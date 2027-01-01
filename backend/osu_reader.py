"""Zero-injection, read-only osu!stable & osu!lazer detector + Songs directory locator.

Ported directly from LeoBlackMT/osumania_map_analyser's Rust `desktop/src/osu/` architecture:
  1. Optional `tosu` (`127.0.0.1:24050/json/v2`) zero-read transport when running.
  2. Native Windows read-only memory reader (`OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)`):
     - 32-bit `osu!.exe` (PE machine 0x014C) -> osu!stable / ppysb signature scanner + anchor cache
     - 64-bit `osu!.exe` (PE machine 0x8664) -> osu!lazer offset-table GameBase & ScreenStack reader
  3. Automatic osu! Songs / Lazer `files` directory discovery (in-memory + cfg + storage.ini + registry).
"""

from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes as wt
import glob
import hashlib
import json
import os
import re
import struct
import time
import urllib.request
import winreg
from typing import Any

# Win32 Constants (Strictly Read-Only!)
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_READ_FLAGS = PROCESS_VM_READ | PROCESS_QUERY_INFORMATION

TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010

MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_READONLY = 0x02

RW_PROTECTIONS = {PAGE_READWRITE, PAGE_WRITECOPY, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY}
READABLE_PROTECTIONS = RW_PROTECTIONS | {PAGE_READONLY, PAGE_EXECUTE_READ}

MOD_BIT_FLAGS: list[tuple[str, int]] = [
    ("NF", 1),
    ("EZ", 2),
    ("TD", 4),
    ("HD", 8),
    ("HR", 16),
    ("SD", 32),
    ("DT", 64),
    ("RX", 128),
    ("HT", 256),
    ("NC", 512),
    ("FL", 1024),
    ("AT", 2048),
    ("SO", 4096),
    ("AP", 8192),
    ("PF", 16384),
    ("4K", 32768),
    ("5K", 65536),
    ("6K", 131072),
    ("7K", 262144),
    ("8K", 524288),
    ("FI", 1048576),
    ("RD", 2097152),
    ("CN", 4194304),
    ("TG", 8388608),
    ("9K", 16777216),
    ("10K", 33554432),
    ("1K", 67108864),
    ("2K", 134217728),
    ("3K", 268435456),
    ("SV2", 536870912),
    ("MR", 1073741824),
]

LAZER_MOD_TYPE_MAP: list[tuple[str, str, float | None]] = [
    ("DoubleTime", "DT", 1.5),
    ("Nightcore", "NC", 1.5),
    ("HalfTime", "HT", 0.75),
    ("Daycore", "DC", 0.75),
    ("HardRock", "HR", None),
    ("Easy", "EZ", None),
    ("Hidden", "HD", None),
    ("Flashlight", "FL", None),
    ("FadeIn", "FI", None),
    ("Mirror", "MR", None),
    ("Invert", "IN", None),
    ("HoldOff", "HO", None),
    ("Classic", "CL", None),
    ("ScoreV2", "SV2", None),
    ("DifficultyAdjust", "DA", None),
    ("NoFail", "NF", None),
    ("Relax", "RX", None),
    ("Autoplay", "AT", None),
    ("Cinema", "CN", None),
    ("Perfect", "PF", None),
    ("SuddenDeath", "SD", None),
    ("Random", "RD", None),
    ("Key4", "4K", None),
    ("Key5", "5K", None),
    ("Key6", "6K", None),
    ("Key7", "7K", None),
    ("Key8", "8K", None),
    ("Key9", "9K", None),
    ("Key10", "10K", None),
]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", wt.LONG),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("th32ModuleID", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("GlblcntUsage", wt.DWORD),
        ("ProccntUsage", wt.DWORD),
        ("modBaseAddr", ctypes.c_void_p),
        ("modBaseSize", wt.DWORD),
        ("hModule", wt.HMODULE),
        ("szModule", wt.WCHAR * 256),
        ("szExePath", wt.WCHAR * 260),
    ]


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_uint64),
        ("AllocationBase", ctypes.c_uint64),
        ("AllocationProtect", wt.DWORD),
        ("__alignment1", wt.DWORD),
        ("RegionSize", ctypes.c_uint64),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("__alignment2", wt.DWORD),
    ]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.ReadProcessMemory.argtypes = [
    wt.HANDLE,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.ReadProcessMemory.restype = wt.BOOL
kernel32.VirtualQueryEx.argtypes = [
    wt.HANDLE,
    ctypes.c_void_p,
    ctypes.POINTER(MEMORY_BASIC_INFORMATION64),
    ctypes.c_size_t,
]
kernel32.VirtualQueryEx.restype = ctypes.c_size_t
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wt.BOOL
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wt.BOOL
kernel32.Module32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Module32FirstW.restype = wt.BOOL
kernel32.Module32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
kernel32.Module32NextW.restype = wt.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ctypes.POINTER(wt.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL


class VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wt.DWORD),
        ("dwStrucVersion", wt.DWORD),
        ("dwFileVersionMS", wt.DWORD),
        ("dwFileVersionLS", wt.DWORD),
        ("dwProductVersionMS", wt.DWORD),
        ("dwProductVersionLS", wt.DWORD),
        ("dwFileFlagsMask", wt.DWORD),
        ("dwFileFlags", wt.DWORD),
        ("dwFileOS", wt.DWORD),
        ("dwFileType", wt.DWORD),
        ("dwFileSubtype", wt.DWORD),
        ("dwFileDateMS", wt.DWORD),
        ("dwFileDateLS", wt.DWORD),
    ]


def read_pe_file_version(path: str) -> str:
    """Read the Windows PE FileVersion resource (e.g. lazer '2026.1231.0.0')."""
    if not path or not os.path.isfile(path):
        return ""
    try:
        version = ctypes.WinDLL("version", use_last_error=True)
        version.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        version.GetFileVersionInfoSizeW.restype = wt.DWORD
        version.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        version.GetFileVersionInfoW.restype = wt.BOOL
        version.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wt.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wt.UINT),
        ]
        version.VerQueryValueW.restype = wt.BOOL

        handle = wt.DWORD(0)
        size = version.GetFileVersionInfoSizeW(path, ctypes.byref(handle))
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wt.UINT(0)
        if not version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        if not ptr.value or length.value < ctypes.sizeof(VS_FIXEDFILEINFO):
            return ""
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        if info.dwSignature != 0xFEEF04BD:
            return ""
        parts = [
            info.dwFileVersionMS >> 16,
            info.dwFileVersionMS & 0xFFFF,
            info.dwFileVersionLS >> 16,
            info.dwFileVersionLS & 0xFFFF,
        ]
        return ".".join(str(p) for p in parts)
    except Exception:
        return ""


def lazer_version_key(version: Any) -> tuple[int, ...]:
    """Normalize a lazer version string ('2026.1231.0.0' / '2026.1231.0') to a comparable tuple."""
    nums = [int(x) for x in re.findall(r"\d+", str(version or ""))]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def decode_mods_bitmask(mask: int) -> dict[str, Any]:
    codes: list[str] = []
    for code, bit in MOD_BIT_FLAGS:
        if (mask & bit) != 0:
            codes.append(code)
    rate = 1.0
    if "NC" in codes or "DT" in codes:
        rate = 1.5
    elif "HT" in codes:
        rate = 0.75
    od_flag = "HR" if "HR" in codes else ("EZ" if "EZ" in codes else None)
    is_sv2 = "SV2" in codes
    mods_str = "".join(codes) if codes else "NM"
    return {
        "codes": codes,
        "mods_str": mods_str,
        "rate": rate,
        "od_flag": od_flag,
        "cvt_flag": None,
        "classic_mod": not is_sv2,
        "is_score_v2": is_sv2,
    }


def parse_osu_header_quick(osu_path: str) -> dict[str, Any]:
    """Fast header-only + background + note/mania check for a .osu file."""
    info: dict[str, Any] = {
        "mode": 0,
        "keys": 4,
        "od": 8.0,
        "title": "",
        "artist": "",
        "creator": "",
        "version": "",
        "audio": "",
        "background": "",
        "first_object_ms": 0,
        "last_object_ms": 0,
    }
    if not osu_path or not os.path.isfile(osu_path):
        return info
    sec = ""
    first_seen = False
    last_end = 0
    try:
        with open(osu_path, "r", encoding="utf-8-sig", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("//"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    sec = line[1:-1]
                    continue
                if sec == "General":
                    if line.startswith("Mode:"):
                        try:
                            info["mode"] = int(line.split(":", 1)[1].strip())
                        except ValueError:
                            pass
                    elif line.startswith("AudioFilename:"):
                        info["audio"] = line.split(":", 1)[1].strip()
                elif sec == "Difficulty":
                    if line.startswith("CircleSize:"):
                        try:
                            info["keys"] = max(1, int(round(float(line.split(":", 1)[1].strip()))))
                        except ValueError:
                            pass
                    elif line.startswith("OverallDifficulty:"):
                        try:
                            info["od"] = float(line.split(":", 1)[1].strip())
                        except ValueError:
                            pass
                elif sec == "Metadata":
                    if line.startswith("Title:") and not info["title"]:
                        info["title"] = line.split(":", 1)[1].strip()
                    elif line.startswith("TitleUnicode:"):
                        val = line.split(":", 1)[1].strip()
                        if val:
                            info["title"] = val
                    elif line.startswith("Artist:") and not info["artist"]:
                        info["artist"] = line.split(":", 1)[1].strip()
                    elif line.startswith("ArtistUnicode:"):
                        val = line.split(":", 1)[1].strip()
                        if val:
                            info["artist"] = val
                    elif line.startswith("Creator:"):
                        info["creator"] = line.split(":", 1)[1].strip()
                    elif line.startswith("Version:"):
                        info["version"] = line.split(":", 1)[1].strip()
                elif sec == "Events":
                    if not info["background"] and line.startswith("0,0,"):
                        rest = line[4:].strip().lstrip('"')
                        bg_name = rest.split('"', 1)[0].strip()
                        if bg_name:
                            info["background"] = bg_name
                elif sec == "HitObjects":
                    parts = line.split(",")
                    if len(parts) >= 4:
                        try:
                            t = int(round(float(parts[2])))
                            typ = int(parts[3])
                            if not first_seen:
                                info["first_object_ms"] = t
                                first_seen = True
                            end_t = t
                            if (typ & 128) != 0 and len(parts) >= 6:
                                tail_str = parts[5].split(":", 1)[0].strip()
                                if tail_str:
                                    end_t = max(t, int(round(float(tail_str))))
                            if end_t > last_end:
                                last_end = end_t
                        except ValueError:
                            pass
        info["last_object_ms"] = last_end
    except Exception:
        pass
    return info


def discover_static_osu_folders() -> dict[str, str]:
    """Discover osu!stable Songs dir and osu!lazer files dir even when osu! is not running."""
    stable_dir = ""
    songs_dir = ""
    lazer_files_dir = ""

    # 1. Registry lookup for osu!stable exe path
    reg_paths = [
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\osu\Shell\Open\Command"),
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\osu!\shell\open\command"),
        (winreg.HKEY_CLASSES_ROOT, r"osu\Shell\Open\Command"),
        (winreg.HKEY_CLASSES_ROOT, r"osu!\shell\open\command"),
    ]
    for root, sub in reg_paths:
        try:
            with winreg.OpenKey(root, sub) as k:
                val, _ = winreg.QueryValueEx(k, "")
                m = re.search(r'"([^"]+osu!\.exe)"', str(val), re.IGNORECASE)
                if m and os.path.isfile(m.group(1)):
                    cand = os.path.dirname(m.group(1))
                    # Check PE bitness: stable has Songs or osu!.cfg
                    if os.path.isdir(os.path.join(cand, "Songs")) or glob.glob(os.path.join(cand, "osu!.*.cfg")):
                        stable_dir = cand
                        break
        except OSError:
            pass

    if not stable_dir:
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(local_app, "osu!"),
            r"D:\osu!",
            r"D:\Games\osu!",
            r"C:\osu!",
            r"C:\Games\osu!",
            r"E:\osu!",
            r"G:\osu!",
        ]
        for c in candidates:
            if c and os.path.isfile(os.path.join(c, "osu!.exe")):
                stable_dir = c
                break

    if stable_dir:
        songs_dir = resolve_stable_songs_from_game_dir(stable_dir)

    # 2. osu!lazer storage.ini or default %APPDATA%\osu\files
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        for folder_name in ("osu", "osu!"):
            ini_path = os.path.join(appdata, folder_name, "storage.ini")
            if os.path.isfile(ini_path):
                try:
                    with open(ini_path, "r", encoding="utf-8-sig", errors="replace") as f:
                        for line in f:
                            s = line.strip()
                            if s.lower().startswith("fullpath") and "=" in s:
                                custom_root = s.split("=", 1)[1].strip()
                                cand_files = os.path.join(custom_root, "files")
                                if os.path.isdir(cand_files):
                                    lazer_files_dir = cand_files
                                    break
                except OSError:
                    pass
            if not lazer_files_dir:
                cand_files = os.path.join(appdata, folder_name, "files")
                if os.path.isdir(cand_files):
                    lazer_files_dir = cand_files
            if lazer_files_dir:
                break

    return {
        "stable_game_dir": stable_dir,
        "stable_songs_dir": songs_dir,
        "lazer_files_dir": lazer_files_dir,
    }


def resolve_stable_songs_from_game_dir(game_dir: str, cfg_override: str | None = None) -> str:
    if cfg_override:
        cand = cfg_override if os.path.isabs(cfg_override) else os.path.join(game_dir, cfg_override)
        if os.path.isdir(cand):
            return os.path.abspath(cand)

    # Parse osu!.<WindowsUser>.cfg for BeatmapDirectory
    for cfg_path in glob.glob(os.path.join(game_dir, "osu!.*.cfg")):
        base_name = os.path.basename(cfg_path).lower()
        if base_name == "osu!.cfg":
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == "BeatmapDirectory":
                        raw = v.strip().strip('"')
                        if raw:
                            cand = raw if os.path.isabs(raw) else os.path.join(game_dir, raw)
                            if os.path.isdir(cand):
                                return os.path.abspath(cand)
        except OSError:
            pass

    default_songs = os.path.join(game_dir, "Songs")
    return os.path.abspath(default_songs) if os.path.isdir(default_songs) else ""


_OSU_KEY_TO_VK: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{f"D{d}": ord("0") + d for d in range(10)},
    **{str(d): ord("0") + d for d in range(10)},
    **{f"NUMPAD{d}": 0x60 + d for d in range(10)},
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "LSHIFT": 0xA0,
    "LEFTSHIFT": 0xA0,
    "RSHIFT": 0xA1,
    "RIGHTSHIFT": 0xA1,
    "LCONTROL": 0xA2,
    "LEFTCONTROL": 0xA2,
    "RCONTROL": 0xA3,
    "RIGHTCONTROL": 0xA3,
    "LALT": 0xA4,
    "LEFTALT": 0xA4,
    "RALT": 0xA5,
    "RIGHTALT": 0xA5,
    "OEMSEMICOLON": 0xBA,
    "SEMICOLON": 0xBA,
    "OEMPLUS": 0xBB,
    "OEMCOMMA": 0xBC,
    "COMMA": 0xBC,
    "OEMMINUS": 0xBD,
    "OEMPERIOD": 0xBE,
    "PERIOD": 0xBE,
    "OEMQUESTION": 0xBF,
    "SLASH": 0xBF,
    "OEMTILDE": 0xC0,
    "OEMOPENBRACKETS": 0xDB,
    "OEMPIPE": 0xDC,
    "OEMCLOSEBRACKETS": 0xDD,
    "OEMQUOTES": 0xDE,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
}

_DEFAULT_MANIA_VK: dict[str, list[int]] = {
    "4": [0x44, 0x46, 0x4A, 0x4B],  # D F J K
    "5": [0x44, 0x46, 0x20, 0x4A, 0x4B],  # D F Space J K
    "6": [0x53, 0x44, 0x46, 0x4A, 0x4B, 0x4C],  # S D F J K L
    "7": [0x53, 0x44, 0x46, 0x20, 0x4A, 0x4B, 0x4C],  # S D F Space J K L
    "8": [0x41, 0x53, 0x44, 0x46, 0x4A, 0x4B, 0x4C, 0xBA],
    "9": [0x41, 0x53, 0x44, 0x46, 0x20, 0x4A, 0x4B, 0x4C, 0xBA],
}


def read_stable_mania_keybinds(game_dir: str) -> dict[str, list[int]]:
    """Read player's osu!stable ManiaLayoutsNK keybinds from osu!.<User>.cfg -> Win32 VK codes."""
    result: dict[str, list[int]] = {k: list(v) for k, v in _DEFAULT_MANIA_VK.items()}
    if not game_dir or not os.path.isdir(game_dir):
        return result
    try:
        for fn in os.listdir(game_dir):
            if fn.startswith("osu!.") and fn.endswith(".cfg"):
                full = os.path.join(game_dir, fn)
                with open(full, "r", encoding="utf-8", errors="ignore") as f:
                    for raw in f:
                        line = raw.strip()
                        if not line.startswith("ManiaLayouts"):
                            continue
                        m = re.match(r"^ManiaLayouts(\d+)K\s*=\s*(.+)$", line)
                        if not m:
                            continue
                        k_str = m.group(1)
                        k_num = int(k_str)
                        tokens = m.group(2).strip().split()
                        if len(tokens) >= k_num:
                            vks: list[int] = []
                            for tok in tokens[:k_num]:
                                vk = _OSU_KEY_TO_VK.get(tok.strip().upper(), 0)
                                vks.append(vk)
                            if all(v > 0 for v in vks):
                                result[k_str] = vks
    except Exception:
        pass
    return result


def read_stable_local_usernames(game_dir: str) -> list[str]:
    names: list[str] = []
    if not game_dir or not os.path.isdir(game_dir):
        return names
    for cfg_path in glob.glob(os.path.join(game_dir, "osu!.*.cfg")):
        try:
            with open(cfg_path, "r", encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == "Username":
                        u = v.strip().strip('"').strip()
                        if u and u not in names:
                            names.append(u)
        except OSError:
            pass
    return names


def pattern_to_regex(pattern_hex: str) -> re.Pattern[bytes]:
    tokens = pattern_hex.strip().split()
    parts: list[bytes] = []
    for tok in tokens:
        if tok in ("??", "?"):
            parts.append(b".")
        else:
            b = bytes([int(tok, 16)])
            parts.append(re.escape(b))
    return re.compile(b"".join(parts), re.DOTALL)


def to_lazer_rel_path(store_hash: str) -> str | None:
    h = (store_hash or "").strip().lower()
    if len(h) != 64 or not all(c in "0123456789abcdef" for c in h):
        return None
    return os.path.join(h[0], h[:2], h)


class WinProcessReader:
    """Thin read-only wrapper around a single target process handle."""

    def __init__(self, pid: int, handle: int, exe_path: str, pe_machine: int, module_base: int):
        self.pid = pid
        self.handle = handle
        self.exe_path = exe_path
        self.pe_machine = pe_machine  # 0x014C = x86 stable, 0x8664 = x64 lazer
        self.module_base = module_base
        self.client = "lazer" if pe_machine == 0x8664 else "stable"

    def close(self) -> None:
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = 0

    def is_alive(self) -> bool:
        if not self.handle:
            return False
        # Quick 2-byte MZ read at module_base
        return self.read_bytes(self.module_base, 2) == b"MZ"

    def read_bytes(self, addr: int, size: int) -> bytes | None:
        if not self.handle or addr <= 0 or size <= 0 or size > 2 * 1024 * 1024:
            return None
        buf = ctypes.create_string_buffer(size)
        read_n = ctypes.c_size_t(0)
        ok = kernel32.ReadProcessMemory(
            self.handle,
            ctypes.c_void_p(addr),
            buf,
            size,
            ctypes.byref(read_n),
        )
        if not ok or read_n.value != size:
            return None
        return buf.raw

    def read_u8(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 1)
        return b[0] if b else None

    def read_u16(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 2)
        return struct.unpack("<H", b)[0] if b else None

    def read_i32(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<i", b)[0] if b else None

    def read_u32(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<I", b)[0] if b else None

    def read_u64(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 8)
        return struct.unpack("<Q", b)[0] if b else None

    def read_f32(self, addr: int) -> float | None:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<f", b)[0] if b else None

    def read_f64(self, addr: int) -> float | None:
        b = self.read_bytes(addr, 8)
        return struct.unpack("<d", b)[0] if b else None

    def read_ptr32_indirect(self, addr: int) -> int | None:
        """Two-hop dereference `[[addr]]` matching MMA win::read_pointer."""
        p1 = self.read_u32(addr)
        if not p1:
            return None
        return self.read_u32(p1)

    def read_csharp_string32(self, ptr: int) -> str | None:
        """32-bit CLR System.String: length @ +0x4, UTF-16 chars @ +0x8."""
        if not ptr or ptr < 0x10000:
            return None
        length = self.read_i32(ptr + 4)
        if length is None or length < 0 or length > 2048:
            return None
        if length == 0:
            return ""
        raw = self.read_bytes(ptr + 8, length * 2)
        if raw is None:
            return None
        try:
            return raw.decode("utf-16-le", errors="replace")
        except Exception:
            return None

    def read_csharp_string64(self, ptr: int, len_off: int = 8, chars_off: int = 12) -> str | None:
        """64-bit CoreCLR System.String: length @ +0x8, UTF-16 chars @ +0xC."""
        if not ptr or ptr < 0x10000:
            return None
        length = self.read_i32(ptr + len_off)
        if length is None or length < 0 or length > 2048:
            return None
        if length == 0:
            return ""
        raw = self.read_bytes(ptr + chars_off, length * 2)
        if raw is None:
            return None
        try:
            return raw.decode("utf-16-le", errors="replace")
        except Exception:
            return None

    def iter_regions(self, rw_only: bool = True) -> list[tuple[int, int]]:
        prot_set = RW_PROTECTIONS if rw_only else READABLE_PROTECTIONS
        max_addr = 0x7FFF0000 if self.pe_machine == 0x014C else 0x00007FFFFFFF0000
        addr = 0x10000
        mbi = MEMORY_BASIC_INFORMATION64()
        mbi_size = ctypes.sizeof(mbi)
        regions: list[tuple[int, int]] = []
        while addr < max_addr and len(regions) < 65536:
            ret = kernel32.VirtualQueryEx(
                self.handle,
                ctypes.c_void_p(addr),
                ctypes.byref(mbi),
                mbi_size,
            )
            if not ret or mbi.RegionSize == 0:
                break
            if (
                mbi.State == MEM_COMMIT
                and (mbi.Protect & PAGE_GUARD) == 0
                and (mbi.Protect & PAGE_NOACCESS) == 0
                and (mbi.Protect & 0xFF) in prot_set
            ):
                regions.append((int(mbi.BaseAddress), int(mbi.RegionSize)))
            next_addr = int(mbi.BaseAddress) + int(mbi.RegionSize)
            if next_addr <= addr:
                break
            addr = next_addr
        return regions

    def list_modules(self) -> list[tuple[int, str]]:
        flags = TH32CS_SNAPMODULE | (TH32CS_SNAPMODULE32 if self.pe_machine == 0x014C else 0)
        snap = kernel32.CreateToolhelp32Snapshot(flags, self.pid)
        if not snap or snap == wt.HANDLE(-1).value:
            return []
        out: list[tuple[int, str]] = []
        try:
            me = MODULEENTRY32W()
            me.dwSize = ctypes.sizeof(me)
            if kernel32.Module32FirstW(snap, ctypes.byref(me)):
                while True:
                    base = int(me.modBaseAddr or 0)
                    name = str(me.szModule)
                    if base and name:
                        out.append((base, name))
                    if not kernel32.Module32NextW(snap, ctypes.byref(me)):
                        break
        finally:
            kernel32.CloseHandle(snap)
        return out


def find_osu_process() -> WinProcessReader | None:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return None
    pids: list[int] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                if str(pe.szExeFile).lower() == "osu!.exe":
                    pids.append(int(pe.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)

    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_READ_FLAGS, False, pid)
        if not handle:
            continue
        buf = ctypes.create_unicode_buffer(1024)
        sz = wt.DWORD(1024)
        exe_path = ""
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(sz)):
            exe_path = buf.value
        if not exe_path or not os.path.isfile(exe_path):
            kernel32.CloseHandle(handle)
            continue

        # Read PE machine from file header & find main module base
        pe_machine = 0
        try:
            with open(exe_path, "rb") as f:
                mz = f.read(64)
                if len(mz) == 64 and mz[:2] == b"MZ":
                    e_lfanew = struct.unpack("<I", mz[60:64])[0]
                    f.seek(e_lfanew)
                    sig_hdr = f.read(6)
                    if len(sig_hdr) == 6 and sig_hdr[:4] == b"PE\x00\x00":
                        pe_machine = struct.unpack("<H", sig_hdr[4:6])[0]
        except OSError:
            pass

        if pe_machine not in (0x014C, 0x8664):
            kernel32.CloseHandle(handle)
            continue

        # Main module base
        mod_base = 0x00400000 if pe_machine == 0x014C else 0
        flags = TH32CS_SNAPMODULE | (TH32CS_SNAPMODULE32 if pe_machine == 0x014C else 0)
        msnap = kernel32.CreateToolhelp32Snapshot(flags, pid)
        if msnap and msnap != wt.HANDLE(-1).value:
            try:
                me = MODULEENTRY32W()
                me.dwSize = ctypes.sizeof(me)
                if kernel32.Module32FirstW(msnap, ctypes.byref(me)):
                    while True:
                        if str(me.szModule).lower() == "osu!.exe":
                            mod_base = int(me.modBaseAddr or 0)
                            break
                        if not kernel32.Module32NextW(msnap, ctypes.byref(me)):
                            break
            finally:
                kernel32.CloseHandle(msnap)

        return WinProcessReader(pid, handle, exe_path, pe_machine, mod_base)
    return None


class OsuReader:
    """Unified low-overhead osu! game state reader (tosu / osu!stable / osu!lazer)."""

    def __init__(self, offsets_dir: str, data_dir: str):
        self.offsets_dir = offsets_dir
        self.data_dir = data_dir
        self.anchor_cache_path = os.path.join(data_dir, "anchor_cache.json")

        self.proc: WinProcessReader | None = None
        self.stable_table: dict[str, Any] | None = None
        self.stable_anchors: dict[str, int] | None = None
        self.stable_usernames: list[str] = []
        self._static_dirs = discover_static_osu_folders()
        self._last_static_refresh = time.time()
        self.stable_keybinds: dict[str, list[int]] = read_stable_mania_keybinds(
            self._static_dirs.get("stable_game_dir", "")
        )

        self.lazer_table: dict[str, Any] | None = None
        self.lazer_game_base: int = 0
        self.lazer_modules: list[tuple[int, str]] = []
        self.lazer_files_dir: str = ""
        self.lazer_last_play_mods: list[dict[str, Any]] = []

        self._last_osu_header_cache: tuple[str, dict[str, Any]] = ("", {})
        self._tosu_backoff_until: float = 0.0

        # Live per-lane judgement & KPS session state (zero-injection read-only)
        self._lane_session_key: tuple[int, int, int] | None = None
        self._lane_notes: list[tuple[int, int]] = []  # (note_ptr, col)
        self._lane_judged: bytearray = bytearray()
        self._lane_scan_floor: int = 0
        self._lane_counts: list[list[int]] = []  # per col: [geki, 300, 200, 100, 50, miss]
        self._replay_session_key: tuple[int, int] | None = None
        self._replay_cursor: int = 0
        self._replay_prev_mask: int = 0
        self._kps_timestamps: collections.deque[float] = collections.deque()
        self._peak_kps: int = 0
        self._pressed_mask: int = 0
        self._lazer_hit_session_key: tuple[int, int] | None = None
        self._lazer_hit_cursor: int = 0
        self._lazer_lane_counts: list[list[int]] = []
        self._lazer_rep_session_key: tuple[int, int] | None = None
        self._lazer_rep_cursor: int = 0
        self._lazer_rep_prev_mask: int = 0
        self._lazer_kps_timestamps: collections.deque[float] = collections.deque()
        self._lazer_peak_kps: int = 0
        self._lazer_pressed_mask: int = 0
        self._last_live_telemetry: dict[str, Any] | None = None

    def get_discovered_dirs(self) -> dict[str, str]:
        if time.time() - self._last_static_refresh > 30:
            self._static_dirs = discover_static_osu_folders()
            self._last_static_refresh = time.time()
        return dict(self._static_dirs)

    # ---- 1. Optional tosu / MMA HTTP reader (zero duplicate memory reads) ----

    def try_read_tosu(self, endpoint: str = "127.0.0.1:24050") -> dict[str, Any] | None:
        now = time.monotonic()
        if now < self._tosu_backoff_until:
            return None
        url = f"http://{endpoint.strip()}/json/v2"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=0.06) as resp:
                if resp.status != 200:
                    self._tosu_backoff_until = now + 15.0
                    return None
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception:
            self._tosu_backoff_until = now + 15.0
            return None

        if not isinstance(data, dict) or "state" not in data:
            return None

        client = str(data.get("client") or "stable").lower()
        state_name = str((data.get("state") or {}).get("name") or "menu")
        bm = data.get("beatmap") or {}
        folders = data.get("folders") or {}
        files = data.get("files") or {}
        direct = data.get("directPath") or {}

        songs_dir = str(folders.get("songs") or "")
        bm_folder = str(folders.get("beatmap") or "")
        bm_file = str(files.get("beatmap") or "")
        bg_file = str(files.get("background") or "")

        osu_path = ""
        if direct.get("beatmapFile") and os.path.isfile(str(direct["beatmapFile"])):
            osu_path = str(direct["beatmapFile"])
        elif songs_dir and bm_file:
            cand = os.path.join(songs_dir, bm_folder, bm_file) if bm_folder and bm_folder != "." else os.path.join(songs_dir, bm_file)
            if os.path.isfile(cand):
                osu_path = cand

        bg_path = ""
        if direct.get("beatmapBackground") and os.path.isfile(str(direct["beatmapBackground"])):
            bg_path = str(direct["beatmapBackground"])
        elif songs_dir and bg_file:
            cand = os.path.join(songs_dir, bm_folder, bg_file) if bm_folder and bm_folder != "." else os.path.join(songs_dir, bg_file)
            if os.path.isfile(cand):
                bg_path = cand

        # Mods resolution
        prefer_mods = (
            (data.get("resultsScreen") or {}).get("mods")
            if state_name == "resultScreen"
            else ((data.get("play") or {}).get("mods") if state_name == "play" else (data.get("menu") or {}).get("mods"))
        )
        if not prefer_mods:
            prefer_mods = (data.get("menu") or {}).get("mods") or (data.get("play") or {}).get("mods") or {}

        rate, mods_str, mod_codes, od_flag, cvt_flag, classic_mod, is_sv2 = self._parse_tosu_mods(prefer_mods, client)

        play_obj = data.get("play") or {}
        res_obj = data.get("resultsScreen") or {}
        hits = res_obj.get("hits") if state_name == "resultScreen" else play_obj.get("hits")
        time_obj = bm.get("time") or {}

        hdr = self._cached_header(osu_path)
        return {
            "connected": True,
            "transport": "tosu",
            "client": client,
            "state": state_name,
            "replay": bool(data.get("replay", False)),
            "paused": bool((data.get("game") or {}).get("paused", False)),
            "live_time_ms": int(time_obj.get("live") or 0),
            "first_object_ms": int(time_obj.get("firstObject") or hdr.get("first_object_ms") or 0),
            "last_object_ms": int(time_obj.get("lastObject") or hdr.get("last_object_ms") or 0),
            "md5": str(bm.get("checksum") or bm.get("md5") or ""),
            "beatmap_id": int(bm.get("id") or 0),
            "set_id": int(bm.get("set") or 0),
            "title": str(bm.get("titleUnicode") or bm.get("title") or hdr.get("title") or ""),
            "artist": str(bm.get("artistUnicode") or bm.get("artist") or hdr.get("artist") or ""),
            "version": str(bm.get("version") or hdr.get("version") or ""),
            "mapper": str(bm.get("mapper") or hdr.get("creator") or ""),
            "mode": int((bm.get("mode") or {}).get("number", hdr.get("mode", 3)) if isinstance(bm.get("mode"), dict) else hdr.get("mode", 3)),
            "keys": int((bm.get("stats") or {}).get("cs", {}).get("original", hdr.get("keys", 4)) if isinstance((bm.get("stats") or {}).get("cs"), dict) else hdr.get("keys", 4)),
            "osu_path": osu_path,
            "bg_path": bg_path,
            "songs_dir": songs_dir,
            "rate": rate,
            "mods_str": mods_str,
            "mod_codes": mod_codes,
            "od_flag": od_flag,
            "cvt_flag": cvt_flag,
            "classic_mod": classic_mod,
            "is_score_v2": is_sv2,
            "hits": hits or {},
            "score": int(res_obj.get("score") or play_obj.get("score") or 0),
            "max_combo": int(res_obj.get("maxCombo") or (play_obj.get("combo") or {}).get("max") or 0),
        }

    def _parse_tosu_mods(self, mods_obj: Any, client: str) -> tuple[float, str, list[str], Any, Any, bool, bool]:
        codes: list[str] = []
        rate = 1.0
        od_flag: Any = None
        cvt_flag: Any = None

        if isinstance(mods_obj, dict):
            num = mods_obj.get("number", mods_obj.get("num"))
            if isinstance(num, int) and num > 0:
                dec = decode_mods_bitmask(num)
                codes.extend(dec["codes"])
                rate = dec["rate"]
                od_flag = dec["od_flag"]
            arr = mods_obj.get("array")
            if isinstance(arr, list):
                for item in arr:
                    if isinstance(item, str):
                        c = item.upper()
                        if c and c not in codes:
                            codes.append(c)
                    elif isinstance(item, dict):
                        acr = str(item.get("acronym") or item.get("name") or "").upper()
                        if acr and acr not in codes:
                            codes.append(acr)
                        st = item.get("settings") or {}
                        sc = st.get("speed_change", item.get("speed_change", item.get("rate")))
                        if isinstance(sc, (int, float)) and sc > 0:
                            rate = round(float(sc), 4)
                        if acr == "DA" and isinstance(st.get("overall_difficulty"), (int, float)):
                            od_flag = float(st["overall_difficulty"])
            name_str = str(mods_obj.get("name") or mods_obj.get("str") or "").upper()
            if not codes and name_str and name_str not in ("NM", "NOMOD", "NONE"):
                for code, _ in MOD_BIT_FLAGS:
                    if code in name_str and code not in codes:
                        codes.append(code)

        if rate == 1.0:
            if "DT" in codes or "NC" in codes:
                rate = 1.5
            elif "HT" in codes or "DC" in codes:
                rate = 0.75
        if od_flag is None:
            if "HR" in codes:
                od_flag = "HR"
            elif "EZ" in codes:
                od_flag = "EZ"
        if client == "lazer":
            if "IN" in codes:
                cvt_flag = "IN"
            elif "HO" in codes:
                cvt_flag = "HO"

        is_sv2 = ("SV2" in codes) or (client == "lazer" and "CL" not in codes)
        classic_mod = not is_sv2
        mods_str = "".join(codes) if codes else "NM"
        if abs(rate - 1.0) > 1e-3 and f"{rate:g}x" not in mods_str:
            if rate not in (1.5, 0.75):
                mods_str = f"{mods_str}({rate:.2f}x)"
        return rate, mods_str, codes, od_flag, cvt_flag, classic_mod, is_sv2

    def _cached_header(self, osu_path: str) -> dict[str, Any]:
        if not osu_path:
            return {}
        if self._last_osu_header_cache[0] == osu_path:
            return self._last_osu_header_cache[1]
        hdr = parse_osu_header_quick(osu_path)
        self._last_osu_header_cache = (osu_path, hdr)
        return hdr

    # ---- 2. Native Windows Memory Reader ----

    def poll(
        self,
        *,
        prefer_tosu: bool = True,
        tosu_endpoint: str = "127.0.0.1:24050",
        custom_songs_dir: str = "",
        custom_lazer_files_dir: str = "",
    ) -> dict[str, Any]:
        # Only probe tosu when not already attached natively (avoids loopback connect overhead!)
        if prefer_tosu and self.proc is None:
            tosu_snap = self.try_read_tosu(tosu_endpoint)
            if tosu_snap is not None:
                return tosu_snap

        # Ensure process attached
        if self.proc is not None and not self.proc.is_alive():
            self._detach()

        if self.proc is None:
            self.proc = find_osu_process()
            if self.proc is None:
                return {
                    "connected": False,
                    "transport": "none",
                    "client": None,
                    "state": "offline",
                    "phase": "waiting-for-game",
                    "discovered_dirs": self.get_discovered_dirs(),
                }

        try:
            if self.proc.client == "stable":
                return self._poll_stable(custom_songs_dir)
            else:
                return self._poll_lazer(custom_lazer_files_dir)
        except Exception as exc:
            self._detach()
            return {
                "connected": False,
                "transport": "native",
                "client": None,
                "state": "offline",
                "phase": f"reattaching:{exc}",
                "discovered_dirs": self.get_discovered_dirs(),
            }

    def _detach(self) -> None:
        if self.proc is not None:
            self.proc.close()
        self.proc = None
        self.stable_anchors = None
        self.stable_table = None
        self.lazer_table = None
        self.lazer_game_base = 0
        self.lazer_modules = []
        self.lazer_last_play_mods = []
        self._reset_live_telemetry()

    def _reset_live_telemetry(self) -> None:
        self._lane_session_key = None
        self._lane_notes = []
        self._lane_judged = bytearray()
        self._lane_scan_floor = 0
        self._lane_counts = []
        self._replay_session_key = None
        self._replay_cursor = 0
        self._replay_prev_mask = 0
        self._kps_timestamps.clear()
        self._peak_kps = 0
        self._pressed_mask = 0
        self._lazer_hit_session_key = None
        self._lazer_hit_cursor = 0
        self._lazer_lane_counts = []
        self._lazer_rep_session_key = None
        self._lazer_rep_cursor = 0
        self._lazer_rep_prev_mask = 0
        self._lazer_kps_timestamps.clear()
        self._lazer_peak_kps = 0
        self._lazer_pressed_mask = 0
        self._last_live_telemetry = None

    def _read_lazer_lane_telemetry(
        self,
        player_screen: int,
        keys: int,
        live_ms: int,
        last_object_ms: int,
        tbl: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Read per-column judgements directly from osu!lazer 64-bit ScoreProcessor.hitEvents."""
        assert self.proc is not None
        score_sec = tbl.get("score") or {}
        sp_off = score_sec.get("player_score_processor")
        he_off = score_sec.get("hit_events")
        if sp_off is None or he_off is None or not self._plausible_ptr64(player_screen):
            return None

        k_count = max(1, min(10, int(keys or 4)))
        sp_ptr = self._read_ptr64_field(player_screen, int(sp_off))
        if not sp_ptr:
            return None
        he_list = self._read_ptr64_field(sp_ptr, int(he_off))
        if not he_list:
            return None

        items_ptr = self._read_ptr64_field(he_list, 0x08)
        size = self.proc.read_i32(he_list + 0x10) or 0
        if not items_ptr or size < 0 or size > 500000:
            return None

        skey = (player_screen, he_list)
        if self._lazer_hit_session_key != skey or size < self._lazer_hit_cursor or len(self._lazer_lane_counts) != k_count:
            self._lazer_hit_session_key = skey
            self._lazer_hit_cursor = 0
            self._lazer_lane_counts = [[0, 0, 0, 0, 0, 0] for _ in range(k_count)]

        stride = int(score_sec.get("stride", 64))
        ho_off = int(score_sec.get("hit_object", 0))
        res_off = int(score_sec.get("result", 24))
        col_off = int(score_sec.get("column", 72))

        if size > self._lazer_hit_cursor:
            # Process up to 512 new events per tick to keep tick <0.3ms
            end_idx = min(size, self._lazer_hit_cursor + 512)
            cnt = end_idx - self._lazer_hit_cursor
            raw = self.proc.read_bytes(items_ptr + 0x10 + self._lazer_hit_cursor * stride, cnt * stride)
            if raw and len(raw) == cnt * stride:
                advanced = 0
                for i in range(cnt):
                    base = i * stride
                    ho_ptr = struct.unpack_from("<Q", raw, base + ho_off)[0]
                    res_val = struct.unpack_from("<i", raw, base + res_off)[0]
                    if res_val in (1, 2, 3, 4, 5, 6):
                        if not self._plausible_ptr64(ho_ptr):
                            break
                        col = self.proc.read_i32(ho_ptr + col_off)
                        if col is None or not (0 <= col < k_count):
                            break
                        b = self._lazer_lane_counts[col]
                        if res_val == 6:  # Perfect / MAX
                            b[0] += 1
                        elif res_val == 5:  # Great / 300
                            b[1] += 1
                        elif res_val == 4:  # Good / 200
                            b[2] += 1
                        elif res_val == 3:  # Ok / 100
                            b[3] += 1
                        elif res_val == 2:  # Meh / 50
                            b[4] += 1
                        elif res_val == 1:  # Miss
                            b[5] += 1
                    advanced += 1
                self._lazer_hit_cursor += advanced

        # 2. Live KPS & pressed columns from Lazer Player.Score -> Replay -> Frames (works for ANY keybinds!)
        now_mono = time.monotonic()
        p_score_off = score_sec.get("player_score")
        s_rep_off = score_sec.get("score_replay")
        r_frames_off = score_sec.get("replay_frames")
        r_acts_off = score_sec.get("replay_actions")
        a_items_off = int(score_sec.get("actions_items", 8))
        a_size_off = int(score_sec.get("actions_size", 16))

        if p_score_off is not None and s_rep_off is not None and r_frames_off is not None and r_acts_off is not None:
            p_score = self._read_ptr64_field(player_screen, int(p_score_off))
            rep_ptr = self._read_ptr64_field(p_score or 0, int(s_rep_off)) if p_score else None
            frames_list = self._read_ptr64_field(rep_ptr or 0, int(r_frames_off)) if rep_ptr else None
            if frames_list:
                f_items = self._read_ptr64_field(frames_list, 0x08)
                f_size = self.proc.read_i32(frames_list + 0x10) or 0
                rkey = (player_screen, frames_list)
                if self._lazer_rep_session_key != rkey or f_size < self._lazer_rep_cursor:
                    self._lazer_rep_session_key = rkey
                    self._lazer_rep_cursor = max(0, f_size - 4)
                    self._lazer_rep_prev_mask = 0
                    self._lazer_kps_timestamps.clear()
                    self._lazer_peak_kps = 0
                    self._lazer_pressed_mask = 0

                if f_items and f_size > self._lazer_rep_cursor:
                    start_i = max(self._lazer_rep_cursor, f_size - 96)
                    cnt_f = f_size - start_i
                    raw_f = self.proc.read_bytes(f_items + 0x10 + start_i * 8, cnt_f * 8)
                    if raw_f and len(raw_f) == cnt_f * 8:
                        f_ptrs = struct.unpack(f"<{cnt_f}Q", raw_f)
                        for fptr in f_ptrs:
                            if not self._plausible_ptr64(fptr):
                                continue
                            act_list = self._read_ptr64_field(fptr, int(r_acts_off))
                            mask = 0
                            if act_list:
                                a_items = self._read_ptr64_field(act_list, a_items_off)
                                a_size = self.proc.read_i32(act_list + a_size_off) or 0
                                if a_items and 0 < a_size <= 16:
                                    raw_a = self.proc.read_bytes(a_items + 0x10, a_size * 4)
                                    if raw_a and len(raw_a) == a_size * 4:
                                        for act_val in struct.unpack(f"<{a_size}i", raw_a):
                                            # ManiaAction.Key1 = 10 .. Key10 = 19 (or Special1 = 1)
                                            if 10 <= act_val < 10 + k_count:
                                                mask |= 1 << (act_val - 10)
                                            elif 0 <= act_val < k_count:
                                                mask |= 1 << act_val
                            rising = mask & ~self._lazer_rep_prev_mask
                            if rising:
                                for _ in range(bin(rising).count("1")):
                                    self._lazer_kps_timestamps.append(now_mono)
                            self._lazer_rep_prev_mask = mask
                            self._lazer_pressed_mask = mask
                    self._lazer_rep_cursor = f_size

        cutoff = now_mono - 1.0
        while self._lazer_kps_timestamps and self._lazer_kps_timestamps[0] < cutoff:
            self._lazer_kps_timestamps.popleft()
        cur_kps = len(self._lazer_kps_timestamps)
        if cur_kps > self._lazer_peak_kps:
            self._lazer_peak_kps = cur_kps

        lanes: list[dict[str, Any]] = []
        for col in range(k_count):
            geki, n300, n200, n100, n50, miss = self._lazer_lane_counts[col]
            tot = geki + n300 + n200 + n100 + n50 + miss
            if tot > 0:
                v1 = (300 * (geki + n300) + 200 * n200 + 100 * n100 + 50 * n50) / (300.0 * tot) * 100.0
                v2 = (305 * geki + 300 * n300 + 200 * n200 + 100 * n100 + 50 * n50) / (305.0 * tot) * 100.0
            else:
                v1 = 100.0
                v2 = 100.0
            lanes.append(
                {
                    "col": col,
                    "acc_v1": round(v1, 2),
                    "acc_v2": round(v2, 2),
                    "miss": miss,
                    "total": tot,
                    "pressed": bool(self._lazer_pressed_mask & (1 << col)),
                }
            )

        half = k_count // 2
        left_cols = list(range(0, half))
        right_cols = list(range(k_count - half, k_count))

        def _hand_acc(cols: list[int]) -> float | None:
            pts = 0
            tot = 0
            for c in cols:
                g, c3, c2, c1, c5, m = self._lazer_lane_counts[c]
                t = g + c3 + c2 + c1 + c5 + m
                if t > 0:
                    pts += 305 * g + 300 * c3 + 200 * c2 + 100 * c1 + 50 * c5
                    tot += t
            return round((pts / (305.0 * tot)) * 100.0, 2) if tot > 0 else None

        progress = 0.0
        if last_object_ms > 0 and live_ms > 0:
            progress = max(0.0, min(1.0, live_ms / float(last_object_ms)))

        return {
            "playing": True,
            "keys": k_count,
            "live_ms": live_ms,
            "total_ms": last_object_ms,
            "progress": round(progress, 4),
            "kps": cur_kps,
            "peak_kps": self._lazer_peak_kps,
            "pressed_mask": self._lazer_pressed_mask,
            "left_acc": _hand_acc(left_cols),
            "right_acc": _hand_acc(right_cols),
            "lanes": lanes,
        }

    def _read_stable_lane_telemetry(
        self,
        gp: int,
        score_base: int,
        keys: int,
        live_ms: int,
        last_object_ms: int,
        topo: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Read per-column judgements from [gameplay+0xDC] List<Note> and live KPS from
        [score+0x34] List<ReplayFrame> in <0.3ms per tick (100% read-only).
        """
        assert self.proc is not None
        k_count = max(1, min(10, int(keys or 4)))
        notes_spec = topo.get("notes") or {}
        rep_spec = topo.get("replay") or {}

        # 1. Per-column judgements via List<Note>
        note_list_off = int(notes_spec.get("note_list_from_gameplay", 220))
        n_items_off = int(notes_spec.get("list_items", 4))
        n_size_off = int(notes_spec.get("list_size", 12))
        n_arr_off = int(notes_spec.get("array_data", 8))
        n_col_off = int(notes_spec.get("note_column", 156))
        n_jdg_off = int(notes_spec.get("note_judgement", 92))

        note_list = self.proc.read_u32(gp + note_list_off) or 0
        if note_list >= 0x10000:
            items_ptr = self.proc.read_u32(note_list + n_items_off) or 0
            n_size = self.proc.read_i32(note_list + n_size_off) or 0
            if items_ptr >= 0x10000 and 0 < n_size <= 40000:
                skey = (gp, note_list, n_size)
                if self._lane_session_key != skey:
                    self._lane_session_key = skey
                    self._lane_counts = [[0, 0, 0, 0, 0, 0] for _ in range(k_count)]
                    self._lane_judged = bytearray(n_size)
                    self._lane_scan_floor = 0
                    self._lane_notes = []
                    raw_ptrs = self.proc.read_bytes(items_ptr + n_arr_off, n_size * 4)
                    if raw_ptrs and len(raw_ptrs) == n_size * 4:
                        ptrs = struct.unpack(f"<{n_size}I", raw_ptrs)
                        for ptr in ptrs:
                            if ptr >= 0x10000:
                                col = self.proc.read_i32(ptr + n_col_off)
                                c_idx = int(col) if (col is not None and 0 <= col < k_count) else 0
                                self._lane_notes.append((ptr, c_idx))
                            else:
                                self._lane_notes.append((0, 0))

                # Incrementally check unjudged notes from _lane_scan_floor onward
                total_n = len(self._lane_notes)
                consecutive_unjudged = 0
                new_floor = self._lane_scan_floor
                floor_locked = False
                for idx in range(self._lane_scan_floor, total_n):
                    if self._lane_judged[idx]:
                        if not floor_locked:
                            new_floor = idx + 1
                        continue
                    ptr, col = self._lane_notes[idx]
                    if ptr < 0x10000:
                        self._lane_judged[idx] = 1
                        continue
                    jdg = self.proc.read_i32(ptr + n_jdg_off)
                    if jdg is None or jdg == 0:
                        floor_locked = True
                        consecutive_unjudged += 1
                        if consecutive_unjudged >= 48:
                            break
                        continue
                    self._lane_judged[idx] = 1
                    consecutive_unjudged = 0
                    if not floor_locked:
                        new_floor = idx + 1
                    b = self._lane_counts[col]
                    if jdg == 268435456:  # MAX (300g)
                        b[0] += 1
                    elif jdg == 134217728:  # 300
                        b[1] += 1
                    elif jdg == 67108864:  # 200
                        b[2] += 1
                    elif jdg == 33554432:  # 100
                        b[3] += 1
                    elif jdg == 16777216:  # 50
                        b[4] += 1
                    elif jdg < 0:  # miss (-65536)
                        b[5] += 1
                self._lane_scan_floor = new_floor

        # 2. Live KPS & active pressed columns via List<ReplayFrame>
        now_mono = time.monotonic()
        if score_base >= 0x10000:
            r_frames_off = int(rep_spec.get("score_frames", 52))
            r_items_off = int(rep_spec.get("list_items", 4))
            r_size_off = int(rep_spec.get("list_size", 12))
            r_arr_off = int(rep_spec.get("array_data", 8))
            r_keys_off = int(rep_spec.get("frame_keys", 4))

            frame_list = self.proc.read_u32(score_base + r_frames_off) or 0
            if frame_list >= 0x10000:
                f_items = self.proc.read_u32(frame_list + r_items_off) or 0
                f_size = self.proc.read_i32(frame_list + r_size_off) or 0
                rkey = (score_base, frame_list)
                if self._replay_session_key != rkey or f_size < self._replay_cursor:
                    self._replay_session_key = rkey
                    self._replay_cursor = max(0, f_size - 4)
                    self._replay_prev_mask = 0
                    self._kps_timestamps.clear()
                    self._peak_kps = 0
                    self._pressed_mask = 0

                if f_items >= 0x10000 and f_size > self._replay_cursor:
                    # Cap catch-up batch to last 96 frames for zero latency spikes
                    start_i = max(self._replay_cursor, f_size - 96)
                    cnt = f_size - start_i
                    raw_f = self.proc.read_bytes(f_items + r_arr_off + start_i * 4, cnt * 4)
                    if raw_f and len(raw_f) == cnt * 4:
                        f_ptrs = struct.unpack(f"<{cnt}I", raw_f)
                        for fptr in f_ptrs:
                            if fptr < 0x10000:
                                continue
                            kb = self.proc.read_bytes(fptr + r_keys_off, 4)
                            if not kb or len(kb) < 4:
                                continue
                            f_val = struct.unpack("<f", kb)[0]
                            mask = int(round(f_val)) if (0 <= f_val < 2048) else 0
                            rising = mask & ~self._replay_prev_mask
                            if rising:
                                bits = bin(rising).count("1")
                                for _ in range(bits):
                                    self._kps_timestamps.append(now_mono)
                            self._replay_prev_mask = mask
                            self._pressed_mask = mask
                    self._replay_cursor = f_size

        # Prune KPS rolling 1.0s window
        cutoff = now_mono - 1.0
        while self._kps_timestamps and self._kps_timestamps[0] < cutoff:
            self._kps_timestamps.popleft()
        cur_kps = len(self._kps_timestamps)
        if cur_kps > self._peak_kps:
            self._peak_kps = cur_kps

        # Build per-lane accuracy summary & Left/Right hand averages
        if len(self._lane_counts) != k_count:
            self._lane_counts = [[0, 0, 0, 0, 0, 0] for _ in range(k_count)]

        lanes: list[dict[str, Any]] = []
        for col in range(k_count):
            geki, n300, n200, n100, n50, miss = self._lane_counts[col]
            tot = geki + n300 + n200 + n100 + n50 + miss
            if tot > 0:
                v1 = (300 * (geki + n300) + 200 * n200 + 100 * n100 + 50 * n50) / (300.0 * tot) * 100.0
                v2 = (305 * geki + 300 * n300 + 200 * n200 + 100 * n100 + 50 * n50) / (305.0 * tot) * 100.0
            else:
                v1 = 100.0
                v2 = 100.0
            lanes.append(
                {
                    "col": col,
                    "acc_v1": round(v1, 2),
                    "acc_v2": round(v2, 2),
                    "miss": miss,
                    "total": tot,
                    "pressed": bool(self._pressed_mask & (1 << col)),
                }
            )

        # Left / Right hand split (4K: 0-1 / 2-3; 6K: 0-2 / 3-5; 7K: 0-2 / 4-6)
        half = k_count // 2
        left_cols = list(range(0, half))
        right_cols = list(range(k_count - half, k_count))

        def _hand_acc(cols: list[int]) -> float | None:
            pts = 0
            tot = 0
            for c in cols:
                g, c3, c2, c1, c5, m = self._lane_counts[c]
                t = g + c3 + c2 + c1 + c5 + m
                if t > 0:
                    pts += 300 * (g + c3) + 200 * c2 + 100 * c1 + 50 * c5
                    tot += t
            return round((pts / (300.0 * tot)) * 100.0, 2) if tot > 0 else None

        progress = 0.0
        if last_object_ms > 0 and live_ms > 0:
            progress = max(0.0, min(1.0, live_ms / float(last_object_ms)))

        return {
            "playing": True,
            "keys": k_count,
            "live_ms": live_ms,
            "total_ms": last_object_ms,
            "progress": round(progress, 4),
            "kps": cur_kps,
            "peak_kps": self._peak_kps,
            "pressed_mask": self._pressed_mask,
            "left_acc": _hand_acc(left_cols),
            "right_acc": _hand_acc(right_cols),
            "lanes": lanes,
        }

    # ---- 2A. osu!stable (32-bit) ----

    def _load_stable_table(self) -> dict[str, Any]:
        assert self.proc is not None
        variant = "stable"
        for _, mname in self.proc.list_modules():
            low = mname.lower()
            if "ppysb" in low or "sb_pp_ffi" in low or "sbpatcher" in low:
                variant = "ppysb"
                break
        fname = "ppysb__x86.json" if variant == "ppysb" else "stable__x86.json"
        tpath = os.path.join(self.offsets_dir, "stable", fname)
        with open(tpath, "r", encoding="utf-8") as f:
            return json.load(f)

    def _prove_stable_anchor(self, key: str, addr: int, topo: dict[str, Any]) -> bool:
        assert self.proc is not None
        if key == "statusPtr":
            val = self.proc.read_ptr32_indirect(addr)
            return val is not None and 0 <= val <= 32
        if key == "baseAddr":
            off = int(topo.get("beatmap_from_base", 12))
            obj = self.proc.read_ptr32_indirect(addr - off)
            return obj is not None and obj >= 0x10000
        if key == "menuModsPtr":
            val = self.proc.read_ptr32_indirect(addr)
            return val is not None
        if key == "playTimeAddr":
            off = int(topo.get("play_time_from_anchor", 5))
            slot = self.proc.read_u32(addr + off)
            if not slot or slot < 0x10000 or slot % 4 != 0:
                return False
            t = self.proc.read_i32(slot)
            return t is not None and abs(t) <= 86_400_000
        if key == "rulesetsAddr":
            a_off = int(topo.get("ruleset_from_anchor", 11))
            slot = self.proc.read_u32(addr - a_off)
            return slot is not None and slot >= 0x10000 and slot % 4 == 0
        return True

    def _resolve_stable_anchors(self) -> dict[str, int] | None:
        assert self.proc is not None
        if self.stable_table is None:
            self.stable_table = self._load_stable_table()
        anchors_spec = self.stable_table.get("anchors") or {}
        topo = self.stable_table.get("topology") or {}

        # Check disk cache first
        st = os.stat(self.proc.exe_path)
        cache_id = f"{self.proc.exe_path}|{st.st_size}|{int(st.st_mtime)}|{self.proc.module_base}"
        try:
            if os.path.isfile(self.anchor_cache_path):
                with open(self.anchor_cache_path, "r", encoding="utf-8") as f:
                    cdata = json.load(f)
                if cdata.get("cache_id") == cache_id:
                    cand_map = {k: int(v) for k, v in (cdata.get("anchors") or {}).items()}
                    required = ("statusPtr", "baseAddr", "playTimeAddr", "rulesetsAddr", "menuModsPtr")
                    if all(k in cand_map and self._prove_stable_anchor(k, cand_map[k], topo) for k in required):
                        return cand_map
        except Exception:
            pass

        compiled = {
            k: (pattern_to_regex(spec["pattern"]), int(spec.get("offset", 0)))
            for k, spec in anchors_spec.items()
        }
        resolved: dict[str, int] = {}
        required = ("statusPtr", "baseAddr", "playTimeAddr", "rulesetsAddr", "menuModsPtr")

        for rw_only in (True, False):
            regions = self.proc.iter_regions(rw_only=rw_only)
            for base, size in regions:
                if all(k in resolved for k in compiled):
                    break
                # Read region in 512 KB chunks with 64-byte overlap
                step = 512 * 1024
                pos = 0
                while pos < size:
                    chunk_len = min(step + 64, size - pos)
                    buf = self.proc.read_bytes(base + pos, chunk_len)
                    if buf:
                        for key, (rx, off) in compiled.items():
                            if key in resolved:
                                continue
                            for m in rx.finditer(buf):
                                cand = base + pos + m.start() + off
                                if self._prove_stable_anchor(key, cand, topo):
                                    resolved[key] = cand
                                    break
                    pos += step
            if all(k in resolved for k in required):
                break

        if not all(k in resolved for k in required):
            return None

        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(self.anchor_cache_path, "w", encoding="utf-8") as f:
                json.dump({"cache_id": cache_id, "anchors": resolved}, f)
        except OSError:
            pass
        return resolved

    def _poll_stable(self, custom_songs_dir: str) -> dict[str, Any]:
        assert self.proc is not None
        if self.stable_anchors is None:
            game_dir = os.path.dirname(self.proc.exe_path)
            self.stable_usernames = read_stable_local_usernames(game_dir)
            self.stable_keybinds = read_stable_mania_keybinds(game_dir)
            self.stable_anchors = self._resolve_stable_anchors()
            if self.stable_anchors is None:
                return {
                    "connected": False,
                    "transport": "native",
                    "client": "stable",
                    "state": "scanning",
                    "phase": "scanning",
                }

        assert self.stable_table is not None
        topo = self.stable_table.get("topology") or {}
        states_map = (self.stable_table.get("mappings") or {}).get("states") or {}
        anc = self.stable_anchors

        raw_status = self.proc.read_ptr32_indirect(anc["statusPtr"])
        if raw_status is None:
            self.stable_anchors = None
            raise RuntimeError("statusPtr unreadable")
        state_name = str(states_map.get(str(raw_status), "menu"))

        # Play time
        live_ms = 0
        pt_slot = self.proc.read_u32(anc["playTimeAddr"] + int(topo.get("play_time_from_anchor", 5)))
        if pt_slot:
            t_val = self.proc.read_i32(pt_slot)
            if t_val is not None:
                live_ms = t_val

        # Beatmap object
        bm_obj = self.proc.read_ptr32_indirect(anc["baseAddr"] - int(topo.get("beatmap_from_base", 12))) or 0
        md5 = ""
        filename = ""
        folder = ""
        version = ""
        artist = ""
        title = ""
        mapper = ""
        map_id = 0
        set_id = 0
        if bm_obj >= 0x10000:
            def rstr(off_key: str, default_off: int) -> str:
                p = self.proc.read_u32(bm_obj + int(topo.get(off_key, default_off)))
                return (self.proc.read_csharp_string32(p) if p else None) or ""

            md5 = rstr("beatmap_md5", 108)
            filename = rstr("beatmap_filename", 144)
            folder = rstr("beatmap_folder", 120)
            version = rstr("beatmap_version", 172)
            artist = rstr("beatmap_artist", 24)
            title = rstr("beatmap_title", 36)
            mapper = rstr("beatmap_mapper", 124)
            map_id = self.proc.read_i32(bm_obj + int(topo.get("beatmap_id", 200))) or 0
            set_id = self.proc.read_i32(bm_obj + int(topo.get("beatmap_set_id", 204))) or 0

        # Songs directory resolution
        game_dir = os.path.dirname(self.proc.exe_path)
        cfg_songs_mem = None
        if "settingsClassAddr" in anc:
            p1 = self.proc.read_ptr32_indirect(anc["settingsClassAddr"] + 8)
            if p1:
                p2 = self.proc.read_u32(p1 + 0xB8)
                if p2:
                    p3 = self.proc.read_u32(p2 + 0x4)
                    if p3:
                        cfg_songs_mem = self.proc.read_csharp_string32(p3)
        songs_dir = custom_songs_dir.strip() if (custom_songs_dir and os.path.isdir(custom_songs_dir.strip())) else resolve_stable_songs_from_game_dir(game_dir, cfg_songs_mem)

        osu_path = ""
        if songs_dir and folder and filename:
            cand = os.path.join(songs_dir, folder, filename)
            if os.path.isfile(cand):
                osu_path = cand
        hdr = self._cached_header(osu_path)
        bg_path = ""
        if osu_path and hdr.get("background"):
            cand_bg = os.path.join(os.path.dirname(osu_path), hdr["background"])
            if os.path.isfile(cand_bg):
                bg_path = cand_bg

        # Mods & Hits
        menu_mask = self.proc.read_ptr32_indirect(anc["menuModsPtr"]) or 0
        active_mask = menu_mask
        hits: dict[str, int] = {}
        score_val = 0
        max_combo = 0
        score_base = 0
        is_replay = False

        rs_slot = self.proc.read_u32(anc["rulesetsAddr"] - int(topo.get("ruleset_from_anchor", 11)))
        ruleset = self.proc.read_u32(rs_slot + int(topo.get("ruleset_list_offset", 4))) if rs_slot else 0

        cand_offsets = topo.get("hits_candidate_offsets") or [136, 138, 140, 142, 144, 146, 148, 104]
        slot_mapping = topo.get("hits_slot_mapping") or [[0, "100"], [1, "300"], [2, "50"], [3, "geki"], [4, "katu"], [5, "miss"]]

        def read_score_obj(s_obj: int) -> tuple[int, dict[str, int]]:
            mod_cont = self.proc.read_u32(s_obj + int(topo.get("mods_container", 28))) or 0
            m_mask = 0
            if mod_cont >= 0x10000:
                hi = self.proc.read_u32(mod_cont + int(topo.get("mods_xor_high", 12))) or 0
                lo = self.proc.read_u32(mod_cont + int(topo.get("mods_xor_low", 8))) or 0
                m_mask = hi ^ lo
            cands: list[int] = []
            for off in cand_offsets:
                v = self.proc.read_u16(s_obj + int(off))
                if v is None:
                    return m_mask, {}
                cands.append(v)
            h_out: dict[str, int] = {}
            for idx, key_name in slot_mapping:
                k = "0" if key_name == "miss" else str(key_name)
                h_out[k] = int(cands[int(idx)])
            return m_mask, h_out

        live_telemetry: dict[str, Any] | None = None
        if ruleset and ruleset >= 0x10000:
            if state_name == "play":
                gp = self.proc.read_u32(ruleset + int(topo.get("gameplay_from_ruleset", 100))) or 0
                if gp >= 0x10000:
                    score_base = self.proc.read_u32(gp + int(topo.get("score_from_gameplay", 56))) or 0
                    if score_base >= 0x10000:
                        active_mask, hits = read_score_obj(score_base)
                        max_combo = self.proc.read_u16(score_base + int(topo.get("result_max_combo_offset", 104))) or 0
                        score_val = self.proc.read_i32(score_base + int(topo.get("result_score_offset", 120))) or 0
                    if int(hdr.get("mode", 3)) == 3:
                        try:
                            live_telemetry = self._read_stable_lane_telemetry(
                                gp,
                                score_base,
                                int(hdr.get("keys", 4)),
                                live_ms,
                                int(hdr.get("last_object_ms") or 0),
                                topo,
                            )
                            if live_telemetry is not None:
                                self._last_live_telemetry = dict(live_telemetry)
                        except Exception:
                            live_telemetry = None
            elif state_name == "resultScreen":
                # Keep frozen end-of-play per-finger ACC & Peak KPS visible during resultScreen!
                if self._last_live_telemetry is not None:
                    frozen = dict(self._last_live_telemetry)
                    frozen["playing"] = False
                    frozen["kps"] = 0
                    frozen["pressed_mask"] = 0
                    frozen["progress"] = 1.0
                    live_telemetry = frozen
                res_base = self.proc.read_u32(ruleset + int(topo.get("result_from_ruleset", 56))) or 0
                if res_base >= 0x10000:
                    score_base = res_base
                    active_mask, hits = read_score_obj(res_base)
                    max_combo = self.proc.read_u16(res_base + int(topo.get("result_max_combo_offset", 104))) or 0
                    score_val = self.proc.read_i32(res_base + int(topo.get("result_score_offset", 120))) or 0
                    pname_ptr = self.proc.read_u32(res_base + int(topo.get("result_player_name_offset", 40))) or 0
                    pname = (self.proc.read_csharp_string32(pname_ptr) or "").strip()
                    if pname and self.stable_usernames and pname not in self.stable_usernames:
                        is_replay = True
            else:
                if self._lane_session_key is not None or self._replay_session_key is not None or self._last_live_telemetry is not None:
                    self._reset_live_telemetry()

        mod_info = decode_mods_bitmask(active_mask)

        return {
            "connected": True,
            "transport": "native",
            "client": "stable",
            "state": state_name,
            "replay": is_replay,
            "paused": False,
            "score_session_ptr": score_base,
            "live_time_ms": live_ms,
            "first_object_ms": int(hdr.get("first_object_ms") or 0),
            "last_object_ms": int(hdr.get("last_object_ms") or 0),
            "md5": md5,
            "beatmap_id": map_id,
            "set_id": set_id,
            "title": hdr.get("title") or title,
            "artist": hdr.get("artist") or artist,
            "version": version or hdr.get("version") or "",
            "mapper": mapper or hdr.get("creator") or "",
            "mode": int(hdr.get("mode", 0)),
            "keys": int(hdr.get("keys", 4)),
            "osu_path": osu_path,
            "bg_path": bg_path,
            "songs_dir": songs_dir,
            "rate": mod_info["rate"],
            "mods_str": mod_info["mods_str"],
            "mod_codes": mod_info["codes"],
            "od_flag": mod_info["od_flag"],
            "cvt_flag": None,
            "classic_mod": mod_info["classic_mod"],
            "is_score_v2": mod_info["is_score_v2"],
            "hits": hits,
            "score": score_val,
            "max_combo": max_combo,
            "live_telemetry": live_telemetry,
            "keybinds": self.stable_keybinds,
        }

    # ---- 2B. osu!lazer (64-bit) ----

    def _plausible_ptr64(self, ptr: int | None) -> bool:
        return ptr is not None and 0x10000 <= ptr < 0x0000800000000000 and (ptr % 8 == 0)

    def _read_ptr64_field(self, base: int, offset: int | None) -> int | None:
        assert self.proc is not None
        if offset is None or offset < 0 or not self._plausible_ptr64(base):
            return None
        val = self.proc.read_u64(base + offset)
        return val if self._plausible_ptr64(val) else None

    def _lookup_lazer_offset(self, table: dict[str, Any], type_candidates: list[str], field_name: str) -> int | None:
        types = table.get("types") or {}
        for tkey, fields in types.items():
            if all(sub in tkey for sub in type_candidates) and field_name in fields:
                return int(fields[field_name])
        return None

    def _attach_lazer(self, custom_lazer_files_dir: str) -> bool:
        assert self.proc is not None
        self.lazer_modules = self.proc.list_modules()

        # Resolve Lazer files directory
        if custom_lazer_files_dir and os.path.isdir(custom_lazer_files_dir.strip()):
            cdir = custom_lazer_files_dir.strip()
            self.lazer_files_dir = cdir if os.path.basename(cdir).lower() == "files" else os.path.join(cdir, "files")
        else:
            self.lazer_files_dir = discover_static_osu_folders().get("lazer_files_dir") or ""

        # Gather all candidate Lazer offset JSON tables.
        # Prefer the table whose lazer_version matches the running osu!.exe, then newest version.
        # Bundled tables are read first so an official bundled table wins over stale copies left
        # in %APPDATA%\ManiaMapAnalyser (which previously shadowed newer bundled tables and made
        # the reader resolve screen RIDs with an outdated typedef map).
        cand_dirs = [os.path.join(self.offsets_dir, "lazer")]
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            cand_dirs.append(os.path.join(appdata, "ManiaMapAnalyser", "offsets", "lazer"))

        tables: list[tuple[tuple[int, ...], dict[str, Any]]] = []
        seen_versions: set[tuple[int, ...]] = set()
        for d in cand_dirs:
            if os.path.isdir(d):
                for jp in sorted(glob.glob(os.path.join(d, "*.json")), reverse=True):
                    try:
                        with open(jp, "r", encoding="utf-8") as f:
                            t = json.load(f)
                        if not (isinstance(t, dict) and t.get("types")):
                            continue
                        vkey = lazer_version_key(t.get("lazer_version"))
                        if vkey:
                            if vkey in seen_versions:
                                continue
                            seen_versions.add(vkey)
                        tables.append((vkey, t))
                    except Exception:
                        pass
        if not tables:
            return False

        # osu!.exe is a bare apphost with version 0.0.0.0; the real game version lives in osu.Game.dll.
        exe_vkey: tuple[int, ...] = ()
        for ver_path in (
            os.path.join(os.path.dirname(self.proc.exe_path), "osu.Game.dll"),
            self.proc.exe_path,
        ):
            cand_vkey = lazer_version_key(read_pe_file_version(ver_path))
            if len(cand_vkey) >= 2 and any(cand_vkey):
                exe_vkey = cand_vkey
                break
        if exe_vkey:
            def _table_rank(item: tuple[tuple[int, ...], dict[str, Any]]) -> tuple[int, tuple[int, ...]]:
                vk = item[0]
                if vk == exe_vkey:
                    rank = 2  # exact build match
                elif vk and vk < exe_vkey:
                    rank = 1  # closest older table
                else:
                    rank = 0
                return (rank, vk)

            tables.sort(key=_table_rank, reverse=True)
        else:
            tables.sort(key=lambda item: item[0], reverse=True)

        # Scan MARKER_PATTERN (`01 01 00 00 00 00 80 44 00 00 40 44`)
        marker_bytes = bytes.fromhex("010100000000804400004044")
        hits: list[int] = []
        for rw_only in (True, False):
            for base, size in self.proc.iter_regions(rw_only=rw_only):
                step = 512 * 1024
                pos = 0
                while pos < size and len(hits) < 16:
                    buf = self.proc.read_bytes(base + pos, min(step + 32, size - pos))
                    if buf:
                        idx = buf.find(marker_bytes)
                        while idx != -1 and len(hits) < 16:
                            hits.append(base + pos + idx)
                            idx = buf.find(marker_bytes, idx + 1)
                    pos += step
                if len(hits) >= 16:
                    break
            if hits:
                break

        if not hits:
            return False

        site_deltas = [0x24, 0x28, 0x2C, 0x20, 0x30, 0x1C, 0x34]
        hops = [0x0, 0x218, 0x310]
        candidates: list[int] = []
        for anc in hits:
            for delta in site_deltas:
                cur = anc - delta
                ok = True
                for h in hops:
                    nxt = self.proc.read_u64(cur + h)
                    if not self._plausible_ptr64(nxt):
                        ok = False
                        break
                    cur = nxt  # type: ignore[assignment]
                if ok and cur not in candidates:
                    mt = self.proc.read_u64(cur)
                    if self._plausible_ptr64(mt) and self.proc.read_u64(mt) is not None:  # type: ignore[arg-type]
                        candidates.append(cur)

        if not candidates:
            return False

        # Structural proof across candidate tables & candidate game_bases
        for _, tbl in tables:
            st_off = self._lookup_lazer_offset(tbl, ["OsuGame"], "<Storage>k__BackingField")
            clk_off = self._lookup_lazer_offset(tbl, ["OsuGame"], "beatmapClock")
            trk_off = self._lookup_lazer_offset(tbl, ["FramedBeatmapClock"], "interpolatedTrack")
            tm_off = self._lookup_lazer_offset(tbl, ["InterpolatingFramedClock"], "<CurrentTime>k__BackingField")
            for gb in candidates:
                storage = self._read_ptr64_field(gb, st_off)
                if not storage:
                    continue
                if clk_off is not None and trk_off is not None and tm_off is not None:
                    clk = self._read_ptr64_field(gb, clk_off)
                    trk = self._read_ptr64_field(clk or 0, trk_off)
                    if not trk:
                        continue
                    ct = self.proc.read_f64(trk + tm_off)
                    if ct is None or not (-86_400_000 <= ct <= 86_400_000) or (ct != 0.0 and abs(ct) < 0.5):
                        continue
                self.lazer_table = tbl
                self.lazer_game_base = gb
                return True

        return False

    def _resolve_lazer_eetype_name(self, obj_ptr: int) -> str:
        assert self.proc is not None and self.lazer_table is not None
        rt = self.lazer_table.get("runtime") or {}
        eetype_cfg = rt.get("eetype") or {}
        tok_cfg = eetype_cfg.get("token") or {"offset": 8, "shift": 8}
        mod_cfg = eetype_cfg.get("loader_module") or {"offset": 24}
        img_cfg = (rt.get("module") or {}).get("image_base") or {"offset": 200}

        mt = self.proc.read_u64(obj_ptr)
        if not self._plausible_ptr64(mt):
            return ""
        raw_tok = self.proc.read_u32(mt + int(tok_cfg.get("offset", 8)))  # type: ignore[operator]
        if not raw_tok:
            return ""
        rid = raw_tok >> int(tok_cfg.get("shift", 8))
        if rid == 0:
            return ""
        loader_mod = self.proc.read_u64(mt + int(mod_cfg.get("offset", 24)))  # type: ignore[operator]
        if not self._plausible_ptr64(loader_mod):
            return ""
        image_base = self.proc.read_u64(loader_mod + int(img_cfg.get("offset", 200)))  # type: ignore[operator]
        if not self._plausible_ptr64(image_base):
            return ""

        mod_name = ""
        for mbase, mname in self.lazer_modules:
            if mbase == image_base:
                mod_name = mname
                break
        if not mod_name:
            self.lazer_modules = self.proc.list_modules()
            for mbase, mname in self.lazer_modules:
                if mbase == image_base:
                    mod_name = mname
                    break

        typedefs = (rt.get("typedefs") or {}).get(mod_name) or {}
        hex_key = f"{rid:X}"
        if hex_key in typedefs:
            return str(typedefs[hex_key])
        return self._read_pe_typedef_name(image_base, rid)  # type: ignore[arg-type]

    def _read_pe_typedef_name(self, image_base: int, rid: int) -> str:
        """Fallback CLI metadata TypeDef parser (ported from MMA screen.rs::read_pe_typedef_name)."""
        assert self.proc is not None
        if rid <= 0:
            return ""
        e_lfanew = self.proc.read_u32(image_base + 0x3C)
        if not e_lfanew or e_lfanew > 0x1000:
            return ""
        if self.proc.read_u32(image_base + e_lfanew) != 0x00004550:
            return ""
        opt_magic = self.proc.read_u16(image_base + e_lfanew + 24)
        dir_off = 112 if opt_magic == 0x20B else (96 if opt_magic == 0x10B else 0)
        if not dir_off:
            return ""
        cli_rva = self.proc.read_u32(image_base + e_lfanew + 24 + dir_off + 14 * 8)
        if not cli_rva:
            return ""
        meta_rva = self.proc.read_u32(image_base + cli_rva + 8)
        if not meta_rva:
            return ""
        meta_addr = image_base + meta_rva
        if self.proc.read_u32(meta_addr) != 0x424A5342:
            return ""
        v_len = self.proc.read_u32(meta_addr + 12) or 0
        streams_hdr = meta_addr + 16 + ((v_len + 3) & ~3)
        streams_cnt = self.proc.read_u16(streams_hdr + 2) or 0
        if streams_cnt > 16:
            return ""
        cur = streams_hdr + 4
        tilde_off = None
        strings_off = None
        strings_sz = 0
        for _ in range(streams_cnt):
            s_off = self.proc.read_u32(cur) or 0
            s_sz = self.proc.read_u32(cur + 4) or 0
            cur += 8
            raw_name = self.proc.read_bytes(cur, 32) or b"\x00"
            nul = raw_name.find(b"\x00")
            sname = raw_name[:nul].decode("ascii", errors="ignore") if nul >= 0 else ""
            cur += ((nul + 1 + 3) & ~3) if nul >= 0 else 4
            if sname == "#~":
                tilde_off = s_off
            elif sname == "#Strings":
                strings_off = s_off
                strings_sz = s_sz
        if tilde_off is None or strings_off is None:
            return ""
        tilde_addr = meta_addr + tilde_off
        heap_sizes = self.proc.read_u8(tilde_addr + 6) or 0
        str_idx_sz = 4 if (heap_sizes & 1) else 2
        guid_idx_sz = 4 if (heap_sizes & 2) else 2
        valid = self.proc.read_u64(tilde_addr + 8) or 0
        if (valid & (1 << 2)) == 0:
            return ""
        row_counts = [0] * 64
        tcur = tilde_addr + 24
        for b in range(64):
            if (valid & (1 << b)) != 0:
                row_counts[b] = self.proc.read_u32(tcur) or 0
                tcur += 4
        if rid > row_counts[2]:
            return ""
        t0_sz = row_counts[0] * (2 + str_idx_sz + 3 * guid_idx_sz) if (valid & 1) else 0
        max_res = max(row_counts[0], row_counts[0x1A], row_counts[0x23], row_counts[1])
        t1_sz = row_counts[1] * ((2 if max_res < (1 << 14) else 4) + 2 * str_idx_sz) if (valid & 2) else 0
        td_table = tcur + t0_sz + t1_sz
        tdor_sz = 2 if max(row_counts[2], row_counts[1], row_counts[0x1B]) < (1 << 14) else 4
        f_sz = 2 if row_counts[4] < (1 << 16) else 4
        m_sz = 2 if row_counts[6] < (1 << 16) else 4
        row_sz = 4 + 2 * str_idx_sz + tdor_sz + f_sz + m_sz
        target_row = td_table + (rid - 1) * row_sz
        name_idx = (self.proc.read_u32(target_row + 4) if str_idx_sz == 4 else self.proc.read_u16(target_row + 4)) or 0
        ns_idx = (
            self.proc.read_u32(target_row + 4 + str_idx_sz)
            if str_idx_sz == 4
            else self.proc.read_u16(target_row + 4 + str_idx_sz)
        ) or 0

        def r_cstr(idx: int) -> str:
            if idx <= 0 or idx >= strings_sz:
                return ""
            raw = self.proc.read_bytes(meta_addr + strings_off + idx, min(128, strings_sz - idx)) or b""
            n = raw.find(b"\x00")
            return raw[:n].decode("utf-8", errors="ignore") if n >= 0 else ""

        tname = r_cstr(name_idx)
        tns = r_cstr(ns_idx)
        return f"{tns}.{tname}" if (tns and tname) else tname

    def _read_lazer_dict_hits(self, dict_ptr: int, entries_off: int, hit_map: dict[str, int]) -> dict[str, int]:
        assert self.proc is not None
        entries = self._read_ptr64_field(dict_ptr, entries_off)
        if not entries:
            return {}
        arr_len = self.proc.read_i32(entries + 8)
        if arr_len is None or arr_len <= 0 or arr_len > 64:
            return {}
        counts: dict[int, int] = {}
        for i in range(arr_len):
            e_addr = entries + 16 + i * 16
            h = self.proc.read_i32(e_addr)
            if h is None or h < 0:
                continue
            k = self.proc.read_i32(e_addr + 8)
            v = self.proc.read_i32(e_addr + 12)
            if k is not None and v is not None and k >= 0 and v >= 0:
                counts[k] = v
        if not counts:
            return {}
        return {
            "geki": counts.get(int(hit_map.get("perfect", 6)), 0),
            "300": counts.get(int(hit_map.get("great", 5)), 0),
            "katu": counts.get(int(hit_map.get("good", 4)), 0),
            "100": counts.get(int(hit_map.get("ok", 3)), 0),
            "50": counts.get(int(hit_map.get("meh", 2)), 0),
            "0": counts.get(int(hit_map.get("miss", 1)), 0),
        }

    def _poll_lazer(self, custom_lazer_files_dir: str) -> dict[str, Any]:
        assert self.proc is not None
        if self.lazer_table is None or not self.lazer_game_base:
            if not self._attach_lazer(custom_lazer_files_dir):
                return {
                    "connected": False,
                    "transport": "native",
                    "client": "lazer",
                    "state": "scanning",
                    "phase": "scanning",
                }

        tbl = self.lazer_table
        assert tbl is not None
        gb = self.lazer_game_base

        # Verify GameBase MethodTable still valid
        mt = self.proc.read_u64(gb)
        if not self._plausible_ptr64(mt):
            self.lazer_game_base = 0
            raise RuntimeError("lazer GameBase invalidated")

        str_len_off = self._lookup_lazer_offset(tbl, ["System.String"], "_stringLength") or 8
        str_chr_off = self._lookup_lazer_offset(tbl, ["System.String"], "_firstChar") or 12

        def rstr64(base: int, off: int | None) -> str:
            p = self._read_ptr64_field(base, off)
            return (self.proc.read_csharp_string64(p, str_len_off, str_chr_off) if p else None) or ""

        # Storage base_path fallback if lazer_files_dir empty
        if not self.lazer_files_dir:
            st_ptr = self._read_ptr64_field(gb, self._lookup_lazer_offset(tbl, ["OsuGame"], "<Storage>k__BackingField"))
            if st_ptr:
                bpath = rstr64(st_ptr, self._lookup_lazer_offset(tbl, ["OsuStorage"], "<BasePath>k__BackingField") or 8)
                if bpath and os.path.isdir(os.path.join(bpath, "files")):
                    self.lazer_files_dir = os.path.join(bpath, "files")

        # Beatmap chain
        bm_bind = self._read_ptr64_field(gb, self._lookup_lazer_offset(tbl, ["OsuGame"], "<Beatmap>k__BackingField"))
        bind_val_off = self._lookup_lazer_offset(tbl, ["NonNullableBindable", "WorkingBeatmap"], "value") or 32
        working_bm = self._read_ptr64_field(bm_bind or 0, bind_val_off)
        bm_info_off = self._lookup_lazer_offset(tbl, ["BeatmapManagerWorkingBeatmap"], "BeatmapInfo") or 8
        bm_info = self._read_ptr64_field(working_bm or 0, bm_info_off)

        md5 = ""
        osu_path = ""
        bg_path = ""
        version = ""
        title = ""
        artist = ""
        mapper = ""
        map_id = 0
        set_id = 0

        if bm_info:
            md5 = rstr64(bm_info, self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<MD5Hash>k__BackingField"))
            bhash = rstr64(bm_info, self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<Hash>k__BackingField"))
            rel = to_lazer_rel_path(bhash)
            if rel and self.lazer_files_dir:
                cand = os.path.join(self.lazer_files_dir, rel)
                if os.path.isfile(cand):
                    osu_path = cand
            version = rstr64(bm_info, self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<DifficultyName>k__BackingField"))
            id_off = self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<OnlineID>k__BackingField")
            if id_off is not None:
                map_id = self.proc.read_i32(bm_info + id_off) or 0

            meta = self._read_ptr64_field(bm_info, self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<Metadata>k__BackingField"))
            bg_name = ""
            if meta:
                title = rstr64(meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<TitleUnicode>k__BackingField")) or rstr64(
                    meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<Title>k__BackingField")
                )
                artist = rstr64(meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<ArtistUnicode>k__BackingField")) or rstr64(
                    meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<Artist>k__BackingField")
                )
                bg_name = rstr64(meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<BackgroundFile>k__BackingField") or 96)
                author = self._read_ptr64_field(meta, self._lookup_lazer_offset(tbl, ["BeatmapMetadata"], "<Author>k__BackingField"))
                if author:
                    mapper = rstr64(author, self._lookup_lazer_offset(tbl, ["RealmUser"], "<Username>k__BackingField"))

            bset = self._read_ptr64_field(bm_info, self._lookup_lazer_offset(tbl, ["BeatmapInfo"], "<BeatmapSet>k__BackingField"))
            if bset:
                sid_off = self._lookup_lazer_offset(tbl, ["BeatmapSetInfo"], "<OnlineID>k__BackingField")
                if sid_off is not None:
                    set_id = self.proc.read_i32(bset + sid_off) or 0
                if self.lazer_files_dir:
                    bg_rel = self._find_lazer_set_bg(bset, bg_name, str_len_off, str_chr_off)
                    if bg_rel:
                        cand_bg = os.path.join(self.lazer_files_dir, bg_rel)
                        if os.path.isfile(cand_bg):
                            bg_path = cand_bg

        # ScreenStack -> state_name & screen_top
        state_name = "selectPlay"
        screen_type = ""
        screen_top = 0
        is_replay = False
        is_player_loader = False

        sstack = self._read_ptr64_field(gb, self._lookup_lazer_offset(tbl, ["OsuGame"], "<ScreenStack>k__BackingField"))
        slist = self._read_ptr64_field(sstack or 0, self._lookup_lazer_offset(tbl, ["OsuScreenStack"], "stack"))
        sarr = self._read_ptr64_field(slist or 0, self._lookup_lazer_offset(tbl, ["Stack`1", "IScreen"], "_array") or 8)
        sz_off = self._lookup_lazer_offset(tbl, ["Stack`1", "IScreen"], "_size") or 16
        if slist and sarr:
            ssize = self.proc.read_i32(slist + sz_off) or 0
            if 0 < ssize <= 64:
                elem = self.proc.read_u64(sarr + 16 + (ssize - 1) * 8)
                if self._plausible_ptr64(elem):
                    screen_top = elem  # type: ignore[assignment]
                    screen_type = self._resolve_lazer_eetype_name(screen_top)
                    screen_map = tbl.get("screen_states") or {}
                    if screen_type in screen_map:
                        state_name = str(screen_map[screen_type])
                    elif screen_type.endswith("ResultsScreen") or screen_type.endswith("ResultsScreenV2"):
                        state_name = "resultScreen"
                    elif screen_type.endswith("PlayerLoader"):
                        state_name = "play"
                    elif "Player" in screen_type:
                        state_name = "play"
                    elif "SongSelect" in screen_type:
                        state_name = "selectPlay"
                    elif "MainMenu" in screen_type:
                        state_name = "menu"
                    if "ReplayPlayer" in screen_type:
                        is_replay = True
                    if screen_type.endswith("PlayerLoader"):
                        is_player_loader = True

        # Live clock
        live_ms = 0
        clk = self._read_ptr64_field(gb, self._lookup_lazer_offset(tbl, ["OsuGame"], "beatmapClock"))
        trk = self._read_ptr64_field(clk or 0, self._lookup_lazer_offset(tbl, ["FramedBeatmapClock"], "interpolatedTrack"))
        tm_off = self._lookup_lazer_offset(tbl, ["InterpolatingFramedClock"], "<CurrentTime>k__BackingField")
        if trk and tm_off is not None:
            ct = self.proc.read_f64(trk + tm_off)
            if ct is not None and -86_400_000 <= ct <= 86_400_000:
                live_ms = int(round(ct))

        # SelectedMods
        lazer_mods = self._read_lazer_selected_mods(gb, tbl)
        if state_name == "play" and not is_player_loader and lazer_mods is not None:
            self.lazer_last_play_mods = list(lazer_mods)
        elif state_name == "resultScreen" and not lazer_mods and self.lazer_last_play_mods:
            lazer_mods = list(self.lazer_last_play_mods)
        elif state_name not in ("play", "resultScreen"):
            self.lazer_last_play_mods = []

        codes: list[str] = []
        rate = 1.0
        od_flag: Any = None
        cvt_flag: Any = None
        for m in lazer_mods or []:
            acr = m["acronym"]
            if acr not in codes:
                codes.append(acr)
            if m.get("speed_change"):
                rate = round(float(m["speed_change"]), 4)
            if acr == "DA" and m.get("overall_difficulty") is not None:
                od_flag = round(float(m["overall_difficulty"]), 2)
        if od_flag is None:
            if "HR" in codes:
                od_flag = "HR"
            elif "EZ" in codes:
                od_flag = "EZ"
        if "IN" in codes:
            cvt_flag = "IN"
        elif "HO" in codes:
            cvt_flag = "HO"
        classic_mod = "CL" in codes
        is_sv2 = not classic_mod
        mods_str = "".join(codes) if codes else "NM"
        if abs(rate - 1.0) > 1e-3 and rate not in (1.5, 0.75):
            mods_str = f"{mods_str}({rate:.2f}x)"

        # Hits (play or resultsScreen)
        hits: dict[str, int] = {}
        results_sec = tbl.get("results") or {}
        score_sec = tbl.get("score") or {}
        hit_val_map = results_sec.get("hit_result_values") or {"miss": 1, "meh": 2, "ok": 3, "good": 4, "great": 5, "perfect": 6}

        if state_name == "play" and not is_player_loader and screen_top and score_sec:
            sp = self._read_ptr64_field(screen_top, int(score_sec.get("player_score_processor", 1104)))
            cnt_off = score_sec.get("score_result_counts")
            if sp and cnt_off is not None:
                dict_ptr = self._read_ptr64_field(sp, int(cnt_off))
                if dict_ptr:
                    hits = self._read_lazer_dict_hits(dict_ptr, int(results_sec.get("dict_entries_offset", 16)), hit_val_map)
        elif state_name == "resultScreen" and screen_top and results_sec:
            pl_off = results_sec.get("player_offset")
            if pl_off is not None:
                pl_obj = self._read_ptr64_field(screen_top, int(pl_off))
                if pl_obj and "ReplayPlayer" in self._resolve_lazer_eetype_name(pl_obj):
                    is_replay = True
            sc_ptr = self._read_ptr64_field(screen_top, int(results_sec.get("score_offset", 944)))
            if sc_ptr and results_sec.get("score_bindable_value_offset") is not None:
                sc_ptr = self._read_ptr64_field(sc_ptr, int(results_sec["score_bindable_value_offset"]))
            if sc_ptr:
                # 1) StatisticsJson string
                stat_json_off = results_sec.get("statistics_offset")
                if stat_json_off is not None:
                    jtext = rstr64(sc_ptr, int(stat_json_off))
                    if jtext.strip().startswith("{"):
                        try:
                            jobj = json.loads(jtext)
                            hits = {
                                "geki": int(jobj.get("perfect") or 0),
                                "300": int(jobj.get("great") or 0),
                                "katu": int(jobj.get("good") or 0),
                                "100": int(jobj.get("ok") or 0),
                                "50": int(jobj.get("meh") or 0),
                                "0": int(jobj.get("miss") or 0),
                            }
                        except Exception:
                            pass
                # 2) Live dictionary fallback
                if not hits or sum(hits.values()) == 0:
                    dict_off = results_sec.get("statistics_dict_offset")
                    if dict_off is not None:
                        dict_ptr = self._read_ptr64_field(sc_ptr, int(dict_off))
                        if dict_ptr:
                            hits = self._read_lazer_dict_hits(dict_ptr, int(results_sec.get("dict_entries_offset", 16)), hit_val_map)

        hdr = self._cached_header(osu_path)
        lazer_telemetry: dict[str, Any] | None = None
        if not is_player_loader and state_name == "play" and int(hdr.get("mode", 3)) == 3:
            try:
                lazer_telemetry = self._read_lazer_lane_telemetry(
                    screen_top,
                    int(hdr.get("keys", 4)),
                    live_ms,
                    int(hdr.get("last_object_ms") or 0),
                    tbl,
                )
                if lazer_telemetry is not None:
                    self._last_live_telemetry = dict(lazer_telemetry)
            except Exception:
                lazer_telemetry = None
        elif state_name == "resultScreen":
            if self._last_live_telemetry is not None:
                frozen = dict(self._last_live_telemetry)
                frozen["playing"] = False
                frozen["kps"] = 0
                frozen["pressed_mask"] = 0
                frozen["progress"] = 1.0
                lazer_telemetry = frozen
        elif self._lazer_hit_session_key is not None or self._last_live_telemetry is not None:
            self._reset_live_telemetry()

        return {
            "connected": True,
            "transport": "native",
            "client": "lazer",
            "state": "selectPlay" if is_player_loader else state_name,
            "raw_screen": screen_type,
            "is_player_loader": is_player_loader,
            "replay": is_replay,
            "paused": False,
            "score_session_ptr": screen_top,
            "live_time_ms": live_ms,
            "first_object_ms": int(hdr.get("first_object_ms") or 0),
            "last_object_ms": int(hdr.get("last_object_ms") or 0),
            "md5": md5,
            "beatmap_id": map_id,
            "set_id": set_id,
            "title": title or hdr.get("title") or "",
            "artist": artist or hdr.get("artist") or "",
            "version": version or hdr.get("version") or "",
            "mapper": mapper or hdr.get("creator") or "",
            "mode": int(hdr.get("mode", 3)),
            "keys": int(hdr.get("keys", 4)),
            "osu_path": osu_path,
            "bg_path": bg_path,
            "songs_dir": self.lazer_files_dir,
            "rate": rate,
            "mods_str": mods_str,
            "mod_codes": codes,
            "od_flag": od_flag,
            "cvt_flag": cvt_flag,
            "classic_mod": classic_mod,
            "is_score_v2": is_sv2,
            "hits": hits,
            "score": 0,
            "max_combo": 0,
            "live_telemetry": lazer_telemetry,
            "keybinds": self.stable_keybinds,
        }

    def _read_lazer_selected_mods(self, gb: int, tbl: dict[str, Any]) -> list[dict[str, Any]]:
        assert self.proc is not None
        sel_ptr = self._read_ptr64_field(gb, self._lookup_lazer_offset(tbl, ["OsuGame"], "SelectedMods"))
        if not sel_ptr:
            return []
        b_off = self._lookup_lazer_offset(tbl, ["Bindable", "IReadOnlyList", "Mod"], "value") or 32
        list_or_arr = self._read_ptr64_field(sel_ptr, b_off)
        if not list_or_arr:
            return []
        val8 = self.proc.read_u64(list_or_arr + 8) or 0
        if self._plausible_ptr64(val8):
            items_arr = val8
            size = self.proc.read_i32(list_or_arr + 16) or 0
        else:
            items_arr = list_or_arr
            size = int(val8 & 0xFFFFFFFF)
        if size <= 0 or size > 32:
            return []

        mods_sec = tbl.get("mods") or {}
        bind_val = int(mods_sec.get("bindable_value", 64))
        diff_cur = int(mods_sec.get("difficulty_current", 96))
        settings_by_mod = mods_sec.get("settings") or {}

        out: list[dict[str, Any]] = []
        for i in range(size):
            m_obj = self.proc.read_u64(items_arr + 16 + i * 8)
            if not self._plausible_ptr64(m_obj):
                continue
            tname = self._resolve_lazer_eetype_name(m_obj)  # type: ignore[arg-type]
            if not tname:
                continue
            for needle, acr, def_spd in LAZER_MOD_TYPE_MAP:
                if needle in tname:
                    entry: dict[str, Any] = {"acronym": acr, "speed_change": def_spd, "overall_difficulty": None}
                    m_fields = settings_by_mod.get(acr)
                    if isinstance(m_fields, dict) and (acr != "DA" or "Mania" in tname):
                        if "speed_change" in m_fields:
                            b_ptr = self._read_ptr64_field(m_obj, int(m_fields["speed_change"]))  # type: ignore[arg-type]
                            if b_ptr:
                                sc = self.proc.read_f64(b_ptr + bind_val)
                                if sc is not None and 0.1 <= sc <= 5.0:
                                    entry["speed_change"] = sc
                        if "overall_difficulty" in m_fields:
                            b_ptr = self._read_ptr64_field(m_obj, int(m_fields["overall_difficulty"]))  # type: ignore[arg-type]
                            cur_num = self._read_ptr64_field(b_ptr or 0, diff_cur)
                            if cur_num:
                                od_v = self.proc.read_f32(cur_num + bind_val)
                                if od_v is not None and -5.0 <= od_v <= 15.0:
                                    entry["overall_difficulty"] = od_v
                    elif def_spd is not None:
                        # Heuristic fallback for custom DT/HT rate
                        for cand_off in (0x10, 0x18, 0x20, 0x28, 0x30, 0x38):
                            b_ptr = self._read_ptr64_field(m_obj, cand_off)  # type: ignore[arg-type]
                            if b_ptr:
                                for v_off in (0x40, 0x20):
                                    sc = self.proc.read_f64(b_ptr + v_off)
                                    if sc is not None and 0.25 <= sc <= 3.0:
                                        entry["speed_change"] = sc
                                        break
                                if entry["speed_change"] != def_spd:
                                    break
                    out.append(entry)
                    break
        return out

    def _find_lazer_set_bg(self, bset: int, target_bg: str, len_off: int, chr_off: int) -> str | None:
        assert self.proc is not None
        flist = self._read_ptr64_field(bset, 0x20)
        if not flist:
            return None
        size = self.proc.read_i32(flist + 0x10) or 0
        items = self._read_ptr64_field(flist, 0x08)
        if not items or size <= 0 or size > 400:
            return None
        fallback_rel = None
        clean_target = (target_bg or "").strip().strip('"').lower()
        for i in range(min(size, 400)):
            usage = self._read_ptr64_field(items, 0x10 + i * 8)
            if not usage:
                continue
            pa = self._read_ptr64_field(usage, 0x18)
            pb = self._read_ptr64_field(usage, 0x20)
            if not pa or not pb:
                continue
            sa = self.proc.read_csharp_string64(pa, len_off, chr_off)
            if sa is not None and len(sa) > 0:
                fname, fptr = sa, pb
            else:
                sb = self.proc.read_csharp_string64(pb, len_off, chr_off)
                if not sb:
                    continue
                fname, fptr = sb, pa
            hp = self._read_ptr64_field(fptr, 0x18) or self._read_ptr64_field(fptr, 0x20)
            fhash = self.proc.read_csharp_string64(hp or 0, len_off, chr_off) if hp else None
            rel = to_lazer_rel_path(fhash or "")
            if not rel:
                continue
            flow = fname.lower()
            if clean_target and (flow == clean_target or os.path.basename(flow) == os.path.basename(clean_target)):
                return rel
            if fallback_rel is None and flow.endswith((".jpg", ".jpeg", ".png", ".webp")):
                fallback_rel = rel
        return fallback_rel
