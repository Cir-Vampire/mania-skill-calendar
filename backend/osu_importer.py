"""Local osu!stable historical score & replay importer.

Reads:
  - <osu_dir>/osu!.db       (beatmap MD5 -> Songs/<folder>/<file>.osu & metadata index)
  - <osu_dir>/scores.db     (local leaderboard mania scores)
  - <osu_dir>/Data/r/*.osr  (historical replay headers; reads only uncompressed header bytes)

Deduplicates scores, runs batch MMA difficulty analysis via the persistent Node worker
(with SQLite analysis_cache & withGraph=False for fast throughput), and supports 3-tier
missing-beatmap handling:
  L1: Local Songs/<folder>/<file>.osu via osu!.db
  L2: Optional online .osu text download into data/osu_cache/<md5>.osu
  L3: Offline fallback (recorded into daily history & PC as '谱面缺失·未定级' without
      polluting career peaks; can be backfilled anytime with 1-click re-analyze).
"""

from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import io
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any

from .db import CalendarDB
from .od_recalc import compute_od_normalized_acc
from .osu_reader import discover_static_osu_folders
from .realm_reader import read_lazer_realm_mania_scores
from .skill_rating import compute_accuracies, evaluate_ln_rc_secondary, evaluate_play_achievement
from .thumb_cache import extract_bg_path_from_osu

DOTNET_EPOCH_TICKS = 621355968000000000
TICKS_PER_SECOND = 10_000_000

MOD_BITS: list[tuple[int, str]] = [
    (1 << 0, "NF"),
    (1 << 1, "EZ"),
    (1 << 3, "HD"),
    (1 << 4, "HR"),
    (1 << 5, "SD"),
    (1 << 6, "DT"),
    (1 << 8, "HT"),
    (1 << 9, "NC"),
    (1 << 10, "FL"),
    (1 << 14, "PF"),
    (1 << 15, "4K"),
    (1 << 16, "5K"),
    (1 << 17, "6K"),
    (1 << 18, "7K"),
    (1 << 19, "8K"),
    (1 << 20, "FI"),
    (1 << 21, "RD"),
    (1 << 29, "V2"),
    (1 << 30, "MR"),
]


def format_mods_bitmask(mods: int) -> tuple[str, float, bool, str | None]:
    """Return (mods_str, rate, is_score_v2, od_flag)."""
    if mods <= 0:
        return "NM", 1.0, False, None
    has_nc = bool(mods & (1 << 9))
    has_dt = bool(mods & (1 << 6))
    has_ht = bool(mods & (1 << 8))
    has_pf = bool(mods & (1 << 14))
    is_v2 = bool(mods & (1 << 29))

    names: list[str] = []
    for bit, name in MOD_BITS:
        if not (mods & bit):
            continue
        if name == "DT" and has_nc:
            continue
        if name == "SD" and has_pf:
            continue
        names.append(name)

    rate = 1.0
    if has_nc or has_dt:
        rate = 1.5
    elif has_ht:
        rate = 0.75

    od_flag: str | None = None
    if mods & (1 << 4):
        od_flag = "HR"
    elif mods & (1 << 1):
        od_flag = "EZ"

    return ("".join(names) or "NM"), rate, is_v2, od_flag


def ticks_to_unix(ticks: int) -> int:
    if ticks <= DOTNET_EPOCH_TICKS:
        return 0
    ts = int((ticks - DOTNET_EPOCH_TICKS) // TICKS_PER_SECOND)
    if ts < 1167609600 or ts > 4102444800:  # 2007-01-01 .. 2100-01-01
        return 0
    return ts


class _BinReader:
    __slots__ = ("buf", "pos", "length")

    def __init__(self, data: bytes):
        self.buf = data
        self.pos = 0
        self.length = len(data)

    def read_u8(self) -> int:
        v = self.buf[self.pos]
        self.pos += 1
        return v

    def read_u16(self) -> int:
        v = struct.unpack_from("<H", self.buf, self.pos)[0]
        self.pos += 2
        return v

    def read_i32(self) -> int:
        v = struct.unpack_from("<i", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_u32(self) -> int:
        v = struct.unpack_from("<I", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_i64(self) -> int:
        v = struct.unpack_from("<q", self.buf, self.pos)[0]
        self.pos += 8
        return v

    def read_f32(self) -> float:
        v = struct.unpack_from("<f", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_f64(self) -> float:
        v = struct.unpack_from("<d", self.buf, self.pos)[0]
        self.pos += 8
        return v

    def read_uleb128(self) -> int:
        result = 0
        shift = 0
        while True:
            b = self.buf[self.pos]
            self.pos += 1
            result |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        return result

    def read_str(self) -> str:
        flag = self.buf[self.pos]
        self.pos += 1
        if flag == 0x00:
            return ""
        if flag != 0x0B:
            raise ValueError(f"Unexpected osu! string tag 0x{flag:02x} at {self.pos - 1}")
        byte_len = self.read_uleb128()
        s = self.buf[self.pos : self.pos + byte_len].decode("utf-8", errors="replace")
        self.pos += byte_len
        return s

    def skip(self, n: int) -> None:
        self.pos += n


def parse_osu_db(osu_db_path: str) -> dict[str, Any]:
    """Parse osu!.db and build an md5 -> beatmap metadata index."""
    with open(osu_db_path, "rb") as f:
        data = f.read()
    r = _BinReader(data)
    version = r.read_i32()
    _folder_count = r.read_i32()
    _account_unlocked = r.read_u8()
    _unlock_date = r.read_i64()
    player_name = r.read_str()
    beatmap_count = r.read_i32()

    by_md5: dict[str, dict[str, Any]] = {}
    has_entry_size = version < 20191106
    star_uses_f32 = version >= 20250107
    parse_errors = 0
    last_error = ""

    for _ in range(beatmap_count):
        if r.pos >= r.length:
            break
        entry_end = None
        if has_entry_size:
            entry_size = r.read_i32()
            entry_end = r.pos + entry_size
        try:
            artist = r.read_str()
            _artist_u = r.read_str()
            title = r.read_str()
            _title_u = r.read_str()
            creator = r.read_str()
            diff_version = r.read_str()
            _audio_file = r.read_str()
            md5 = r.read_str().strip().lower()
            osu_file = r.read_str()
            _ranked_status = r.read_u8()
            _n_circles = r.read_u16()
            _n_sliders = r.read_u16()
            _n_spinners = r.read_u16()
            _last_mod = r.read_i64()
            if version < 20140609:
                _ar = float(r.read_u8())
                cs = float(r.read_u8())
                _hp = float(r.read_u8())
                od = float(r.read_u8())
            else:
                _ar = r.read_f32()
                cs = r.read_f32()
                _hp = r.read_f32()
                od = r.read_f32()
            _slider_vel = r.read_f64()

            # Precomputed star ratings for 4 modes (osu, taiko, ctb, mania)
            # Each IntDoublePair / IntFloatPair is: 1(0x08)+4(i32 mods) + 1(0x0c/0x0d)+(4 f32 or 8 f64)
            if version >= 20140609:
                pair_bytes = 10 if star_uses_f32 else 14
                for _m in range(4):
                    pair_cnt = r.read_i32()
                    if pair_cnt > 0:
                        r.skip(pair_cnt * pair_bytes)

            drain_time = r.read_i32()
            _total_time = r.read_i32()
            _preview_time = r.read_i32()
            tp_count = r.read_i32()
            if tp_count > 0:
                r.skip(tp_count * 17)  # f64 bpm + f64 offset + u8 inherited

            beatmap_id = r.read_i32()
            set_id = r.read_i32()
            _thread_id = r.read_i32()
            r.skip(4)  # 4 mode grades
            _local_offset = r.read_u16()
            _stack_leniency = r.read_f32()
            mode = r.read_u8()
            _source = r.read_str()
            _tags = r.read_str()
            _online_offset = r.read_u16()
            _title_font = r.read_str()
            _unplayed = r.read_u8()
            _last_played = r.read_i64()
            _is_osz2 = r.read_u8()
            folder_name = r.read_str()
            _last_checked = r.read_i64()
            r.skip(5)  # ignore sound/skin/storyboard/video/visual_override
            if version < 20140609:
                r.skip(2)
            _last_mod_time = r.read_i32()
            _scroll_speed = r.read_u8()

            if md5:
                by_md5[md5] = {
                    "md5": md5,
                    "title": title,
                    "artist": artist,
                    "version": diff_version,
                    "creator": creator,
                    "folder_name": folder_name,
                    "osu_file": osu_file,
                    "beatmap_id": beatmap_id,
                    "set_id": set_id,
                    "mode": mode,
                    "keys": max(1, int(round(cs))) if mode == 3 else 4,
                    "od": od,
                    "drain_time": max(0, drain_time),
                }
        except Exception as exc:
            parse_errors += 1
            if not last_error:
                last_error = str(exc)
            if entry_end is not None and entry_end <= r.length:
                r.pos = entry_end
            else:
                break

    return {
        "version": version,
        "player_name": player_name,
        "beatmap_count": beatmap_count,
        "by_md5": by_md5,
        "parse_errors": parse_errors,
        "last_error": last_error,
    }


def parse_scores_db(scores_db_path: str) -> list[dict[str, Any]]:
    """Parse scores.db and return all osu!mania (mode == 3) local scores."""
    with open(scores_db_path, "rb") as f:
        data = f.read()
    r = _BinReader(data)
    _version = r.read_i32()
    map_count = r.read_i32()
    out: list[dict[str, Any]] = []

    for _ in range(map_count):
        if r.pos >= r.length:
            break
        _map_md5 = r.read_str().strip().lower()
        score_count = r.read_i32()
        for _s in range(score_count):
            mode = r.read_u8()
            _score_ver = r.read_i32()
            b_md5 = r.read_str().strip().lower() or _map_md5
            player_name = r.read_str()
            _replay_md5 = r.read_str()
            n300 = r.read_u16()
            n100 = r.read_u16()
            n50 = r.read_u16()
            geki = r.read_u16()
            katu = r.read_u16()
            miss = r.read_u16()
            score = r.read_i32()
            max_combo = r.read_u16()
            _perfect = r.read_u8()
            mods = r.read_u32()
            _empty = r.read_str()
            ticks = r.read_i64()
            _neg1 = r.read_i32()
            _online_id = r.read_i64()
            if mods & (1 << 23):  # Target Practice extra double
                r.read_f64()

            if mode != 3:
                continue
            played_at = ticks_to_unix(ticks)
            if played_at <= 0:
                continue
            total_hits = geki + n300 + katu + n100 + n50 + miss
            if total_hits <= 0:
                continue
            out.append(
                {
                    "source": "scores.db",
                    "beatmap_md5": b_md5,
                    "player_name": player_name,
                    "played_at": played_at,
                    "geki": geki,
                    "n300": n300,
                    "katu": katu,
                    "n100": n100,
                    "n50": n50,
                    "miss": miss,
                    "score": score,
                    "max_combo": max_combo,
                    "mods": mods,
                }
            )
    return out


def parse_osr_header(osr_path: str) -> dict[str, Any] | None:
    """Fast header-only parser for .osr replay files (does NOT decompress LZMA)."""
    try:
        with open(osr_path, "rb") as f:
            head = f.read(4096)
        if len(head) < 40:
            return None
        if head[0] != 3:  # fast reject non-mania
            return None
        r = _BinReader(head)
        mode = r.read_u8()
        if mode != 3:
            return None
        _ver = r.read_i32()
        b_md5 = r.read_str().strip().lower()
        player_name = r.read_str()
        _replay_md5 = r.read_str()
        n300 = r.read_u16()
        n100 = r.read_u16()
        n50 = r.read_u16()
        geki = r.read_u16()
        katu = r.read_u16()
        miss = r.read_u16()
        score = r.read_i32()
        max_combo = r.read_u16()
        _perfect = r.read_u8()
        mods = r.read_u32()
        # Lifebar graph string can occasionally exceed 4096 bytes; re-read if needed
        if r.pos >= len(head):
            with open(osr_path, "rb") as f:
                head = f.read(65536)
            r.buf = head
            r.length = len(head)
        flag = r.buf[r.pos]
        if flag == 0x0B:
            save_pos = r.pos
            r.pos += 1
            lb_len = r.read_uleb128()
            if r.pos + lb_len + 16 > len(head):
                with open(osr_path, "rb") as f:
                    head = f.read(r.pos + lb_len + 32)
                r.buf = head
                r.length = len(head)
            r.pos = save_pos
        _lifebar = r.read_str()
        ticks = r.read_i64()

        played_at = ticks_to_unix(ticks)
        if played_at <= 0:
            return None
        total_hits = geki + n300 + katu + n100 + n50 + miss
        if total_hits <= 0:
            return None
        return {
            "source": "osr",
            "osr_path": osr_path,
            "beatmap_md5": b_md5,
            "player_name": player_name,
            "played_at": played_at,
            "geki": geki,
            "n300": n300,
            "katu": katu,
            "n100": n100,
            "n50": n50,
            "miss": miss,
            "score": score,
            "max_combo": max_combo,
            "mods": mods,
        }
    except Exception:
        return None


def detect_osu_dir(custom_songs_dir: str = "") -> str:
    candidates: list[str] = []
    if custom_songs_dir:
        p = os.path.abspath(custom_songs_dir)
        if os.path.basename(p).lower() == "songs":
            candidates.append(os.path.dirname(p))
        else:
            candidates.append(p)
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates.extend(
        [
            r"G:\osu!",
            os.path.join(local_app, "osu!") if local_app else "",
            r"C:\osu!",
            r"D:\osu!",
            r"E:\osu!",
            r"F:\osu!",
        ]
    )
    for c in candidates:
        if c and os.path.isdir(c) and (
            os.path.isfile(os.path.join(c, "osu!.db"))
            or os.path.isdir(os.path.join(c, "Data", "r"))
        ):
            return c
    return ""


def _detect_cfg_username(osu_dir: str) -> str:
    try:
        # 1. osu!stable: osu!.<WindowsUser>.cfg
        for fn in os.listdir(osu_dir):
            if fn.startswith("osu!.") and fn.endswith(".cfg"):
                full = os.path.join(osu_dir, fn)
                with open(full, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.startswith("Username"):
                            parts = line.split("=", 1)
                            if len(parts) == 2 and parts[1].strip():
                                return parts[1].strip()
        # 2. osu!lazer: game.ini (Username = ...)
        game_ini = os.path.join(osu_dir, "game.ini")
        if os.path.isfile(game_ini):
            with open(game_ini, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("Username"):
                        parts = line.split("=", 1)
                        if len(parts) == 2 and parts[1].strip():
                            return parts[1].strip()
    except Exception:
        pass
    return ""


def _normalize_player_name(raw: Any) -> str:
    s = str(raw or "").strip()
    return s if s else "Unknown"


def _score_fingerprint(rec: dict[str, Any]) -> str:
    return (
        f"hist|{rec['beatmap_md5']}|{rec['played_at']}|{rec['score']}|"
        f"{rec['geki']}|{rec['n300']}|{rec['katu']}|{rec['n100']}|{rec['n50']}|{rec['miss']}"
    )


def _sanitize_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    return cleaned[:120] or "beatmap"


def _parse_osu_metadata_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse [Metadata] from raw .osu file bytes (ASCII Artist/Title preferred for folder names)."""
    out: dict[str, Any] = {
        "title": "",
        "title_ascii": "",
        "artist": "",
        "artist_ascii": "",
        "version": "",
        "creator": "",
        "beatmap_id": 0,
        "set_id": 0,
    }
    in_meta = False
    try:
        text = raw_bytes.decode("utf-8", errors="replace")
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                if in_meta:
                    break
                in_meta = line.lower() == "[metadata]"
                continue
            if not in_meta or ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if k == "title" and v:
                out["title_ascii"] = v
                if not out["title"]:
                    out["title"] = v
            elif k == "titleunicode" and v:
                out["title"] = v
            elif k == "artist" and v:
                out["artist_ascii"] = v
                if not out["artist"]:
                    out["artist"] = v
            elif k == "artistunicode" and v:
                out["artist"] = v
            elif k == "version" and v:
                out["version"] = v
            elif k == "creator" and v:
                out["creator"] = v
            elif k == "beatmapid":
                try:
                    out["beatmap_id"] = int(v)
                except ValueError:
                    pass
            elif k == "beatmapsetid":
                try:
                    out["set_id"] = int(v)
                except ValueError:
                    pass
    except Exception:
        pass
    return out


def _parse_osu_metadata(osu_path: str) -> dict[str, Any]:
    """Read [Metadata] fields from a local .osu file."""
    if not osu_path or not os.path.isfile(osu_path):
        return {
            "title": "",
            "title_ascii": "",
            "artist": "",
            "artist_ascii": "",
            "version": "",
            "creator": "",
            "beatmap_id": 0,
            "set_id": 0,
        }
    try:
        with open(osu_path, "rb") as f:
            return _parse_osu_metadata_bytes(f.read(32768))
    except Exception:
        return _parse_osu_metadata_bytes(b"")


def _resolve_set_info_online(
    md5: str,
    beatmap_id: int,
    set_id: int,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str, str]:
    """Resolve (set_id, artist, title) via public no-key osu! mirror APIs."""
    headers = {"User-Agent": "ManiaSkillCalendar/1.0"}
    if set_id and set_id > 0:
        return set_id, "", ""
    if cancel_event is not None and cancel_event.is_set():
        return 0, "", ""

    # 1. Mino (catboy.best) MD5 lookup
    if md5:
        for url in (
            f"https://catboy.best/api/v2/md5/{md5}",
            f"https://osu.direct/api/v2/md5/{md5}",
        ):
            if cancel_event is not None and cancel_event.is_set():
                return 0, "", ""
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=4) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                        sid = int(data.get("beatmapset_id") or data.get("BeatmapSetID") or 0)
                        if sid > 0:
                            bs = data.get("beatmapset") or {}
                            return (
                                sid,
                                str(bs.get("artist") or data.get("artist") or ""),
                                str(bs.get("title") or data.get("title") or ""),
                            )
            except Exception:
                continue

    if cancel_event is not None and cancel_event.is_set():
        return 0, "", ""

    # 2. Sayobot (fast in China) lookup by beatmap_id or md5
    query_key = str(beatmap_id) if beatmap_id and beatmap_id > 0 else md5
    if query_key:
        try:
            req = urllib.request.Request(
                f"https://api.sayobot.cn/v2/beatmapinfo?K={query_key}&T=1",
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=4) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    d = payload.get("data") or {}
                    sid = int(d.get("sid") or 0)
                    if sid > 0:
                        return sid, str(d.get("artist") or ""), str(d.get("title") or "")
        except Exception:
            pass

    return 0, "", ""


def _find_matching_osu_in_dir(folder: str, target_md5: str) -> str | None:
    """Find the .osu file inside `folder` matching `target_md5` (or first mania .osu)."""
    first_osu: str | None = None
    try:
        for fn in os.listdir(folder):
            if not fn.lower().endswith(".osu"):
                continue
            full = os.path.join(folder, fn)
            if not os.path.isfile(full):
                continue
            if first_osu is None:
                first_osu = full
            if target_md5:
                with open(full, "rb") as f:
                    h = hashlib.md5(f.read()).hexdigest().lower()
                if h == target_md5:
                    return full
    except Exception:
        pass
    return first_osu


def _download_full_osz_to_songs(
    *,
    osu_dir: str,
    md5: str,
    beatmap_id: int,
    set_id: int,
    artist: str,
    title: str,
    failed_sets: set[int],
    on_dl_progress: Any = None,
    lazer_osz_dir: str = "",
    cache_dir: str = "",
    cancel_event: threading.Event | None = None,
) -> tuple[str | None, bool, int]:
    """Download complete .osz (audio + BG + .osu, no-video).

    - In osu!stable mode (lazer_osz_dir == ""): extracts into <osu_dir>/Songs/<sid> <Artist> - <Title>/
      where Artist & Title are read directly from the .osu [Metadata] inside the .osz ZIP!
      Also auto-renames any legacy "<sid> Unknown - 未知谱面 (...)" folder if found.
    - In osu!lazer mode (lazer_osz_dir != ""): saves the intact .osz file as
      <lazer_osz_dir>/<sid> <Artist> - <Title>.osz (ready for drag/drop or double-click into Lazer)
      AND caches the matched .osu file into `cache_dir` for immediate MMA analysis.

    Returns (matched_osu_path, downloaded_new_osz, written_disk_bytes).
    """
    is_lazer = bool(lazer_osz_dir)
    songs_dir = os.path.join(osu_dir, "Songs") if (not is_lazer and osu_dir) else ""
    if songs_dir:
        os.makedirs(songs_dir, exist_ok=True)
    if is_lazer:
        os.makedirs(lazer_osz_dir, exist_ok=True)
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

    sid, r_artist, r_title = _resolve_set_info_online(md5, beatmap_id, set_id, cancel_event=cancel_event)
    if sid <= 0 or sid in failed_sets or (cancel_event is not None and cancel_event.is_set()):
        return None, False, 0

    clean_artist = "" if (not artist or artist.strip().lower() == "unknown") else artist.strip()
    clean_title = "" if (not title or title.strip().startswith("未知谱面")) else title.strip()
    use_artist = clean_artist or r_artist or "Unknown"
    use_title = clean_title or r_title or f"BeatmapSet {sid}"

    # Check if this set_id folder already exists in Songs/ (stable)
    if songs_dir:
        prefix = f"{sid} "
        try:
            for entry in os.scandir(songs_dir):
                if entry.is_dir() and (entry.name.startswith(prefix) or entry.name == str(sid)):
                    matched = _find_matching_osu_in_dir(entry.path, md5)
                    if matched:
                        # Auto-repair legacy "Unknown - 未知谱面 (...)" folder name from real .osu metadata
                        if "未知谱面" in entry.name or "Unknown -" in entry.name:
                            om = _parse_osu_metadata(matched)
                            ra = om.get("artist_ascii") or om.get("artist") or use_artist
                            rt = om.get("title_ascii") or om.get("title") or use_title
                            if ra and rt and "未知谱面" not in rt:
                                better = os.path.join(songs_dir, _sanitize_folder_name(f"{sid} {ra} - {rt}"))
                                if better != entry.path and not os.path.exists(better):
                                    try:
                                        os.rename(entry.path, better)
                                        matched = os.path.join(better, os.path.basename(matched))
                                    except OSError:
                                        pass
                        return matched, False, 0
        except Exception:
            pass

    # Multi-mirror .osz download (no-video for speed & disk efficiency, includes full audio + BG + .osu)
    mirrors: list[tuple[str, str]] = [
        ("Sayobot", f"https://dl.sayobot.cn/beatmaps/download/novideo/{sid}"),
        ("Nerinyan", f"https://api.nerinyan.moe/d/{sid}?nv=1"),
        ("Mino", f"https://catboy.best/d/{sid}n"),
        ("osu.direct", f"https://osu.direct/api/d/{sid}?noVideo=true"),
        ("Mino-Full", f"https://catboy.best/d/{sid}"),
    ]
    headers = {"User-Agent": "ManiaSkillCalendar/1.0"}
    osz_bytes: bytes | None = None
    song_label = f"{use_artist} - {use_title}" if use_artist != "Unknown" else use_title

    for mirror_name, url in mirrors:
        if cancel_event is not None and cancel_event.is_set():
            return None, False, 0
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status != 200:
                    continue
                total_len = int(resp.headers.get("Content-Length") or 0)
                buf = bytearray()
                max_cap = 120 * 1024 * 1024
                if on_dl_progress:
                    on_dl_progress(True, mirror_name, song_label, 0, total_len)
                while len(buf) < max_cap:
                    if cancel_event is not None and cancel_event.is_set():
                        buf.clear()
                        return None, False, 0
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) >= 4 and buf[:4] != b"PK\x03\x04":
                        buf.clear()
                        break
                    if on_dl_progress:
                        on_dl_progress(True, mirror_name, song_label, len(buf), total_len)
                if len(buf) > 512 and buf[:4] == b"PK\x03\x04":
                    osz_bytes = bytes(buf)
                    break
        except Exception:
            continue
        finally:
            if on_dl_progress:
                on_dl_progress(False, "", "", 0, 0)

    if not osz_bytes:
        if cancel_event is None or not cancel_event.is_set():
            failed_sets.add(sid)
        return None, False, 0

    # Inspect .osu [Metadata] INSIDE the .osz ZIP BEFORE naming the folder/file!
    matched_osu_bytes: bytes | None = None
    first_osu_bytes: bytes | None = None
    try:
        with zipfile.ZipFile(io.BytesIO(osz_bytes), "r") as zf:
            osu_members = [info for info in zf.infolist() if not info.is_dir() and info.filename.lower().endswith(".osu")]
            if not osu_members:
                failed_sets.add(sid)
                return None, False, 0
            for info in osu_members:
                raw_o = zf.read(info)
                if first_osu_bytes is None:
                    first_osu_bytes = raw_o
                if md5 and hashlib.md5(raw_o).hexdigest().lower() == md5:
                    matched_osu_bytes = raw_o
                    break
            meta_in_zip = _parse_osu_metadata_bytes(matched_osu_bytes or first_osu_bytes or b"")
            z_artist = meta_in_zip.get("artist_ascii") or meta_in_zip.get("artist") or ""
            z_title = meta_in_zip.get("title_ascii") or meta_in_zip.get("title") or ""
            if z_artist:
                use_artist = z_artist
            if z_title:
                use_title = z_title

            clean_base_name = _sanitize_folder_name(f"{sid} {use_artist} - {use_title}")

            if is_lazer:
                # Lazer mode: save intact .osz for Lazer import + cache matched .osu for analysis
                osz_out = os.path.join(lazer_osz_dir, f"{clean_base_name}.osz")
                with open(osz_out, "wb") as f:
                    f.write(osz_bytes)
                written_bytes = len(osz_bytes)
                matched_path: str | None = None
                if cache_dir and (matched_osu_bytes or first_osu_bytes):
                    matched_path = os.path.join(cache_dir, f"{md5 or sid}.osu")
                    with open(matched_path, "wb") as f:
                        f.write(matched_osu_bytes or first_osu_bytes or b"")
                return matched_path, True, written_bytes

            # Stable mode: extract full beatmapset into <osu_dir>/Songs/<sid> <Artist> - <Title>/
            dest_dir = os.path.join(songs_dir, clean_base_name)
            os.makedirs(dest_dir, exist_ok=True)
            dest_abs = os.path.abspath(dest_dir)
            written_bytes = 0
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename.replace("\\", "/").lstrip("/")
                if not rel or ".." in rel.split("/"):
                    continue
                out_path = os.path.abspath(os.path.join(dest_abs, rel))
                if not out_path.startswith(dest_abs + os.sep) and out_path != dest_abs:
                    continue
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                data_part = zf.read(info)
                with open(out_path, "wb") as dst_f:
                    dst_f.write(data_part)
                written_bytes += len(data_part)
    except Exception:
        failed_sets.add(sid)
        return None, False, 0

    matched = _find_matching_osu_in_dir(dest_dir, md5)
    return matched, True, written_bytes


def _download_osu_file(
    md5: str,
    beatmap_id: int,
    cache_dir: str,
    cancel_event: threading.Event | None = None,
) -> str | None:
    """L2 optional online .osu text download (~20-50 KB) into local osu_cache."""
    os.makedirs(cache_dir, exist_ok=True)
    target = os.path.join(cache_dir, f"{md5}.osu")
    if os.path.isfile(target) and os.path.getsize(target) > 100:
        return target
    if cancel_event is not None and cancel_event.is_set():
        return None

    urls: list[str] = []
    if beatmap_id and beatmap_id > 0:
        urls.append(f"https://osu.ppy.sh/osu/{beatmap_id}")
        urls.append(f"https://catboy.best/osu/{beatmap_id}")

    headers = {"User-Agent": "ManiaSkillCalendar/1.0"}

    # If no beatmap_id, resolve beatmap_id via catboy.best MD5 lookup
    if not urls and md5:
        try:
            req = urllib.request.Request(
                f"https://catboy.best/api/v2/md5/{md5}",
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=4) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    bid = int(payload.get("id") or 0)
                    if bid > 0:
                        urls.append(f"https://osu.ppy.sh/osu/{bid}")
                        urls.append(f"https://catboy.best/osu/{bid}")
        except Exception:
            pass

    for url in urls:
        if cancel_event is not None and cancel_event.is_set():
            return None
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    body = resp.read()
                    if b"[HitObjects]" in body and len(body) > 120:
                        with open(target, "wb") as f:
                            f.write(body)
                        return target
        except Exception:
            continue
    return None


class OsuHistoryImporter:
    """Manages fast pre-scans and background batch imports from local osu!stable files."""

    def __init__(self, db: CalendarDB, tracker: Any, project_root: str):
        self.db = db
        self.tracker = tracker
        self.cache_dir = os.path.join(project_root, "data", "osu_cache")
        self.lazer_osz_dir = os.path.join(project_root, "data", "lazer_osz")
        self.lazer_index_path = os.path.join(project_root, "data", "lazer_files_index.json")
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._scan_thread: threading.Thread | None = None
        self._last_scan_cache: tuple[str, float, dict[str, Any], list[dict[str, Any]], int] | None = None
        self._lazer_md5_cache: tuple[float, dict[str, str]] | None = None
        self._scan_status: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "step_text": "",
            "done": 0,
            "total": 0,
            "pct": 0,
            "osu_dir": "",
            "result": None,
            "error": "",
        }
        self._status: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "total": 0,
            "done": 0,
            "imported": 0,
            "skipped_existing": 0,
            "missing_maps": 0,
            "fetched_online": 0,
            "downloaded_osz": 0,
            "downloaded_bytes": 0,
            "estimated_total_bytes": 0,
            "current_dl": {
                "active": False,
                "mirror": "",
                "song": "",
                "bytes": 0,
                "total_bytes": 0,
                "pct": 0,
            },
            "reanalyzed": 0,
            "failed": 0,
            "current_song": "",
            "last_error": "",
            "started_at": 0,
            "finished_at": 0,
        }

    def get_status(self) -> dict[str, Any]:
        settings = self.db.get_settings()
        detected_stable = detect_osu_dir(settings.get("custom_songs_dir", ""))
        static_dirs = discover_static_osu_folders()
        lazer_files = str(settings.get("custom_lazer_files_dir") or "").strip() or static_dirs.get("lazer_files_dir", "")
        detected_lazer = ""
        lazer_cands = []
        if lazer_files:
            p = os.path.abspath(lazer_files)
            lazer_cands.append(os.path.dirname(p) if os.path.basename(p).lower() == "files" else p)
        appdata = os.environ.get("APPDATA", "")
        lazer_cands.extend(
            [
                r"G:\osu-lazer",
                r"D:\osu-lazer",
                r"E:\osu-lazer",
                r"C:\osu-lazer",
                os.path.join(appdata, "osu") if appdata else "",
            ]
        )
        for cand in lazer_cands:
            if cand and os.path.isdir(cand) and (
                os.path.isdir(os.path.join(cand, "files")) or os.path.isfile(os.path.join(cand, "client.realm"))
            ):
                detected_lazer = cand
                break
        now = time.time()
        with self._lock:
            st = dict(self._status)
            st["current_dl"] = dict(self._status.get("current_dl") or {})
            st["detected_osu_dir"] = detected_stable or detected_lazer
            st["detected_stable_dir"] = detected_stable
            st["detected_lazer_dir"] = detected_lazer
            st["scan"] = dict(self._scan_status)
            started = float(st.get("started_at") or 0)
            finished = float(st.get("finished_at") or 0)
            if started > 0:
                elapsed = max(0, int((now if st.get("running") else (finished or now)) - started))
            else:
                elapsed = 0
            st["elapsed_sec"] = elapsed
            done = int(st.get("done") or 0)
            total = int(st.get("total") or 0)
            remaining = max(0, total - done)
            if st.get("running") and done >= 1 and remaining > 0 and elapsed >= 1:
                st["eta_sec"] = int((elapsed / done) * remaining)
            else:
                st["eta_sec"] = 0
            return st

    def get_scan_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._scan_status)

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        with self._lock:
            if self._status.get("running"):
                self._status["cancelling"] = True
                self._status["current_song"] = "正在停止当前导入任务…"
                if isinstance(self._status.get("current_dl"), dict):
                    self._status["current_dl"]["active"] = False
        return self.get_status()

    def _collect_local_scores(
        self,
        osu_dir: str,
        on_progress: Any = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        osu_db_path = os.path.join(osu_dir, "osu!.db")
        scores_db_path = os.path.join(osu_dir, "scores.db")
        replays_dir = os.path.join(osu_dir, "Data", "r")

        if on_progress:
            on_progress("reading_osu_db", "正在读取 osu!.db 谱面索引…", 0, 100, 8)
        db_info: dict[str, Any] = {"player_name": "", "by_md5": {}}
        if os.path.isfile(osu_db_path):
            db_info = parse_osu_db(osu_db_path)

        if on_progress:
            on_progress("reading_scores_db", "正在读取 scores.db 本地排行榜成绩…", 0, 100, 18)
        raw_scores: list[dict[str, Any]] = []
        if os.path.isfile(scores_db_path):
            try:
                raw_scores.extend(parse_scores_db(scores_db_path))
            except Exception as exc:
                db_info["scores_db_error"] = str(exc)

        osr_total_files = 0
        osr_dirs = [replays_dir, os.path.join(osu_dir, "exports"), osu_dir]
        osr_entries: list[str] = []
        seen_osr: set[str] = set()
        for d in osr_dirs:
            if not os.path.isdir(d):
                continue
            try:
                with os.scandir(d) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.lower().endswith(".osr"):
                            ap = os.path.abspath(entry.path)
                            if ap not in seen_osr:
                                seen_osr.add(ap)
                                osr_entries.append(ap)
            except Exception:
                pass
        # Also recursively scan <osu_dir>/Replays (and any subdirectories)
        exported_replays_dir = os.path.join(osu_dir, "Replays")
        if os.path.isdir(exported_replays_dir):
            try:
                for root, _dirs, files in os.walk(exported_replays_dir):
                    for fn in files:
                        if fn.lower().endswith(".osr"):
                            ap = os.path.abspath(os.path.join(root, fn))
                            if ap not in seen_osr:
                                seen_osr.add(ap)
                                osr_entries.append(ap)
            except Exception:
                pass
        if osr_entries:
            try:
                osr_total_files = len(osr_entries)
                if on_progress:
                    on_progress(
                        "scanning_osr",
                        f"正在扫描回放文件头 (0 / {osr_total_files})…",
                        0,
                        max(1, osr_total_files),
                        20,
                    )
                for idx, p in enumerate(osr_entries):
                    rec = parse_osr_header(p)
                    if rec:
                        raw_scores.append(rec)
                    if on_progress and ((idx + 1) % 120 == 0 or idx + 1 == osr_total_files):
                        pct = 20 + int(((idx + 1) / max(1, osr_total_files)) * 72)
                        on_progress(
                            "scanning_osr",
                            f"正在扫描回放文件头 ({idx + 1} / {osr_total_files})…",
                            idx + 1,
                            osr_total_files,
                            pct,
                        )
            except Exception:
                pass

        # If this is an osu!lazer data folder (has `files/` hash warehouse), scan `files/` using:
        #   - Persistent content-addressed cache (`lazer_files_index.json`): since filenames are
        #     immutable SHA-256 hashes, subsequent scans skip 100% of previously seen files (<0.3s!).
        #   - Fast `os.scandir` + 12-thread parallel I/O for cold first-time scans (~8-15x faster!).
        lazer_files_dir = os.path.join(osu_dir, "files")
        if os.path.isdir(lazer_files_dir) and not os.path.isfile(osu_db_path):
            by_md5 = db_info.setdefault("by_md5", {})
            # Load immutable SHA-256 classification cache
            lazer_cache: dict[str, Any] = {"other": [], "osu": {}, "osr": {}}
            try:
                if os.path.isfile(self.lazer_index_path):
                    with open(self.lazer_index_path, "r", encoding="utf-8") as cf:
                        loaded = json.load(cf)
                        if isinstance(loaded, dict):
                            lazer_cache["other"] = loaded.get("other") or []
                            lazer_cache["osu"] = loaded.get("osu") or {}
                            lazer_cache["osr"] = loaded.get("osr") or {}
            except Exception:
                pass

            known_other: set[str] = set(lazer_cache["other"])
            known_osu: dict[str, dict[str, Any]] = lazer_cache["osu"]
            known_osr: dict[str, dict[str, Any]] = lazer_cache["osr"]

            if on_progress:
                on_progress("scanning_lazer_files", "正在枚举 osu!lazer files 目录…", 0, 100, 12)

            # Fast 2-level scandir enumeration (avoids redundant stat syscalls on Windows)
            to_probe: list[tuple[str, str]] = []  # (sha256_name, full_path)
            total_sf = 0
            try:
                with os.scandir(lazer_files_dir) as lvl1:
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
                                                total_sf += 1
                                                fname = e3.name
                                                if fname in known_other:
                                                    continue
                                                if fname in known_osu:
                                                    m_info = dict(known_osu[fname])
                                                    m_info["direct_path"] = e3.path
                                                    by_md5[m_info["md5"]] = m_info
                                                    continue
                                                if fname in known_osr:
                                                    osr_rec = dict(known_osr[fname])
                                                    osr_rec["osr_path"] = e3.path
                                                    osr_total_files += 1
                                                    raw_scores.append(osr_rec)
                                                    continue
                                                try:
                                                    sz = e3.stat(follow_symlinks=False).st_size
                                                except OSError:
                                                    continue
                                                # Audio/video/large BG > 750KB are never .osu/.osr
                                                if sz < 40 or sz > 750_000:
                                                    known_other.add(fname)
                                                    continue
                                                to_probe.append((fname, e3.path))
                                    except OSError:
                                        pass
                        except OSError:
                            pass
            except OSError:
                pass

            hex_chars = set(b"0123456789abcdefABCDEF")
            probe_total = len(to_probe)
            if on_progress:
                if probe_total == 0:
                    on_progress("scanning_lazer_files", f"已命中缓存，秒扫 {total_sf} 个 Lazer 文件", total_sf, max(1, total_sf), 92)
                else:
                    on_progress("scanning_lazer_files", f"并发扫描新增 Lazer 文件 (0 / {probe_total}，已跳过 {total_sf - probe_total} 个缓存/媒体)…", 0, probe_total, 20)

            def _probe_one(item: tuple[str, str]) -> tuple[str, str, Any]:
                fname, fpath = item
                try:
                    with open(fpath, "rb") as f:
                        head = f.read(44)
                    if len(head) < 40:
                        return ("other", fname, None)
                    # Fast reject common binary media headers
                    b0 = head[0]
                    if head.startswith((b"\x89PNG", b"\xff\xd8", b"ID3", b"OggS", b"RIFF", b"PK\x03\x04", b"fLaC")):
                        return ("other", fname, None)
                    if head.startswith(b"osu file format") or head.startswith(b"\xef\xbb\xbfosu file format"):
                        with open(fpath, "rb") as f:
                            raw_b = f.read()
                        b_md5 = hashlib.md5(raw_b).hexdigest().lower()
                        om = _parse_osu_metadata_bytes(raw_b[:16384])
                        meta_obj = {
                            "md5": b_md5,
                            "title": om["title"],
                            "artist": om["artist"],
                            "version": om["version"],
                            "creator": om["creator"],
                            "folder_name": "",
                            "osu_file": "",
                            "direct_path": fpath,
                            "beatmap_id": om["beatmap_id"],
                            "set_id": om["set_id"],
                            "mode": 3,
                            "keys": 4,
                            "od": 8.0,
                            "drain_time": 0,
                        }
                        return ("osu", fname, meta_obj)
                    if (
                        b0 == 3
                        and head[5] == 0x0B
                        and head[6] == 0x20
                        and all(b in hex_chars for b in head[7:39])
                    ):
                        rec = parse_osr_header(fpath)
                        if rec:
                            rec["source"] = "lazer-files"
                            return ("osr", fname, rec)
                except Exception:
                    pass
                return ("other", fname, None)

            cache_dirty = False
            if probe_total > 0:
                done_cnt = 0
                with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                    for kind, fname, payload in pool.map(_probe_one, to_probe, chunksize=64):
                        done_cnt += 1
                        cache_dirty = True
                        if kind == "osu" and payload:
                            known_osu[fname] = payload
                            by_md5[payload["md5"]] = payload
                        elif kind == "osr" and payload:
                            known_osr[fname] = payload
                            osr_total_files += 1
                            raw_scores.append(payload)
                        else:
                            known_other.add(fname)
                        if on_progress and (done_cnt % 400 == 0 or done_cnt == probe_total):
                            pct = 20 + int((done_cnt / probe_total) * 73)
                            on_progress(
                                "scanning_lazer_files",
                                f"并发扫描 Lazer 文件 ({done_cnt} / {probe_total})…",
                                done_cnt,
                                probe_total,
                                pct,
                            )

            if cache_dirty or not os.path.isfile(self.lazer_index_path):
                try:
                    os.makedirs(os.path.dirname(self.lazer_index_path), exist_ok=True)
                    with open(self.lazer_index_path, "w", encoding="utf-8") as cf:
                        json.dump(
                            {"other": list(known_other), "osu": known_osu, "osr": known_osr},
                            cf,
                            ensure_ascii=False,
                        )
                except Exception:
                    pass

        # Read osu!lazer client.realm score database (recovers legacy stable-imported
        # scores and any native scores whose .osr replay files are missing from files/).
        realm_path = os.path.join(osu_dir, "client.realm")
        if os.path.isfile(realm_path) and not os.path.isfile(osu_db_path):
            if on_progress:
                on_progress("reading_realm", "正在读取 client.realm 历史成绩…", 93, 100, 93)
            sha_to_md5: dict[str, str] = {}
            # Build sha256 -> md5 map from cached lazer files index (if present)
            try:
                if os.path.isfile(self.lazer_index_path):
                    with open(self.lazer_index_path, "r", encoding="utf-8") as cf:
                        loaded_idx = json.load(cf)
                    for fn_sha, entry in ((loaded_idx.get("osu") if isinstance(loaded_idx, dict) else None) or {}).items():
                        if isinstance(entry, dict) and entry.get("md5"):
                            sha_to_md5[str(fn_sha).strip().lower()] = str(entry["md5"]).strip().lower()
            except Exception:
                pass
            realm_res = read_lazer_realm_mania_scores(osu_dir, sha256_to_md5=sha_to_md5)
            if realm_res.get("ok"):
                for bm_md5, bm_meta in (realm_res.get("beatmap_meta") or {}).items():
                    if bm_md5 not in by_md5:
                        by_md5[bm_md5] = bm_meta
                    else:
                        # Backfill any missing title/artist/version/beatmap_id
                        cur_m = by_md5[bm_md5]
                        for k in ("title", "artist", "version", "creator", "beatmap_id"):
                            if not cur_m.get(k) and bm_meta.get(k):
                                cur_m[k] = bm_meta[k]
                raw_scores.extend(realm_res.get("scores") or [])
                db_info["realm_scores"] = int(realm_res.get("total_scores") or 0)
                db_info["realm_legacy_count"] = int(realm_res.get("legacy_count") or 0)
                db_info["realm_native_count"] = int(realm_res.get("native_count") or 0)
            elif realm_res.get("error"):
                db_info["realm_error"] = str(realm_res["error"])

        if on_progress:
            on_progress("dedup", "正在去重并匹配本地谱面…", osr_total_files, max(1, osr_total_files), 95)

        # Deduplicate scores across scores.db + Data/r/*.osr + Replays/*.osr + client.realm
        # Preserve osr_path, rate_override, and non-empty player_name when merging duplicates.
        # Also match by normalized osr_path so a client.realm row whose deleted BeatmapInfo
        # left beatmap_md5 empty merges cleanly with its physical .osr file (zero duplicates!).
        dedup: dict[str, dict[str, Any]] = {}
        by_osr_path: dict[str, str] = {}
        for rec in raw_scores:
            norm_osr = os.path.normcase(os.path.abspath(str(rec["osr_path"]))) if rec.get("osr_path") else ""
            fp = _score_fingerprint(rec)
            # If this exact physical .osr file was already seen under a richer/different fingerprint
            # (e.g. realm row with empty beatmap_md5 vs .osr header with real MD5), merge into it.
            target_fp = fp if fp in dedup else (by_osr_path.get(norm_osr) if norm_osr else None)
            if target_fp is None:
                rec["fingerprint"] = fp
                dedup[fp] = rec
                if norm_osr:
                    by_osr_path[norm_osr] = fp
            else:
                existing = dedup[target_fp]
                if rec.get("osr_path") and not existing.get("osr_path"):
                    existing["osr_path"] = rec["osr_path"]
                    by_osr_path[norm_osr] = target_fp
                if rec.get("rate_override") is not None and existing.get("rate_override") is None:
                    existing["rate_override"] = rec["rate_override"]
                if not existing.get("player_name") and rec.get("player_name"):
                    existing["player_name"] = rec["player_name"]
                if not existing.get("beatmap_md5") and rec.get("beatmap_md5"):
                    # Upgrade key to the real MD5 fingerprint so it matches future scans & DB rows
                    new_fp = _score_fingerprint(
                        {**existing, "beatmap_md5": rec["beatmap_md5"]}
                    )
                    existing["beatmap_md5"] = rec["beatmap_md5"]
                    if new_fp != target_fp and new_fp not in dedup:
                        dedup.pop(target_fp, None)
                        existing["fingerprint"] = new_fp
                        dedup[new_fp] = existing
                        if norm_osr:
                            by_osr_path[norm_osr] = new_fp

        scores = sorted(dedup.values(), key=lambda x: x["played_at"])
        self._last_scan_cache = (osu_dir, time.time(), db_info, scores, osr_total_files)
        return db_info, scores, osr_total_files

    def start_scan(self, osu_dir: str = "") -> dict[str, Any]:
        settings = self.db.get_settings()
        target_dir = osu_dir.strip() or detect_osu_dir(settings.get("custom_songs_dir", ""))
        if not target_dir or not os.path.isdir(target_dir):
            err = {
                "ok": False,
                "error": "未找到有效的 osu! 安装目录，请点击「浏览目录」选择（如 G:\\osu!）",
                "osu_dir": target_dir,
            }
            with self._lock:
                self._scan_status = {
                    "running": False,
                    "phase": "error",
                    "step_text": err["error"],
                    "done": 0,
                    "total": 0,
                    "pct": 0,
                    "osu_dir": target_dir,
                    "result": err,
                    "error": err["error"],
                }
            return {"ok": False, "osu_dir": target_dir, "scan": self.get_scan_status()}

        with self._lock:
            if self._scan_status["running"]:
                return {"ok": True, "osu_dir": self._scan_status["osu_dir"], "scan": dict(self._scan_status)}
            self._scan_status = {
                "running": True,
                "phase": "starting",
                "step_text": f"已定位目录 {target_dir}，准备扫描…",
                "done": 0,
                "total": 100,
                "pct": 4,
                "osu_dir": target_dir,
                "result": None,
                "error": "",
            }

        def _worker() -> None:
            def _cb(phase: str, text: str, done: int, total: int, pct: int) -> None:
                with self._lock:
                    self._scan_status["phase"] = phase
                    self._scan_status["step_text"] = text
                    self._scan_status["done"] = done
                    self._scan_status["total"] = total
                    self._scan_status["pct"] = pct

            try:
                res = self.scan(target_dir, on_progress=_cb)
                with self._lock:
                    self._scan_status["running"] = False
                    self._scan_status["phase"] = "done" if res.get("ok") else "error"
                    self._scan_status["pct"] = 100 if res.get("ok") else 0
                    self._scan_status["step_text"] = "扫描完成" if res.get("ok") else str(res.get("error") or "扫描失败")
                    self._scan_status["result"] = res
                    self._scan_status["error"] = "" if res.get("ok") else str(res.get("error") or "")
            except Exception as exc:
                with self._lock:
                    self._scan_status["running"] = False
                    self._scan_status["phase"] = "error"
                    self._scan_status["error"] = str(exc)
                    self._scan_status["step_text"] = f"扫描出错: {exc}"

        self._scan_thread = threading.Thread(target=_worker, daemon=True, name="osu-history-scanner")
        self._scan_thread.start()
        return {"ok": True, "osu_dir": target_dir, "scan": self.get_scan_status()}

    def _get_lazer_osu_md5_map(self) -> dict[str, str]:
        """Lazy-load md5 -> file_path fallback map from cached osu!lazer files index."""
        if not os.path.isfile(self.lazer_index_path):
            return {}
        try:
            mtime = os.path.getmtime(self.lazer_index_path)
            if self._lazer_md5_cache is not None and self._lazer_md5_cache[0] == mtime:
                return self._lazer_md5_cache[1]
            with open(self.lazer_index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            out: dict[str, str] = {}
            osu_entries = data.get("osu") if isinstance(data, dict) else None
            if isinstance(osu_entries, dict):
                for entry in osu_entries.values():
                    if not isinstance(entry, dict):
                        continue
                    m = str(entry.get("md5") or "").strip().lower()
                    dp = str(entry.get("direct_path") or "").strip()
                    if m and dp and m not in out:
                        out[m] = dp
            self._lazer_md5_cache = (mtime, out)
            return out
        except Exception:
            return {}

    def _resolve_local_osu_path(self, osu_dir: str, md5: str, meta: dict[str, Any] | None) -> str | None:
        if meta and meta.get("direct_path") and os.path.isfile(str(meta["direct_path"])):
            return str(meta["direct_path"])
        if meta and meta.get("folder_name") and meta.get("osu_file"):
            cand = os.path.join(osu_dir, "Songs", meta["folder_name"], meta["osu_file"])
            if os.path.isfile(cand):
                return cand
        cached = os.path.join(self.cache_dir, f"{md5}.osu")
        if os.path.isfile(cached):
            return cached
        lazer_path = self._get_lazer_osu_md5_map().get(md5)
        if lazer_path and os.path.isfile(lazer_path):
            return lazer_path
        return None

    def scan(self, osu_dir: str = "", on_progress: Any = None) -> dict[str, Any]:
        settings = self.db.get_settings()
        target_dir = osu_dir.strip() or detect_osu_dir(settings.get("custom_songs_dir", ""))
        if not target_dir or not os.path.isdir(target_dir):
            return {
                "ok": False,
                "error": "未找到有效的 osu! 安装目录，请手动填写路径（如 G:\\osu!）",
                "osu_dir": target_dir,
            }

        t0 = time.perf_counter()
        db_info, scores, osr_total_files = self._collect_local_scores(target_dir, on_progress=on_progress)
        by_md5: dict[str, dict[str, Any]] = db_info.get("by_md5") or {}

        is_lazer_dir = os.path.isfile(os.path.join(target_dir, "client.realm")) or (
            os.path.isdir(os.path.join(target_dir, "files")) and not os.path.isfile(os.path.join(target_dir, "osu!.db"))
        )
        detected_player = db_info.get("player_name") or _detect_cfg_username(target_dir)
        player_counts: dict[str, int] = {}
        for s in scores:
            p = _normalize_player_name(s.get("player_name"))
            player_counts[p] = player_counts.get(p, 0) + 1

        players = [
            {"name": k, "count": v}
            for k, v in sorted(player_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
        ]
        # In osu!lazer (when game.ini Username is blank / logged out), do NOT mislabel
        # whichever player has the most replays as the local account owner.
        if not detected_player and not is_lazer_dir and players:
            detected_player = players[0]["name"]

        # Count matched vs missing maps for detected player (and overall)
        matched_local = 0
        missing_local = 0
        uniq_pairs: set[tuple[str, float]] = set()
        uniq_missing_md5s: set[str] = set()
        for s in scores:
            md5 = s["beatmap_md5"]
            meta = by_md5.get(md5)
            path = self._resolve_local_osu_path(target_dir, md5, meta)
            if path:
                matched_local += 1
                _, rate, _, _ = format_mods_bitmask(s["mods"])
                if s.get("rate_override") is not None:
                    rate = float(s["rate_override"])
                uniq_pairs.add((md5, rate))
            else:
                missing_local += 1
                if md5:
                    uniq_missing_md5s.add(md5)

        missing_in_db = self.db.count_missing_map_plays()
        cached_only_in_db = self.db.count_cached_only_plays()
        total_recomputable_in_db = self.db.count_recomputable_plays()

        return {
            "ok": True,
            "osu_dir": target_dir,
            "is_lazer_dir": is_lazer_dir,
            "lazer_osz_dir": self.lazer_osz_dir,
            "osu_db_found": os.path.isfile(os.path.join(target_dir, "osu!.db")),
            "osu_db_maps": len(by_md5),
            "osu_db_error": str(db_info.get("last_error") or ""),
            "scores_db_found": os.path.isfile(os.path.join(target_dir, "scores.db")),
            "scores_db_error": str(db_info.get("scores_db_error") or ""),
            "realm_error": str(db_info.get("realm_error") or ""),
            "realm_scores": int(db_info.get("realm_scores") or 0),
            "realm_legacy_count": int(db_info.get("realm_legacy_count") or 0),
            "realm_native_count": int(db_info.get("realm_native_count") or 0),
            "osr_total_files": osr_total_files,
            "mania_scores_total": len(scores),
            "detected_player": detected_player,
            "players": players,
            "matched_local": matched_local,
            "missing_local": missing_local,
            "unique_missing_maps": len(uniq_missing_md5s),
            "unique_maps_to_analyze": len(uniq_pairs),
            "existing_missing_in_db": missing_in_db,
            "existing_cached_only_in_db": cached_only_in_db,
            "existing_total_in_db": total_recomputable_in_db,
            "scan_ms": int((time.perf_counter() - t0) * 1000),
        }

    def start_import(
        self,
        *,
        osu_dir: str = "",
        player_filter: str = "",
        exclude_players: list[str] | None = None,
        fetch_missing_online: bool = False,
        missing_download_mode: str = "",
        reanalyze_missing_only: bool = False,
        upgrade_cached_to_osz_only: bool = False,
        recompute_all_existing: bool = False,
        client_target: str = "stable",
    ) -> dict[str, Any]:
        mode = (missing_download_mode or "").strip().lower()
        if mode not in ("none", "osu_only", "full_osz"):
            mode = "osu_only" if fetch_missing_online else "none"
        target_client = "lazer" if str(client_target or "").lower() == "lazer" else "stable"
        with self._lock:
            if self._status["running"]:
                return {"ok": False, "error": "已有导入任务正在进行中", "status": dict(self._status)}
            self._cancel.clear()
            self._status = {
                "running": True,
                "cancelling": False,
                "phase": "scanning",
                "total": 0,
                "done": 0,
                "imported": 0,
                "skipped_existing": 0,
                "missing_maps": 0,
                "fetched_online": 0,
                "downloaded_osz": 0,
                "downloaded_bytes": 0,
                "estimated_total_bytes": 0,
                "current_dl": {
                    "active": False,
                    "mirror": "",
                    "song": "",
                    "bytes": 0,
                    "total_bytes": 0,
                    "pct": 0,
                },
                "reanalyzed": 0,
                "failed": 0,
                "current_song": "正在读取 osu!.db / scores.db / .osr …",
                "last_error": "",
                "started_at": int(time.time()),
                "finished_at": 0,
            }

        self._thread = threading.Thread(
            target=self._run_worker,
            kwargs={
                "osu_dir": osu_dir,
                "player_filter": player_filter.strip(),
                "exclude_players": list(exclude_players or []),
                "download_mode": mode,
                "reanalyze_missing_only": bool(reanalyze_missing_only),
                "upgrade_cached_to_osz_only": bool(upgrade_cached_to_osz_only),
                "recompute_all_existing": bool(recompute_all_existing),
                "client_target": target_client,
            },
            daemon=True,
            name="osu-history-importer",
        )
        self._thread.start()
        return {"ok": True, "status": self.get_status()}

    def _run_worker(
        self,
        *,
        osu_dir: str,
        player_filter: str,
        exclude_players: list[str],
        download_mode: str,
        reanalyze_missing_only: bool,
        upgrade_cached_to_osz_only: bool,
        recompute_all_existing: bool,
        client_target: str,
    ) -> None:
        try:
            settings = self.db.get_settings()
            target_dir = osu_dir.strip() or detect_osu_dir(settings.get("custom_songs_dir", ""))
            if client_target != "lazer" and (not target_dir or not os.path.isdir(target_dir)):
                raise RuntimeError("未找到有效的 osu! 目录")

            lazer_out = self.lazer_osz_dir if client_target == "lazer" else ""

            if recompute_all_existing:
                self._run_recompute_all_existing(target_dir, settings)
                return

            if upgrade_cached_to_osz_only:
                self._run_upgrade_cached_to_osz(target_dir, lazer_out)
                return

            if reanalyze_missing_only:
                self._run_reanalyze_missing(target_dir, settings, download_mode, lazer_out)
                return

            if (
                self._last_scan_cache is not None
                and self._last_scan_cache[0] == target_dir
                and (time.time() - self._last_scan_cache[1]) < 600
            ):
                _, _, db_info, scores_cached, _ = self._last_scan_cache
                scores = list(scores_cached)
            else:
                db_info, scores, _ = self._collect_local_scores(target_dir)
            by_md5: dict[str, dict[str, Any]] = db_info.get("by_md5") or {}

            if player_filter and player_filter != "__ALL__":
                pf_low = _normalize_player_name(player_filter).lower()
                scores = [
                    s
                    for s in scores
                    if _normalize_player_name(s.get("player_name")).lower() == pf_low
                ]
            elif exclude_players:
                excl_set = {
                    _normalize_player_name(p).lower()
                    for p in exclude_players
                    if p is not None and str(p).strip()
                }
                if excl_set:
                    scores = [
                        s
                        for s in scores
                        if _normalize_player_name(s.get("player_name")).lower() not in excl_set
                    ]

            with self._lock:
                self._status["phase"] = "importing"
                self._status["total"] = len(scores)

            client_tag = "lazer-import" if (client_target == "lazer" or (
                os.path.isdir(os.path.join(target_dir, "files")) and not os.path.isfile(os.path.join(target_dir, "osu!.db"))
            )) else "stable-import"
            algo = settings.get("estimator_algorithm", "Mixed")
            existing_fps = self.db.get_all_fingerprints()
            missing_fp_to_id = self.db.get_missing_map_fingerprints()
            touched_dates: dict[str, int] = {}
            failed_sets: set[int] = set()
            downloaded_md5_paths: dict[str, str] = {}

            # Estimate unique missing beatmaps to download for initial disk-space estimate
            pending_missing_md5s: set[str] = set()
            if download_mode in ("full_osz", "osu_only"):
                for s in scores:
                    if s["fingerprint"] in existing_fps and s["fingerprint"] not in missing_fp_to_id:
                        continue
                    m = s["beatmap_md5"]
                    if not self._resolve_local_osu_path(target_dir, m, by_md5.get(m)):
                        pending_missing_md5s.add(m)
            avg_per_map = (4_600_000 if download_mode == "full_osz" else 35_000)
            with self._lock:
                self._status["estimated_total_bytes"] = len(pending_missing_md5s) * avg_per_map

            def _on_dl_progress(active: bool, mirror: str, song: str, b_dl: int, b_tot: int) -> None:
                pct = int((b_dl / b_tot) * 100) if (active and b_tot > 0) else 0
                with self._lock:
                    self._status["current_dl"] = {
                        "active": active,
                        "mirror": mirror,
                        "song": song,
                        "bytes": b_dl,
                        "total_bytes": b_tot,
                        "pct": min(100, pct),
                    }

            for idx, rec in enumerate(scores):
                if self._cancel.is_set():
                    break

                fp = rec["fingerprint"]
                existing_missing_id = missing_fp_to_id.get(fp)
                if fp in existing_fps and existing_missing_id is None:
                    with self._lock:
                        self._status["done"] = idx + 1
                        self._status["skipped_existing"] += 1
                    continue

                md5 = rec["beatmap_md5"]
                meta = by_md5.get(md5)
                mods_str, rate, is_v2, od_flag = format_mods_bitmask(rec["mods"])
                if rec.get("rate_override") is not None:
                    rate = float(rec["rate_override"])
                title = (meta or {}).get("title") or f"未知谱面 ({(md5 or rec.get('beatmap_sha256') or 'unknown')[:8]})"
                artist = (meta or {}).get("artist") or ""
                version = (meta or {}).get("version") or "Unknown"
                creator = (meta or {}).get("creator") or ""
                keys = int((meta or {}).get("keys") or 4)
                beatmap_id = int((meta or {}).get("beatmap_id") or 0)
                set_id = int((meta or {}).get("set_id") or 0)

                with self._lock:
                    self._status["current_song"] = f"{title} [{version}] ({rate:.2f}x)"

                osu_path = downloaded_md5_paths.get(md5) or self._resolve_local_osu_path(target_dir, md5, meta)
                if not osu_path and download_mode == "full_osz":
                    with self._lock:
                        self._status["current_song"] = f"正在下载完整 .osz: {title}…"
                    matched_path, is_new_dl, written_b = _download_full_osz_to_songs(
                        osu_dir=target_dir,
                        md5=md5,
                        beatmap_id=beatmap_id,
                        set_id=set_id,
                        artist=artist,
                        title=title,
                        failed_sets=failed_sets,
                        on_dl_progress=_on_dl_progress,
                        lazer_osz_dir=lazer_out,
                        cache_dir=self.cache_dir,
                        cancel_event=self._cancel,
                    )
                    pending_missing_md5s.discard(md5)
                    if matched_path:
                        osu_path = matched_path
                        downloaded_md5_paths[md5] = matched_path
                        with self._lock:
                            self._status["fetched_online"] += 1
                            if is_new_dl:
                                self._status["downloaded_osz"] += 1
                                self._status["downloaded_bytes"] += written_b
                            dl_cnt = max(1, int(self._status["downloaded_osz"]))
                            cur_avg = (
                                int(self._status["downloaded_bytes"] / dl_cnt)
                                if self._status["downloaded_bytes"] > 0
                                else avg_per_map
                            )
                            self._status["estimated_total_bytes"] = (
                                int(self._status["downloaded_bytes"]) + len(pending_missing_md5s) * cur_avg
                            )
                elif not osu_path and download_mode == "osu_only":
                    fetched = _download_osu_file(md5, beatmap_id, self.cache_dir, cancel_event=self._cancel)
                    pending_missing_md5s.discard(md5)
                    if fetched:
                        osu_path = fetched
                        downloaded_md5_paths[md5] = fetched
                        f_sz = os.path.getsize(fetched) if os.path.isfile(fetched) else 0
                        with self._lock:
                            self._status["fetched_online"] += 1
                            self._status["downloaded_bytes"] += f_sz
                            self._status["estimated_total_bytes"] = (
                                int(self._status["downloaded_bytes"]) + len(pending_missing_md5s) * avg_per_map
                            )

                played_at = rec["played_at"]
                date_key = datetime.datetime.fromtimestamp(played_at).strftime("%Y-%m-%d")
                acc_info = compute_accuracies(
                    {
                        "geki": rec["geki"],
                        "n300": rec["n300"],
                        "katu": rec["katu"],
                        "n100": rec["n100"],
                        "n50": rec["n50"],
                        "miss": rec["miss"],
                    }
                )

                if osu_path:
                    if not meta or title.startswith("未知谱面") or version == "Unknown":
                        osu_meta = _parse_osu_metadata(osu_path)
                        if osu_meta["title"]:
                            title = osu_meta["title"]
                        if osu_meta["artist"] and not artist:
                            artist = osu_meta["artist"]
                        if osu_meta["version"]:
                            version = osu_meta["version"]
                        if osu_meta["creator"] and not creator:
                            creator = osu_meta["creator"]
                        if osu_meta["beatmap_id"] and not beatmap_id:
                            beatmap_id = osu_meta["beatmap_id"]
                        if osu_meta["set_id"] and not set_id:
                            set_id = osu_meta["set_id"]
                    try:
                        analysis = self.tracker.analyze_sync(
                            osu_path=osu_path,
                            md5=md5,
                            rate=rate,
                            od_flag=od_flag,
                            cvt_flag=None,
                            classic_mod=not is_v2,
                            with_graph=False,
                        )
                    except Exception as exc:
                        analysis = None
                        with self._lock:
                            self._status["failed"] += 1
                            self._status["last_error"] = f"{title} [{version}]: {exc}"
                else:
                    analysis = None

                if analysis:
                    cur = analysis["current"]
                    base = analysis["base"]
                    skillset = analysis["skillset"]
                    hits_dict = {
                        "geki": rec["geki"],
                        "n300": rec["n300"],
                        "katu": rec["katu"],
                        "n100": rec["n100"],
                        "n50": rec["n50"],
                        "miss": rec["miss"],
                    }
                    k_cnt = int(analysis.get("columnCount") or keys)
                    od_info = compute_od_normalized_acc(
                        skillset=skillset,
                        keys=k_cnt,
                        hits=hits_dict,
                        base_od=analysis.get("od") if analysis.get("od") is not None else (meta or {}).get("od"),
                        od_flag=od_flag,
                        rate=rate,
                        mods=int(rec.get("mods") or 0),
                        osr_path=str(rec.get("osr_path") or ""),
                        osu_path=osu_path or "",
                        rules=settings,
                    )
                    rating = evaluate_play_achievement(
                        skillset=skillset,
                        analysis=analysis,
                        hits=hits_dict,
                        is_score_v2=is_v2,
                        rules=settings,
                        od_override=od_info,
                    )
                    rc_sec = evaluate_ln_rc_secondary(analysis=analysis, hits=hits_dict, rules=settings) or {}
                    bg_path = extract_bg_path_from_osu(osu_path) if osu_path else ""
                    play_row = {
                        "played_at": played_at,
                        "date_key": date_key,
                        "client": client_tag,
                        "fingerprint": fp,
                        "beatmap_md5": md5,
                        "beatmap_path": osu_path,
                        "bg_path": bg_path,
                        "beatmap_id": beatmap_id,
                        "set_id": set_id,
                        "title": title,
                        "artist": artist,
                        "version": version,
                        "mapper": creator,
                        "keys": k_cnt,
                        "skillset": skillset,
                        "sub_category": analysis.get("subCategory", ""),
                        "mode_tag": analysis.get("modeTag", "RC"),
                        "rate": rate,
                        "mods_str": mods_str,
                        "is_score_v2": 1 if is_v2 else 0,
                        "score_algo": rating["score_algo"],
                        "base_star": float(base.get("star") or 0.0),
                        "base_diff": str(base.get("estDiff") or ""),
                        "base_badge": str(base.get("badge") or ""),
                        "base_numeric": (base.get("primary") or {}).get("numeric"),
                        "rate_star": float(cur.get("star") or 0.0),
                        "rate_diff": str(cur.get("estDiff") or ""),
                        "rate_badge": str(cur.get("badge") or ""),
                        "rate_numeric": (cur.get("primary") or {}).get("numeric"),
                        "acc_v1": acc_info["acc_v1"],
                        "acc_v2": acc_info["acc_v2"],
                        "effective_acc": rating["effective_acc"],
                        "target_acc": rating["target_acc"],
                        "status": rating["status"],
                        "status_zh": rating["status_zh"],
                        "achieved_numeric": rating["achieved_numeric"],
                        "achieved_symbol": rating["achieved_symbol"],
                        "achieved_tier": rating["achieved_tier"],
                        "achieved_badge": rating["achieved_badge"],
                        "achieved_full_badge": rating["achieved_full_badge"],
                        "geki": rec["geki"],
                        "n300": rec["n300"],
                        "katu": rec["katu"],
                        "n100": rec["n100"],
                        "n50": rec["n50"],
                        "miss": rec["miss"],
                        "max_combo": rec["max_combo"],
                        "score": rec["score"],
                        "duration_sec": int((meta or {}).get("drain_time") or 0),
                        "od_map": (od_info or {}).get("od_map"),
                        "od_target": (od_info or {}).get("od_target"),
                        "od_acc": (od_info or {}).get("od_acc"),
                        "od_source": (od_info or {}).get("od_source") or "",
                        **rc_sec,
                    }
                    if existing_missing_id is not None:
                        upd_fields = {
                            k: v
                            for k, v in play_row.items()
                            if k not in ("played_at", "date_key", "client", "fingerprint")
                        }
                        if self.db.update_play_analysis(existing_missing_id, upd_fields):
                            missing_fp_to_id.pop(fp, None)
                            touched_dates[date_key] = touched_dates.get(date_key, 0) + 1
                            with self._lock:
                                self._status["reanalyzed"] += 1
                        else:
                            with self._lock:
                                self._status["skipped_existing"] += 1
                    else:
                        inserted_id = self.db.insert_play(play_row)
                        if inserted_id:
                            existing_fps.add(fp)
                            touched_dates[date_key] = touched_dates.get(date_key, 0) + 1
                            with self._lock:
                                self._status["imported"] += 1
                        else:
                            with self._lock:
                                self._status["skipped_existing"] += 1
                else:
                    if existing_missing_id is not None:
                        with self._lock:
                            self._status["skipped_existing"] += 1
                            self._status["done"] = idx + 1
                        continue
                    # L3 offline fallback: record into daily history & PC without polluting peaks
                    play_row = {
                        "played_at": played_at,
                        "date_key": date_key,
                        "client": client_tag,
                        "fingerprint": fp,
                        "beatmap_md5": md5,
                        "beatmap_path": "",
                        "bg_path": "",
                        "beatmap_id": beatmap_id,
                        "set_id": set_id,
                        "title": title,
                        "artist": artist,
                        "version": version,
                        "mapper": creator,
                        "keys": keys,
                        "skillset": "stream",
                        "sub_category": "MissingMap",
                        "mode_tag": "RC",
                        "rate": rate,
                        "mods_str": mods_str,
                        "is_score_v2": 1 if is_v2 else 0,
                        "score_algo": "ScoreV2" if is_v2 else "ScoreV1",
                        "base_star": 0.0,
                        "base_diff": "谱面缺失",
                        "base_badge": "",
                        "base_numeric": None,
                        "rate_star": 0.0,
                        "rate_diff": "谱面缺失",
                        "rate_badge": "谱面缺失",
                        "rate_numeric": None,
                        "acc_v1": acc_info["acc_v1"],
                        "acc_v2": acc_info["acc_v2"],
                        "effective_acc": acc_info["acc_v2"] if is_v2 else acc_info["acc_v1"],
                        "target_acc": 97.0 if is_v2 else 96.0,
                        "status": "missing_map",
                        "status_zh": "谱面缺失·未定级",
                        "achieved_numeric": None,
                        "achieved_symbol": None,
                        "achieved_tier": None,
                        "achieved_badge": None,
                        "achieved_full_badge": None,
                        "geki": rec["geki"],
                        "n300": rec["n300"],
                        "katu": rec["katu"],
                        "n100": rec["n100"],
                        "n50": rec["n50"],
                        "miss": rec["miss"],
                        "max_combo": rec["max_combo"],
                        "score": rec["score"],
                        "duration_sec": int((meta or {}).get("drain_time") or 0),
                    }
                    inserted_id = self.db.insert_play(play_row)
                    if inserted_id:
                        existing_fps.add(fp)
                        touched_dates[date_key] = touched_dates.get(date_key, 0) + 1
                        with self._lock:
                            self._status["imported"] += 1
                            self._status["missing_maps"] += 1
                    else:
                        with self._lock:
                            self._status["skipped_existing"] += 1

                with self._lock:
                    self._status["done"] = idx + 1

            # Sync daily_stats play_count / completed_count for historical dates
            for d_key, cnt in touched_dates.items():
                self.db.ensure_daily_counts_at_least(d_key, cnt)
            if touched_dates:
                self.tracker.bump_seq()

            with self._lock:
                self._status["phase"] = "cancelled" if self._cancel.is_set() else "done"
                self._status["current_song"] = ""
        except Exception as e:
            with self._lock:
                self._status["phase"] = "error"
                self._status["last_error"] = str(e)
        finally:
            with self._lock:
                self._status["running"] = False
                self._status["finished_at"] = int(time.time())

    def _run_upgrade_cached_to_osz(self, osu_dir: str, lazer_osz_dir: str = "") -> None:
        """Upgrade previously osu_only-cached plays to full .osz (audio + BG + .osu) in Songs/ (or Lazer folder)."""
        rows = self.db.get_cached_only_plays()
        # Group by md5 so each unique beatmap/set is downloaded only once
        by_md5_rows: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            m = str(r.get("beatmap_md5") or "").strip().lower()
            if m:
                by_md5_rows.setdefault(m, []).append(r)

        unique_items = list(by_md5_rows.items())
        avg_per_map = 4_600_000
        with self._lock:
            self._status["phase"] = "upgrading_osz"
            self._status["total"] = len(unique_items)
            self._status["estimated_total_bytes"] = len(unique_items) * avg_per_map

        def _on_dl_progress(active: bool, mirror: str, song: str, b_dl: int, b_tot: int) -> None:
            pct = int((b_dl / b_tot) * 100) if (active and b_tot > 0) else 0
            with self._lock:
                self._status["current_dl"] = {
                    "active": active,
                    "mirror": mirror,
                    "song": song,
                    "bytes": b_dl,
                    "total_bytes": b_tot,
                    "pct": min(100, pct),
                }

        failed_sets: set[int] = set()
        updated_any = False
        for idx, (md5, grp) in enumerate(unique_items):
            if self._cancel.is_set():
                break
            sample = grp[0]
            title = str(sample.get("title") or md5[:8])
            artist = str(sample.get("artist") or "")
            bid = int(sample.get("beatmap_id") or 0)
            sid = int(sample.get("set_id") or 0)
            with self._lock:
                self._status["current_song"] = f"补下完整 .osz: {title}"

            matched_path, is_new_dl, written_b = _download_full_osz_to_songs(
                osu_dir=osu_dir,
                md5=md5,
                beatmap_id=bid,
                set_id=sid,
                artist=artist,
                title=title,
                failed_sets=failed_sets,
                on_dl_progress=_on_dl_progress,
                lazer_osz_dir=lazer_osz_dir,
                cache_dir=self.cache_dir,
                cancel_event=self._cancel,
            )
            if matched_path:
                om = _parse_osu_metadata(matched_path)
                for r in grp:
                    upd: dict[str, Any] = {}
                    if not lazer_osz_dir:
                        upd["beatmap_path"] = matched_path
                    if om["title"] and (not r.get("title") or str(r.get("title")).startswith("未知谱面")):
                        upd["title"] = om["title"]
                    if om["artist"] and not r.get("artist"):
                        upd["artist"] = om["artist"]
                    if om["version"] and (not r.get("version") or r.get("version") == "Unknown"):
                        upd["version"] = om["version"]
                    if om["set_id"] and not r.get("set_id"):
                        upd["set_id"] = om["set_id"]
                    if upd:
                        self.db.update_play_analysis(int(r["id"]), upd)
                updated_any = True
                with self._lock:
                    self._status["reanalyzed"] += len(grp)
                    if is_new_dl:
                        self._status["downloaded_osz"] += 1
                        self._status["downloaded_bytes"] += written_b
                    dl_cnt = max(1, int(self._status["downloaded_osz"]))
                    cur_avg = (
                        int(self._status["downloaded_bytes"] / dl_cnt)
                        if self._status["downloaded_bytes"] > 0
                        else avg_per_map
                    )
                    rem = max(0, len(unique_items) - (idx + 1))
                    self._status["estimated_total_bytes"] = int(self._status["downloaded_bytes"]) + rem * cur_avg
            else:
                with self._lock:
                    self._status["failed"] += 1

            with self._lock:
                self._status["done"] = idx + 1

        if updated_any:
            self.tracker.bump_seq()

        with self._lock:
            self._status["phase"] = "cancelled" if self._cancel.is_set() else "done"
            self._status["current_song"] = ""
            self._status["running"] = False
            self._status["finished_at"] = int(time.time())

    def _run_reanalyze_missing(
        self,
        osu_dir: str,
        settings: dict[str, Any],
        download_mode: str,
        lazer_osz_dir: str = "",
    ) -> None:
        osu_db_path = os.path.join(osu_dir, "osu!.db")
        by_md5: dict[str, dict[str, Any]] = {}
        if os.path.isfile(osu_db_path):
            by_md5 = parse_osu_db(osu_db_path).get("by_md5") or {}

        rows = self.db.get_missing_map_plays()
        with self._lock:
            self._status["phase"] = "reanalyzing"
            self._status["total"] = len(rows)

        updated_any = False
        failed_sets: set[int] = set()
        downloaded_md5_paths: dict[str, str] = {}
        pending_md5s = {str(r.get("beatmap_md5") or "").strip().lower() for r in rows if r.get("beatmap_md5")}
        avg_per_map = (4_600_000 if download_mode == "full_osz" else (35_000 if download_mode == "osu_only" else 0))
        with self._lock:
            self._status["estimated_total_bytes"] = len(pending_md5s) * avg_per_map

        def _on_dl_progress(active: bool, mirror: str, song: str, b_dl: int, b_tot: int) -> None:
            pct = int((b_dl / b_tot) * 100) if (active and b_tot > 0) else 0
            with self._lock:
                self._status["current_dl"] = {
                    "active": active,
                    "mirror": mirror,
                    "song": song,
                    "bytes": b_dl,
                    "total_bytes": b_tot,
                    "pct": min(100, pct),
                }

        for idx, row in enumerate(rows):
            if self._cancel.is_set():
                break
            md5 = (row.get("beatmap_md5") or "").strip().lower()
            meta = by_md5.get(md5)
            bid = int(row.get("beatmap_id") or (meta or {}).get("beatmap_id") or 0)
            sid = int(row.get("set_id") or (meta or {}).get("set_id") or 0)
            artist = str(row.get("artist") or (meta or {}).get("artist") or "")
            title = str(row.get("title") or (meta or {}).get("title") or md5[:8])
            with self._lock:
                self._status["current_song"] = f"{title} [{row.get('version', '')}]"

            osu_path = downloaded_md5_paths.get(md5) or self._resolve_local_osu_path(osu_dir, md5, meta)
            if not osu_path and download_mode == "full_osz":
                with self._lock:
                    self._status["current_song"] = f"正在下载完整 .osz 到 Songs: {title}…"
                matched_path, is_new_dl, written_b = _download_full_osz_to_songs(
                    osu_dir=osu_dir,
                    md5=md5,
                    beatmap_id=bid,
                    set_id=sid,
                    artist=artist,
                    title=title,
                    failed_sets=failed_sets,
                    on_dl_progress=_on_dl_progress,
                    lazer_osz_dir=lazer_osz_dir,
                    cache_dir=self.cache_dir,
                    cancel_event=self._cancel,
                )
                pending_md5s.discard(md5)
                if matched_path:
                    osu_path = matched_path
                    downloaded_md5_paths[md5] = matched_path
                    with self._lock:
                        self._status["fetched_online"] += 1
                        if is_new_dl:
                            self._status["downloaded_osz"] += 1
                            self._status["downloaded_bytes"] += written_b
                        dl_cnt = max(1, int(self._status["downloaded_osz"]))
                        cur_avg = (
                            int(self._status["downloaded_bytes"] / dl_cnt)
                            if self._status["downloaded_bytes"] > 0
                            else avg_per_map
                        )
                        self._status["estimated_total_bytes"] = (
                            int(self._status["downloaded_bytes"]) + len(pending_md5s) * cur_avg
                        )
            elif not osu_path and download_mode == "osu_only":
                fetched = _download_osu_file(md5, bid, self.cache_dir, cancel_event=self._cancel)
                pending_md5s.discard(md5)
                if fetched:
                    osu_path = fetched
                    downloaded_md5_paths[md5] = fetched
                    f_sz = os.path.getsize(fetched) if os.path.isfile(fetched) else 0
                    with self._lock:
                        self._status["fetched_online"] += 1
                        self._status["downloaded_bytes"] += f_sz
                        self._status["estimated_total_bytes"] = (
                            int(self._status["downloaded_bytes"]) + len(pending_md5s) * avg_per_map
                        )

            if osu_path:
                osu_meta = _parse_osu_metadata(osu_path)
                mods_str = str(row.get("mods_str") or "NM")
                od_flag = "HR" if "HR" in mods_str else ("EZ" if "EZ" in mods_str else None)
                is_v2 = bool(row.get("is_score_v2"))
                rate = float(row.get("rate") or 1.0)
                try:
                    analysis = self.tracker.analyze_sync(
                        osu_path=osu_path,
                        md5=md5,
                        rate=rate,
                        od_flag=od_flag,
                        cvt_flag=None,
                        classic_mod=not is_v2,
                        with_graph=False,
                    )
                    cur = analysis["current"]
                    base = analysis["base"]
                    skillset = analysis["skillset"]
                    hits_dict = {
                        "geki": int(row.get("geki") or 0),
                        "n300": int(row.get("n300") or 0),
                        "katu": int(row.get("katu") or 0),
                        "n100": int(row.get("n100") or 0),
                        "n50": int(row.get("n50") or 0),
                        "miss": int(row.get("miss") or 0),
                    }
                    k_cnt = int(analysis.get("columnCount") or row.get("keys") or 4)
                    od_info = compute_od_normalized_acc(
                        skillset=skillset,
                        keys=k_cnt,
                        hits=hits_dict,
                        base_od=analysis.get("od") if analysis.get("od") is not None else (meta or {}).get("od"),
                        od_flag=od_flag,
                        rate=rate,
                        osu_path=osu_path,
                        rules=settings,
                    )
                    rating = evaluate_play_achievement(
                        skillset=skillset,
                        analysis=analysis,
                        hits=hits_dict,
                        is_score_v2=is_v2,
                        rules=settings,
                        od_override=od_info,
                    )
                    rc_sec = evaluate_ln_rc_secondary(analysis=analysis, hits=hits_dict, rules=settings) or {}
                    bg_path = extract_bg_path_from_osu(osu_path)
                    update_fields: dict[str, Any] = {
                        "beatmap_path": osu_path,
                        "bg_path": bg_path,
                        "keys": k_cnt,
                        "skillset": skillset,
                        "sub_category": analysis.get("subCategory", ""),
                        "mode_tag": analysis.get("modeTag", "RC"),
                        "score_algo": rating["score_algo"],
                        "base_star": float(base.get("star") or 0.0),
                        "base_diff": str(base.get("estDiff") or ""),
                        "base_badge": str(base.get("badge") or ""),
                        "base_numeric": (base.get("primary") or {}).get("numeric"),
                        "rate_star": float(cur.get("star") or 0.0),
                        "rate_diff": str(cur.get("estDiff") or ""),
                        "rate_badge": str(cur.get("badge") or ""),
                        "rate_numeric": (cur.get("primary") or {}).get("numeric"),
                        "effective_acc": rating["effective_acc"],
                        "target_acc": rating["target_acc"],
                        "status": rating["status"],
                        "status_zh": rating["status_zh"],
                        "achieved_numeric": rating["achieved_numeric"],
                        "achieved_symbol": rating["achieved_symbol"],
                        "achieved_tier": rating["achieved_tier"],
                        "achieved_badge": rating["achieved_badge"],
                        "achieved_full_badge": rating["achieved_full_badge"],
                        "od_map": (od_info or {}).get("od_map"),
                        "od_target": (od_info or {}).get("od_target"),
                        "od_acc": (od_info or {}).get("od_acc"),
                        "od_source": (od_info or {}).get("od_source") or "",
                        **rc_sec,
                    }
                    if osu_meta["title"] and (not row.get("title") or str(row.get("title")).startswith("未知谱面")):
                        update_fields["title"] = osu_meta["title"]
                    if osu_meta["artist"] and not row.get("artist"):
                        update_fields["artist"] = osu_meta["artist"]
                    if osu_meta["version"] and (not row.get("version") or row.get("version") == "Unknown"):
                        update_fields["version"] = osu_meta["version"]
                    if osu_meta["creator"] and not row.get("mapper"):
                        update_fields["mapper"] = osu_meta["creator"]
                    if osu_meta["beatmap_id"] and not row.get("beatmap_id"):
                        update_fields["beatmap_id"] = osu_meta["beatmap_id"]
                    if osu_meta["set_id"] and not row.get("set_id"):
                        update_fields["set_id"] = osu_meta["set_id"]
                    self.db.update_play_analysis(int(row["id"]), update_fields)
                    updated_any = True
                    with self._lock:
                        self._status["reanalyzed"] += 1
                except Exception:
                    with self._lock:
                        self._status["failed"] += 1
            else:
                with self._lock:
                    self._status["missing_maps"] += 1

            with self._lock:
                self._status["done"] = idx + 1

        if updated_any:
            self.tracker.bump_seq()

        with self._lock:
            self._status["phase"] = "cancelled" if self._cancel.is_set() else "done"
            self._status["current_song"] = ""
            self._status["running"] = False
            self._status["finished_at"] = int(time.time())

    def _run_recompute_all_existing(self, osu_dir: str, settings: dict[str, Any]) -> None:
        """Re-evaluate all existing non-missing plays with Vibro classification + OD replay recalculation."""
        with self._lock:
            self._status["phase"] = "recomputing_all"
            self._status["current_song"] = "正在索引本地 .osr 回放以进行 OD 重判…"

        by_md5: dict[str, dict[str, Any]] = {}
        fp_to_osr: dict[str, tuple[str, int]] = {}
        if osu_dir and os.path.isdir(osu_dir):
            if (
                self._last_scan_cache is not None
                and self._last_scan_cache[0] == osu_dir
                and (time.time() - self._last_scan_cache[1]) < 600
            ):
                _, _, db_info, scores_cached, _ = self._last_scan_cache
                by_md5 = db_info.get("by_md5") or {}
                for s in scores_cached:
                    if s.get("osr_path") and s.get("fingerprint"):
                        fp_to_osr[str(s["fingerprint"])] = (str(s["osr_path"]), int(s.get("mods") or 0))
            else:
                db_info, scores_fresh, _ = self._collect_local_scores(osu_dir)
                by_md5 = db_info.get("by_md5") or {}
                for s in scores_fresh:
                    if s.get("osr_path") and s.get("fingerprint"):
                        fp_to_osr[str(s["fingerprint"])] = (str(s["osr_path"]), int(s.get("mods") or 0))

        rows = self.db.get_recomputable_plays()
        with self._lock:
            self._status["total"] = len(rows)

        updated_any = False
        bg_cache: dict[str, str] = {}

        for idx, row in enumerate(rows):
            if self._cancel.is_set():
                break

            md5 = str(row.get("beatmap_md5") or "").strip().lower()
            meta = by_md5.get(md5)
            osu_path = str(row.get("beatmap_path") or "")
            if not osu_path or not os.path.isfile(osu_path):
                osu_path = self._resolve_local_osu_path(osu_dir, md5, meta) or ""

            title = str(row.get("title") or md5[:8])
            with self._lock:
                self._status["current_song"] = f"{title} [{row.get('version', '')}]"

            if not osu_path or not os.path.isfile(osu_path):
                with self._lock:
                    self._status["skipped_existing"] += 1
                    self._status["done"] = idx + 1
                continue

            mods_str = str(row.get("mods_str") or "NM")
            od_flag = "HR" if "HR" in mods_str else ("EZ" if "EZ" in mods_str else None)
            is_v2 = bool(row.get("is_score_v2"))
            rate = float(row.get("rate") or 1.0)
            fp = str(row.get("fingerprint") or "")
            osr_path, osr_mods = fp_to_osr.get(fp, ("", 0))

            try:
                analysis = self.tracker.analyze_sync(
                    osu_path=osu_path,
                    md5=md5,
                    rate=rate,
                    od_flag=od_flag,
                    cvt_flag=None,
                    classic_mod=not is_v2,
                    with_graph=False,
                )
                cur = analysis["current"]
                base = analysis["base"]
                skillset = analysis["skillset"]
                hits_dict = {
                    "geki": int(row.get("geki") or 0),
                    "n300": int(row.get("n300") or 0),
                    "katu": int(row.get("katu") or 0),
                    "n100": int(row.get("n100") or 0),
                    "n50": int(row.get("n50") or 0),
                    "miss": int(row.get("miss") or 0),
                }
                k_cnt = int(analysis.get("columnCount") or row.get("keys") or 4)
                od_info = compute_od_normalized_acc(
                    skillset=skillset,
                    keys=k_cnt,
                    hits=hits_dict,
                    base_od=analysis.get("od") if analysis.get("od") is not None else (meta or {}).get("od"),
                    od_flag=od_flag,
                    rate=rate,
                    mods=osr_mods,
                    osr_path=osr_path,
                    osu_path=osu_path,
                    rules=settings,
                )
                rating = evaluate_play_achievement(
                    skillset=skillset,
                    analysis=analysis,
                    hits=hits_dict,
                    is_score_v2=is_v2,
                    rules=settings,
                    od_override=od_info,
                )
                rc_sec = evaluate_ln_rc_secondary(analysis=analysis, hits=hits_dict, rules=settings) or {}
                bg_path = str(row.get("bg_path") or "")
                if not bg_path:
                    bg_path = bg_cache.get(osu_path) or ""
                    if osu_path not in bg_cache:
                        bg_path = extract_bg_path_from_osu(osu_path)
                        bg_cache[osu_path] = bg_path

                upd_fields: dict[str, Any] = {
                    "beatmap_path": osu_path,
                    "bg_path": bg_path,
                    "keys": k_cnt,
                    "skillset": skillset,
                    "sub_category": analysis.get("subCategory", ""),
                    "mode_tag": analysis.get("modeTag", "RC"),
                    "score_algo": rating["score_algo"],
                    "base_star": float(base.get("star") or 0.0),
                    "base_diff": str(base.get("estDiff") or ""),
                    "base_badge": str(base.get("badge") or ""),
                    "base_numeric": (base.get("primary") or {}).get("numeric"),
                    "rate_star": float(cur.get("star") or 0.0),
                    "rate_diff": str(cur.get("estDiff") or ""),
                    "rate_badge": str(cur.get("badge") or ""),
                    "rate_numeric": (cur.get("primary") or {}).get("numeric"),
                    "effective_acc": rating["effective_acc"],
                    "target_acc": rating["target_acc"],
                    "status": rating["status"],
                    "status_zh": rating["status_zh"],
                    "achieved_numeric": rating["achieved_numeric"],
                    "achieved_symbol": rating["achieved_symbol"],
                    "achieved_tier": rating["achieved_tier"],
                    "achieved_badge": rating["achieved_badge"],
                    "achieved_full_badge": rating["achieved_full_badge"],
                    "od_map": (od_info or {}).get("od_map"),
                    "od_target": (od_info or {}).get("od_target"),
                    "od_acc": (od_info or {}).get("od_acc"),
                    "od_source": (od_info or {}).get("od_source") or "",
                    "rc_skillset": str(rc_sec.get("rc_skillset") or ""),
                    "rc_rate_diff": str(rc_sec.get("rc_rate_diff") or ""),
                    "rc_rate_badge": str(rc_sec.get("rc_rate_badge") or ""),
                    "rc_rate_numeric": rc_sec.get("rc_rate_numeric"),
                    "rc_achieved_numeric": rc_sec.get("rc_achieved_numeric"),
                    "rc_achieved_symbol": rc_sec.get("rc_achieved_symbol"),
                    "rc_achieved_tier": rc_sec.get("rc_achieved_tier"),
                    "rc_achieved_badge": rc_sec.get("rc_achieved_badge"),
                    "rc_achieved_full_badge": rc_sec.get("rc_achieved_full_badge"),
                    "rc_status": str(rc_sec.get("rc_status") or ""),
                    "rc_status_zh": str(rc_sec.get("rc_status_zh") or ""),
                }
                self.db.update_play_analysis(int(row["id"]), upd_fields)
                updated_any = True
                with self._lock:
                    self._status["reanalyzed"] += 1
                if (idx + 1) % 250 == 0:
                    self.tracker.bump_seq()
            except Exception:
                with self._lock:
                    self._status["failed"] += 1

            with self._lock:
                self._status["done"] = idx + 1

        if updated_any:
            self.tracker.bump_seq()

        with self._lock:
            self._status["phase"] = "cancelled" if self._cancel.is_set() else "done"
            self._status["current_song"] = ""
            self._status["running"] = False
            self._status["finished_at"] = int(time.time())
