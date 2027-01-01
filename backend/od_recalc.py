"""OD-normalized osu!mania accuracy recalculator (exact .osr replay re-judging + statistical fallback).

Standard Dan OD targets:
  - 4K RC (jack/chord/tech/stream): OD 9.0 (ScoreV1)
  - 4K LN (ln):                     OD 8.0 (ScoreV2)
  - 7K RC (jack/chord/tech/stream): OD 8.5 (ScoreV1)
  - 7K LN (ln):                     OD 5.0 (ScoreV2)
  - Vibro (vibro):                  OD 7.0 (ScoreV1)
"""

from __future__ import annotations

import lzma
import math
import os
import struct
from typing import Any

# Default standard OD targets by (keys, category)
def get_target_od_and_v2(skillset: str, keys: int, rules: dict[str, Any] | None = None) -> tuple[float, bool]:
    """Return (target_od, use_score_v2) for a given skillset and key count."""
    cfg = rules or {}
    sk = (skillset or "stream").lower()
    k = int(keys or 4)
    if sk == "vibro":
        return float(cfg.get("od_vibro", 7.0)), False
    if sk == "ln":
        if k == 7:
            return float(cfg.get("od_7k_ln", 5.0)), True
        return float(cfg.get("od_4k_ln", 8.0)), True
    # RC (jack / chord / tech / stream)
    if k == 7:
        return float(cfg.get("od_7k_rc", 8.5)), False
    return float(cfg.get("od_4k_rc", 9.0)), False


def effective_map_od(base_od: float, od_flag: str | None = None) -> float:
    """Apply HR/EZ mod multipliers to a beatmap's base OD."""
    od = max(0.0, min(10.0, float(base_od)))
    flag = (od_flag or "").upper()
    if flag == "HR":
        return min(10.0, od * 1.4)
    if flag == "EZ":
        return od * 0.5
    return od


def mania_hit_windows_ms(od: float, is_v2: bool = False) -> tuple[float, float, float, float, float, float]:
    """Return osu!mania hit windows (MAX, 300, 200, 100, 50, MISS) in real-time ms."""
    od_c = max(0.0, min(10.0, float(od)))
    w_max = 16.0 if is_v2 else 16.5
    w_300 = max(w_max, 64.5 - 3.0 * od_c)
    w_200 = max(w_300, 97.5 - 3.0 * od_c)
    w_100 = max(w_200, 127.5 - 3.0 * od_c)
    w_50 = max(w_100, 151.5 - 3.0 * od_c)
    w_miss = max(w_50, 188.5 - 3.0 * od_c)
    return w_max, w_300, w_200, w_100, w_50, w_miss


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


def _skip_osu_str(buf: bytes, pos: int) -> int:
    if pos >= len(buf):
        return pos
    flag = buf[pos]
    pos += 1
    if flag == 0x00:
        return pos
    if flag != 0x0B:
        raise ValueError(f"Invalid osu string flag 0x{flag:02x}")
    n, pos = _read_uleb128(buf, pos)
    return pos + n


def parse_osu_mania_notes(osu_path: str) -> tuple[int, float, list[tuple[int, int, int]]]:
    """Parse (keys, base_od, notes) from a .osu file.
    Each note is (column_index, start_ms, end_ms), where end_ms == start_ms for rice notes.
    """
    keys = 4
    base_od = 8.0
    notes: list[tuple[int, int, int]] = []
    section = ""
    with open(osu_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip().lower()
                continue
            if section == "difficulty" and ":" in line:
                k, v = line.split(":", 1)
                kl = k.strip().lower()
                try:
                    if kl == "circlesize":
                        keys = max(1, min(18, int(round(float(v.strip())))))
                    elif kl == "overalldifficulty":
                        base_od = float(v.strip())
                except ValueError:
                    pass
            elif section == "hitobjects":
                parts = line.split(",")
                if len(parts) < 5:
                    continue
                try:
                    x = float(parts[0])
                    t_start = int(round(float(parts[2])))
                    obj_type = int(parts[3])
                    col = int(math.floor(x * keys / 512.0))
                    col = max(0, min(keys - 1, col))
                    t_end = t_start
                    if (obj_type & 128) and len(parts) >= 6:
                        end_part = parts[5].split(":", 1)[0]
                        t_end = max(t_start, int(round(float(end_part))))
                    notes.append((col, t_start, t_end))
                except ValueError:
                    continue
    notes.sort(key=lambda item: (item[1], item[0]))
    return keys, base_od, notes


def extract_osr_replay_frames(osr_path: str) -> tuple[int, list[tuple[int, int]]]:
    """Decompress .osr LZMA replay stream and return (mods, [(time_ms, key_mask), ...])."""
    with open(osr_path, "rb") as f:
        data = f.read()
    if len(data) < 40 or data[0] != 3:
        return 0, []
    pos = 1 + 4  # mode + version
    pos = _skip_osu_str(data, pos)  # beatmap md5
    pos = _skip_osu_str(data, pos)  # player name
    pos = _skip_osu_str(data, pos)  # replay md5
    pos += 12  # 6 x u16 hits
    pos += 4 + 2 + 1  # score, max_combo, perfect
    mods = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    pos = _skip_osu_str(data, pos)  # lifebar
    pos += 8  # timestamp ticks
    if pos + 4 > len(data):
        return mods, []
    comp_len = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    if comp_len <= 0 or pos + comp_len > len(data):
        return mods, []

    raw = lzma.decompress(data[pos : pos + comp_len]).decode("ascii", errors="ignore")
    frames: list[tuple[int, int]] = []
    cur_t = 0
    for token in raw.split(","):
        if not token:
            continue
        parts = token.split("|")
        if len(parts) < 4:
            continue
        try:
            dt = int(parts[0])
            if dt == -12345:
                continue
            cur_t += dt
            key_mask = int(float(parts[1]))
            frames.append((cur_t, key_mask))
        except ValueError:
            continue
    return mods, frames


def _judge_error(abs_err_real_ms: float, windows: tuple[float, float, float, float, float, float]) -> int:
    """Return bucket index: 0=geki, 1=300, 2=200, 3=100, 4=50, 5=miss."""
    w_max, w_300, w_200, w_100, w_50, _w_miss = windows
    if abs_err_real_ms <= w_max:
        return 0
    if abs_err_real_ms <= w_300:
        return 1
    if abs_err_real_ms <= w_200:
        return 2
    if abs_err_real_ms <= w_100:
        return 3
    if abs_err_real_ms <= w_50:
        return 4
    return 5


def recalculate_od_from_replay(
    *,
    osr_path: str,
    osu_path: str,
    target_od: float,
    use_v2: bool,
    rate: float = 1.0,
    mods: int = 0,
    recorded_total_hits: int = 0,
) -> dict[str, Any] | None:
    """Re-judge an osu!mania .osr replay against its .osu chart at `target_od`."""
    if not osr_path or not os.path.isfile(osr_path) or not osu_path or not os.path.isfile(osu_path):
        return None
    # Random mod (RD = 1 << 21) shuffles columns unpredictably; cannot re-judge from raw frames
    if mods & (1 << 21):
        return None

    try:
        osr_mods, frames = extract_osr_replay_frames(osr_path)
    except Exception:
        return None
    if not frames:
        return None
    eff_mods = mods or osr_mods
    if eff_mods & (1 << 21):
        return None

    try:
        keys, base_od, notes = parse_osu_mania_notes(osu_path)
    except Exception:
        return None
    if not notes:
        return None

    is_mirror = bool(eff_mods & (1 << 30))
    rate_c = max(0.5, float(rate or 1.0))
    windows = mania_hit_windows_ms(target_od, is_v2=use_v2)
    w_miss_map = windows[5] * rate_c
    # Release windows in osu!stable are 1.5x of tap windows
    rel_windows = tuple(w * 1.5 for w in windows)
    w_rel_miss_map = rel_windows[5] * rate_c

    # Extract per-column press & release events from replay frames
    presses: list[list[tuple[int, int]]] = [[] for _ in range(keys)]  # (press_t, release_t)
    prev_mask = 0
    open_press: list[int | None] = [None] * keys
    for t_ms, mask in frames:
        if mask == prev_mask:
            continue
        diff = mask ^ prev_mask
        for c in range(keys):
            bit = 1 << c
            if not (diff & bit):
                continue
            if mask & bit:
                open_press[c] = t_ms
            else:
                st = open_press[c]
                if st is not None:
                    presses[c].append((st, t_ms))
                    open_press[c] = None
        prev_mask = mask
    last_t = frames[-1][0]
    for c in range(keys):
        if open_press[c] is not None:
            presses[c].append((open_press[c], last_t))

    # Group notes by column (applying Mirror mod if active)
    col_notes: list[list[tuple[int, int]]] = [[] for _ in range(keys)]
    for col, t_start, t_end in notes:
        c = (keys - 1 - col) if is_mirror else col
        col_notes[c].append((t_start, t_end))

    counts = [0, 0, 0, 0, 0, 0]  # geki, 300, 200, 100, 50, miss
    matched_notes = 0

    for c in range(keys):
        c_notes = col_notes[c]
        c_presses = presses[c]
        p_idx = 0
        p_len = len(c_presses)

        for t_start, t_end in c_notes:
            # Skip presses too early for this note
            while p_idx < p_len and c_presses[p_idx][0] < t_start - w_miss_map:
                p_idx += 1

            if p_idx >= p_len or c_presses[p_idx][0] > t_start + w_miss_map:
                # Missed note
                counts[5] += 1
                if use_v2 and t_end > t_start:
                    counts[5] += 1
                continue

            press_t, rel_t = c_presses[p_idx]
            p_idx += 1
            matched_notes += 1

            head_err = abs(press_t - t_start) / rate_c
            head_j = _judge_error(head_err, windows)

            if t_end > t_start:
                rel_err = abs(rel_t - t_end) / rate_c
                if rel_t < t_start or abs(rel_t - t_end) > w_rel_miss_map:
                    rel_j = 5
                else:
                    rel_j = _judge_error(rel_err, rel_windows)
                if use_v2:
                    counts[head_j] += 1
                    counts[rel_j] += 1
                else:
                    # ScoreV1 combines LN head + tail into 1 judgment (approx worst/avg)
                    comb = max(head_j, rel_j) if rel_j >= 4 else int(round((head_j + rel_j) * 0.5))
                    counts[min(5, comb)] += 1
            else:
                counts[head_j] += 1

    total = sum(counts)
    if total <= 0:
        return None
    # Sanity check against recorded hits (avoid bad alignment on weird converts/replays)
    if recorded_total_hits >= 50 and matched_notes < int(min(len(notes), recorded_total_hits) * 0.35):
        return None

    geki, n300, katu, n100, n50, miss = counts
    acc_v1 = ((300 * (geki + n300) + 200 * katu + 100 * n100 + 50 * n50) / (300.0 * total)) * 100.0
    acc_v2 = ((305 * geki + 300 * n300 + 200 * katu + 100 * n100 + 50 * n50) / (305.0 * total)) * 100.0

    return {
        "od_source": "replay",
        "od_map": round(base_od, 2),
        "od_target": round(float(target_od), 2),
        "od_acc": round(acc_v2 if use_v2 else acc_v1, 2),
        "od_acc_v1": round(acc_v1, 2),
        "od_acc_v2": round(acc_v2, 2),
        "geki": geki,
        "n300": n300,
        "katu": katu,
        "n100": n100,
        "n50": n50,
        "miss": miss,
    }


def _erf_prob(window_ms: float, sigma: float) -> float:
    if sigma <= 1e-6:
        return 1.0
    return math.erf(window_ms / (sigma * math.sqrt(2.0)))


def estimate_od_from_judgments(
    *,
    hits: dict[str, Any],
    map_od: float,
    target_od: float,
    use_v2: bool,
) -> dict[str, Any] | None:
    """Statistical Gaussian OD conversion fallback when .osr replay frames are unavailable."""
    geki = max(0, int(hits.get("geki", 0) or 0))
    n300 = max(0, int(hits.get("n300", hits.get("300", 0)) or 0))
    katu = max(0, int(hits.get("katu", 0) or 0))
    n100 = max(0, int(hits.get("n100", hits.get("100", 0)) or 0))
    n50 = max(0, int(hits.get("n50", hits.get("50", 0)) or 0))
    miss = max(0, int(hits.get("miss", hits.get("0", 0)) or 0))
    total = geki + n300 + katu + n100 + n50 + miss
    if total <= 0:
        return None

    acc_v1_orig = ((300 * (geki + n300) + 200 * katu + 100 * n100 + 50 * n50) / (300.0 * total)) * 100.0
    acc_v2_orig = ((305 * geki + 300 * n300 + 200 * katu + 100 * n100 + 50 * n50) / (305.0 * total)) * 100.0
    orig_acc = acc_v2_orig if use_v2 else acc_v1_orig

    if abs(float(map_od) - float(target_od)) < 0.05:
        return {
            "od_source": "exact",
            "od_map": round(float(map_od), 2),
            "od_target": round(float(target_od), 2),
            "od_acc": round(orig_acc, 2),
            "od_acc_v1": round(acc_v1_orig, 2),
            "od_acc_v2": round(acc_v2_orig, 2),
        }

    # Estimate hit-error sigma (ms) from non-miss hit accuracy under map_od
    non_miss = total - miss
    if non_miss <= 0:
        return {
            "od_source": "estimated",
            "od_map": round(float(map_od), 2),
            "od_target": round(float(target_od), 2),
            "od_acc": 0.0,
            "od_acc_v1": 0.0,
            "od_acc_v2": 0.0,
        }

    orig_w = mania_hit_windows_ms(map_od, is_v2=use_v2)
    tgt_w = mania_hit_windows_ms(target_od, is_v2=use_v2)
    p_geki_300 = (geki + n300) / float(non_miss)

    # Fit sigma via bisection so P(|e| <= w_300_orig) ~= p_geki_300 (or w_max if p_geki_300 >= 0.995)
    lo, hi = 2.0, 120.0
    if p_geki_300 >= 0.995 and geki < non_miss:
        target_p = max(0.05, min(0.999, geki / float(non_miss)))
        ref_w = orig_w[0]
    else:
        target_p = max(0.05, min(0.999, p_geki_300))
        ref_w = orig_w[1]

    for _ in range(28):
        mid = 0.5 * (lo + hi)
        if _erf_prob(ref_w, mid) > target_p:
            lo = mid
        else:
            hi = mid
    sigma = 0.5 * (lo + hi)

    def _expected_acc(w: tuple[float, float, float, float, float, float]) -> tuple[float, float]:
        p0 = _erf_prob(w[0], sigma)
        p1 = max(0.0, _erf_prob(w[1], sigma) - p0)
        p2 = max(0.0, _erf_prob(w[2], sigma) - _erf_prob(w[1], sigma))
        p3 = max(0.0, _erf_prob(w[3], sigma) - _erf_prob(w[2], sigma))
        p4 = max(0.0, _erf_prob(w[4], sigma) - _erf_prob(w[3], sigma))
        v1 = (300 * (p0 + p1) + 200 * p2 + 100 * p3 + 50 * p4) / 300.0 * 100.0
        v2 = (305 * p0 + 300 * p1 + 200 * p2 + 100 * p3 + 50 * p4) / 305.0 * 100.0
        return v1, v2

    orig_model_v1, orig_model_v2 = _expected_acc(orig_w)
    tgt_model_v1, tgt_model_v2 = _expected_acc(tgt_w)
    non_miss_ratio = non_miss / float(total)
    delta_v1 = (tgt_model_v1 - orig_model_v1) * non_miss_ratio
    delta_v2 = (tgt_model_v2 - orig_model_v2) * non_miss_ratio

    est_v1 = max(0.0, min(100.0, acc_v1_orig + delta_v1))
    est_v2 = max(0.0, min(100.0, acc_v2_orig + delta_v2))
    return {
        "od_source": "estimated",
        "od_map": round(float(map_od), 2),
        "od_target": round(float(target_od), 2),
        "od_acc": round(est_v2 if use_v2 else est_v1, 2),
        "od_acc_v1": round(est_v1, 2),
        "od_acc_v2": round(est_v2, 2),
    }


def compute_od_normalized_acc(
    *,
    skillset: str,
    keys: int,
    hits: dict[str, Any],
    base_od: float | None,
    od_flag: str | None = None,
    rate: float = 1.0,
    mods: int = 0,
    osr_path: str = "",
    osu_path: str = "",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Unified entry: returns OD-normalized accuracy info using .osr replay when available,
    exact recorded acc when map_od == target_od, or statistical Gaussian conversion fallback.
    """
    cfg = rules or {}
    if not bool(cfg.get("enable_od_recalc", True)):
        return None
    target_od, use_v2 = get_target_od_and_v2(skillset, keys, cfg)
    map_od = effective_map_od(8.0 if base_od is None else float(base_od), od_flag)

    geki = max(0, int(hits.get("geki", 0) or 0))
    n300 = max(0, int(hits.get("n300", hits.get("300", 0)) or 0))
    katu = max(0, int(hits.get("katu", 0) or 0))
    n100 = max(0, int(hits.get("n100", hits.get("100", 0)) or 0))
    n50 = max(0, int(hits.get("n50", hits.get("50", 0)) or 0))
    miss = max(0, int(hits.get("miss", hits.get("0", 0)) or 0))
    total = geki + n300 + katu + n100 + n50 + miss
    if total <= 0:
        return None

    # If the beatmap's effective OD already equals the target OD, keep exact recorded accuracy
    if abs(map_od - target_od) < 0.05:
        acc_v1 = ((300 * (geki + n300) + 200 * katu + 100 * n100 + 50 * n50) / (300.0 * total)) * 100.0
        acc_v2 = ((305 * geki + 300 * n300 + 200 * katu + 100 * n100 + 50 * n50) / (305.0 * total)) * 100.0
        return {
            "od_source": "exact",
            "od_map": round(map_od, 2),
            "od_target": round(target_od, 2),
            "od_acc": round(acc_v2 if use_v2 else acc_v1, 2),
            "od_acc_v1": round(acc_v1, 2),
            "od_acc_v2": round(acc_v2, 2),
        }

    # Try exact .osr replay re-judging first
    if osr_path and osu_path:
        rep_res = recalculate_od_from_replay(
            osr_path=osr_path,
            osu_path=osu_path,
            target_od=target_od,
            use_v2=use_v2,
            rate=rate,
            mods=mods,
            recorded_total_hits=total,
        )
        if rep_res is not None:
            rep_res["od_map"] = round(map_od, 2)
            return rep_res

    # Fallback to statistical OD conversion
    return estimate_od_from_judgments(
        hits=hits,
        map_od=map_od,
        target_od=target_od,
        use_v2=use_v2,
    )
