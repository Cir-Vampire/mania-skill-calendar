"""Local HTTP Server & Native Overlay Controller for Mania Skill Calendar.

Serves the React osu!lazer calendar frontend from `dist/`, runs the background
`ManiaTrackerService` (osu!stable/lazer memory reader + persistent MMA Node worker + SQLite),
and manages the toggleable Always-on-Top native WPF overlay (`overlay/OverlayHost.exe`).
"""

from __future__ import annotations

import argparse
import datetime
import http.server
import json
import mimetypes
import os
import re
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

from backend.od_recalc import compute_od_normalized_acc
from backend.osu_importer import OsuHistoryImporter
from backend.scores_recovery import recover_stable_scores_db
from backend.skill_rating import SKILLSETS, SKILLSET_INFO, evaluate_play_achievement
from backend.thumb_cache import get_or_create_thumbnail
from backend.tracker_service import ManiaTrackerService
from backend.version import APP_VERSION, GITHUB_LATEST_RELEASE_API, GITHUB_RELEASES_URL

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(APP_DIR)
DIST_DIR = os.path.join(APP_DIR, "dist")
OVERLAY_DIR = os.path.join(APP_DIR, "overlay")
OVERLAY_EXE = os.path.join(OVERLAY_DIR, "OverlayHost.exe")
OVERLAY_CS = os.path.join(OVERLAY_DIR, "OverlayHost.cs")
DEFAULT_PORT = 8788


class OverlayManager:
    """Manages the native frameless Always-on-Top WPF overlay window process."""

    def __init__(self, port: int):
        self.port = port
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self.topmost: bool = True
        self.click_through: bool = False

    def ensure_compiled(self) -> bool:
        if os.path.isfile(OVERLAY_EXE):
            # Recompile only if .cs source is newer than .exe
            if not os.path.isfile(OVERLAY_CS) or os.path.getmtime(OVERLAY_EXE) >= os.path.getmtime(OVERLAY_CS):
                return True
        if not os.path.isfile(OVERLAY_CS):
            return False
        csc = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
        wpf_dir = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\WPF"
        if not os.path.isfile(csc):
            return False
        os.makedirs(OVERLAY_DIR, exist_ok=True)
        ico_path = os.path.join(OVERLAY_DIR, "app.ico")
        cmd = [
            csc,
            "/nologo",
            "/codepage:65001",
            "/target:winexe",
            "/optimize+",
            f"/out:{OVERLAY_EXE}",
            *([f"/win32icon:{ico_path}"] if os.path.isfile(ico_path) else []),
            f"/r:{os.path.join(wpf_dir, 'PresentationFramework.dll')}",
            f"/r:{os.path.join(wpf_dir, 'PresentationCore.dll')}",
            f"/r:{os.path.join(wpf_dir, 'WindowsBase.dll')}",
            "/r:System.Xaml.dll",
            "/r:System.Web.Extensions.dll",
            "/r:System.Net.Http.dll",
            OVERLAY_CS,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        return res.returncode == 0 and os.path.isfile(OVERLAY_EXE)

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def open(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            if not self.ensure_compiled():
                return False
            self._proc = subprocess.Popen(
                [OVERLAY_EXE, f"http://127.0.0.1:{self.port}"],
                cwd=OVERLAY_DIR,
            )
            return True

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None

    def toggle(self) -> bool:
        if self.is_running():
            self.close()
            return False
        return self.open()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.is_running(),
            "topmost": self.topmost,
            "click_through": self.click_through,
        }


class AppContext:
    def __init__(self, port: int):
        self.port = port
        self.tracker = ManiaTrackerService(APP_DIR, WORKSPACE_ROOT)
        self.overlay = OverlayManager(port)
        self.importer = OsuHistoryImporter(self.tracker.db, self.tracker, APP_DIR)


# ---- GitHub latest-release check ----
_UPDATE_CACHE_TTL_SEC = 600.0
_UPDATE_CACHE_LOCK = threading.Lock()
_UPDATE_CACHE: dict[str, Any] = {"data": None, "ts": 0.0}


def _parse_version_tuple(version: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(version or ""))[:4]]
    return tuple(nums) if nums else (0,)


def _fetch_latest_github_release() -> dict[str, Any]:
    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"ManiaSkillCalendar/{APP_VERSION}",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not isinstance(raw, dict):
        raise ValueError("Unexpected GitHub API response")
    tag = str(raw.get("tag_name") or "").strip()
    assets = []
    for a in raw.get("assets") or []:
        if not isinstance(a, dict):
            continue
        assets.append(
            {
                "name": str(a.get("name") or ""),
                "size": int(a.get("size") or 0),
                "download_url": str(a.get("browser_download_url") or ""),
            }
        )
    return {
        "tag_name": tag,
        "latest_version": tag.lstrip("vV"),
        "release_name": str(raw.get("name") or tag),
        "release_url": str(raw.get("html_url") or GITHUB_RELEASES_URL),
        "published_at": str(raw.get("published_at") or ""),
        "notes": str(raw.get("body") or ""),
        "assets": assets,
    }


def check_for_update(force: bool = False) -> dict[str, Any]:
    """Compare APP_VERSION with the latest GitHub Release tag (cached for 10 minutes)."""
    now = time.time()
    with _UPDATE_CACHE_LOCK:
        cached = _UPDATE_CACHE.get("data")
        if (
            not force
            and isinstance(cached, dict)
            and now - float(_UPDATE_CACHE.get("ts") or 0.0) < _UPDATE_CACHE_TTL_SEC
        ):
            out = dict(cached)
            out["cached"] = True
            return out
    try:
        rel = _fetch_latest_github_release()
        current_t = _parse_version_tuple(APP_VERSION)
        latest_t = _parse_version_tuple(rel["latest_version"])
        has_update = latest_t > current_t
        out: dict[str, Any] = {
            "ok": True,
            "current_version": APP_VERSION,
            "has_update": has_update,
            "is_latest": not has_update,
            "checked_at": int(now),
            "cached": False,
            **rel,
        }
        with _UPDATE_CACHE_LOCK:
            _UPDATE_CACHE["data"] = out
            _UPDATE_CACHE["ts"] = now
        return out
    except Exception as exc:
        return {
            "ok": False,
            "current_version": APP_VERSION,
            "has_update": False,
            "is_latest": False,
            "error": f"无法连接 GitHub 检查更新：{exc}",
            "release_url": GITHUB_RELEASES_URL,
            "checked_at": int(now),
            "cached": False,
        }


CTX: AppContext | None = None


class CalendarHTTPHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=DIST_DIR, **kwargs)

    def _send_json(self, obj: Any, status: int = 200) -> None:
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 2 * 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8", errors="replace"))

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        assert CTX is not None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/live":
            data = CTX.tracker.get_live_payload()
            data["overlay"] = CTX.overlay.status()
            self._send_json(data)
            return

        def _parse_keys_param() -> int | None:
            raw = (qs.get("keys") or [""])[0].strip().lower()
            if not raw or raw in ("all", "0"):
                return None
            try:
                v = int(raw)
                return v if 1 <= v <= 18 else None
            except ValueError:
                return None

        if path == "/api/calendar":
            today = datetime.date.today()
            year = int((qs.get("year") or [today.year])[0])
            month = int((qs.get("month") or [today.month])[0])
            month = max(1, min(12, month))
            self._send_json(CTX.tracker.db.get_calendar_month(year, month, keys=_parse_keys_param()))
            return

        if path == "/api/day":
            dkey = (qs.get("date") or [datetime.date.today().strftime("%Y-%m-%d")])[0]
            self._send_json(CTX.tracker.db.get_day_detail(dkey, keys=_parse_keys_param()))
            return

        if path == "/api/career":
            self._send_json(CTX.tracker.db.get_career_peaks(keys=_parse_keys_param()))
            return

        if path == "/api/career/top":
            sk = (qs.get("skillset") or ["jack"])[0].strip().lower()
            limit = int((qs.get("limit") or ["50"])[0])
            dedup = (qs.get("dedup") or ["1"])[0].strip().lower() not in ("0", "false", "no")
            self._send_json(
                CTX.tracker.db.get_career_top_plays(
                    skillset=sk,
                    keys=_parse_keys_param(),
                    limit=limit,
                    dedup_map=dedup,
                )
            )
            return

        if path == "/api/settings":
            st = CTX.tracker.db.get_settings()
            st["discovered_dirs"] = CTX.tracker.reader.get_discovered_dirs()
            st["overlay"] = CTX.overlay.status()
            st["app_version"] = APP_VERSION
            self._send_json(st)
            return

        if path == "/api/update/check":
            force = (qs.get("force") or ["0"])[0].strip().lower() in ("1", "true", "yes")
            self._send_json(check_for_update(force=force))
            return

        if path == "/api/preview-maps":
            q = (qs.get("q") or [""])[0]
            limit = min(200, max(10, int((qs.get("limit") or ["80"])[0])))
            self._send_json({"maps": CTX.tracker.list_local_preview_maps(q, limit)})
            return

        if path == "/api/bg":
            bg_path = (qs.get("path") or [""])[0]
            self._serve_background_image(bg_path)
            return

        if path == "/api/thumb":
            bg_path = (qs.get("path") or [""])[0]
            md5_key = (qs.get("md5") or [""])[0]
            self._serve_thumbnail_image(bg_path, md5_key)
            return

        if path == "/api/import/status":
            self._send_json(CTX.importer.get_status())
            return

        if path == "/api/import/scan-status":
            self._send_json(CTX.importer.get_scan_status())
            return

        if path == "/api/open-main":
            webbrowser.open(f"http://127.0.0.1:{CTX.port}")
            self._send_json({"ok": True})
            return

        # SPA fallback
        rel = path.lstrip("/")
        if not path.startswith("/api") and (not rel or not os.path.exists(os.path.join(DIST_DIR, rel))):
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self) -> None:
        assert CTX is not None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, status=400)
            return

        if path == "/api/settings":
            had_algo_change = (
                "estimator_algorithm" in body
                and body["estimator_algorithm"] != CTX.tracker.db.get_settings().get("estimator_algorithm")
            )
            updated = CTX.tracker.db.update_settings(body)
            if had_algo_change:
                CTX.tracker.current_analysis = None
                CTX.tracker.event_seq += 1
            elif "ln_dual_track_rc" in body:
                CTX.tracker.event_seq += 1
            if "overlay_topmost" in body:
                CTX.overlay.topmost = bool(body["overlay_topmost"])
            if "overlay_click_through" in body:
                CTX.overlay.click_through = bool(body["overlay_click_through"])
            updated["overlay"] = CTX.overlay.status()
            updated["app_version"] = APP_VERSION
            self._send_json({"ok": True, "settings": updated})
            return

        if path == "/api/overlay":
            action = str(body.get("action") or "toggle")
            if action == "open":
                ok = CTX.overlay.open()
                CTX.tracker.db.update_settings({"overlay_enabled": ok})
            elif action == "close":
                CTX.overlay.close()
                CTX.tracker.db.update_settings({"overlay_enabled": False})
            elif action == "toggle":
                running = CTX.overlay.toggle()
                CTX.tracker.db.update_settings({"overlay_enabled": running})
            elif action == "set_topmost":
                CTX.overlay.topmost = bool(body.get("value", True))
                CTX.tracker.db.update_settings({"overlay_topmost": CTX.overlay.topmost})
            elif action == "set_click_through":
                CTX.overlay.click_through = bool(body.get("value", False))
                CTX.tracker.db.update_settings({"overlay_click_through": CTX.overlay.click_through})
            self._send_json({"ok": True, "overlay": CTX.overlay.status()})
            return

        if path == "/api/preview-select":
            osu_path = str(body.get("osu_path") or "")
            rate = max(0.5, min(2.5, float(body.get("rate") or 1.0)))
            od_flag = body.get("od_flag")
            cvt_flag = body.get("cvt_flag")
            try:
                res = CTX.tracker.select_offline_preview(osu_path, rate=rate, od_flag=od_flag, cvt_flag=cvt_flag)
                self._send_json({"ok": True, "preview": res})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if path == "/api/manual-play":
            osu_path = str(body.get("osu_path") or "")
            rate = max(0.5, min(2.5, float(body.get("rate") or 1.0)))
            acc_pct = max(50.0, min(100.0, float(body.get("acc_pct") or 96.2)))
            is_sv2 = bool(body.get("is_score_v2", False))
            date_key = body.get("date_key") or None
            try:
                rec = CTX.tracker.record_manual_play(
                    osu_path=osu_path,
                    rate=rate,
                    acc_pct=acc_pct,
                    is_score_v2=is_sv2,
                    date_key=date_key,
                )
                self._send_json({"ok": True, "play": rec})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        if path == "/api/play-delete":
            pid = int(body.get("id") or 0)
            ok = CTX.tracker.db.delete_play(pid)
            CTX.tracker.event_seq += 1
            self._send_json({"ok": ok})
            return

        if path == "/api/play-retag":
            pid = int(body.get("id") or 0)
            new_sk = str(body.get("skillset") or "")
            row = CTX.tracker.db.get_play_by_id(pid)
            if not row or new_sk not in SKILLSETS:
                self._send_json({"ok": False, "error": "Record or skillset invalid"}, status=400)
                return
            hits = {
                "geki": row["geki"],
                "300": row["n300"],
                "katu": row["katu"],
                "100": row["n100"],
                "50": row["n50"],
                "0": row["miss"],
            }
            mods_str = str(row.get("mods_str") or "NM")
            od_flag = "HR" if "HR" in mods_str else ("EZ" if "EZ" in mods_str else None)
            is_sv2 = bool(row.get("is_score_v2"))
            k_cnt = int(row.get("keys") or 4)
            # Re-analyze if beatmap file still exists so LN vs RC primary numeric is accurate
            analysis: dict[str, Any] = {}
            if row.get("beatmap_path") and os.path.isfile(row["beatmap_path"]):
                try:
                    analysis = CTX.tracker.analyze_sync(
                        osu_path=row["beatmap_path"],
                        md5=row.get("beatmap_md5") or "",
                        rate=float(row.get("rate") or 1.0),
                        od_flag=od_flag,
                        classic_mod=not is_sv2,
                        with_graph=False,
                    )
                except Exception:
                    analysis = {}
            if analysis:
                # Pick the difficulty block matching the requested skillset (LN vs RC/Vibro)
                cur_blk = dict(analysis.get("current") or {})
                picked = cur_blk.get("ln") if (new_sk == "ln" and cur_blk.get("ln")) else cur_blk.get("rc")
                if picked:
                    cur_blk["primary"] = picked
                    analysis = {**analysis, "current": cur_blk}
                k_cnt = int(analysis.get("columnCount") or k_cnt)
            else:
                analysis = {
                    "columnCount": k_cnt,
                    "od": row.get("od_map"),
                    "totalNotes": row["geki"] + row["n300"] + row["katu"] + row["n100"] + row["n50"] + row["miss"],
                    "current": {
                        "primary": {
                            "numeric": row.get("rate_numeric"),
                            "symbol": None,
                            "tier": None,
                        }
                    },
                }
            settings = CTX.tracker.db.get_settings()
            od_info = compute_od_normalized_acc(
                skillset=new_sk,
                keys=k_cnt,
                hits=hits,
                base_od=analysis.get("od") if analysis.get("od") is not None else row.get("od_map"),
                od_flag=od_flag,
                rate=float(row.get("rate") or 1.0),
                osu_path=str(row.get("beatmap_path") or ""),
                rules=settings,
            )
            ev = evaluate_play_achievement(
                skillset=new_sk,
                analysis=analysis,
                hits=hits,
                is_score_v2=is_sv2,
                rules=settings,
                od_override=od_info,
            )
            extra_upd: dict[str, Any] = {
                "od_map": (od_info or {}).get("od_map"),
                "od_target": (od_info or {}).get("od_target"),
                "od_acc": (od_info or {}).get("od_acc"),
                "od_source": (od_info or {}).get("od_source") or "",
            }
            ok = CTX.tracker.db.update_play_skillset(pid, new_sk, ev, extra_fields=extra_upd)
            CTX.tracker.event_seq += 1
            self._send_json({"ok": ok, "evaluated": ev})
            return

        if path == "/api/import/scan":
            osu_dir = str(body.get("osu_dir") or "")
            self._send_json(CTX.importer.start_scan(osu_dir))
            return

        if path == "/api/import/browse":
            initial_dir = str(body.get("initial_dir") or "")
            selected = _pick_windows_folder(initial_dir)
            self._send_json({"ok": bool(selected), "path": selected})
            return

        if path == "/api/import/start":
            raw_excl = body.get("exclude_players")
            exclude_players = (
                [str(x) for x in raw_excl if x is not None]
                if isinstance(raw_excl, list)
                else []
            )
            res = CTX.importer.start_import(
                osu_dir=str(body.get("osu_dir") or ""),
                player_filter=str(body.get("player_filter") or ""),
                exclude_players=exclude_players,
                fetch_missing_online=bool(body.get("fetch_missing_online", False)),
                missing_download_mode=str(body.get("missing_download_mode") or ""),
                reanalyze_missing_only=bool(body.get("reanalyze_missing_only", False)),
                upgrade_cached_to_osz_only=bool(body.get("upgrade_cached_to_osz_only", False)),
                recompute_all_existing=bool(body.get("recompute_all_existing", False)),
                client_target=str(body.get("client_target") or "stable"),
            )
            self._send_json(res)
            return

        if path == "/api/import/open-lazer-osz":
            os.makedirs(CTX.importer.lazer_osz_dir, exist_ok=True)
            try:
                os.startfile(CTX.importer.lazer_osz_dir)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._send_json({"ok": True, "path": CTX.importer.lazer_osz_dir})
            return

        if path == "/api/import/recover-scores":
            osu_dir = str(body.get("osu_dir") or "")
            res = recover_stable_scores_db(osu_dir)
            if res.get("ok"):
                CTX.importer._last_scan_cache = None
            self._send_json(res)
            return

        if path == "/api/import/cancel":
            self._send_json({"ok": True, "status": CTX.importer.cancel()})
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def _serve_background_image(self, bg_path: str) -> None:
        if not bg_path or not os.path.isfile(bg_path):
            self.send_error(404, "Image not found")
            return
        ext = os.path.splitext(bg_path)[1].lower()
        # Note: osu!lazer store files have 64-hex filenames with no extension; allow those too
        base_name = os.path.basename(bg_path)
        is_lazer_hash = len(base_name) == 64 and all(c in "0123456789abcdef" for c in base_name.lower())
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp") and not is_lazer_hash:
            self.send_error(403, "Unsupported image type")
            return
        try:
            with open(bg_path, "rb") as f:
                data = f.read(12 * 1024 * 1024)
        except OSError:
            self.send_error(404, "Cannot read image")
            return
        mime, _ = mimetypes.guess_type(bg_path)
        if not mime:
            if data.startswith(b"\x89PNG"):
                mime = "image/png"
            elif data.startswith(b"RIFF") and b"WEBP" in data[:16]:
                mime = "image/webp"
            else:
                mime = "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_thumbnail_image(self, bg_path: str, md5_key: str = "") -> None:
        if not bg_path or not os.path.isfile(bg_path):
            self.send_error(404, "Thumbnail not found")
            return
        ext = os.path.splitext(bg_path)[1].lower()
        base_name = os.path.basename(bg_path)
        is_lazer_hash = len(base_name) == 64 and all(c in "0123456789abcdef" for c in base_name.lower())
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp") and not is_lazer_hash:
            self.send_error(403, "Unsupported image type")
            return
        thumb_dir = os.path.join(APP_DIR, "data", "thumbs")
        data = get_or_create_thumbnail(bg_path, thumb_dir, cache_key=md5_key)
        if not data:
            self.send_error(404, "Thumbnail generation failed")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        pass


class ThreadedHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _pick_windows_folder(initial_dir: str = "") -> str:
    """Open a native Windows folder selection dialog (topmost)."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(
            title="选择 osu! 安装目录（包含 osu!.db / Data\\r）",
            initialdir=initial_dir if initial_dir and os.path.isdir(initial_dir) else None,
            mustexist=True,
        )
        root.destroy()
        return os.path.normpath(folder) if folder else ""
    except Exception:
        return ""


def _apply_highres_taskbar_icon_async(ico_path: str, title_hint: str = "Mania 生涯日历") -> None:
    """Bypass Edge --app's blurry 16x16 favicon cache by applying a native 48px/32px Win32 icon."""
    if sys.platform != "win32" or not os.path.isfile(ico_path):
        return

    def _worker() -> None:
        try:
            import ctypes
            import time

            user32 = ctypes.windll.user32
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            ICON_BIG = 1

            hicon_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            hicon_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            if not hicon_big and not hicon_small:
                return

            EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            applied_hwnds: set[int] = set()

            def _scan_and_apply() -> None:
                def _cb(hwnd: int, _lparam: int) -> bool:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length <= 0:
                        return True
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if title_hint in buf.value:
                        if hicon_big:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
                        if hicon_small:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                        applied_hwnds.add(hwnd)
                    return True

                user32.EnumWindows(EnumWindowsProc(_cb), 0)

            for _ in range(24):  # poll up to ~12s until Edge window finishes loading
                _scan_and_apply()
                if applied_hwnds:
                    time.sleep(1.5)
                    _scan_and_apply()  # re-apply once after Edge finishes favicon paint
                    time.sleep(2.5)
                    _scan_and_apply()
                    return
                time.sleep(0.5)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True, name="win32-icon-applier").start()


def open_app_window(url: str) -> None:
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    ico_path = os.path.join(OVERLAY_DIR, "app.ico")
    for ep in edge_paths:
        if os.path.isfile(ep):
            try:
                subprocess.Popen([ep, f"--app={url}"])
                _apply_highres_taskbar_icon_async(ico_path)
                return
            except Exception:
                pass
    webbrowser.open(url)


def _is_existing_calendar_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=1.2) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return isinstance(data, dict) and "estimator_algorithm" in data
    except Exception:
        return False
    return False


def main() -> None:
    global CTX
    parser = argparse.ArgumentParser(description="Mania Skill Calendar Server")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--overlay", action="store_true", help="Launch topmost overlay on startup")
    args = parser.parse_args()

    # Smart port selection: if Mania Skill Calendar is already running on target port,
    # simply open/focus its window instead of crashing with WinError 10048!
    bound_server: ThreadedHTTPServer | None = None
    actual_port = args.port
    for try_port in range(args.port, args.port + 11):
        try:
            bound_server = ThreadedHTTPServer(("127.0.0.1", try_port), CalendarHTTPHandler)
            actual_port = try_port
            break
        except OSError:
            if try_port == args.port and _is_existing_calendar_server(try_port):
                url = f"http://127.0.0.1:{try_port}"
                print(f"[提示] Mania 生涯日历已在 {url} 运行，正在直接打开界面...")
                if not args.no_browser:
                    open_app_window(url)
                return
            continue

    if bound_server is None:
        print(f"[错误] 端口 {args.port}~{args.port + 10} 均被占用，请关闭冲突程序后重试。")
        sys.exit(1)

    CTX = AppContext(actual_port)
    CTX.tracker.start()

    st = CTX.tracker.db.get_settings()
    CTX.overlay.topmost = bool(st.get("overlay_topmost", True))
    CTX.overlay.click_through = bool(st.get("overlay_click_through", False))

    url = f"http://127.0.0.1:{actual_port}"
    print("========================================================")
    print("  Mania 生涯日历 · osu!mania 每日状态与段位追踪器")
    print(f"  本地图形界面: {url}")
    print("  置顶悬浮小窗: 可在界面右上角一键开关 (快捷键 Ctrl+Shift+O)")
    print("========================================================")

    if args.overlay or bool(st.get("overlay_enabled", False)):
        CTX.overlay.open()

    if not args.no_browser and os.path.isdir(DIST_DIR):
        open_app_window(url)

    with bound_server as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n正在保存数据并退出...")
        finally:
            CTX.overlay.close()
            CTX.tracker.stop()


if __name__ == "__main__":
    main()
