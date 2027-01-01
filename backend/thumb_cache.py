"""Compact JPEG thumbnail generator & disk cache for osu! beatmap backgrounds.

Generates 180x102 (16:9 center-cropped, JPEG q=78, ~3-6 KB each) thumbnails inside
`data/thumbs/<hash>.jpg` so local score lists can display osu!-style song-select
thumbnails with minimal disk footprint and instant loading.

Zero-dependency fallback chain on Windows:
  1. Pillow (PIL) if installed (fastest, high-quality Lanczos fit)
  2. Native Windows GDI+ (`gdiplus.dll` via stdlib `ctypes` — built into Win10/11, zero pip deps!)
  3. Direct original image bytes if both are unavailable
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys

try:
    from PIL import Image, ImageOps
except Exception:
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

THUMB_W = 180
THUMB_H = 102

# JPEG encoder CLSID: {557CF401-1A04-11D3-9A73-0000F81EF32E}
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", ctypes.c_int),
        ("SuppressExternalCodecs", ctypes.c_int),
    ]


_JPEG_CLSID = _GUID(
    0x557CF401,
    0x1A04,
    0x11D3,
    (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E),
)

_GDIPLUS_TOKEN = ctypes.c_void_p(0)
_GDIPLUS_DLL: ctypes.WinDLL | None = None
_GDIPLUS_INIT_ATTEMPTED = False


def _ensure_gdiplus() -> ctypes.WinDLL | None:
    global _GDIPLUS_DLL, _GDIPLUS_INIT_ATTEMPTED
    if _GDIPLUS_INIT_ATTEMPTED:
        return _GDIPLUS_DLL
    _GDIPLUS_INIT_ATTEMPTED = True
    if sys.platform != "win32":
        return None
    try:
        gdip = ctypes.windll.gdiplus
        si = _GdiplusStartupInput(1, None, 0, 0)
        tok = ctypes.c_void_p(0)
        if gdip.GdiplusStartup(ctypes.byref(tok), ctypes.byref(si), None) == 0:
            _GDIPLUS_TOKEN.value = tok.value
            _GDIPLUS_DLL = gdip
    except Exception:
        _GDIPLUS_DLL = None
    return _GDIPLUS_DLL


def _resize_with_gdiplus(src_path: str, dst_path: str, w: int = THUMB_W, h: int = THUMB_H) -> bool:
    """Center-crop & resize image to (w, h) JPEG using built-in Windows gdiplus.dll (zero pip deps)."""
    gdip = _ensure_gdiplus()
    if gdip is None:
        return False
    src_img = ctypes.c_void_p(0)
    dst_bmp = ctypes.c_void_p(0)
    gfx = ctypes.c_void_p(0)
    try:
        if gdip.GdipLoadImageFromFile(ctypes.c_wchar_p(src_path), ctypes.byref(src_img)) != 0 or not src_img.value:
            return False
        sw = ctypes.c_uint32(0)
        sh = ctypes.c_uint32(0)
        gdip.GdipGetImageWidth(src_img, ctypes.byref(sw))
        gdip.GdipGetImageHeight(src_img, ctypes.byref(sh))
        if sw.value <= 0 or sh.value <= 0:
            return False

        # Compute 16:9 center-crop source rect
        target_ratio = w / float(h)
        src_ratio = sw.value / float(sh.value)
        if src_ratio > target_ratio:
            crop_h = float(sh.value)
            crop_w = crop_h * target_ratio
            crop_x = (sw.value - crop_w) * 0.5
            crop_y = 0.0
        else:
            crop_w = float(sw.value)
            crop_h = crop_w / target_ratio
            crop_x = 0.0
            crop_y = (sh.value - crop_h) * 0.5

        # PixelFormat24bppRGB = 0x21808
        if gdip.GdipCreateBitmapFromScan0(w, h, 0, 0x21808, None, ctypes.byref(dst_bmp)) != 0 or not dst_bmp.value:
            return False
        if gdip.GdipGetImageGraphicsContext(dst_bmp, ctypes.byref(gfx)) != 0 or not gfx.value:
            return False

        # InterpolationModeHighQualityBicubic = 7
        gdip.GdipSetInterpolationMode(gfx, 7)
        # UnitPixel = 2
        st = gdip.GdipDrawImageRectRect(
            gfx,
            src_img,
            ctypes.c_float(0.0),
            ctypes.c_float(0.0),
            ctypes.c_float(float(w)),
            ctypes.c_float(float(h)),
            ctypes.c_float(crop_x),
            ctypes.c_float(crop_y),
            ctypes.c_float(crop_w),
            ctypes.c_float(crop_h),
            ctypes.c_int(2),
            None,
            None,
            None,
        )
        if st != 0:
            return False

        tmp_path = dst_path + ".tmp"
        if gdip.GdipSaveImageToFile(dst_bmp, ctypes.c_wchar_p(tmp_path), ctypes.byref(_JPEG_CLSID), None) != 0:
            return False
        if os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 200:
            os.replace(tmp_path, dst_path)
            return True
        return False
    except Exception:
        return False
    finally:
        if gfx.value:
            gdip.GdipDeleteGraphics(gfx)
        if dst_bmp.value:
            gdip.GdipDisposeImage(dst_bmp)
        if src_img.value:
            gdip.GdipDisposeImage(src_img)


def extract_bg_path_from_osu(osu_path: str) -> str:
    """Fast scan of [Events] section in a .osu file to resolve full background image path."""
    if not osu_path or not os.path.isfile(osu_path):
        return ""
    in_events = False
    bg_rel = ""
    try:
        with open(osu_path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("//"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    if in_events:
                        break
                    in_events = line.lower() == "[events]"
                    continue
                if not in_events:
                    continue
                if line.startswith("0,0,") and '"' in line:
                    q1 = line.find('"')
                    q2 = line.find('"', q1 + 1)
                    if q2 > q1 + 1:
                        bg_rel = line[q1 + 1 : q2]
                        break
    except Exception:
        return ""
    if not bg_rel:
        return ""
    full = os.path.join(os.path.dirname(osu_path), bg_rel)
    return full if os.path.isfile(full) else ""


def get_or_create_thumbnail(bg_path: str, thumb_dir: str, cache_key: str = "") -> bytes | None:
    """Return JPEG thumbnail bytes for `bg_path`, creating & caching on disk if needed."""
    if not bg_path or not os.path.isfile(bg_path):
        return None
    os.makedirs(thumb_dir, exist_ok=True)
    key_src = (cache_key or "").strip().lower() or os.path.abspath(bg_path).lower()
    h = hashlib.sha1(key_src.encode("utf-8", errors="ignore")).hexdigest()[:20]
    thumb_path = os.path.join(thumb_dir, f"{h}.jpg")

    if os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 200:
        try:
            with open(thumb_path, "rb") as f:
                return f.read()
        except OSError:
            pass

    # 1. Try Pillow if installed
    if Image is not None and ImageOps is not None:
        try:
            with Image.open(bg_path) as im:
                im = im.convert("RGB")
                thumb = ImageOps.fit(im, (THUMB_W, THUMB_H), method=Image.Resampling.LANCZOS)
                tmp_path = thumb_path + ".tmp"
                thumb.save(tmp_path, format="JPEG", quality=78, optimize=True)
                os.replace(tmp_path, thumb_path)
            with open(thumb_path, "rb") as f:
                return f.read()
        except Exception:
            pass

    # 2. Zero-dependency Windows native GDI+ resize fallback
    if _resize_with_gdiplus(bg_path, thumb_path, THUMB_W, THUMB_H):
        try:
            with open(thumb_path, "rb") as f:
                return f.read()
        except OSError:
            pass

    # 3. Last-resort fallback: serve original image bytes
    try:
        with open(bg_path, "rb") as f:
            return f.read(4 * 1024 * 1024)
    except OSError:
        return None
