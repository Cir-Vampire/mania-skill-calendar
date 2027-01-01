"""Safe osu!stable local `scores.db` recovery from `Data/r/*.osr` replays.

When `scores.db` is cleared or corrupted while `Data/r/*.osr` is still intact,
osu!stable shows empty local leaderboards. This module:
  1. Verifies osu!stable is NOT currently running (so osu! won't overwrite `scores.db` on exit).
  2. Creates an automatic timestamped backup `scores.db.bak.<YYYYMMDD_HHMMSS>`.
  3. Merges ALL existing scores in `scores.db` with ALL valid `.osr` replay headers in `Data/r/`
     across all 4 osu! game modes (std/taiko/catch/mania), deduplicating cleanly.
  4. Atomically writes the rebuilt `scores.db` so all local leaderboards & replays reappear in-game!
"""

from __future__ import annotations

import datetime
import os
import struct
from typing import Any

from .osu_importer import _BinReader
from .osu_reader import find_osu_process


def _encode_uleb128(value: int) -> bytes:
    out = bytearray()
    v = max(0, int(value))
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _encode_osu_str(s: str) -> bytes:
    if not s:
        return b"\x00"
    raw = s.encode("utf-8")
    return b"\x0b" + _encode_uleb128(len(raw)) + raw


def _read_all_scores_db_records(scores_db_path: str) -> tuple[int, list[dict[str, Any]]]:
    """Read ALL game modes from existing scores.db so nothing is lost on merge."""
    if not os.path.isfile(scores_db_path):
        return 20250107, []
    with open(scores_db_path, "rb") as f:
        data = f.read()
    if len(data) < 8:
        return 20250107, []
    r = _BinReader(data)
    version = r.read_i32()
    map_count = r.read_i32()
    records: list[dict[str, Any]] = []
    for _ in range(map_count):
        if r.pos >= r.length:
            break
        map_md5 = r.read_str().strip().lower()
        sc_cnt = r.read_i32()
        for _s in range(sc_cnt):
            mode = r.read_u8()
            s_ver = r.read_i32()
            b_md5 = r.read_str().strip().lower() or map_md5
            player = r.read_str()
            rep_md5 = r.read_str()
            n300 = r.read_u16()
            n100 = r.read_u16()
            n50 = r.read_u16()
            geki = r.read_u16()
            katu = r.read_u16()
            miss = r.read_u16()
            score = r.read_i32()
            max_combo = r.read_u16()
            perfect = r.read_u8()
            mods = r.read_u32()
            _empty = r.read_str()
            ticks = r.read_i64()
            _neg1 = r.read_i32()
            online_id = r.read_i64()
            tp_acc = r.read_f64() if (mods & (1 << 23)) else None
            records.append(
                {
                    "mode": mode,
                    "score_ver": s_ver,
                    "beatmap_md5": b_md5,
                    "player_name": player,
                    "replay_md5": rep_md5,
                    "n300": n300,
                    "n100": n100,
                    "n50": n50,
                    "geki": geki,
                    "katu": katu,
                    "miss": miss,
                    "score": score,
                    "max_combo": max_combo,
                    "perfect": perfect,
                    "mods": mods,
                    "ticks": ticks,
                    "online_id": online_id,
                    "tp_acc": tp_acc,
                }
            )
    return version, records


def _read_any_mode_osr_header(osr_path: str) -> dict[str, Any] | None:
    """Read header of any osu! mode (std/taiko/catch/mania) .osr replay file."""
    try:
        with open(osr_path, "rb") as f:
            head = f.read(4096)
        if len(head) < 40 or head[0] not in (0, 1, 2, 3):
            return None
        r = _BinReader(head)
        mode = r.read_u8()
        s_ver = r.read_i32()
        b_md5 = r.read_str().strip().lower()
        if len(b_md5) != 32:
            return None
        player = r.read_str()
        rep_md5 = r.read_str()
        n300 = r.read_u16()
        n100 = r.read_u16()
        n50 = r.read_u16()
        geki = r.read_u16()
        katu = r.read_u16()
        miss = r.read_u16()
        score = r.read_i32()
        max_combo = r.read_u16()
        perfect = r.read_u8()
        mods = r.read_u32()

        if r.pos >= len(head):
            with open(osr_path, "rb") as f:
                head = f.read(65536)
            r.buf = head
            r.length = len(head)
        if r.buf[r.pos] == 0x0B:
            save = r.pos
            r.pos += 1
            lb_len = r.read_uleb128()
            if r.pos + lb_len + 32 > len(head):
                with open(osr_path, "rb") as f:
                    head = f.read(r.pos + lb_len + 64)
                r.buf = head
                r.length = len(head)
            r.pos = save
        _lifebar = r.read_str()
        ticks = r.read_i64()
        # Try reading online_id at end of .osr if present; default 0
        online_id = 0
        try:
            comp_len = r.read_i32()
            if comp_len >= 0:
                file_sz = os.path.getsize(osr_path)
                tail_off = r.pos + comp_len
                if tail_off + 8 <= file_sz:
                    with open(osr_path, "rb") as f:
                        f.seek(tail_off)
                        tail = f.read(8)
                    if len(tail) == 8:
                        online_id = struct.unpack("<q", tail)[0]
        except Exception:
            online_id = 0

        return {
            "mode": mode,
            "score_ver": s_ver,
            "beatmap_md5": b_md5,
            "player_name": player,
            "replay_md5": rep_md5,
            "n300": n300,
            "n100": n100,
            "n50": n50,
            "geki": geki,
            "katu": katu,
            "miss": miss,
            "score": score,
            "max_combo": max_combo,
            "perfect": perfect,
            "mods": mods,
            "ticks": ticks,
            "online_id": online_id,
            "tp_acc": 0.0 if (mods & (1 << 23)) else None,
        }
    except Exception:
        return None


def recover_stable_scores_db(osu_dir: str, force_even_if_running: bool = False) -> dict[str, Any]:
    """Rebuild `<osu_dir>/scores.db` by merging existing `scores.db` with all `Data/r/*.osr` replays."""
    target_dir = (osu_dir or "").strip()
    if not target_dir or not os.path.isdir(target_dir):
        return {"ok": False, "error": "未找到有效的 osu!stable 目录"}

    replays_dir = os.path.join(target_dir, "Data", "r")
    if not os.path.isdir(replays_dir):
        return {"ok": False, "error": f"目录下未找到 Data\\r 回放文件夹: {replays_dir}"}

    # Safety check: osu!stable overwrites scores.db when it exits!
    if not force_even_if_running:
        running = find_osu_process()
        if running is not None:
            is_stable = running.client == "stable"
            running.close()
            if is_stable:
                return {
                    "ok": False,
                    "error": "检测到 osu!stable 正在运行！请先完全退出 osu!stable 再点恢复，否则游戏退出时会覆盖新建的 scores.db。",
                }

    scores_db_path = os.path.join(target_dir, "scores.db")
    db_ver, existing_records = _read_all_scores_db_records(scores_db_path)
    existing_count = len(existing_records)

    # Create timestamped backup before touching scores.db
    backup_path = ""
    if os.path.isfile(scores_db_path):
        ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{scores_db_path}.bak.{ts_tag}"
        with open(scores_db_path, "rb") as src, open(backup_path, "wb") as dst:
            dst.write(src.read())

    # Scan all Data/r/*.osr replays + optional Replays/ folder recursively
    osr_records: list[dict[str, Any]] = []
    osr_scanned = 0
    seen_osr_paths: set[str] = set()
    with os.scandir(replays_dir) as it:
        for entry in it:
            if entry.is_file() and entry.name.lower().endswith(".osr"):
                ap = os.path.abspath(entry.path)
                seen_osr_paths.add(ap)
                osr_scanned += 1
                rec = _read_any_mode_osr_header(ap)
                if rec:
                    osr_records.append(rec)

    extra_replays_dir = os.path.join(target_dir, "Replays")
    if os.path.isdir(extra_replays_dir):
        for root, _dirs, files in os.walk(extra_replays_dir):
            for fn in files:
                if not fn.lower().endswith(".osr"):
                    continue
                ap = os.path.abspath(os.path.join(root, fn))
                if ap in seen_osr_paths:
                    continue
                seen_osr_paths.add(ap)
                osr_scanned += 1
                rec = _read_any_mode_osr_header(ap)
                if rec:
                    osr_records.append(rec)

    # Merge & deduplicate by (beatmap_md5, replay_md5 or ticks+score+hits)
    by_map: dict[str, list[dict[str, Any]]] = {}
    seen_keys: set[tuple[Any, ...]] = set()
    for rec in existing_records + osr_records:
        md5 = rec["beatmap_md5"]
        if not md5:
            continue
        k = (
            md5,
            rec["mode"],
            rec["ticks"],
            rec["score"],
            rec["n300"],
            rec["n100"],
            rec["n50"],
            rec["geki"],
            rec["katu"],
            rec["miss"],
        )
        if k in seen_keys:
            continue
        seen_keys.add(k)
        by_map.setdefault(md5, []).append(rec)

    # Sort each beatmap's scores descending by score, then serialize binary scores.db
    buf = bytearray()
    buf += struct.pack("<ii", db_ver or 20250107, len(by_map))
    total_written = 0
    for md5, sc_list in sorted(by_map.items()):
        sc_list.sort(key=lambda x: (-int(x["score"]), -int(x["ticks"])))
        buf += _encode_osu_str(md5)
        buf += struct.pack("<i", len(sc_list))
        for s in sc_list:
            buf += struct.pack("<Bi", int(s["mode"]) & 0xFF, int(s["score_ver"] or 20250107))
            buf += _encode_osu_str(s["beatmap_md5"])
            buf += _encode_osu_str(s["player_name"])
            buf += _encode_osu_str(s["replay_md5"])
            buf += struct.pack(
                "<HHHHHHiHBI",
                int(s["n300"]) & 0xFFFF,
                int(s["n100"]) & 0xFFFF,
                int(s["n50"]) & 0xFFFF,
                int(s["geki"]) & 0xFFFF,
                int(s["katu"]) & 0xFFFF,
                int(s["miss"]) & 0xFFFF,
                int(s["score"]),
                int(s["max_combo"]) & 0xFFFF,
                int(s["perfect"]) & 0xFF,
                int(s["mods"]) & 0xFFFFFFFF,
            )
            buf += b"\x00"  # empty lifebar string in scores.db
            buf += struct.pack("<qiq", int(s["ticks"]), -1, int(s["online_id"] or 0))
            if int(s["mods"]) & (1 << 23):
                buf += struct.pack("<d", float(s.get("tp_acc") or 0.0))
            total_written += 1

    tmp_path = scores_db_path + ".tmp"
    with open(tmp_path, "wb") as f:
        f.write(buf)
    os.replace(tmp_path, scores_db_path)

    return {
        "ok": True,
        "scores_db_path": scores_db_path,
        "backup_path": backup_path,
        "existing_before": existing_count,
        "osr_scanned": osr_scanned,
        "recovered_added": max(0, total_written - existing_count),
        "total_scores": total_written,
        "total_beatmaps": len(by_map),
    }
