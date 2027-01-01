"""Zero-dependency osu!lazer minimal replay & database packer.

Packs ONLY what is needed to debug/import osu!lazer scores while completely
skipping skins, audio, videos, backgrounds, logs, online.db, and auth tokens:
  - client.realm        (local scores & RealmUser table; warn if osu! is running)
  - game.ini.sanitized  (ONLY safe fields: Username, Version, Ruleset, ReleaseStream, SaveUsername)
  - exports/**/*.osr    (manually exported replays)
  - files/<aa>/<ab>/<hash>  (ONLY .osr mania replays, plus optional .osu beatmaps)
  - summary.json        (scan stats, player name counts, replay versions, privacy note)

Usage:
  - Double-click `打包Lazer成绩调试包.bat` (auto-detects or asks for folder)
  - Or run: python pack_lazer_scores.py "E:\\lazer" [--include-osu] [--out path.zip]
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import json
import os
import struct
import sys
import time
import zipfile
from typing import Any

SAFE_GAME_INI_KEYS = {
    "Username",
    "Version",
    "Ruleset",
    "ReleaseStream",
    "SaveUsername",
}

MEDIA_MAGICS = (
    b"\x89PNG",
    b"\xff\xd8",
    b"ID3",
    b"OggS",
    b"RIFF",
    b"PK\x03\x04",
    b"fLaC",
    b"\x1aE\xdf\xa3",
    b"BM",
    b"GIF8",
    b"{\"",
)

HEX_BYTES = set(b"0123456789abcdefABCDEF")


def _read_uleb128(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def _read_osu_str(buf: bytes, pos: int) -> tuple[str, int]:
    if pos >= len(buf):
        raise ValueError("EOF in osu string")
    flag = buf[pos]
    pos += 1
    if flag == 0x00:
        return "", pos
    if flag != 0x0B:
        raise ValueError(f"Bad osu string tag 0x{flag:02x}")
    n, pos = _read_uleb128(buf, pos)
    if pos + n > len(buf):
        raise ValueError("Truncated osu string")
    return buf[pos : pos + n].decode("utf-8", errors="replace"), pos + n


def _is_lazer_dir(path: str) -> bool:
    if not path or not os.path.isdir(path):
        return False
    return os.path.isdir(os.path.join(path, "files")) or os.path.isfile(os.path.join(path, "client.realm"))


def _detect_lazer_dir() -> str:
    appdata = os.environ.get("APPDATA", "")
    candidates = [
        os.getcwd(),
        os.path.dirname(os.path.abspath(__file__)),
        r"E:\lazer",
        r"E:\osu-lazer",
        r"G:\osu-lazer",
        r"D:\osu-lazer",
        r"D:\lazer",
        r"C:\osu-lazer",
        os.path.join(appdata, "osu") if appdata else "",
    ]
    for c in candidates:
        if _is_lazer_dir(c):
            return os.path.abspath(c)
    return ""


def _pick_folder_dialog(initial_dir: str = "") -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(
            title="选择 osu!lazer 数据目录（包含 client.realm / files）",
            initialdir=initial_dir if initial_dir and os.path.isdir(initial_dir) else None,
            mustexist=True,
        )
        root.destroy()
        return os.path.normpath(folder) if folder else ""
    except Exception:
        return ""


def _parse_safe_game_ini(lazer_dir: str) -> tuple[str, dict[str, str]]:
    """Return (sanitized_ini_text, safe_kv_dict). Never copies Token or password."""
    ini_path = os.path.join(lazer_dir, "game.ini")
    if not os.path.isfile(ini_path):
        return "", {}
    safe_lines: list[str] = []
    kv: dict[str, str] = {}
    try:
        with open(ini_path, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                line = raw.strip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k in SAFE_GAME_INI_KEYS:
                    val = v.strip()
                    safe_lines.append(f"{k} = {val}")
                    kv[k] = val
    except OSError:
        return "", {}
    return ("\n".join(safe_lines) + "\n") if safe_lines else "", kv


def _inspect_osr_header(head: bytes) -> dict[str, Any] | None:
    """Broad osu!replay (.osr) header check across all game modes and lazer versions."""
    if len(head) < 40:
        return None
    mode = head[0]
    if mode not in (0, 1, 2, 3):
        return None
    ver = struct.unpack_from("<i", head, 1)[0]
    tag = head[5]
    if tag not in (0x00, 0x0B):
        return None
    # Broad version check: standard YYYYMMDD (20070000..21000000) or lazer >= 30000000
    is_valid_ver = (20070000 <= ver <= 21000000) or (30000000 <= ver <= 40000000)
    if not is_valid_ver:
        return None
    # If md5 string tag is 0x0B, validate length byte looks reasonable (0..64)
    try:
        b_md5, pos = _read_osu_str(head, 5)
        if b_md5 and (len(b_md5) != 32 or not all(b in HEX_BYTES for b in b_md5.encode("ascii", errors="ignore"))):
            return None
        player_name, _ = _read_osu_str(head, pos)
    except Exception:
        return None
    return {
        "mode": mode,
        "version": ver,
        "beatmap_md5": b_md5.lower(),
        "player_name": player_name,
    }


def _is_osu_file_head(head: bytes) -> bool:
    return head.startswith(b"osu file format") or head.startswith(b"\xef\xbb\xbfosu file format")


def _check_osu_running_windows() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import subprocess

        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq osu!.exe", "/NH"],
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=0x08000000,
        )
        return "osu!.exe" in out.lower()
    except Exception:
        return False


def pack_lazer(
    lazer_dir: str,
    out_zip: str,
    *,
    include_osu: bool = False,
    include_all_modes: bool = False,
    include_realm: bool = True,
) -> dict[str, Any]:
    lazer_dir = os.path.abspath(lazer_dir)
    if not _is_lazer_dir(lazer_dir):
        raise RuntimeError(f"不是有效的 osu!lazer 数据目录（未找到 files/ 或 client.realm）: {lazer_dir}")

    print(f"[1/4] 目标目录: {lazer_dir}")
    print(f"[1/4] 输出文件: {out_zip}")

    os.makedirs(os.path.dirname(os.path.abspath(out_zip)), exist_ok=True)
    tmp_zip = out_zip + ".tmp"

    stats: dict[str, Any] = {
        "source_dir": lazer_dir,
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "include_osu": include_osu,
        "include_all_modes": include_all_modes,
        "client_realm_included": False,
        "client_realm_bytes": 0,
        "client_realm_error": "",
        "game_ini_safe": {},
        "files_scanned": 0,
        "files_skipped_size": 0,
        "files_skipped_media": 0,
        "osr_mania_packed": 0,
        "osr_other_modes_packed": 0,
        "osr_other_modes_skipped": 0,
        "osu_packed": 0,
        "exports_osr_packed": 0,
        "empty_player_osr_count": 0,
        "whitespace_player_osr_count": 0,
        "player_counts": {},
        "replay_versions": {},
        "read_errors": 0,
    }

    player_counter: collections.Counter[str] = collections.Counter()
    ver_counter: collections.Counter[str] = collections.Counter()

    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        # 1. Sanitized game.ini (NO Token / NO Password)
        safe_ini_text, safe_kv = _parse_safe_game_ini(lazer_dir)
        stats["game_ini_safe"] = safe_kv
        if safe_ini_text:
            zf.writestr("game.ini.sanitized", safe_ini_text.encode("utf-8"))
            print(f"[2/4] 已写入脱敏 game.ini（Username={safe_kv.get('Username', '')!r}，已剔除 Token）")
        else:
            print("[2/4] 未找到 game.ini 或无可导出安全字段（已跳过）")

        # 2. client.realm (optional, excludes .lock / .management / .backup-log)
        realm_path = os.path.join(lazer_dir, "client.realm")
        if include_realm and os.path.isfile(realm_path):
            try:
                sz = os.path.getsize(realm_path)
                zf.write(realm_path, "client.realm")
                stats["client_realm_included"] = True
                stats["client_realm_bytes"] = sz
                print(f"[2/4] 已打包 client.realm ({sz / (1024 * 1024):.2f} MB)")
            except Exception as exc:
                stats["client_realm_error"] = str(exc)
                print(f"[警告] 无法读取 client.realm（请先退出 osu!lazer 后重试）: {exc}")

        # 3. exports/**/*.osr
        exports_dir = os.path.join(lazer_dir, "exports")
        if os.path.isdir(exports_dir):
            for root, _dirs, files in os.walk(exports_dir):
                for fn in files:
                    if not fn.lower().endswith(".osr"):
                        continue
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, lazer_dir).replace("\\", "/")
                    try:
                        with open(fp, "rb") as f:
                            head = f.read(512)
                        info = _inspect_osr_header(head)
                        if info:
                            pname = info["player_name"]
                            if pname == "":
                                stats["empty_player_osr_count"] += 1
                            elif not pname.strip():
                                stats["whitespace_player_osr_count"] += 1
                            player_counter[pname] += 1
                            ver_counter[str(info["version"])] += 1
                        zf.write(fp, rel)
                        stats["exports_osr_packed"] += 1
                    except Exception:
                        stats["read_errors"] += 1

        # 4. files/ warehouse (skip all skins, songs, audio, video, BG!)
        files_dir = os.path.join(lazer_dir, "files")
        if os.path.isdir(files_dir):
            t_scan = time.perf_counter()
            print("[3/4] 正在枚举 files/ 目录…", flush=True)
            candidates: list[tuple[str, str]] = []  # (full_path, rel_path)
            scanned = 0
            try:
                with os.scandir(files_dir) as lvl1:
                    for e1 in lvl1:
                        if not e1.is_dir(follow_symlinks=False):
                            continue
                        try:
                            with os.scandir(e1.path) as lvl2:
                                for e2 in lvl2:
                                    if not e2.is_dir(follow_symlinks=False):
                                        continue
                                    try:
                                        with os.scandir(e2.path) as lvl3:
                                            for e3 in lvl3:
                                                if not e3.is_file(follow_symlinks=False):
                                                    continue
                                                scanned += 1
                                                try:
                                                    sz = e3.stat(follow_symlinks=False).st_size
                                                except OSError:
                                                    stats["read_errors"] += 1
                                                    continue
                                                # Skip tiny files and >2MB media/audio/video/BG without opening them
                                                if sz < 40 or sz > 2_000_000:
                                                    stats["files_skipped_size"] += 1
                                                    continue
                                                rel = f"files/{e1.name}/{e2.name}/{e3.name}"
                                                candidates.append((e3.path, rel))
                                    except OSError:
                                        stats["read_errors"] += 1
                        except OSError:
                            stats["read_errors"] += 1
            except OSError:
                stats["read_errors"] += 1

            stats["files_scanned"] = scanned
            enum_s = time.perf_counter() - t_scan
            print(
                f"[3/4] 枚举完成：共 {scanned} 个文件（{enum_s:.1f}s），"
                f"已按大小直接跳过 {stats['files_skipped_size']} 个，待并发识别 {len(candidates)} 个",
                flush=True,
            )

            def _probe(item: tuple[str, str]) -> tuple[str, str, str, Any]:
                fp, rel = item
                try:
                    with open(fp, "rb") as f:
                        head = f.read(44)
                    if len(head) < 40 or head.startswith(MEDIA_MAGICS):
                        return ("skip", fp, rel, None)
                    if include_osu and _is_osu_file_head(head):
                        return ("osu", fp, rel, None)
                    # Fast reject before reading 512 bytes for full username
                    if head[0] not in (0, 1, 2, 3) or head[5] not in (0x00, 0x0B):
                        return ("skip", fp, rel, None)
                    ver = struct.unpack_from("<i", head, 1)[0]
                    if not ((20070000 <= ver <= 21000000) or (30000000 <= ver <= 40000000)):
                        return ("skip", fp, rel, None)
                    with open(fp, "rb") as f:
                        head_full = f.read(512)
                    info = _inspect_osr_header(head_full)
                    if info is not None:
                        return ("osr", fp, rel, info)
                    return ("skip", fp, rel, None)
                except OSError:
                    return ("err", fp, rel, None)

            t_probe = time.perf_counter()
            probed = 0
            osr_to_pack: list[tuple[str, str, dict[str, Any]]] = []
            osu_to_pack: list[tuple[str, str]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
                for kind, fp, rel, info in pool.map(_probe, candidates, chunksize=128):
                    probed += 1
                    if kind == "osr" and info is not None:
                        if info["mode"] == 3 or include_all_modes:
                            osr_to_pack.append((fp, rel, info))
                        else:
                            stats["osr_other_modes_skipped"] += 1
                    elif kind == "osu":
                        osu_to_pack.append((fp, rel))
                    elif kind == "err":
                        stats["read_errors"] += 1
                    else:
                        stats["files_skipped_media"] += 1

                    if probed % 5000 == 0 or probed == len(candidates):
                        dt = max(0.01, time.perf_counter() - t_probe)
                        print(
                            f"      并发识别 {probed} / {len(candidates)} ({probed / dt:.0f}/s) | "
                            f"命中回放 {len(osr_to_pack)} 个"
                            + (f" | 谱面 {len(osu_to_pack)} 个" if include_osu else ""),
                            flush=True,
                        )

            print(
                f"[3/4] 正在写入压缩包（回放 {len(osr_to_pack)} 个"
                + (f"，谱面 {len(osu_to_pack)} 个" if include_osu else "")
                + "）…",
                flush=True,
            )
            # Store already-LZMA-compressed .osr files without wasting CPU re-compressing them
            for fp, rel, info in osr_to_pack:
                try:
                    zf.write(fp, rel, compress_type=zipfile.ZIP_STORED)
                    if info["mode"] == 3:
                        stats["osr_mania_packed"] += 1
                    else:
                        stats["osr_other_modes_packed"] += 1
                    pname = info["player_name"]
                    if pname == "":
                        stats["empty_player_osr_count"] += 1
                    elif not pname.strip():
                        stats["whitespace_player_osr_count"] += 1
                    player_counter[pname] += 1
                    ver_counter[str(info["version"])] += 1
                except OSError:
                    stats["read_errors"] += 1

            for idx, (fp, rel) in enumerate(osu_to_pack, 1):
                try:
                    zf.write(fp, rel, compress_type=zipfile.ZIP_DEFLATED)
                    stats["osu_packed"] += 1
                except OSError:
                    stats["read_errors"] += 1
                if idx % 2000 == 0 or idx == len(osu_to_pack):
                    print(f"      已打包谱面 {idx} / {len(osu_to_pack)}", flush=True)

        stats["player_counts"] = dict(player_counter.most_common())
        stats["replay_versions"] = dict(ver_counter.most_common())
        zf.writestr("summary.json", json.dumps(stats, ensure_ascii=False, indent=2).encode("utf-8"))

    os.replace(tmp_zip, out_zip)
    zip_mb = os.path.getsize(out_zip) / (1024 * 1024)
    print("\n[4/4] 打包完成！")
    print(f"      输出压缩包: {out_zip} ({zip_mb:.2f} MB)")
    print(f"      扫描 files/: {stats['files_scanned']} 个文件（已自动跳过所有皮肤/音频/视频/背景）")
    print(f"      打包 mania 回放: {stats['osr_mania_packed']} 个 | exports 回放: {stats['exports_osr_packed']} 个")
    if include_osu:
        print(f"      打包 .osu 谱面: {stats['osu_packed']} 个")
    if include_all_modes:
        print(f"      打包其他模式回放: {stats['osr_other_modes_packed']} 个")
    print(
        f"      空用户名回放: {stats['empty_player_osr_count']} 个 | "
        f"纯空格用户名回放: {stats['whitespace_player_osr_count']} 个"
    )
    print("      隐私保护: 未包含 .auth_startup / AuthNative.dll / Token / online.db / 皮肤 / 歌曲")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Pack minimal osu!lazer replays & client.realm (zero skins/songs).")
    parser.add_argument("lazer_dir", nargs="?", default="", help="Path to osu!lazer data folder (e.g. E:\\lazer)")
    parser.add_argument("--out", default="", help="Output .zip path")
    parser.add_argument("--include-osu", action="store_true", help="Also pack .osu beatmap text files from files/")
    parser.add_argument("--include-all-modes", action="store_true", help="Also pack std/taiko/catch .osr replays")
    parser.add_argument("--no-realm", action="store_true", help="Skip client.realm")
    parser.add_argument("--non-interactive", action="store_true", help="Do not prompt interactively")
    args = parser.parse_args()

    lazer_dir = (args.lazer_dir or "").strip().strip('"')
    if not lazer_dir:
        detected = _detect_lazer_dir()
        if args.non_interactive:
            lazer_dir = detected
        else:
            print("=== osu!lazer 成绩精简打包工具（不含皮肤/歌曲/登录凭证） ===")
            if detected:
                print(f"检测到 Lazer 目录: {detected}")
                ans = input("直接回车使用该目录，输入 B 弹出文件夹选择框，或粘贴其他路径: ").strip().strip('"')
                if ans.lower() == "b":
                    lazer_dir = _pick_folder_dialog(detected)
                elif ans:
                    lazer_dir = ans
                else:
                    lazer_dir = detected
            else:
                print("未自动检测到 osu!lazer 目录，正在弹出选择框...")
                lazer_dir = _pick_folder_dialog()
                if not lazer_dir:
                    lazer_dir = input("请粘贴 osu!lazer 数据目录路径（如 E:\\lazer）: ").strip().strip('"')

    if not lazer_dir or not _is_lazer_dir(lazer_dir):
        print(f"[错误] 无效的 osu!lazer 目录: {lazer_dir!r}（需要包含 files 文件夹或 client.realm）", file=sys.stderr)
        sys.exit(1)

    include_osu = bool(args.include_osu)
    if not args.non_interactive and not args.include_osu:
        ans_osu = input("是否同时打包 .osu 谱面文本（不含音频和背景，一般几 MB~几十 MB）? [y/N]: ").strip().lower()
        include_osu = ans_osu in ("y", "yes", "1", "是")

    if not args.no_realm and _check_osu_running_windows():
        print("[提醒] 检测到 osu!.exe 正在运行！建议先完全退出 osu!lazer 再打包，以确保 client.realm 完整。")
        if not args.non_interactive:
            ans_go = input("仍要继续打包吗? [y/N]: ").strip().lower()
            if ans_go not in ("y", "yes", "1", "是"):
                print("已取消。")
                sys.exit(0)

    out_zip = (args.out or "").strip().strip('"')
    if not out_zip:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        # Save outside E:\lazer if script is run inside the lazer folder itself
        base_out = os.path.dirname(os.path.abspath(lazer_dir)) if os.path.abspath(os.getcwd()) == os.path.abspath(lazer_dir) else os.getcwd()
        out_zip = os.path.join(base_out, f"lazer_scores_min_{ts}.zip")

    pack_lazer(
        lazer_dir,
        out_zip,
        include_osu=include_osu,
        include_all_modes=bool(args.include_all_modes),
        include_realm=not bool(args.no_realm),
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已取消。")
        sys.exit(130)
    except Exception as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        sys.exit(1)
