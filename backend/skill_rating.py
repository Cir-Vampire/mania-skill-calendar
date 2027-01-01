"""ScoreV1 / ScoreV2 accuracy calculation & player achieved Dan/Greek skill rating.

Implements the exact rules requested by the user:
  - 5 Skillsets:
      * jack   (叠 / Jack)
      * chord  (切 / Chordstream · JS/HS)
      * tech   (技 / Tech)
      * stream (乱 / Stream · Speed)
      * ln     (面 / LN)
  - Accuracy scoring:
      * RC (叠/切/技/乱): ScoreV1 formula
          (300*(MAX + 300) + 200*200 + 100*100 + 50*50) / (300 * total) * 100
        Pass threshold = 96.0% (configurable).
      * LN (面): ScoreV2 formula
          (305*MAX + 300*300 + 200*200 + 100*100 + 50*50) / (305 * total) * 100
        Pass threshold = 97.0% (configurable).
  - Achieved skill level (A1: Pass certification + below-threshold interpolation):
      * >= threshold: "passed" -> full map numeric difficulty & Dan/LN label.
      * [threshold - interp_window, threshold): "interpolated" ->
          achieved_numeric = map_numeric - slope * (threshold - acc)
        and re-formatted into the exact Greek letter / Reform / LN label (A3: LN keeps
        native MMA LN N label; RC uses Intro 1~3, Reform 1~10, and Greek α~κ).
      * < threshold - interp_window or incomplete run: "practice" -> recorded in PC & history,
        does not count toward Daily Best or Career Peak.
"""

from __future__ import annotations

import math
from typing import Any

PRIMARY_SKILLSETS: tuple[str, ...] = ("jack", "chord", "tech", "stream", "ln")
SKILLSETS: tuple[str, ...] = ("jack", "chord", "tech", "stream", "ln", "vibro")

SKILLSET_INFO: dict[str, dict[str, str]] = {
    "jack": {"key": "jack", "zh": "叠", "en": "Jack", "fullEn": "Jack", "desc": "叠键 / Chordjack · Speedjack"},
    "chord": {"key": "chord", "zh": "切", "en": "Stream", "fullEn": "Stream", "desc": "多押切谱 / Jumpstream · Handstream"},
    "tech": {"key": "tech", "zh": "技", "en": "Tech", "fullEn": "Technical", "desc": "技术复合 / Technical · Anti-flow"},
    "stream": {"key": "stream", "zh": "乱", "en": "Speed", "fullEn": "Speed", "desc": "高速乱谱 / Stream · Speed"},
    "ln": {"key": "ln", "zh": "面", "en": "LN", "fullEn": "Long Note", "desc": "长条面谱 / Release · Inverse · Density"},
    "vibro": {"key": "vibro", "zh": "震", "en": "Vibro", "fullEn": "Vibro", "desc": "高速震谱 / Vibro · OD7 过段"},
}

GREEK_LEVELS: list[dict[str, Any]] = [
    {"base": 11, "name": "Alpha", "full": "Alpha", "lower": "α", "upper": "Α"},
    {"base": 12, "name": "Beta", "full": "Beta", "lower": "β", "upper": "Β"},
    {"base": 13, "name": "Gamma", "full": "Gamma", "lower": "γ", "upper": "Γ"},
    {"base": 14, "name": "Delta", "full": "Delta", "lower": "δ", "upper": "Δ"},
    {"base": 15, "name": "Epsilon", "full": "Epsilon", "lower": "ε", "upper": "Ε"},
    {"base": 16, "name": "Zeta", "full": "Emik Zeta", "lower": "ζ", "upper": "Ζ"},
    {"base": 17, "name": "Eta", "full": "Thaumiel Eta", "lower": "η", "upper": "Η"},
    {"base": 18, "name": "Theta", "full": "CloverWisp Theta", "lower": "θ", "upper": "Θ"},
    {"base": 19, "name": "Iota", "full": "Iota", "lower": "ι", "upper": "Ι"},
    {"base": 20, "name": "Kappa", "full": "Kappa", "lower": "κ", "upper": "Κ"},
]

TIER_CANDIDATES: list[tuple[str, str, float]] = [
    ("low", "--", -0.4),
    ("mid/low", "-", -0.2),
    ("mid", "", 0.0),
    ("mid/high", "+", 0.2),
    ("high", "++", 0.4),
]

DEFAULT_RATING_RULES: dict[str, Any] = {
    "rc_pass_acc": 96.0,
    "ln_pass_acc": 97.0,
    "interp_window_pct": 4.0,   # e.g. 92.0%~96.0% for RC, 93.0%~97.0% for LN
    "interp_slope_per_pct": 0.35,  # numeric difficulty drop per 1% below threshold
    "min_completion_ratio": 0.82,  # prevent early-quit 100% acc exploits
    "strict_ln_sv2": False,     # if True, Stable V1 without SV2 mod won't certify LN Dan
    "enable_od_recalc": True,   # recalculate accuracy under standard Dan OD targets
    "od_4k_rc": 9.0,
    "od_4k_ln": 8.0,
    "od_7k_rc": 8.5,
    "od_7k_ln": 5.0,
    "od_vibro": 7.0,
}


def compute_accuracies(hits: dict[str, Any] | None) -> dict[str, Any]:
    """Compute both ScoreV1 (300 max) and ScoreV2 (305 max) accuracies from 6 judgment buckets."""
    h = hits or {}
    geki = max(0, int(h.get("geki", h.get("perfect", 0)) or 0))
    n300 = max(0, int(h.get("300", h.get("n300", h.get("great", 0))) or 0))
    katu = max(0, int(h.get("katu", h.get("good", 0)) or 0))
    n100 = max(0, int(h.get("100", h.get("n100", h.get("ok", 0))) or 0))
    n50 = max(0, int(h.get("50", h.get("n50", h.get("meh", 0))) or 0))
    miss = max(0, int(h.get("0", h.get("miss", 0)) or 0))

    total = geki + n300 + katu + n100 + n50 + miss
    if total <= 0:
        return {
            "geki": 0,
            "n300": 0,
            "katu": 0,
            "n100": 0,
            "n50": 0,
            "miss": 0,
            "total_hits": 0,
            "acc_v1": 0.0,
            "acc_v2": 0.0,
            "ratio_ma": 0.0,
        }

    pts_v1 = 300 * (geki + n300) + 200 * katu + 100 * n100 + 50 * n50
    pts_v2 = 305 * geki + 300 * n300 + 200 * katu + 100 * n100 + 50 * n50

    acc_v1 = (pts_v1 / (300.0 * total)) * 100.0
    acc_v2 = (pts_v2 / (305.0 * total)) * 100.0
    ratio_ma = round(geki / n300, 2) if n300 > 0 else (99.99 if geki > 0 else 0.0)

    return {
        "geki": geki,
        "n300": n300,
        "katu": katu,
        "n100": n100,
        "n50": n50,
        "miss": miss,
        "total_hits": total,
        "acc_v1": round(acc_v1, 2),
        "acc_v2": round(acc_v2, 2),
        "ratio_ma": ratio_ma,
    }


SEVEN_K_DAN_NAMES: dict[int, tuple[str, str]] = {
    11: ("Gamma", "Regular Gamma"),
    12: ("Azimuth", "Regular Azimuth"),
    13: ("Zenith", "Regular Zenith"),
    14: ("Stellium", "Regular Stellium"),
}


def format_rc_level_from_numeric(numeric_val: float, skill_en: str = "Jack", key_count: int = 4) -> dict[str, Any]:
    """Convert an RC continuous numeric level into 4K (Intro/Reform/Greek) or 7K (0~10/Gamma/Azimuth/Zenith/Stellium)."""
    if int(key_count or 4) == 7:
        clamped7 = max(0.0, min(14.4, float(numeric_val)))
        best_base = 0
        best_tier = "mid"
        best_short_tier = ""
        best_dist = 1e9
        for base in range(0, 15):
            for tier_name, short_tier, offset in TIER_CANDIDATES:
                dist = abs(clamped7 - (base + offset))
                if dist < best_dist:
                    best_dist = dist
                    best_base = base
                    best_tier = tier_name
                    best_short_tier = short_tier
        if best_base >= 11:
            sym, dan_name = SEVEN_K_DAN_NAMES[min(14, best_base)]
            prefix = "> " if float(numeric_val) > 14.5 else ""
            symbol = f"{prefix}{sym}"
            return {
                "family": "rc",
                "numeric": round(float(numeric_val), 2),
                "base": best_base,
                "symbol": symbol,
                "greekLower": "γ" if best_base == 11 else None,
                "greekUpper": "Γ" if best_base == 11 else None,
                "danName": dan_name,
                "tier": best_tier,
                "shortTier": best_short_tier,
                "rawLabel": f"{dan_name} {best_tier}",
                "badge": f"{skill_en} {symbol}",
                "fullBadge": f"{skill_en} {symbol} · {best_tier}",
            }
        prefix = "< " if float(numeric_val) < -0.5 else ""
        symbol = f"{prefix}{best_base}"
        dan_name = f"Regular {best_base}"
        return {
            "family": "rc",
            "numeric": round(float(numeric_val), 2),
            "base": best_base,
            "symbol": symbol,
            "greekLower": None,
            "greekUpper": None,
            "danName": dan_name,
            "tier": best_tier,
            "shortTier": best_short_tier,
            "rawLabel": f"{dan_name} {best_tier}",
            "badge": f"{skill_en} {symbol}",
            "fullBadge": f"{skill_en} {symbol} · {best_tier}",
        }

    clamped = max(-2.4, min(20.4, float(numeric_val)))
    best_base = 11
    best_tier = "mid"
    best_short_tier = ""
    best_dist = 1e9

    for base in range(-2, 21):
        for tier_name, short_tier, offset in TIER_CANDIDATES:
            center = base + offset
            dist = abs(clamped - center)
            if dist < best_dist:
                best_dist = dist
                best_base = base
                best_tier = tier_name
                best_short_tier = short_tier

    if best_base >= 11:
        g = GREEK_LEVELS[min(len(GREEK_LEVELS) - 1, best_base - 11)]
        symbol = g["lower"]
        dan_name = g["full"]
        raw_label = f"{dan_name} {best_tier}"
        return {
            "family": "rc",
            "numeric": round(float(numeric_val), 2),
            "base": best_base,
            "symbol": symbol,
            "greekLower": g["lower"],
            "greekUpper": g["upper"],
            "danName": dan_name,
            "tier": best_tier,
            "shortTier": best_short_tier,
            "rawLabel": raw_label,
            "badge": f"{skill_en} {symbol}",
            "fullBadge": f"{skill_en} {symbol} · {best_tier}",
        }

    if best_base >= 1:
        symbol = f"Rf.{best_base}"
        dan_name = f"Reform {best_base}"
        return {
            "family": "rc",
            "numeric": round(float(numeric_val), 2),
            "base": best_base,
            "symbol": symbol,
            "greekLower": None,
            "greekUpper": None,
            "danName": dan_name,
            "tier": best_tier,
            "shortTier": best_short_tier,
            "rawLabel": f"{dan_name} {best_tier}",
            "badge": f"{skill_en} {best_base}",
            "fullBadge": f"{skill_en} Rf.{best_base} · {best_tier}",
        }

    intro_num = max(1, min(3, best_base + 3))
    symbol = f"In.{intro_num}"
    dan_name = f"Intro {intro_num}"
    return {
        "family": "rc",
        "numeric": round(float(numeric_val), 2),
        "base": best_base,
        "symbol": symbol,
        "greekLower": None,
        "greekUpper": None,
        "danName": dan_name,
        "tier": best_tier,
        "shortTier": best_short_tier,
        "rawLabel": f"{dan_name} {best_tier}",
        "badge": f"{skill_en} In.{intro_num}",
        "fullBadge": f"{skill_en} In.{intro_num} · {best_tier}",
    }


def format_ln_level_from_numeric(numeric_val: float, key_count: int = 4) -> dict[str, Any]:
    """Convert an LN continuous numeric level into native MMA LN label (4K LN N or 7K LN 0~10/Gamma/Azimuth/Zenith/Stellium)."""
    if int(key_count or 4) == 7:
        clamped7 = max(0.0, min(14.4, float(numeric_val)))
        best_base = 0
        best_tier = "mid"
        best_short_tier = ""
        best_dist = 1e9
        for base in range(0, 15):
            for tier_name, short_tier, offset in TIER_CANDIDATES:
                dist = abs(clamped7 - (base + offset))
                if dist < best_dist:
                    best_dist = dist
                    best_base = base
                    best_tier = tier_name
                    best_short_tier = short_tier
        if best_base >= 11:
            sym, _ = SEVEN_K_DAN_NAMES[min(14, best_base)]
            symbol = f"LN {sym}"
        else:
            symbol = f"LN {best_base}"
        return {
            "family": "ln",
            "numeric": round(float(numeric_val), 2),
            "base": best_base,
            "symbol": symbol,
            "tier": best_tier,
            "shortTier": best_short_tier,
            "rawLabel": f"{symbol} {best_tier}",
            "badge": symbol,
            "fullBadge": f"{symbol} · {best_tier}",
        }

    clamped = max(1.0, min(22.4, float(numeric_val)))
    best_base = 10
    best_tier = "mid"
    best_short_tier = ""
    best_dist = 1e9

    for base in range(1, 23):
        for tier_name, short_tier, offset in TIER_CANDIDATES:
            center = base + offset
            dist = abs(clamped - center)
            if dist < best_dist:
                best_dist = dist
                best_base = base
                best_tier = tier_name
                best_short_tier = short_tier

    prefix = ""
    if best_base == 16:
        prefix = "Hypersovae "
    elif best_base >= 17:
        prefix = "Lnlism "

    symbol = f"LN {best_base}"
    raw_label = f"{prefix}LN {best_base} {best_tier}"
    return {
        "family": "ln",
        "numeric": round(float(numeric_val), 2),
        "base": best_base,
        "symbol": symbol,
        "greekLower": None,
        "greekUpper": None,
        "danName": f"{prefix}LN {best_base}".strip(),
        "tier": best_tier,
        "shortTier": best_short_tier,
        "rawLabel": raw_label,
        "badge": symbol,
        "fullBadge": f"{symbol} · {best_tier}",
    }


def evaluate_play_achievement(
    *,
    skillset: str,
    analysis: dict[str, Any],
    hits: dict[str, Any],
    is_score_v2: bool,
    rules: dict[str, Any] | None = None,
    od_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a completed mania play and compute achieved player level."""
    cfg = {**DEFAULT_RATING_RULES, **(rules or {})}
    s_key = skillset if skillset in SKILLSET_INFO else "stream"
    s_meta = SKILLSET_INFO[s_key]
    acc_info = compute_accuracies(hits)

    is_ln = s_key == "ln"
    raw_effective_acc = acc_info["acc_v2"] if is_ln else acc_info["acc_v1"]
    effective_acc = (
        float(od_override["od_acc"])
        if (od_override and od_override.get("od_acc") is not None)
        else raw_effective_acc
    )
    target_acc = float(cfg["ln_pass_acc"] if is_ln else cfg["rc_pass_acc"])
    score_algo = "ScoreV2" if is_ln else "ScoreV1"

    current_block = (analysis or {}).get("current") or {}
    primary = current_block.get("primary") or {}
    map_numeric = primary.get("numeric")
    is_vibro = bool((analysis or {}).get("isVibro"))

    # Expected total judgments check (prevent 10-note quit 100% exploit)
    total_notes = int((analysis or {}).get("totalNotes") or 0)
    ln_ratio = float((analysis or {}).get("lnRatio") or 0.0)
    # In Lazer (or Stable SV2), each LN has head + tail judgments (~1 + ln_ratio multiplier),
    # whereas in Stable V1 each LN is 1 judgment. Compare against total_notes (conservative lower bound).
    min_expected_hits = int(total_notes * float(cfg["min_completion_ratio"])) if total_notes >= 40 else 15
    completed_enough = acc_info["total_hits"] >= max(10, min_expected_hits)

    # Only block vibro if it was mistakenly assigned to a non-vibro skillset;
    # dedicated 'vibro' skillset is rated normally on its own scale & OD7 target!
    if (is_vibro and s_key != "vibro") or map_numeric is None or not math.isfinite(float(map_numeric)):
        return {
            **acc_info,
            "skillset": s_key,
            "skillset_zh": s_meta["zh"],
            "skillset_en": s_meta["en"],
            "score_algo": score_algo,
            "is_score_v2": bool(is_score_v2),
            "effective_acc": effective_acc,
            "target_acc": target_acc,
            "completed_enough": completed_enough,
            "status": "practice",
            "status_zh": "VIBRO / 未定级" if is_vibro else "仅记 PC",
            "achieved_numeric": None,
            "achieved_symbol": None,
            "achieved_tier": None,
            "achieved_badge": None,
            "achieved_full_badge": None,
            "reason": "vibro_or_unrated",
        }

    map_num = float(map_numeric)

    if not completed_enough:
        return {
            **acc_info,
            "skillset": s_key,
            "skillset_zh": s_meta["zh"],
            "skillset_en": s_meta["en"],
            "score_algo": score_algo,
            "is_score_v2": bool(is_score_v2),
            "effective_acc": effective_acc,
            "target_acc": target_acc,
            "completed_enough": False,
            "status": "practice",
            "status_zh": "中途退出 · 记PC",
            "achieved_numeric": None,
            "achieved_symbol": None,
            "achieved_tier": None,
            "achieved_badge": None,
            "achieved_full_badge": None,
            "reason": "incomplete_run",
        }

    if is_ln and bool(cfg.get("strict_ln_sv2")) and not is_score_v2:
        return {
            **acc_info,
            "skillset": s_key,
            "skillset_zh": s_meta["zh"],
            "skillset_en": s_meta["en"],
            "score_algo": score_algo,
            "is_score_v2": False,
            "effective_acc": effective_acc,
            "target_acc": target_acc,
            "completed_enough": True,
            "status": "practice",
            "status_zh": "未开 V2 · 记PC",
            "achieved_numeric": None,
            "achieved_symbol": None,
            "achieved_tier": None,
            "achieved_badge": None,
            "achieved_full_badge": None,
            "reason": "strict_sv2_required",
        }

    interp_floor = target_acc - float(cfg["interp_window_pct"])
    slope = float(cfg["interp_slope_per_pct"])

    if effective_acc >= target_acc:
        # Certified Dan pass! Small tie-break bonus up to +0.08 for high acc (98-100%)
        # used strictly for sorting two passes on the exact same tier without changing the base tier.
        acc_bonus = min(0.08, max(0.0, (effective_acc - target_acc) * 0.02))
        achieved_num = round(map_num + acc_bonus, 3)
        k_cnt = int(analysis.get("columnCount") or 4)
        formatted = (
            format_ln_level_from_numeric(map_num, key_count=k_cnt)
            if is_ln
            else format_rc_level_from_numeric(map_num, s_meta["en"], key_count=k_cnt)
        )
        # Preserve exact primary symbol/tier from map when passed directly
        symbol = primary.get("symbol") or formatted["symbol"]
        tier = primary.get("tier") or formatted["tier"]
        badge = symbol if is_ln else f"{s_meta['en']} {symbol}"
        full_badge = f"{badge} · {tier}" if tier else badge
        return {
            **acc_info,
            "skillset": s_key,
            "skillset_zh": s_meta["zh"],
            "skillset_en": s_meta["en"],
            "score_algo": score_algo,
            "is_score_v2": bool(is_score_v2),
            "effective_acc": effective_acc,
            "target_acc": target_acc,
            "completed_enough": True,
            "status": "passed",
            "status_zh": "段位达标",
            "achieved_numeric": achieved_num,
            "achieved_symbol": symbol,
            "achieved_tier": tier,
            "achieved_badge": badge,
            "achieved_full_badge": full_badge,
            "reason": "passed",
        }

    if effective_acc >= interp_floor:
        deficit = target_acc - effective_acc
        interp_num = map_num - slope * deficit
        k_cnt = int(analysis.get("columnCount") or 4)
        formatted = (
            format_ln_level_from_numeric(interp_num, key_count=k_cnt)
            if is_ln
            else format_rc_level_from_numeric(interp_num, s_meta["en"], key_count=k_cnt)
        )
        return {
            **acc_info,
            "skillset": s_key,
            "skillset_zh": s_meta["zh"],
            "skillset_en": s_meta["en"],
            "score_algo": score_algo,
            "is_score_v2": bool(is_score_v2),
            "effective_acc": effective_acc,
            "target_acc": target_acc,
            "completed_enough": True,
            "status": "interpolated",
            "status_zh": "准度折算",
            "achieved_numeric": round(interp_num, 3),
            "achieved_symbol": formatted["symbol"],
            "achieved_tier": formatted["tier"],
            "achieved_badge": formatted["badge"],
            "achieved_full_badge": formatted["fullBadge"],
            "reason": "interpolated",
        }

    return {
        **acc_info,
        "skillset": s_key,
        "skillset_zh": s_meta["zh"],
        "skillset_en": s_meta["en"],
        "score_algo": score_algo,
        "is_score_v2": bool(is_score_v2),
        "effective_acc": effective_acc,
        "target_acc": target_acc,
        "completed_enough": True,
        "status": "practice",
        "status_zh": "练习记录",
        "achieved_numeric": None,
        "achieved_symbol": None,
        "achieved_tier": None,
        "achieved_badge": None,
        "achieved_full_badge": None,
        "reason": "below_interp_floor",
    }


def evaluate_ln_rc_secondary(
    *,
    analysis: dict[str, Any],
    hits: dict[str, Any],
    rules: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """For an LN chart, also evaluate its Regular (RC) difficulty under its underlying
    RC skillset (jack/chord/tech/stream) using the standard RC ScoreV1 >= 96% rule
    (including both passed AND interpolated levels).
    """
    if not analysis or str(analysis.get("skillset") or "").lower() != "ln":
        return None
    cur = analysis.get("current") or {}
    rc_diff = cur.get("rc")
    if not isinstance(rc_diff, dict) or rc_diff.get("numeric") is None:
        return None

    rc_sk = str(analysis.get("rcSkillset") or "").lower()
    if rc_sk not in ("jack", "chord", "tech", "stream"):
        # Fallback from MSD if legacy cached analysis lacks rcSkillset
        msd = cur.get("msd") or {}
        if isinstance(msd, dict) and msd:
            m_jack = max(float(msd.get("Chordjack") or 0), float(msd.get("JackSpeed") or 0) * 0.96)
            m_chord = max(float(msd.get("Jumpstream") or 0), float(msd.get("Handstream") or 0))
            m_stream = float(msd.get("Stream") or 0)
            m_tech = float(msd.get("Technical") or 0)
            best_pair = max(
                [("jack", m_jack), ("chord", m_chord), ("stream", m_stream), ("tech", m_tech * 0.98)],
                key=lambda kv: kv[1],
            )
            rc_sk = best_pair[0]
        else:
            rc_sk = "chord"

    rc_analysis_view = {
        **analysis,
        "skillset": rc_sk,
        "current": {
            **cur,
            "primary": rc_diff,
        },
    }
    ev = evaluate_play_achievement(
        skillset=rc_sk,
        analysis=rc_analysis_view,
        hits=hits,
        is_score_v2=False,
        rules=rules,
    )
    rc_meta = SKILLSET_INFO[rc_sk]
    rc_sym = rc_diff.get("symbol") or ""
    rc_rate_badge = f"{rc_meta['en']} {rc_sym}".strip() if rc_sym else str(rc_diff.get("rawLabel") or "")
    return {
        "rc_skillset": rc_sk,
        "rc_rate_diff": str(rc_diff.get("rawLabel") or ""),
        "rc_rate_badge": rc_rate_badge,
        "rc_rate_numeric": rc_diff.get("numeric"),
        "rc_achieved_numeric": ev.get("achieved_numeric"),
        "rc_achieved_symbol": ev.get("achieved_symbol"),
        "rc_achieved_tier": ev.get("achieved_tier"),
        "rc_achieved_badge": ev.get("achieved_badge"),
        "rc_achieved_full_badge": ev.get("achieved_full_badge"),
        "rc_status": ev.get("status") or "",
        "rc_status_zh": ev.get("status_zh") or "",
    }
