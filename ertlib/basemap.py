"""Fetch and cache a Swiss LV95 SWISSIMAGE orthophoto for a static figure."""
from __future__ import annotations

import hashlib
import io
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

WMS = "https://wms.geo.admin.ch/"
LAYER = "ch.swisstopo.swissimage-product"
CACHE_SECONDS = 30 * 24 * 60 * 60


def orthophoto(bounds: tuple[float, float, float, float], cache_dir: Path,
               pixels: int = 600) -> np.ndarray | None:
    """Return RGB pixels; use a cached map when the service is unavailable."""
    xmin, ymin, xmax, ymax = bounds
    if not all(np.isfinite(bounds)) or xmin >= xmax or ymin >= ymax or pixels <= 0:
        raise ValueError("invalid LV95 map bounds or image size")
    params = {
        "SERVICE": "WMS", "REQUEST": "GetMap", "VERSION": "1.3.0",
        "LAYERS": LAYER, "STYLES": "default", "CRS": "EPSG:2056",
        "BBOX": ",".join(f"{v:.2f}" for v in bounds),
        "WIDTH": str(pixels), "HEIGHT": str(pixels), "FORMAT": "image/jpeg",
    }
    url = WMS + "?" + urllib.parse.urlencode(params)
    key = hashlib.sha256(url.encode()).hexdigest()[:20]
    path = cache_dir / f"swissimage_{key}.jpg"

    def read_image(data: bytes) -> np.ndarray:
        with Image.open(io.BytesIO(data)) as image:
            if image.size != (pixels, pixels):
                raise ValueError("swisstopo returned an unexpected image size")
            return np.asarray(image.convert("RGB"))

    if path.is_file() and time.time() - path.stat().st_mtime < CACHE_SECONDS:
        try:
            return read_image(path.read_bytes())
        except (OSError, ValueError):
            pass
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "ERTgeo2x/1.0"})
        with urllib.request.urlopen(request, timeout=12) as response:
            data = response.read(8_000_001)
        if len(data) > 8_000_000:
            raise ValueError("swisstopo image is unexpectedly large")
        image = read_image(data)
        cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)
        return image
    except (OSError, ValueError):
        if path.is_file():
            try:
                return read_image(path.read_bytes())
            except (OSError, ValueError):
                pass
        return None
