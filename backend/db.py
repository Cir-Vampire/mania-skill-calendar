"""SQLite database layer for Mania Skill Calendar.

Stores:
  - `plays`: every completed osu!mania play with skillset, base & modded difficulty,
    ScoreV1/V2 accuracy, judgment counts, and achieved Dan/LN rating.
  - `daily_stats`: daily osu! online duration, active gameplay duration, and play count (PC).
  - `analysis_cache`: persistent disk cache for MMA beatmap analyses keyed by (md5, algo, rate, mods).
  - `settings`: persistent user settings.
"""

from __future__ import annotations

import datetime
import json
import os
import sqlite3
import threading
import time
from typing import Any

from .skill_rating import (
    DEFAULT_RATING_RULES,
    SKILLSETS,
    SKILLSET_INFO,
    format_ln_level_from_numeric,
    format_rc_level_from_numeric,
)
from .thumb_cache import extract_bg_path_from_osu

DEFAULT_SETTINGS: dict[str, Any] = {
    "estimator_algorithm": "Mixed",
    "theme": "dark",
    "overlay_enabled": False,
    "overlay_topmost": True,
    "overlay_click_through": False,
    "overlay_opacity": 0.94,
    "custom_songs_dir": "",
    "custom_lazer_files_dir": "",
    "prefer_tosu": True,
    "tosu_endpoint": "127.0.0.1:24050",
    "ln_dual_track_rc": True,
    **DEFAULT_RATING_RULES,
}


def today_key() -> str:
    return datetime.date.today().strftime("%Y-%m-%d")


class CalendarDB:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS plays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                played_at INTEGER NOT NULL,
                date_key TEXT NOT NULL,
                client TEXT NOT NULL DEFAULT 'stable',
                fingerprint TEXT UNIQUE,
                beatmap_md5 TEXT NOT NULL DEFAULT '',
                beatmap_path TEXT NOT NULL DEFAULT '',
                bg_path TEXT NOT NULL DEFAULT '',
                beatmap_id INTEGER DEFAULT 0,
                set_id INTEGER DEFAULT 0,
                title TEXT NOT NULL DEFAULT '',
                artist TEXT NOT NULL DEFAULT '',
                version TEXT NOT NULL DEFAULT '',
                mapper TEXT NOT NULL DEFAULT '',
                keys INTEGER NOT NULL DEFAULT 4,
                skillset TEXT NOT NULL DEFAULT 'stream',
                sub_category TEXT NOT NULL DEFAULT '',
                mode_tag TEXT NOT NULL DEFAULT 'RC',
                rate REAL NOT NULL DEFAULT 1.0,
                mods_str TEXT NOT NULL DEFAULT 'NM',
                is_score_v2 INTEGER NOT NULL DEFAULT 0,
                score_algo TEXT NOT NULL DEFAULT 'ScoreV1',
                base_star REAL NOT NULL DEFAULT 0.0,
                base_diff TEXT NOT NULL DEFAULT '',
                base_badge TEXT NOT NULL DEFAULT '',
                base_numeric REAL,
                rate_star REAL NOT NULL DEFAULT 0.0,
                rate_diff TEXT NOT NULL DEFAULT '',
                rate_badge TEXT NOT NULL DEFAULT '',
                rate_numeric REAL,
                acc_v1 REAL NOT NULL DEFAULT 0.0,
                acc_v2 REAL NOT NULL DEFAULT 0.0,
                effective_acc REAL NOT NULL DEFAULT 0.0,
                target_acc REAL NOT NULL DEFAULT 96.0,
                status TEXT NOT NULL DEFAULT 'practice',
                status_zh TEXT NOT NULL DEFAULT '练习记录',
                achieved_numeric REAL,
                achieved_symbol TEXT,
                achieved_tier TEXT,
                achieved_badge TEXT,
                achieved_full_badge TEXT,
                geki INTEGER NOT NULL DEFAULT 0,
                n300 INTEGER NOT NULL DEFAULT 0,
                katu INTEGER NOT NULL DEFAULT 0,
                n100 INTEGER NOT NULL DEFAULT 0,
                n50 INTEGER NOT NULL DEFAULT 0,
                miss INTEGER NOT NULL DEFAULT 0,
                max_combo INTEGER NOT NULL DEFAULT 0,
                score INTEGER NOT NULL DEFAULT 0,
                duration_sec INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_plays_date ON plays(date_key);
            CREATE INDEX IF NOT EXISTS idx_plays_skill_num ON plays(skillset, achieved_numeric DESC);

            CREATE TABLE IF NOT EXISTS daily_stats (
                date_key TEXT PRIMARY KEY,
                online_seconds INTEGER NOT NULL DEFAULT 0,
                play_seconds INTEGER NOT NULL DEFAULT 0,
                play_count INTEGER NOT NULL DEFAULT 0,
                retry_count INTEGER NOT NULL DEFAULT 0,
                completed_count INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS analysis_cache (
                cache_key TEXT PRIMARY KEY,
                md5 TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );
            """
        )
        self._conn.commit()
        self._ensure_dual_track_columns()
        mig_row = self._conn.execute("SELECT value_json FROM settings WHERE key = '_schema_mig_v'").fetchone()
        mig_v = int(json.loads(mig_row["value_json"])) if mig_row else 0
        if mig_v < 2:
            self._migrate_skillset_labels()
            self._backfill_unknown_titles()
        if mig_v < 3:
            self._fix_7k_dan_labels()
        if mig_v < 4:
            self._backfill_bg_paths()
            self._conn.execute(
                "INSERT INTO settings(key, value_json) VALUES('_schema_mig_v', '4') "
                "ON CONFLICT(key) DO UPDATE SET value_json='4'"
            )
            self._conn.commit()

    def _fix_7k_dan_labels(self) -> None:
        """Reformat any existing 7K plays that mistakenly got 4K Greek labels (α/β/δ/ε) during interpolation."""
        rows = self._conn.execute(
            "SELECT id, skillset, achieved_numeric, achieved_symbol, rc_skillset, rc_achieved_numeric "
            "FROM plays WHERE keys = 7 AND (achieved_numeric IS NOT NULL OR rc_achieved_numeric IS NOT NULL)"
        ).fetchall()
        updated = False
        for r in rows:
            upd: dict[str, Any] = {}
            sk = str(r["skillset"] or "stream")
            if r["achieved_numeric"] is not None:
                anum = float(r["achieved_numeric"])
                if sk == "ln":
                    f = format_ln_level_from_numeric(anum, key_count=7)
                else:
                    en = SKILLSET_INFO.get(sk, SKILLSET_INFO["stream"])["en"]
                    f = format_rc_level_from_numeric(anum, en, key_count=7)
                upd["achieved_symbol"] = f["symbol"]
                upd["achieved_tier"] = f["tier"]
                upd["achieved_badge"] = f["badge"]
                upd["achieved_full_badge"] = f["fullBadge"]
            rc_sk = str(r["rc_skillset"] or "")
            if rc_sk and r["rc_achieved_numeric"] is not None:
                rc_en = SKILLSET_INFO.get(rc_sk, SKILLSET_INFO["chord"])["en"]
                rf = format_rc_level_from_numeric(float(r["rc_achieved_numeric"]), rc_en, key_count=7)
                upd["rc_achieved_symbol"] = rf["symbol"]
                upd["rc_achieved_tier"] = rf["tier"]
                upd["rc_achieved_badge"] = rf["badge"]
                upd["rc_achieved_full_badge"] = rf["fullBadge"]
            if upd:
                cols = list(upd.keys())
                set_clause = ", ".join(f"{c} = ?" for c in cols)
                self._conn.execute(
                    f"UPDATE plays SET {set_clause} WHERE id = ?",
                    [upd[c] for c in cols] + [int(r["id"])],
                )
                updated = True
        if updated:
            self._conn.commit()

    def _ensure_dual_track_columns(self) -> None:
        existing = {r["name"] for r in self._conn.execute("PRAGMA table_info(plays)").fetchall()}
        add_cols = [
            ("rc_skillset", "TEXT NOT NULL DEFAULT ''"),
            ("rc_rate_diff", "TEXT NOT NULL DEFAULT ''"),
            ("rc_rate_badge", "TEXT NOT NULL DEFAULT ''"),
            ("rc_rate_numeric", "REAL"),
            ("rc_achieved_numeric", "REAL"),
            ("rc_achieved_symbol", "TEXT"),
            ("rc_achieved_tier", "TEXT"),
            ("rc_achieved_badge", "TEXT"),
            ("rc_achieved_full_badge", "TEXT"),
            ("rc_status", "TEXT NOT NULL DEFAULT ''"),
            ("rc_status_zh", "TEXT NOT NULL DEFAULT ''"),
            ("od_map", "REAL"),
            ("od_target", "REAL"),
            ("od_acc", "REAL"),
            ("od_source", "TEXT NOT NULL DEFAULT ''"),
        ]
        changed = False
        for col_name, col_def in add_cols:
            if col_name not in existing:
                self._conn.execute(f"ALTER TABLE plays ADD COLUMN {col_name} {col_def}")
                changed = True
        if changed:
            self._conn.commit()

    def _backfill_bg_paths(self) -> None:
        """Populate bg_path from local .osu [Events] for existing plays missing thumbnails."""
        rows = self._conn.execute(
            "SELECT id, beatmap_path FROM plays WHERE (bg_path IS NULL OR bg_path = '') AND beatmap_path != ''"
        ).fetchall()
        if not rows:
            return
        cache: dict[str, str] = {}
        updated = False
        for r in rows:
            bp = str(r["beatmap_path"] or "")
            if not bp:
                continue
            bg = cache.get(bp)
            if bg is None:
                bg = extract_bg_path_from_osu(bp)
                cache[bp] = bg
            if bg:
                self._conn.execute("UPDATE plays SET bg_path = ? WHERE id = ?", (bg, int(r["id"])))
                updated = True
        if updated:
            self._conn.commit()

    def _backfill_unknown_titles(self) -> None:
        """Fill real Title/Artist/Version/Creator from local .osu files for imported rows."""
        rows = self._conn.execute(
            "SELECT id, beatmap_path, title, artist, version, mapper, beatmap_id, set_id "
            "FROM plays WHERE (title LIKE '未知谱面%' OR version = 'Unknown') AND beatmap_path != ''"
        ).fetchall()
        if not rows:
            return
        cache: dict[str, dict[str, Any]] = {}
        updated = False
        for r in rows:
            path = str(r["beatmap_path"] or "")
            if not path or not os.path.isfile(path):
                continue
            meta = cache.get(path)
            if meta is None:
                meta = {"title": "", "artist": "", "version": "", "creator": "", "beatmap_id": 0, "set_id": 0}
                in_meta = False
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as f:
                        for raw in f:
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
                            if k == "title" and v and not meta["title"]:
                                meta["title"] = v
                            elif k == "titleunicode" and v:
                                meta["title"] = v
                            elif k == "artist" and v and not meta["artist"]:
                                meta["artist"] = v
                            elif k == "artistunicode" and v:
                                meta["artist"] = v
                            elif k == "version" and v:
                                meta["version"] = v
                            elif k == "creator" and v:
                                meta["creator"] = v
                            elif k == "beatmapid":
                                try:
                                    meta["beatmap_id"] = int(v)
                                except ValueError:
                                    pass
                            elif k == "beatmapsetid":
                                try:
                                    meta["set_id"] = int(v)
                                except ValueError:
                                    pass
                except Exception:
                    pass
                cache[path] = meta

            new_title = meta["title"] if meta["title"] and str(r["title"]).startswith("未知谱面") else r["title"]
            new_artist = meta["artist"] if meta["artist"] and not r["artist"] else r["artist"]
            new_version = meta["version"] if meta["version"] and r["version"] == "Unknown" else r["version"]
            new_mapper = meta["creator"] if meta["creator"] and not r["mapper"] else r["mapper"]
            new_bid = meta["beatmap_id"] if meta["beatmap_id"] and not r["beatmap_id"] else r["beatmap_id"]
            new_sid = meta["set_id"] if meta["set_id"] and not r["set_id"] else r["set_id"]
            if (new_title, new_artist, new_version, new_mapper, new_bid, new_sid) != (
                r["title"], r["artist"], r["version"], r["mapper"], r["beatmap_id"], r["set_id"]
            ):
                self._conn.execute(
                    "UPDATE plays SET title=?, artist=?, version=?, mapper=?, beatmap_id=?, set_id=? WHERE id=?",
                    (new_title, new_artist, new_version, new_mapper, new_bid, new_sid, r["id"]),
                )
                updated = True
        if updated:
            self._conn.commit()

    def _migrate_skillset_labels(self) -> None:
        """Normalize legacy English skillset prefixes in existing play rows:
        - chord (切): 'Chord ' / 'Stamina ' -> 'Stream '
        - stream (乱): 'Stream ' -> 'Speed '
        """
        cols = ("base_badge", "rate_badge", "achieved_badge", "achieved_full_badge")
        for col in cols:
            self._conn.execute(
                f"UPDATE plays SET {col} = 'Stream ' || SUBSTR({col}, 7) "
                f"WHERE skillset = 'chord' AND {col} LIKE 'Chord %'"
            )
            self._conn.execute(
                f"UPDATE plays SET {col} = 'Stream ' || SUBSTR({col}, 9) "
                f"WHERE skillset = 'chord' AND {col} LIKE 'Stamina %'"
            )
            self._conn.execute(
                f"UPDATE plays SET {col} = 'Speed ' || SUBSTR({col}, 8) "
                f"WHERE skillset = 'stream' AND {col} LIKE 'Stream %'"
            )
        self._conn.commit()

    # ---- Settings ----

    def get_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM settings").fetchall()
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value_json"])
            except Exception:
                pass
        return out

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_settings()
        with self._lock:
            for k, v in patch.items():
                if k in DEFAULT_SETTINGS:
                    current[k] = v
                    self._conn.execute(
                        "INSERT INTO settings(key, value_json) VALUES(?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )
            self._conn.commit()
        return current

    # ---- Persistent Beatmap Analysis Cache ----

    def get_cached_analysis(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM analysis_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload_json"])
        except Exception:
            return None

    def set_cached_analysis(self, cache_key: str, md5: str, payload: dict[str, Any]) -> None:
        now = int(time.time())
        text = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO analysis_cache(cache_key, md5, payload_json, updated_at) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (cache_key, md5 or "", text, now),
            )
            self._conn.commit()

    def clear_analysis_cache(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM analysis_cache")
            self._conn.commit()

    # ---- Daily Time & PC ----

    def add_daily_activity(
        self,
        *,
        date_key: str | None = None,
        online_delta_sec: int = 0,
        play_delta_sec: int = 0,
        pc_delta: int = 0,
        retry_delta: int = 0,
        completed_delta: int = 0,
    ) -> None:
        dkey = date_key or today_key()
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO daily_stats(
                    date_key, online_seconds, play_seconds, play_count, retry_count, completed_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date_key) DO UPDATE SET
                    online_seconds = online_seconds + excluded.online_seconds,
                    play_seconds = play_seconds + excluded.play_seconds,
                    play_count = play_count + excluded.play_count,
                    retry_count = retry_count + excluded.retry_count,
                    completed_count = completed_count + excluded.completed_count,
                    updated_at = excluded.updated_at
                """,
                (
                    dkey,
                    max(0, int(online_delta_sec)),
                    max(0, int(play_delta_sec)),
                    max(0, int(pc_delta)),
                    max(0, int(retry_delta)),
                    max(0, int(completed_delta)),
                    now,
                ),
            )
            self._conn.commit()

    def get_daily_stats_row(self, date_key: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM daily_stats WHERE date_key = ?",
                (date_key,),
            ).fetchone()
        if not row:
            return {
                "date_key": date_key,
                "online_seconds": 0,
                "play_seconds": 0,
                "play_count": 0,
                "retry_count": 0,
                "completed_count": 0,
            }
        return dict(row)

    # ---- Play Records ----

    def insert_play(self, rec: dict[str, Any]) -> int | None:
        """Insert a completed play record. Returns new row ID, or None if duplicate fingerprint."""
        now = int(rec.get("played_at") or time.time())
        dkey = rec.get("date_key") or datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        fp = rec.get("fingerprint")
        with self._lock:
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO plays(
                        played_at, date_key, client, fingerprint,
                        beatmap_md5, beatmap_path, bg_path, beatmap_id, set_id,
                        title, artist, version, mapper, keys,
                        skillset, sub_category, mode_tag, rate, mods_str,
                        is_score_v2, score_algo,
                        base_star, base_diff, base_badge, base_numeric,
                        rate_star, rate_diff, rate_badge, rate_numeric,
                        acc_v1, acc_v2, effective_acc, target_acc,
                        status, status_zh,
                        achieved_numeric, achieved_symbol, achieved_tier,
                        achieved_badge, achieved_full_badge,
                        geki, n300, katu, n100, n50, miss,
                        max_combo, score, duration_sec,
                        rc_skillset, rc_rate_diff, rc_rate_badge, rc_rate_numeric,
                        rc_achieved_numeric, rc_achieved_symbol, rc_achieved_tier,
                        rc_achieved_badge, rc_achieved_full_badge, rc_status, rc_status_zh,
                        od_map, od_target, od_acc, od_source
                    ) VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?,
                        ?, ?, ?,
                        ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?
                    )
                    """,
                    (
                        now,
                        dkey,
                        str(rec.get("client") or "stable"),
                        fp,
                        str(rec.get("beatmap_md5") or ""),
                        str(rec.get("beatmap_path") or ""),
                        str(rec.get("bg_path") or ""),
                        int(rec.get("beatmap_id") or 0),
                        int(rec.get("set_id") or 0),
                        str(rec.get("title") or "Unknown"),
                        str(rec.get("artist") or ""),
                        str(rec.get("version") or ""),
                        str(rec.get("mapper") or ""),
                        int(rec.get("keys") or 4),
                        str(rec.get("skillset") or "stream"),
                        str(rec.get("sub_category") or ""),
                        str(rec.get("mode_tag") or "RC"),
                        float(rec.get("rate") or 1.0),
                        str(rec.get("mods_str") or "NM"),
                        1 if rec.get("is_score_v2") else 0,
                        str(rec.get("score_algo") or "ScoreV1"),
                        float(rec.get("base_star") or 0.0),
                        str(rec.get("base_diff") or ""),
                        str(rec.get("base_badge") or ""),
                        rec.get("base_numeric"),
                        float(rec.get("rate_star") or 0.0),
                        str(rec.get("rate_diff") or ""),
                        str(rec.get("rate_badge") or ""),
                        rec.get("rate_numeric"),
                        float(rec.get("acc_v1") or 0.0),
                        float(rec.get("acc_v2") or 0.0),
                        float(rec.get("effective_acc") or 0.0),
                        float(rec.get("target_acc") or 96.0),
                        str(rec.get("status") or "practice"),
                        str(rec.get("status_zh") or "练习记录"),
                        rec.get("achieved_numeric"),
                        rec.get("achieved_symbol"),
                        rec.get("achieved_tier"),
                        rec.get("achieved_badge"),
                        rec.get("achieved_full_badge"),
                        int(rec.get("geki") or 0),
                        int(rec.get("n300") or 0),
                        int(rec.get("katu") or 0),
                        int(rec.get("n100") or 0),
                        int(rec.get("n50") or 0),
                        int(rec.get("miss") or 0),
                        int(rec.get("max_combo") or 0),
                        int(rec.get("score") or 0),
                        int(rec.get("duration_sec") or 0),
                        str(rec.get("rc_skillset") or ""),
                        str(rec.get("rc_rate_diff") or ""),
                        str(rec.get("rc_rate_badge") or ""),
                        rec.get("rc_rate_numeric"),
                        rec.get("rc_achieved_numeric"),
                        rec.get("rc_achieved_symbol"),
                        rec.get("rc_achieved_tier"),
                        rec.get("rc_achieved_badge"),
                        rec.get("rc_achieved_full_badge"),
                        str(rec.get("rc_status") or ""),
                        str(rec.get("rc_status_zh") or ""),
                        rec.get("od_map"),
                        rec.get("od_target"),
                        rec.get("od_acc"),
                        str(rec.get("od_source") or ""),
                    ),
                )
                self._conn.commit()
                return int(cur.lastrowid)
            except sqlite3.IntegrityError:
                return None

    def delete_play(self, play_id: int) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT date_key FROM plays WHERE id = ?", (play_id,)).fetchone()
            if not row:
                return False
            dkey = row["date_key"]
            self._conn.execute("DELETE FROM plays WHERE id = ?", (play_id,))
            self._conn.execute(
                "UPDATE daily_stats SET play_count = MAX(0, play_count - 1), "
                "completed_count = MAX(0, completed_count - 1) WHERE date_key = ?",
                (dkey,),
            )
            self._conn.commit()
            return True

    def update_play_skillset(
        self,
        play_id: int,
        new_skillset: str,
        re_eval_fields: dict[str, Any],
        extra_fields: dict[str, Any] | None = None,
    ) -> bool:
        if new_skillset not in SKILLSETS:
            return False
        upd: dict[str, Any] = {
            "skillset": new_skillset,
            "score_algo": re_eval_fields.get("score_algo"),
            "effective_acc": re_eval_fields.get("effective_acc"),
            "target_acc": re_eval_fields.get("target_acc"),
            "status": re_eval_fields.get("status"),
            "status_zh": re_eval_fields.get("status_zh"),
            "achieved_numeric": re_eval_fields.get("achieved_numeric"),
            "achieved_symbol": re_eval_fields.get("achieved_symbol"),
            "achieved_tier": re_eval_fields.get("achieved_tier"),
            "achieved_badge": re_eval_fields.get("achieved_badge"),
            "achieved_full_badge": re_eval_fields.get("achieved_full_badge"),
        }
        if new_skillset != "ln":
            upd.update(
                {
                    "rc_skillset": "",
                    "rc_rate_diff": "",
                    "rc_rate_badge": "",
                    "rc_rate_numeric": None,
                    "rc_achieved_numeric": None,
                    "rc_achieved_symbol": None,
                    "rc_achieved_tier": None,
                    "rc_achieved_badge": None,
                    "rc_achieved_full_badge": None,
                    "rc_status": "",
                    "rc_status_zh": "",
                }
            )
        if extra_fields:
            upd.update(extra_fields)
        return self.update_play_analysis(play_id, upd)

    def get_play_by_id(self, play_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM plays WHERE id = ?", (play_id,)).fetchone()
        return dict(row) if row else None

    # ---- Aggregations: Daily Best per Skillset, Career Peaks & Monthly Calendar ----

    @staticmethod
    def _project_ln_rc_candidate(row_dict: dict[str, Any], rc_pass_acc: float = 96.0) -> dict[str, Any]:
        """Project an LN play's secondary RC evaluation as a candidate for its RC skillset."""
        proj = dict(row_dict)
        proj["skillset"] = str(row_dict.get("rc_skillset") or "chord")
        proj["score_algo"] = "ScoreV1"
        proj["effective_acc"] = float(row_dict.get("acc_v1") or row_dict.get("effective_acc") or 0.0)
        proj["target_acc"] = float(rc_pass_acc)
        proj["status"] = str(row_dict.get("rc_status") or "interpolated")
        proj["status_zh"] = str(row_dict.get("rc_status_zh") or "常规折算")
        proj["achieved_numeric"] = row_dict.get("rc_achieved_numeric")
        proj["achieved_symbol"] = row_dict.get("rc_achieved_symbol")
        proj["achieved_tier"] = row_dict.get("rc_achieved_tier")
        proj["achieved_badge"] = row_dict.get("rc_achieved_badge")
        proj["achieved_full_badge"] = row_dict.get("rc_achieved_full_badge")
        proj["is_ln_rc_dual"] = True
        return proj

    @staticmethod
    def _is_better_candidate(cand: dict[str, Any], cur: dict[str, Any] | None) -> bool:
        if cur is None:
            return True
        c_num = float(cand.get("achieved_numeric") if cand.get("achieved_numeric") is not None else -999.0)
        b_num = float(cur.get("achieved_numeric") if cur.get("achieved_numeric") is not None else -999.0)
        if abs(c_num - b_num) > 1e-6:
            return c_num > b_num
        c_pass = 1 if cand.get("status") == "passed" else 0
        b_pass = 1 if cur.get("status") == "passed" else 0
        if c_pass != b_pass:
            return c_pass > b_pass
        return float(cand.get("effective_acc") or 0.0) > float(cur.get("effective_acc") or 0.0)

    def get_best_by_skillset_for_date(
        self, date_key: str, keys: int | None = None
    ) -> dict[str, dict[str, Any] | None]:
        result: dict[str, dict[str, Any] | None] = {k: None for k in SKILLSETS}
        settings = self.get_settings()
        dual_rc = bool(settings.get("ln_dual_track_rc", True))
        rc_pass_acc = float(settings.get("rc_pass_acc", 96.0))
        key_clause = " AND keys = ?" if keys else ""
        with self._lock:
            for sk in SKILLSETS:
                params: list[Any] = [date_key, sk]
                if keys:
                    params.append(int(keys))
                row = self._conn.execute(
                    f"""
                    SELECT * FROM plays
                    WHERE date_key = ? AND skillset = ? AND achieved_numeric IS NOT NULL{key_clause}
                    ORDER BY achieved_numeric DESC, (CASE WHEN status='passed' THEN 1 ELSE 0 END) DESC, effective_acc DESC
                    LIMIT 1
                    """,
                    params,
                ).fetchone()
                best = dict(row) if row else None
                if dual_rc and sk != "ln":
                    rc_row = self._conn.execute(
                        f"""
                        SELECT * FROM plays
                        WHERE date_key = ? AND skillset = 'ln' AND rc_skillset = ? AND rc_achieved_numeric IS NOT NULL{key_clause}
                        ORDER BY rc_achieved_numeric DESC, (CASE WHEN rc_status='passed' THEN 1 ELSE 0 END) DESC, acc_v1 DESC
                        LIMIT 1
                        """,
                        params,
                    ).fetchone()
                    if rc_row:
                        cand = self._project_ln_rc_candidate(dict(rc_row), rc_pass_acc=rc_pass_acc)
                        if self._is_better_candidate(cand, best):
                            best = cand
                result[sk] = best
        return result

    def get_career_peaks(self, keys: int | None = None) -> dict[str, Any]:
        peaks: dict[str, dict[str, Any] | None] = {k: None for k in SKILLSETS}
        settings = self.get_settings()
        dual_rc = bool(settings.get("ln_dual_track_rc", True))
        rc_pass_acc = float(settings.get("rc_pass_acc", 96.0))
        key_clause = " AND keys = ?" if keys else ""
        with self._lock:
            for sk in SKILLSETS:
                params: list[Any] = [sk]
                if keys:
                    params.append(int(keys))
                row = self._conn.execute(
                    f"""
                    SELECT * FROM plays
                    WHERE skillset = ? AND achieved_numeric IS NOT NULL{key_clause}
                    ORDER BY achieved_numeric DESC, (CASE WHEN status='passed' THEN 1 ELSE 0 END) DESC, effective_acc DESC, played_at ASC
                    LIMIT 1
                    """,
                    params,
                ).fetchone()
                best = dict(row) if row else None
                if dual_rc and sk != "ln":
                    rc_row = self._conn.execute(
                        f"""
                        SELECT * FROM plays
                        WHERE skillset = 'ln' AND rc_skillset = ? AND rc_achieved_numeric IS NOT NULL{key_clause}
                        ORDER BY rc_achieved_numeric DESC, (CASE WHEN rc_status='passed' THEN 1 ELSE 0 END) DESC, acc_v1 DESC, played_at ASC
                        LIMIT 1
                        """,
                        params,
                    ).fetchone()
                    if rc_row:
                        cand = self._project_ln_rc_candidate(dict(rc_row), rc_pass_acc=rc_pass_acc)
                        if self._is_better_candidate(cand, best):
                            best = cand
                peaks[sk] = best

            totals = self._conn.execute(
                """
                SELECT
                    COALESCE(SUM(online_seconds), 0) AS total_online_seconds,
                    COALESCE(SUM(play_seconds), 0) AS total_play_seconds,
                    COALESCE(SUM(play_count), 0) AS total_pc,
                    COUNT(CASE WHEN play_count > 0 OR online_seconds >= 60 THEN 1 END) AS active_days
                FROM daily_stats
                """
            ).fetchone()

            if keys:
                total_records = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM plays WHERE keys = ?", (int(keys),)
                ).fetchone()["cnt"]
            else:
                total_records = self._conn.execute("SELECT COUNT(*) AS cnt FROM plays").fetchone()["cnt"]

            key_rows = self._conn.execute(
                "SELECT keys, COUNT(*) AS cnt FROM plays GROUP BY keys"
            ).fetchall()
            key_counts = {str(int(r["keys"])): int(r["cnt"]) for r in key_rows}

        return {
            "keys_filter": int(keys) if keys else None,
            "key_counts": key_counts,
            "skillsets": SKILLSET_INFO,
            "peaks": peaks,
            "totals": {
                "total_online_seconds": int(totals["total_online_seconds"]) if totals else 0,
                "total_play_seconds": int(totals["total_play_seconds"]) if totals else 0,
                "total_pc": int(totals["total_pc"]) if totals else 0,
                "active_days": int(totals["active_days"]) if totals else 0,
                "total_recorded_plays": int(total_records),
            },
        }

    def get_skill_trend(self, keys: int | None = None) -> dict[str, Any]:
        """Return per-day best achieved level for every skillset (for the trend chart).

        Each day keeps only the best qualifying (passed/interpolated) play of each
        skillset, matching the Daily Best rules used by calendar/career peaks,
        including the LN -> RC dual-track projection when enabled.
        """
        settings = self.get_settings()
        dual_rc = bool(settings.get("ln_dual_track_rc", True))
        rc_pass_acc = float(settings.get("rc_pass_acc", 96.0))
        key_clause = " AND keys = ?" if keys else ""
        cols = (
            "id, played_at, date_key, keys, skillset, status, status_zh, "
            "achieved_numeric, achieved_symbol, achieved_tier, achieved_badge, "
            "effective_acc, acc_v1, acc_v2, target_acc, rate, title, version, "
            "beatmap_md5, bg_path, score_algo, "
            "rc_skillset, rc_status, rc_status_zh, rc_achieved_numeric, "
            "rc_achieved_symbol, rc_achieved_tier, rc_achieved_badge"
        )
        with self._lock:
            params: list[Any] = []
            if keys:
                params.append(int(keys))
            rows = self._conn.execute(
                f"""
                SELECT {cols} FROM plays
                WHERE (achieved_numeric IS NOT NULL OR rc_achieved_numeric IS NOT NULL){key_clause}
                ORDER BY date_key ASC, played_at ASC, id ASC
                """,
                params,
            ).fetchall()
            key_rows = self._conn.execute(
                "SELECT keys, COUNT(*) AS cnt FROM plays GROUP BY keys"
            ).fetchall()
            key_counts = {str(int(r["keys"])): int(r["cnt"]) for r in key_rows}

        daily_best: dict[str, dict[str, dict[str, Any]]] = {k: {} for k in SKILLSETS}
        for r in rows:
            rd = dict(r)
            dk = str(rd.get("date_key") or "")
            if not dk:
                continue
            sk = str(rd.get("skillset") or "stream")
            if sk in daily_best and rd.get("achieved_numeric") is not None:
                prev = daily_best[sk].get(dk)
                if self._is_better_candidate(rd, prev):
                    daily_best[sk][dk] = rd
            if (
                dual_rc
                and sk == "ln"
                and rd.get("rc_skillset")
                and rd.get("rc_achieved_numeric") is not None
            ):
                rc_sk = str(rd["rc_skillset"])
                if rc_sk in daily_best and rc_sk != "ln":
                    cand = self._project_ln_rc_candidate(rd, rc_pass_acc=rc_pass_acc)
                    prev = daily_best[rc_sk].get(dk)
                    if self._is_better_candidate(cand, prev):
                        daily_best[rc_sk][dk] = cand

        available_start = ""
        available_end = ""
        skillsets: dict[str, Any] = {}
        for sk in SKILLSETS:
            points: list[dict[str, Any]] = []
            for dk in sorted(daily_best[sk].keys()):
                rd = daily_best[sk][dk]
                points.append(
                    {
                        "date": dk,
                        "numeric": round(float(rd.get("achieved_numeric") or 0.0), 4),
                        "symbol": str(rd.get("achieved_symbol") or ""),
                        "badge": str(rd.get("achieved_badge") or ""),
                        "tier": str(rd.get("achieved_tier") or ""),
                        "status": str(rd.get("status") or ""),
                        "title": str(rd.get("title") or ""),
                        "version": str(rd.get("version") or ""),
                        "bg_path": str(rd.get("bg_path") or ""),
                        "beatmap_md5": str(rd.get("beatmap_md5") or ""),
                        "rate": float(rd.get("rate") or 1.0),
                        "acc": round(float(rd.get("effective_acc") or 0.0), 2),
                        "is_ln_rc_dual": bool(rd.get("is_ln_rc_dual")),
                    }
                )
            if points:
                available_start = available_start or points[0]["date"]
                available_end = max(available_end, points[-1]["date"])
            skillsets[sk] = {"daily": points}

        return {
            "keys_filter": int(keys) if keys else None,
            "key_counts": key_counts,
            "available_start": available_start,
            "available_end": available_end,
            "skillsets": skillsets,
        }

    def get_career_top_plays(
        self,
        skillset: str,
        keys: int | None = None,
        limit: int = 50,
        dedup_map: bool = True,
    ) -> dict[str, Any]:
        """Return Top-N strongest plays for a given skillset and key mode (4K/6K/7K/all)."""
        sk = skillset if skillset in SKILLSETS else "jack"
        settings = self.get_settings()
        dual_rc = bool(settings.get("ln_dual_track_rc", True))
        rc_pass_acc = float(settings.get("rc_pass_acc", 96.0))
        key_clause = " AND keys = ?" if keys else ""
        lim = max(5, min(200, int(limit or 50)))

        candidates: list[dict[str, Any]] = []
        with self._lock:
            params: list[Any] = [sk]
            if keys:
                params.append(int(keys))
            rows = self._conn.execute(
                f"""
                SELECT * FROM plays
                WHERE skillset = ? AND achieved_numeric IS NOT NULL{key_clause}
                ORDER BY achieved_numeric DESC, (CASE WHEN status='passed' THEN 1 ELSE 0 END) DESC, effective_acc DESC, played_at ASC
                LIMIT ?
                """,
                params + [lim * 4],
            ).fetchall()
            for r in rows:
                candidates.append(dict(r))

            if dual_rc and sk != "ln":
                rc_rows = self._conn.execute(
                    f"""
                    SELECT * FROM plays
                    WHERE skillset = 'ln' AND rc_skillset = ? AND rc_achieved_numeric IS NOT NULL{key_clause}
                    ORDER BY rc_achieved_numeric DESC, (CASE WHEN rc_status='passed' THEN 1 ELSE 0 END) DESC, acc_v1 DESC, played_at ASC
                    LIMIT ?
                    """,
                    params + [lim * 4],
                ).fetchall()
                for r in rc_rows:
                    candidates.append(self._project_ln_rc_candidate(dict(r), rc_pass_acc=rc_pass_acc))

        candidates.sort(
            key=lambda p: (
                -(float(p["achieved_numeric"]) if p.get("achieved_numeric") is not None else -999.0),
                0 if p.get("status") == "passed" else 1,
                -float(p.get("effective_acc") or 0.0),
                -float(p.get("rate_star") or 0.0),
                int(p.get("played_at") or 0),
            )
        )

        if dedup_map:
            seen_maps: set[tuple[str, float]] = set()
            filtered: list[dict[str, Any]] = []
            for p in candidates:
                mkey = (
                    str(p.get("beatmap_md5") or f"{p.get('title')}|{p.get('version')}"),
                    round(float(p.get("rate") or 1.0), 2),
                )
                if mkey in seen_maps:
                    continue
                seen_maps.add(mkey)
                filtered.append(p)
                if len(filtered) >= lim:
                    break
            plays = filtered
        else:
            plays = candidates[:lim]

        return {
            "skillset": sk,
            "keys_filter": int(keys) if keys else None,
            "dedup_map": bool(dedup_map),
            "total_candidates": len(candidates),
            "plays": plays,
        }

    def get_day_detail(self, date_key: str, keys: int | None = None) -> dict[str, Any]:
        stats = self.get_daily_stats_row(date_key)
        best_map = self.get_best_by_skillset_for_date(date_key, keys=keys)
        with self._lock:
            if keys:
                rows = self._conn.execute(
                    "SELECT * FROM plays WHERE date_key = ? AND keys = ? ORDER BY played_at DESC, id DESC",
                    (date_key, int(keys)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM plays WHERE date_key = ? ORDER BY played_at DESC, id DESC",
                    (date_key,),
                ).fetchall()
        plays = [dict(r) for r in rows]
        return {
            "date_key": date_key,
            "keys_filter": int(keys) if keys else None,
            "stats": stats,
            "best_by_skillset": best_map,
            "plays": plays,
        }

    def get_calendar_month(self, year: int, month: int, keys: int | None = None) -> dict[str, Any]:
        prefix = f"{year:04d}-{month:02d}-"
        settings = self.get_settings()
        dual_rc = bool(settings.get("ln_dual_track_rc", True))
        rc_pass_acc = float(settings.get("rc_pass_acc", 96.0))
        career = self.get_career_peaks(keys=keys)["peaks"]
        peak_play_sks: dict[int, list[str]] = {}
        for sk, p in career.items():
            if p:
                peak_play_sks.setdefault(int(p["id"]), []).append(sk)

        with self._lock:
            stat_rows = self._conn.execute(
                "SELECT * FROM daily_stats WHERE date_key LIKE ?",
                (prefix + "%",),
            ).fetchall()
            cols = (
                "id, date_key, skillset, status, achieved_numeric, achieved_symbol, "
                "achieved_tier, achieved_badge, achieved_full_badge, effective_acc, acc_v1, "
                "rate, title, version, rate_star, "
                "rc_skillset, rc_status, rc_status_zh, rc_achieved_numeric, rc_achieved_symbol, "
                "rc_achieved_tier, rc_achieved_badge, rc_achieved_full_badge"
            )
            if keys:
                play_rows = self._conn.execute(
                    f"SELECT {cols} FROM plays WHERE date_key LIKE ? AND keys = ? "
                    "ORDER BY achieved_numeric DESC, effective_acc DESC",
                    (prefix + "%", int(keys)),
                ).fetchall()
            else:
                play_rows = self._conn.execute(
                    f"SELECT {cols} FROM plays WHERE date_key LIKE ? "
                    "ORDER BY achieved_numeric DESC, effective_acc DESC",
                    (prefix + "%",),
                ).fetchall()

        days: dict[str, dict[str, Any]] = {}
        for r in stat_rows:
            dk = r["date_key"]
            days[dk] = {
                "date_key": dk,
                "online_seconds": int(r["online_seconds"]),
                "play_seconds": int(r["play_seconds"]),
                "play_count": int(r["play_count"]),
                "completed_count": int(r["completed_count"]),
                "total_logged": 0,
                "best_by_skillset": {},
                "career_peak_skillsets": [],
            }

        for r in play_rows:
            rd = dict(r)
            dk = rd["date_key"]
            if dk not in days:
                days[dk] = {
                    "date_key": dk,
                    "online_seconds": 0,
                    "play_seconds": 0,
                    "play_count": 0,
                    "completed_count": 0,
                    "total_logged": 0,
                    "best_by_skillset": {},
                    "career_peak_skillsets": [],
                }
            d = days[dk]
            d["total_logged"] += 1
            sk = rd["skillset"]
            for p_sk in peak_play_sks.get(int(rd["id"]), []):
                if p_sk not in d["career_peak_skillsets"]:
                    d["career_peak_skillsets"].append(p_sk)
            if rd["achieved_numeric"] is not None:
                prev = d["best_by_skillset"].get(sk)
                if self._is_better_candidate(rd, prev):
                    d["best_by_skillset"][sk] = rd
            if dual_rc and sk == "ln" and rd.get("rc_skillset") and rd.get("rc_achieved_numeric") is not None:
                rc_sk = str(rd["rc_skillset"])
                rc_cand = self._project_ln_rc_candidate(rd, rc_pass_acc=rc_pass_acc)
                prev_rc = d["best_by_skillset"].get(rc_sk)
                if self._is_better_candidate(rc_cand, prev_rc):
                    d["best_by_skillset"][rc_sk] = rc_cand

        # Preserve total_play_count (all keys) and key_play_count (current key filter)
        for d in days.values():
            if d["play_count"] < d["total_logged"]:
                d["play_count"] = d["total_logged"]
            d["total_play_count"] = d["play_count"]
            d["key_play_count"] = d["total_logged"] if keys else d["play_count"]

        return {
            "year": year,
            "month": month,
            "keys_filter": int(keys) if keys else None,
            "days": days,
        }

    # ---- Historical Importer Helpers ----

    def get_all_fingerprints(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT fingerprint FROM plays WHERE fingerprint IS NOT NULL AND fingerprint != ''"
            ).fetchall()
        return {str(r["fingerprint"]) for r in rows}

    def get_missing_map_fingerprints(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, fingerprint FROM plays WHERE status = 'missing_map' AND fingerprint IS NOT NULL AND fingerprint != ''"
            ).fetchall()
        return {str(r["fingerprint"]): int(r["id"]) for r in rows}

    def count_missing_map_plays(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM plays WHERE status = 'missing_map'"
            ).fetchone()
        return int(row["cnt"] or 0) if row else 0

    def get_missing_map_plays(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM plays WHERE status = 'missing_map' ORDER BY played_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def count_recomputable_plays(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM plays WHERE status != 'missing_map'"
            ).fetchone()
        return int(row["cnt"] or 0) if row else 0

    def get_recomputable_plays(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM plays WHERE status != 'missing_map' ORDER BY played_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def count_cached_only_plays(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM plays WHERE beatmap_path LIKE '%osu_cache%'"
            ).fetchone()
        return int(row["cnt"] or 0) if row else 0

    def get_cached_only_plays(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM plays WHERE beatmap_path LIKE '%osu_cache%' ORDER BY played_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_play_analysis(self, play_id: int, fields: dict[str, Any]) -> bool:
        if not fields:
            return False
        cols = list(fields.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        vals = [fields[c] for c in cols] + [play_id]
        with self._lock:
            cur = self._conn.execute(f"UPDATE plays SET {set_clause} WHERE id = ?", vals)
            self._conn.commit()
            return cur.rowcount > 0

    def ensure_daily_counts_at_least(self, date_key: str, min_delta: int) -> None:
        now = int(time.time())
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM plays WHERE date_key = ?", (date_key,)
            ).fetchone()
            logged = max(int(row["cnt"] or 0) if row else 0, int(min_delta))
            self._conn.execute(
                """
                INSERT INTO daily_stats(date_key, online_seconds, play_seconds, play_count, retry_count, completed_count, updated_at)
                VALUES(?, 0, 0, ?, 0, ?, ?)
                ON CONFLICT(date_key) DO UPDATE SET
                    play_count = MAX(play_count, excluded.play_count),
                    completed_count = MAX(completed_count, excluded.completed_count),
                    updated_at = excluded.updated_at
                """,
                (date_key, logged, logged, now),
            )
            self._conn.commit()
