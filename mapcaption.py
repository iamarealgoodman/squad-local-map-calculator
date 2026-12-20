"""Read a possible map title from the HUD. Terrain must confirm the result."""
import asyncio
from dataclasses import dataclass
import re
import sys
import threading
import unicodedata

import cv2


_engine = None
_engine_lock = threading.Lock()


@dataclass(frozen=True)
class MapHint:
    slug: str
    version: str = ''


def _key(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    # Capital I and lowercase l look alike in short names such as Tallil.
    return ''.join(c for c in text if c.isalnum()).replace('l','i')


def parse_caption(lines, catalog):
    """Allow character spacing, punctuation and layer suffixes in HUD text."""
    found = {}
    for line in lines:
        text = _key(line)
        for meta in catalog:
            names = [meta['slug'], meta['name'], meta.get('cn',''), *meta.get('alias', [])]
            if not any(name and _key(name) in text for name in names):
                continue
            # Read only explicit vN suffixes, never a client build like v9.2.1.
            compact = re.sub(r'\s+', '', line)
            match = re.search(r'v([0-9]{1,2})(?!\d|[.]\d)', compact, re.I)
            slug = meta['slug']
            found[slug] = 'v'+match[1] if match else found.get(slug, '')
            if not match and re.search(r'v[lI](?:_?CL)?$', compact, re.I):
                found[slug] = 'v1'
    if len(found) == 1:
        slug, version = next(iter(found.items()))
        return MapHint(slug, version)
    return None


def _bundled_reader(image):
    global _engine
    from rapidocr import RapidOCR
    with _engine_lock:
        if _engine is None:
            _engine = RapidOCR(params={'Global.log_level': 'error'})
        result = _engine(image)
    return list(result.txts or ())


async def _read(gray):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        return []
    h, w = gray.shape
    with DataWriter() as writer, SoftwareBitmap(BitmapPixelFormat.GRAY8, w, h) as bitmap:
        writer.write_bytes(gray.tobytes())
        bitmap.copy_from_buffer(writer.detach_buffer())
        result = await engine.recognize_async(bitmap)
        return [line.text for line in result.lines]


def detect_caption(image, catalog):
    """Runs on the matching worker. No image files or online OCR services."""
    h, w = image.shape[:2]
    crop = image[int(h*.78):, int(w*.48):]
    try:
        hint = parse_caption(_bundled_reader(crop), catalog)
        if hint:
            return hint
    except Exception:
        # Keep the Windows recognizer as a fallback if the bundled models
        # cannot run on this machine.
        pass
    if sys.platform != 'win32':
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    scale = min(3., 1900/gray.shape[1], 900/gray.shape[0])
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    try:
        hint = parse_caption(asyncio.run(_read(gray)), catalog)
        if hint:
            return hint
        # Separate bright HUD lettering from darker terrain and panel textures.
        _, mask = cv2.threshold(gray, 175, 255, cv2.THRESH_BINARY_INV)
        return parse_caption(asyncio.run(_read(mask)), catalog)
    except (ImportError, OSError, RuntimeError, ValueError):
        # A missing Windows OCR component must not disable manual matching.
        return None
