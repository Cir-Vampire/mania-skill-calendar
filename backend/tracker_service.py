"""Background osu!mania game tracker, persistent Node MMA worker bridge & offline preview manager.

Performance & Anti-Lag Architecture:
  - Spawns `node backend/analyzer_worker.mjs` ONCE at BELOW_NORMAL_PRIORITY_CLASS so Windows
    always schedules osu!.exe's audio and render threads ahead of analysis.
  - Persistent SQLite + in-memory cache keyed by (beatmap_md5, algo, rate, od_flag, cvt_flag, classic).
  - Adaptive polling:
      * Song Select / Menu: 200 ms (instant difficulty preview on song switch)
      * Active Gameplay:    500 ms (Gameplay Quiet Mode — zero analysis jobs, minimal 64-byte read)
      * osu! Offline:      2200 ms (near-zero idle CPU)
  - Accurate Play Count (PC), Play Duration & Anti-False-Record State Machine:
      * Only records a play on `resultScreen` when preceded by an actual non-replay, non-Auto/Relax
        `play` session on that beatmap (preventing false logs when clicking historical leaderboard scores!).
      * Counts retries / mid-song quits (played >= 8s or >= 20 hits) toward Today's PC without
        creating noisy score rows.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import queue
import shutil
import subprocess
import threading
import time
from typing import Any

from .db import CalendarDB, today_key
from .od_recalc import compute_od_normalized_acc
from .osu_reader import OsuReader, parse_osu_header_quick
from .skill_rating import compute_accuracies, evaluate_ln_rc_secondary, evaluate_play_achievement

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_NO_WINDOW = 0x08000000
DISALLOWED_MODS = {"AT", "CN", "RX", "AP"}


def _find_node_executable() -> str:
    """Locate node.exe via PATH or common Windows install locations."""
    found = shutil.which("node")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        r"C:\Program Files\nodejs\node.exe",
        r"C:\Program Files (x86)\nodejs\node.exe",
        os.path.join(local_app, "Programs", "nodejs", "node.exe") if local_app else "",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return "node"


class NodeAnalyzerBridge:
    """Thread-safe bridge to persistent `node analyzer_worker.mjs` subprocess with hang timeout."""

    def __init__(self, worker_script: str, request_timeout_s: float = 15.0):
        self.worker_script = worker_script
        self.request_timeout_s = float(request_timeout_s)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._req_id = 0

    def _kill_proc_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
            try:
                self._proc.wait(timeout=1.5)
            except Exception:
                pass
            self._proc = None
        self._stdout_queue = queue.Queue()

    def _start_reader_thread(self, proc: subprocess.Popen[str], out_q: queue.Queue[str | None]) -> None:
        def _reader() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    out_q.put(line)
            except Exception:
                pass
            finally:
                out_q.put(None)

        threading.Thread(target=_reader, daemon=True, name="mma-stdout-reader").start()

    def _ensure_proc(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._kill_proc_locked()
        creationflags = BELOW_NORMAL_PRIORITY_CLASS | CREATE_NO_WINDOW
        node_bin = _find_node_executable()
        proc = subprocess.Popen(
            [node_bin, self.worker_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=creationflags,
        )
        out_q: queue.Queue[str | None] = queue.Queue()
        self._start_reader_thread(proc, out_q)
        # Wait for ready banner with timeout
        try:
            banner = out_q.get(timeout=10.0)
            if banner is None:
                self._proc = proc
                self._kill_proc_locked()
                raise RuntimeError("Analyzer worker exited during startup")
        except queue.Empty:
            self._proc = proc
            self._kill_proc_locked()
            raise TimeoutError("Analyzer worker startup timed out")
        self._proc = proc
        self._stdout_queue = out_q
        return self._proc

    def analyze(self, payload: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        wait_s = self.request_timeout_s if timeout_s is None else float(timeout_s)
        with self._lock:
            proc = self._ensure_proc()
            out_q = self._stdout_queue
            # Drain any stale lines before sending a new request
            while not out_q.empty():
                try:
                    out_q.get_nowait()
                except queue.Empty:
                    break
            self._req_id += 1
            rid = self._req_id
            msg = json.dumps({"id": rid, "payload": payload}, ensure_ascii=False) + "\n"
            assert proc.stdin is not None
            try:
                proc.stdin.write(msg)
                proc.stdin.flush()
            except Exception as exc:
                self._kill_proc_locked()
                raise RuntimeError(f"Analyzer worker write failed: {exc}") from exc

            deadline = time.monotonic() + wait_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill_proc_locked()
                    raise TimeoutError(f"Analyzer worker timed out after {wait_s:.1f}s")
                try:
                    line = out_q.get(timeout=remaining)
                except queue.Empty:
                    self._kill_proc_locked()
                    raise TimeoutError(f"Analyzer worker timed out after {wait_s:.1f}s")
                if line is None:
                    self._kill_proc_locked()
                    raise RuntimeError("Analyzer worker exited unexpectedly")
                try:
                    resp = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if resp.get("id") == rid:
                    if not resp.get("ok"):
                        raise RuntimeError(str(resp.get("error") or "Analysis failed"))
                    return resp["data"]

    def close(self) -> None:
        with self._lock:
            self._kill_proc_locked()


class ManiaTrackerService:
    def __init__(self, app_dir: str, workspace_root: str):
        self.app_dir = app_dir
        self.workspace_root = workspace_root
        self.data_dir = os.path.join(app_dir, "data")
        self.offsets_dir = os.path.join(app_dir, "offsets")
        self.db = CalendarDB(os.path.join(self.data_dir, "mania_calendar.db"))
        self.reader = OsuReader(self.offsets_dir, self.data_dir)
        self.analyzer = NodeAnalyzerBridge(os.path.join(app_dir, "backend", "analyzer_worker.mjs"))

        self._state_lock = threading.RLock()
        self._analysis_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._inflight_key: str = ""

        # Live runtime state exposed to Main UI & Topmost Overlay
        self.live_snapshot: dict[str, Any] = {
            "connected": False,
            "transport": "none",
            "client": None,
            "state": "offline",
            "discovered_dirs": self.reader.get_discovered_dirs(),
        }
        self.current_analysis: dict[str, Any] | None = None
        self.analysis_loading: bool = False
        self.preview_map: dict[str, Any] | None = None  # Offline preview selection
        self.last_recorded_play: dict[str, Any] | None = None
        self.event_seq: int = 1

        # Active play session tracking (anti-false-result & PC counter)
        self._active_run: dict[str, Any] | None = None
        self._result_settle_ticks: int = 0
        self._result_prev_hits: dict[str, int] | None = None
        self._left_play_at: float = 0.0
        self._unflushed_online_sec: float = 0.0
        self._unflushed_play_sec: float = 0.0
        self._last_flush_ts: float = time.time()
        self._last_tick_ts: float = time.time()
        self._last_live_time_ms: int = 0

        self._stop_event = threading.Event()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name="osu-poller")
        self._worker_thread = threading.Thread(target=self._analysis_loop, daemon=True, name="mma-worker")

    def start(self) -> None:
        # Pre-warm persistent Node MMA worker asynchronously so first song analysis is instant!
        threading.Thread(target=self._prewarm_analyzer, daemon=True, name="mma-prewarm").start()
        self._poll_thread.start()
        self._worker_thread.start()

    def _prewarm_analyzer(self) -> None:
        try:
            self.analyzer._ensure_proc()
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        self._flush_timers(force=True)
        self.analyzer.close()

    # ---- Beatmap Analysis Caching & Dispatch ----

    def make_analysis_key(
        self,
        md5: str,
        osu_path: str,
        algo: str,
        rate: float,
        od_flag: Any,
        cvt_flag: Any,
        classic_mod: bool,
    ) -> str:
        ident = md5 or hashlib.md5(osu_path.encode("utf-8", errors="ignore")).hexdigest()
        return f"v6|{ident}|{algo}|{rate:.4f}|{od_flag or 'none'}|{cvt_flag or 'none'}|{1 if classic_mod else 0}"

    def bump_seq(self) -> None:
        self.event_seq += 1

    def analyze_sync(
        self,
        *,
        osu_path: str,
        md5: str = "",
        rate: float = 1.0,
        od_flag: Any = None,
        cvt_flag: Any = None,
        classic_mod: bool = False,
        algo: str | None = None,
        with_graph: bool = True,
    ) -> dict[str, Any]:
        if not osu_path or not os.path.isfile(osu_path):
            raise FileNotFoundError(f"Beatmap file not found: {osu_path}")
        if not md5:
            with open(osu_path, "rb") as f:
                md5 = hashlib.md5(f.read()).hexdigest()
        settings = self.db.get_settings()
        use_algo = algo or str(settings.get("estimator_algorithm") or "Mixed")
        ckey = self.make_analysis_key(md5, osu_path, use_algo, rate, od_flag, cvt_flag, classic_mod)
        cached = self.db.get_cached_analysis(ckey)
        if cached is not None:
            return cached
        res = self.analyzer.analyze(
            {
                "osuPath": osu_path,
                "md5": md5,
                "estimatorAlgorithm": use_algo,
                "speedRate": rate,
                "odFlag": od_flag,
                "cvtFlag": cvt_flag,
                "classicMod": classic_mod,
                "withGraph": with_graph,
            }
        )
        self.db.set_cached_analysis(ckey, md5, res)
        return res

    def _request_async_analysis(self, snap: dict[str, Any]) -> None:
        osu_path = str(snap.get("osu_path") or "")
        if not osu_path or not os.path.isfile(osu_path):
            return
        if int(snap.get("mode", 3)) != 3:
            # Non-mania map selected
            with self._state_lock:
                self.current_analysis = None
                self.analysis_loading = False
            return

        settings = self.db.get_settings()
        algo = str(settings.get("estimator_algorithm") or "Mixed")
        md5 = str(snap.get("md5") or "")
        if not md5:
            try:
                with open(osu_path, "rb") as f:
                    md5 = hashlib.md5(f.read()).hexdigest()
            except OSError:
                return

        rate = float(snap.get("rate") or 1.0)
        od_flag = snap.get("od_flag")
        cvt_flag = snap.get("cvt_flag")
        classic_mod = bool(snap.get("classic_mod", False))
        ckey = self.make_analysis_key(md5, osu_path, algo, rate, od_flag, cvt_flag, classic_mod)

        with self._state_lock:
            if self.current_analysis and self.current_analysis.get("_cache_key") == ckey:
                return
            cached = self.db.get_cached_analysis(ckey)
            if cached is not None:
                cached["_cache_key"] = ckey
                self.current_analysis = cached
                self.analysis_loading = False
                self.event_seq += 1
                return
            if self._inflight_key == ckey:
                return
            self._inflight_key = ckey
            self.analysis_loading = True

        self._analysis_queue.put(
            {
                "cache_key": ckey,
                "osu_path": osu_path,
                "md5": md5,
                "algo": algo,
                "rate": rate,
                "od_flag": od_flag,
                "cvt_flag": cvt_flag,
                "classic_mod": classic_mod,
            }
        )

    def _analysis_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = self._analysis_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            # Drain to latest queued job if user scrolled rapidly through songs!
            while not self._analysis_queue.empty():
                try:
                    job = self._analysis_queue.get_nowait()
                except queue.Empty:
                    break
            try:
                res = self.analyze_sync(
                    osu_path=job["osu_path"],
                    md5=job["md5"],
                    rate=job["rate"],
                    od_flag=job["od_flag"],
                    cvt_flag=job["cvt_flag"],
                    classic_mod=job["classic_mod"],
                    algo=job["algo"],
                )
                res["_cache_key"] = job["cache_key"]
                with self._state_lock:
                    if self._inflight_key == job["cache_key"]:
                        self.current_analysis = res
                        self.analysis_loading = False
                        self._inflight_key = ""
                        self.event_seq += 1
            except Exception:
                with self._state_lock:
                    if self._inflight_key == job["cache_key"]:
                        self.analysis_loading = False
                        self._inflight_key = ""

    # ---- Main Adaptive Polling Loop ----

    def _poll_loop(self) -> None:
        self._last_tick_ts = time.time()
        while not self._stop_event.is_set():
            now = time.time()
            dt = max(0.0, min(3.0, now - self._last_tick_ts))
            self._last_tick_ts = now

            settings = self.db.get_settings()
            snap = self.reader.poll(
                prefer_tosu=bool(settings.get("prefer_tosu", True)),
                tosu_endpoint=str(settings.get("tosu_endpoint") or "127.0.0.1:24050"),
                custom_songs_dir=str(settings.get("custom_songs_dir") or ""),
                custom_lazer_files_dir=str(settings.get("custom_lazer_files_dir") or ""),
            ) or {"connected": False, "state": "offline", "phase": "empty-snap"}

            connected = bool(snap.get("connected"))
            state_name = str(snap.get("state") or "offline")

            if connected:
                self._unflushed_online_sec += dt
                if state_name == "play" and not snap.get("replay"):
                    live_ms = int(snap.get("live_time_ms") or 0)
                    clock_moving = live_ms != self._last_live_time_ms
                    self._last_live_time_ms = live_ms
                    if clock_moving and not snap.get("paused"):
                        self._unflushed_play_sec += dt

            self._flush_timers(force=False)

            with self._state_lock:
                self.live_snapshot = snap

            if connected:
                # Gameplay Quiet Mode: only queue new beatmap analysis outside active gameplay
                # (or once right on entering play if somehow not yet analyzed).
                if state_name != "play" or self.current_analysis is None:
                    self._request_async_analysis(snap)
                self._step_play_state_machine(snap, dt, settings)

            # Adaptive sleep interval: fast 25Hz telemetry during active gameplay,
            # snappy 10Hz song-select detection, and relaxed 1.2s wait when offline.
            if not connected:
                sleep_s = 1.2
            elif state_name == "play":
                sleep_s = 0.04
            else:
                sleep_s = 0.10

            self._stop_event.wait(sleep_s)

    def _flush_timers(self, force: bool = False) -> None:
        now = time.time()
        if not force and (now - self._last_flush_ts < 12.0):
            return
        on_s = int(self._unflushed_online_sec)
        pl_s = int(self._unflushed_play_sec)
        if on_s > 0 or pl_s > 0:
            self._unflushed_online_sec -= on_s
            self._unflushed_play_sec -= pl_s
            self.db.add_daily_activity(
                date_key=today_key(),
                online_delta_sec=on_s,
                play_delta_sec=pl_s,
            )
        self._last_flush_ts = now

    def _step_play_state_machine(self, snap: dict[str, Any], dt: float, settings: dict[str, Any]) -> None:
        state_name = str(snap.get("state") or "")
        is_mania = int(snap.get("mode", 3)) == 3
        is_replay = bool(snap.get("replay", False))
        mod_codes = set(snap.get("mod_codes") or [])
        disallowed = bool(mod_codes & DISALLOWED_MODS)

        if state_name == "play" and is_mania and not is_replay and not disallowed:
            self._left_play_at = 0.0
            hits = snap.get("hits") or {}
            acc_cur = compute_accuracies(hits)
            total_hits = acc_cur["total_hits"]
            live_ms = int(snap.get("live_time_ms") or 0)
            session_ptr = int(snap.get("score_session_ptr") or 0)
            md5 = str(snap.get("md5") or "")

            if self._active_run is None:
                self._active_run = {
                    "started_at": time.time(),
                    "md5": md5,
                    "osu_path": snap.get("osu_path") or "",
                    "bg_path": snap.get("bg_path") or "",
                    "snap": dict(snap),
                    "session_ptr": session_ptr,
                    "elapsed_sec": dt,
                    "max_live_ms": live_ms,
                    "last_live_ms": live_ms,
                    "max_hits": total_hits,
                    "last_hits": dict(hits),
                }
            else:
                # Detect mid-play Retry (Quick Retry `~` key: score_base changes or clock rewinds > 3.5s)
                ptr_changed = session_ptr != 0 and self._active_run["session_ptr"] != 0 and session_ptr != self._active_run["session_ptr"]
                clock_rewound = (self._active_run["last_live_ms"] - live_ms > 3500) and live_ms < 5000
                map_changed = md5 != self._active_run["md5"]

                if ptr_changed or clock_rewound or map_changed:
                    if self._active_run["elapsed_sec"] >= 8.0 or self._active_run["max_hits"] >= 20:
                        self.db.add_daily_activity(date_key=today_key(), pc_delta=1, retry_delta=1)
                        with self._state_lock:
                            self.event_seq += 1
                    self._active_run = {
                        "started_at": time.time(),
                        "md5": md5,
                        "osu_path": snap.get("osu_path") or "",
                        "bg_path": snap.get("bg_path") or "",
                        "snap": dict(snap),
                        "session_ptr": session_ptr,
                        "elapsed_sec": dt,
                        "max_live_ms": live_ms,
                        "last_live_ms": live_ms,
                        "max_hits": total_hits,
                        "last_hits": dict(hits),
                    }
                else:
                    self._active_run["elapsed_sec"] += dt
                    self._active_run["last_live_ms"] = live_ms
                    if live_ms > self._active_run["max_live_ms"]:
                        self._active_run["max_live_ms"] = live_ms
                    if total_hits >= self._active_run["max_hits"]:
                        self._active_run["max_hits"] = total_hits
                        self._active_run["last_hits"] = dict(hits)
                    self._active_run["snap"] = dict(snap)
            return

        if state_name == "resultScreen" and self._active_run is not None:
            self._left_play_at = 0.0
            run = self._active_run
            # Note: self._active_run was ALREADY verified as not-replay and allowed-mods during `play`.
            # Do NOT discard it on tick 1 of resultScreen if osu!stable's result_base hasn't settled yet!
            res_hits = {k: int(v or 0) for k, v in (snap.get("hits") or {}).items()}
            res_total = sum(res_hits.values())
            play_hits = {k: int(v or 0) for k, v in (run.get("last_hits") or {}).items()}
            play_total = sum(play_hits.values())
            total_notes = int((self.current_analysis or {}).get("totalNotes") or 0)

            # Wait 2 consecutive stable ticks on resultScreen (~200-300ms) so osu!stable's
            # RankingScreen finishes populating Score before we read it (fixes stale/garbage reads!).
            self._result_settle_ticks += 1
            hits_settled = (
                self._result_settle_ticks >= 2
                and self._result_prev_hits is not None
                and res_hits == self._result_prev_hits
                and res_total > 0
            )
            self._result_prev_hits = dict(res_hits)
            if not hits_settled and self._result_settle_ticks < 6:
                return

            self._active_run = None
            self._result_settle_ticks = 0
            self._result_prev_hits = None

            # Sanity-check resultScreen hits & mods against end-of-play snapshot
            max_sane_by_notes = (total_notes * 2.35 + 120) if total_notes > 0 else 25000
            max_sane_by_play = (play_total * 1.45 + 120) if play_total > 0 else 25000
            res_hits_sane = (
                res_total > 0
                and res_total <= max_sane_by_notes
                and res_total <= max_sane_by_play
                and all(0 <= v <= 25000 for v in res_hits.values())
            )
            # Detect impossible std-only mods in osu!mania (e.g. SO/TD/AP garbage XOR)
            res_mod_codes = set(snap.get("mod_codes") or [])
            impossible_mania_mods = bool(res_mod_codes & ({"SO", "TD", "AP"} | DISALLOWED_MODS))

            final_hits = res_hits if res_hits_sane else play_hits
            final_snap = dict(snap)
            if (not res_hits_sane or impossible_mania_mods) and run.get("snap"):
                # Fall back to authoritative play-phase mods/rate/score
                ps = run["snap"]
                final_snap["rate"] = ps.get("rate", 1.0)
                final_snap["mods_str"] = ps.get("mods_str", "NM")
                final_snap["mod_codes"] = ps.get("mod_codes", [])
                final_snap["od_flag"] = ps.get("od_flag")
                final_snap["cvt_flag"] = ps.get("cvt_flag")
                final_snap["classic_mod"] = ps.get("classic_mod", False)
                final_snap["is_score_v2"] = ps.get("is_score_v2", False)
                if not res_hits_sane:
                    final_snap["max_combo"] = ps.get("max_combo", 0)
                    final_snap["score"] = ps.get("score", 0)

            if sum(final_hits.values()) == 0:
                return
            self._record_completed_play(snap=final_snap, run=run, hits=final_hits, settings=settings)
            return

        # Left play without hitting resultScreen yet: wait 1.5s grace window in case of
        # transient state frames between play -> resultScreen (especially at 25Hz polling!).
        if state_name not in ("play", "resultScreen") and self._active_run is not None:
            now_t = time.time()
            if self._left_play_at <= 0.0:
                self._left_play_at = now_t
                return
            if now_t - self._left_play_at < 1.5:
                return

            run = self._active_run
            self._active_run = None
            self._left_play_at = 0.0
            self._result_settle_ticks = 0
            self._result_prev_hits = None

            # If player reached the very end of the chart before exiting quickly, still record it!
            ps = run.get("snap") or {}
            last_obj_ms = int(ps.get("last_object_ms") or 0)
            play_hits = {k: int(v or 0) for k, v in (run.get("last_hits") or {}).items()}
            total_notes = int((self.current_analysis or {}).get("totalNotes") or 0)
            reached_end = (
                (last_obj_ms > 0 and int(run.get("max_live_ms") or 0) >= last_obj_ms - 2500)
                or (total_notes > 0 and sum(play_hits.values()) >= int(total_notes * 0.92))
            )
            if reached_end and sum(play_hits.values()) > 0:
                self._record_completed_play(snap=dict(ps), run=run, hits=play_hits, settings=settings)
            elif run["elapsed_sec"] >= 8.0 or run["max_hits"] >= 20:
                self.db.add_daily_activity(date_key=today_key(), pc_delta=1, retry_delta=1)
                with self._state_lock:
                    self.event_seq += 1

    def _record_completed_play(
        self,
        *,
        snap: dict[str, Any],
        run: dict[str, Any],
        hits: dict[str, Any],
        settings: dict[str, Any],
    ) -> dict[str, Any] | None:
        osu_path = str(snap.get("osu_path") or run.get("osu_path") or "")
        md5 = str(snap.get("md5") or run.get("md5") or "")
        rate = float(snap.get("rate") or run["snap"].get("rate") or 1.0)
        od_flag = snap.get("od_flag") if snap.get("od_flag") is not None else run["snap"].get("od_flag")
        cvt_flag = snap.get("cvt_flag") if snap.get("cvt_flag") is not None else run["snap"].get("cvt_flag")
        classic_mod = bool(snap.get("classic_mod", run["snap"].get("classic_mod", False)))
        is_sv2 = bool(snap.get("is_score_v2", run["snap"].get("is_score_v2", False)))

        analysis = self.current_analysis
        cur_a_rate = float(((analysis or {}).get("current") or {}).get("rate") or 0.0)
        if not analysis or (md5 and analysis.get("md5") != md5) or abs(cur_a_rate - rate) > 1e-3:
            if osu_path and os.path.isfile(osu_path):
                try:
                    analysis = self.analyze_sync(
                        osu_path=osu_path,
                        md5=md5,
                        rate=rate,
                        od_flag=od_flag,
                        cvt_flag=cvt_flag,
                        classic_mod=classic_mod,
                    )
                except Exception:
                    analysis = None

        skillset = str((analysis or {}).get("skillset") or "stream")
        k_cnt = int((analysis or {}).get("columnCount") or snap.get("keys") or 4)
        od_info = compute_od_normalized_acc(
            skillset=skillset,
            keys=k_cnt,
            hits=hits,
            base_od=(analysis or {}).get("od"),
            od_flag=od_flag,
            rate=rate,
            osu_path=osu_path,
            rules=settings,
        )
        eval_res = evaluate_play_achievement(
            skillset=skillset,
            analysis=analysis or {},
            hits=hits,
            is_score_v2=is_sv2,
            rules=settings,
            od_override=od_info,
        )
        rc_sec = evaluate_ln_rc_secondary(analysis=analysis or {}, hits=hits, rules=settings) or {}

        now_ts = int(time.time())
        dkey = today_key()
        # 15-second bucket fingerprint prevents duplicate inserts across ticks
        fp_raw = f"{md5}|{rate:.3f}|{eval_res['geki']}|{eval_res['n300']}|{eval_res['katu']}|{eval_res['n100']}|{eval_res['n50']}|{eval_res['miss']}|{now_ts // 15}"
        fp = hashlib.sha1(fp_raw.encode("utf-8")).hexdigest()

        base_blk = (analysis or {}).get("base") or {}
        cur_blk = (analysis or {}).get("current") or {}

        record = {
            "played_at": now_ts,
            "date_key": dkey,
            "client": snap.get("client") or "stable",
            "fingerprint": fp,
            "beatmap_md5": md5,
            "beatmap_path": osu_path,
            "bg_path": snap.get("bg_path") or run.get("bg_path") or "",
            "beatmap_id": snap.get("beatmap_id") or 0,
            "set_id": snap.get("set_id") or 0,
            "title": snap.get("title") or run["snap"].get("title") or "Unknown",
            "artist": snap.get("artist") or run["snap"].get("artist") or "",
            "version": snap.get("version") or run["snap"].get("version") or "",
            "mapper": snap.get("mapper") or run["snap"].get("mapper") or "",
            "keys": int((analysis or {}).get("columnCount") or snap.get("keys") or 4),
            "skillset": eval_res["skillset"],
            "sub_category": str((analysis or {}).get("subCategory") or ""),
            "mode_tag": str((analysis or {}).get("modeTag") or "RC"),
            "rate": rate,
            "mods_str": snap.get("mods_str") or run["snap"].get("mods_str") or "NM",
            "is_score_v2": is_sv2,
            "score_algo": eval_res["score_algo"],
            "base_star": float(base_blk.get("star") or 0.0),
            "base_diff": str(base_blk.get("estDiff") or ""),
            "base_badge": str(base_blk.get("badge") or ""),
            "base_numeric": (base_blk.get("primary") or {}).get("numeric"),
            "rate_star": float(cur_blk.get("star") or 0.0),
            "rate_diff": str(cur_blk.get("estDiff") or ""),
            "rate_badge": str(cur_blk.get("badge") or ""),
            "rate_numeric": (cur_blk.get("primary") or {}).get("numeric"),
            "acc_v1": eval_res["acc_v1"],
            "acc_v2": eval_res["acc_v2"],
            "effective_acc": eval_res["effective_acc"],
            "target_acc": eval_res["target_acc"],
            "status": eval_res["status"],
            "status_zh": eval_res["status_zh"],
            "achieved_numeric": eval_res["achieved_numeric"],
            "achieved_symbol": eval_res["achieved_symbol"],
            "achieved_tier": eval_res["achieved_tier"],
            "achieved_badge": eval_res["achieved_badge"],
            "achieved_full_badge": eval_res["achieved_full_badge"],
            "geki": eval_res["geki"],
            "n300": eval_res["n300"],
            "katu": eval_res["katu"],
            "n100": eval_res["n100"],
            "n50": eval_res["n50"],
            "miss": eval_res["miss"],
            "max_combo": int(snap.get("max_combo") or 0),
            "score": int(snap.get("score") or 0),
            "duration_sec": int(round(run.get("elapsed_sec") or 0)),
            "od_map": (od_info or {}).get("od_map"),
            "od_target": (od_info or {}).get("od_target"),
            "od_acc": (od_info or {}).get("od_acc"),
            "od_source": (od_info or {}).get("od_source") or "",
            **rc_sec,
        }

        row_id = self.db.insert_play(record)
        if row_id is not None:
            record["id"] = row_id
            self.db.add_daily_activity(date_key=dkey, pc_delta=1, completed_delta=1)
            with self._state_lock:
                self.last_recorded_play = record
                self.event_seq += 1
            return record
        return None

    # ---- Manual / Offline Beatmap Preview & Simulated Score Entry ----

    def list_local_preview_maps(self, query: str = "", limit: int = 80) -> list[dict[str, Any]]:
        """List mania .osu beatmaps from workspace packs & detected osu! Songs folder for offline preview."""
        q = query.strip().lower()
        results: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        # 1. Workspace local packs
        for entry in sorted(os.listdir(self.workspace_root)):
            full_dir = os.path.join(self.workspace_root, entry)
            if not os.path.isdir(full_dir) or entry in ("jack-studio", "mania-skill-calendar", "hitsound", "node_modules"):
                continue
            for opath in sorted(glob.glob(os.path.join(full_dir, "*.osu"))):
                if len(results) >= limit:
                    return results
                if q and q not in os.path.basename(opath).lower():
                    continue
                hdr = parse_osu_header_quick(opath)
                if hdr.get("mode") != 3 or int(hdr.get("last_object_ms") or 0) <= 0 or "delete" in os.path.basename(opath).lower():
                    continue
                seen_paths.add(os.path.abspath(opath))
                bg_p = os.path.join(full_dir, hdr["background"]) if hdr.get("background") else ""
                results.append(
                    {
                        "osu_path": os.path.abspath(opath),
                        "bg_path": bg_p if os.path.isfile(bg_p) else "",
                        "title": hdr["title"] or os.path.basename(opath),
                        "artist": hdr["artist"],
                        "version": hdr["version"],
                        "mapper": hdr["creator"],
                        "keys": hdr["keys"],
                        "source": "本地谱包",
                    }
                )

        # 2. osu!stable Songs directory (lightweight top-level scan)
        settings = self.db.get_settings()
        songs_dir = str(settings.get("custom_songs_dir") or "").strip() or self.reader.get_discovered_dirs().get("stable_songs_dir") or ""
        if songs_dir and os.path.isdir(songs_dir) and len(results) < limit:
            try:
                with os.scandir(songs_dir) as it:
                    for folder_entry in it:
                        if not folder_entry.is_dir():
                            continue
                        if q and q not in folder_entry.name.lower():
                            continue
                        for opath in glob.glob(os.path.join(folder_entry.path, "*.osu")):
                            ap = os.path.abspath(opath)
                            if ap in seen_paths:
                                continue
                            hdr = parse_osu_header_quick(ap)
                            if hdr.get("mode") != 3 or int(hdr.get("last_object_ms") or 0) <= 0:
                                continue
                            seen_paths.add(ap)
                            bg_p = os.path.join(folder_entry.path, hdr["background"]) if hdr.get("background") else ""
                            results.append(
                                {
                                    "osu_path": ap,
                                    "bg_path": bg_p if os.path.isfile(bg_p) else "",
                                    "title": hdr["title"] or folder_entry.name,
                                    "artist": hdr["artist"],
                                    "version": hdr["version"],
                                    "mapper": hdr["creator"],
                                    "keys": hdr["keys"],
                                    "source": "osu! Songs",
                                }
                            )
                            if len(results) >= limit:
                                return results
            except OSError:
                pass

        return results

    def select_offline_preview(self, osu_path: str, rate: float = 1.0, od_flag: Any = None, cvt_flag: Any = None) -> dict[str, Any]:
        hdr = parse_osu_header_quick(osu_path)
        analysis = self.analyze_sync(
            osu_path=osu_path,
            rate=rate,
            od_flag=od_flag,
            cvt_flag=cvt_flag,
            classic_mod=False,
        )
        bg_path = os.path.join(os.path.dirname(osu_path), hdr["background"]) if hdr.get("background") else ""
        preview = {
            "osu_path": osu_path,
            "bg_path": bg_path if os.path.isfile(bg_path) else "",
            "title": hdr["title"] or os.path.basename(osu_path),
            "artist": hdr["artist"],
            "version": hdr["version"],
            "mapper": hdr["creator"],
            "keys": analysis["columnCount"],
            "rate": rate,
            "mods_str": "NM" if abs(rate - 1.0) < 1e-3 else f"{rate:.2f}x",
            "analysis": analysis,
        }
        with self._state_lock:
            self.preview_map = preview
            if not self.live_snapshot.get("connected"):
                self.current_analysis = analysis
            self.event_seq += 1
        return preview

    def record_manual_play(
        self,
        *,
        osu_path: str,
        rate: float = 1.0,
        acc_pct: float = 96.2,
        is_score_v2: bool = False,
        date_key: str | None = None,
    ) -> dict[str, Any]:
        """Allow manual score logging or offline testing with real beatmap difficulty calculation."""
        hdr = parse_osu_header_quick(osu_path)
        with open(osu_path, "rb") as f:
            md5 = hashlib.md5(f.read()).hexdigest()
        analysis = self.analyze_sync(osu_path=osu_path, md5=md5, rate=rate)
        total_notes = max(100, int(analysis.get("totalNotes") or 500))
        is_ln = analysis.get("skillset") == "ln"
        use_v2 = bool(is_score_v2 or is_ln)

        # Synthesize realistic 6-bucket judgment counts matching the given accuracy percentage
        clamped_acc = max(50.0, min(100.0, float(acc_pct)))
        if use_v2:
            # Solve 305*geki + 300*n300 + 200*katu + 0*miss ~= (clamped_acc/100)*305*N
            miss = max(0, int(round(total_notes * max(0.0, (98.5 - clamped_acc) * 0.004))))
            katu = max(0, int(round(total_notes * max(0.0, (99.4 - clamped_acc) * 0.018))))
            n100 = max(0, int(round(total_notes * max(0.0, (97.5 - clamped_acc) * 0.008))))
            rem = max(0, total_notes - miss - katu - n100)
            target_pts = (clamped_acc / 100.0) * 305.0 * total_notes - (200 * katu + 100 * n100)
            # 305*geki + 300*(rem - geki) = 300*rem + 5*geki = target_pts
            geki = int(round((target_pts - 300 * rem) / 5.0))
            if geki < 0:
                # Need more 200s/100s to lower accuracy accurately
                geki = 0
                n300 = max(0, int(round((target_pts - 200 * rem) / 100.0)))
                katu += max(0, rem - n300)
            else:
                geki = min(rem, geki)
                n300 = rem - geki
        else:
            # ScoreV1: 300*(geki+n300) + 200*katu + 100*n100 = (clamped_acc/100)*300*N
            miss = max(0, int(round(total_notes * max(0.0, (97.0 - clamped_acc) * 0.005))))
            rem = max(0, total_notes - miss)
            deficit_pts = max(0.0, 300.0 * rem - (clamped_acc / 100.0) * 300.0 * total_notes)
            katu = min(rem, int(round(deficit_pts / 100.0)))
            hit300_all = max(0, rem - katu)
            geki = int(round(hit300_all * 0.72))
            n300 = hit300_all - geki
            n100 = 0

        hits = {"geki": geki, "300": n300, "katu": katu, "100": n100, "50": 0, "0": miss}
        settings = self.db.get_settings()
        eval_res = evaluate_play_achievement(
            skillset=str(analysis.get("skillset") or "stream"),
            analysis=analysis,
            hits=hits,
            is_score_v2=use_v2,
            rules=settings,
        )
        rc_sec = evaluate_ln_rc_secondary(analysis=analysis, hits=hits, rules=settings) or {}

        now_ts = int(time.time())
        dkey = date_key or today_key()
        bg_p = os.path.join(os.path.dirname(osu_path), hdr["background"]) if hdr.get("background") else ""
        fp = hashlib.sha1(f"manual|{md5}|{rate}|{acc_pct}|{now_ts}|{time.perf_counter_ns()}".encode()).hexdigest()

        base_blk = analysis.get("base") or {}
        cur_blk = analysis.get("current") or {}

        rec = {
            "played_at": now_ts,
            "date_key": dkey,
            "client": "manual",
            "fingerprint": fp,
            "beatmap_md5": md5,
            "beatmap_path": osu_path,
            "bg_path": bg_p if os.path.isfile(bg_p) else "",
            "beatmap_id": 0,
            "set_id": 0,
            "title": hdr["title"] or os.path.basename(osu_path),
            "artist": hdr["artist"],
            "version": hdr["version"],
            "mapper": hdr["creator"],
            "keys": int(analysis.get("columnCount") or 4),
            "skillset": eval_res["skillset"],
            "sub_category": str(analysis.get("subCategory") or ""),
            "mode_tag": str(analysis.get("modeTag") or "RC"),
            "rate": rate,
            "mods_str": ("SV2" if use_v2 else "NM") if abs(rate - 1.0) < 1e-3 else f"{'SV2+' if use_v2 else ''}{rate:.2f}x",
            "is_score_v2": use_v2,
            "score_algo": eval_res["score_algo"],
            "base_star": float(base_blk.get("star") or 0.0),
            "base_diff": str(base_blk.get("estDiff") or ""),
            "base_badge": str(base_blk.get("badge") or ""),
            "base_numeric": (base_blk.get("primary") or {}).get("numeric"),
            "rate_star": float(cur_blk.get("star") or 0.0),
            "rate_diff": str(cur_blk.get("estDiff") or ""),
            "rate_badge": str(cur_blk.get("badge") or ""),
            "rate_numeric": (cur_blk.get("primary") or {}).get("numeric"),
            "acc_v1": eval_res["acc_v1"],
            "acc_v2": eval_res["acc_v2"],
            "effective_acc": eval_res["effective_acc"],
            "target_acc": eval_res["target_acc"],
            "status": eval_res["status"],
            "status_zh": eval_res["status_zh"],
            "achieved_numeric": eval_res["achieved_numeric"],
            "achieved_symbol": eval_res["achieved_symbol"],
            "achieved_tier": eval_res["achieved_tier"],
            "achieved_badge": eval_res["achieved_badge"],
            "achieved_full_badge": eval_res["achieved_full_badge"],
            "geki": eval_res["geki"],
            "n300": eval_res["n300"],
            "katu": eval_res["katu"],
            "n100": eval_res["n100"],
            "n50": eval_res["n50"],
            "miss": eval_res["miss"],
            "max_combo": total_notes - miss,
            "score": int(round((eval_res["effective_acc"] / 100.0) * 1_000_000)),
            "duration_sec": max(30, int((hdr.get("last_object_ms", 90000) - hdr.get("first_object_ms", 0)) / 1000 / max(0.5, rate))),
            **rc_sec,
        }

        row_id = self.db.insert_play(rec)
        if row_id is not None:
            rec["id"] = row_id
            self.db.add_daily_activity(
                date_key=dkey,
                play_delta_sec=rec["duration_sec"],
                pc_delta=1,
                completed_delta=1,
            )
            with self._state_lock:
                self.last_recorded_play = rec
                self.event_seq += 1
        return rec

    def get_live_payload(self) -> dict[str, Any]:
        with self._state_lock:
            snap = dict(self.live_snapshot)
            analysis = self.current_analysis
            loading = self.analysis_loading
            preview = self.preview_map
            last_play = self.last_recorded_play
            seq = self.event_seq

        dkey = today_key()
        today_stats = self.db.get_daily_stats_row(dkey)
        # Include unflushed in-memory seconds for smooth real-time clock!
        today_stats["online_seconds"] += int(self._unflushed_online_sec)
        today_stats["play_seconds"] += int(self._unflushed_play_sec)
        today_best = self.db.get_best_by_skillset_for_date(dkey)

        # Live accuracy during play/results
        live_acc = compute_accuracies(snap.get("hits")) if snap.get("connected") else None

        # Active beatmap metadata (live osu! takes priority; falls back to offline preview)
        if snap.get("connected") and snap.get("osu_path"):
            active_map = {
                "source": f"osu!{snap.get('client') or 'stable'}",
                "state": snap.get("state"),
                "title": snap.get("title") or "Unknown",
                "artist": snap.get("artist") or "",
                "version": snap.get("version") or "",
                "mapper": snap.get("mapper") or "",
                "keys": snap.get("keys") or (analysis or {}).get("columnCount") or 4,
                "rate": snap.get("rate") or 1.0,
                "mods_str": snap.get("mods_str") or "NM",
                "is_score_v2": bool(snap.get("is_score_v2")),
                "osu_path": snap.get("osu_path") or "",
                "bg_path": snap.get("bg_path") or "",
                "live_time_ms": snap.get("live_time_ms") or 0,
                "last_object_ms": snap.get("last_object_ms") or 0,
            }
        elif preview:
            active_map = {
                "source": "离线预览",
                "state": "preview",
                "title": preview["title"],
                "artist": preview["artist"],
                "version": preview["version"],
                "mapper": preview["mapper"],
                "keys": preview["keys"],
                "rate": preview["rate"],
                "mods_str": preview["mods_str"],
                "is_score_v2": False,
                "osu_path": preview["osu_path"],
                "bg_path": preview["bg_path"],
                "live_time_ms": 0,
                "last_object_ms": 0,
            }
            if analysis is None:
                analysis = preview.get("analysis")
        else:
            active_map = None

        return {
            "seq": seq,
            "today_key": dkey,
            "connection": {
                "connected": bool(snap.get("connected")),
                "transport": snap.get("transport") or "none",
                "client": snap.get("client"),
                "state": snap.get("state") or "offline",
                "phase": snap.get("phase") or "",
                "discovered_dirs": snap.get("discovered_dirs") or self.reader.get_discovered_dirs(),
            },
            "active_map": active_map,
            "analysis_loading": loading,
            "analysis": analysis,
            "live_acc": live_acc,
            "live_telemetry": snap.get("live_telemetry") if snap.get("connected") else None,
            "keybinds": snap.get("keybinds") or self.reader.stable_keybinds,
            "today_stats": today_stats,
            "today_best": today_best,
            "last_recorded_play": last_play,
        }
