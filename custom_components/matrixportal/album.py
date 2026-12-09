"""Album art for the music view: fetched from the media player, scaled for the display.

The display cannot decode JPEG/PNG. HA crops the cover square, scales it to COVER_SIZE and sends
RGB565 pixels plus a few strong colors of the cover (palette for the album gradient).
"""

from __future__ import annotations

import base64
import io
import struct
from typing import Any

from PIL import Image, ImageEnhance

from homeassistant.core import HomeAssistant, State

COVER_SIZE = 64  # config.h COVER_W / COVER_H
PALETTE_MAX = 5  # config.h PALETTE_MAX
MEDIA_PLAYER = "media_player"  # hass.data key of the media player entity component


def is_spotify(state: State) -> bool:
    """Spotify integration (content id spotify:...), Spotify Connect apps, or a Spotify entity."""
    content = str(state.attributes.get("media_content_id") or "")
    app = str(state.attributes.get("app_name") or "")
    return content.startswith("spotify:") or "spotify" in app.lower() or "spotify" in state.entity_id


def media_extra(state: State) -> dict[str, Any]:
    """Extra attributes of the media player for the display: position time as epoch, Spotify or not."""
    extra: dict[str, Any] = {"spotify": is_spotify(state)}
    at = state.attributes.get("media_position_updated_at")
    if hasattr(at, "timestamp"):
        extra["pos_at"] = round(at.timestamp(), 2)
    return extra


def cover_key(state: State | None) -> str | None:
    """Changes with the cover (the picture URL carries a hash of the image), None = no cover."""
    if state is None or state.state in ("off", "unavailable", "unknown", "standby"):
        return None
    return state.attributes.get("entity_picture") or None


async def async_media_image(hass: HomeAssistant, entity_id: str) -> bytes | None:
    """The cover as the media player delivers it (JPEG/PNG), via the entity like the image proxy."""
    component = hass.data.get(MEDIA_PLAYER)
    entity = component.get_entity(entity_id) if component is not None else None
    if entity is None:
        return None
    data, _content_type = await entity.async_get_media_image()
    return data


def _palette(image: Image.Image) -> list[list[int]]:
    """Strong colors of the image, frequent and saturated first, brightest channel raised to 255."""
    small = image.resize((32, 32))
    quantized = small.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    colors = quantized.getpalette() or []
    found = []
    for count, index in quantized.getcolors() or []:
        r, g, b = colors[index * 3 : index * 3 + 3]
        hi, lo = max(r, g, b), min(r, g, b)
        if hi < 24:
            continue  # black stays black on the panel
        saturation = (hi - lo) / hi
        found.append((count * (0.15 + saturation), saturation, (r, g, b)))
    found.sort(reverse=True)
    if any(sat >= 0.15 for _, sat, _ in found):
        found = [f for f in found if f[1] >= 0.15]  # grey only for grey covers
    palette: list[list[int]] = []
    for _, _, (r, g, b) in found:
        hi = max(r, g, b)
        color = [c * 255 // hi for c in (r, g, b)]
        if all(sum(abs(x - y) for x, y in zip(color, other)) > 60 for other in palette):
            palette.append(color)
        if len(palette) == PALETTE_MAX:
            break
    return palette


def render_cover(data: bytes) -> tuple[str, list[list[int]]]:
    """Image bytes -> (Base64 of COVER_SIZE² RGB565 little endian, palette). Raises OSError/ValueError."""
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
    width, height = image.size
    side = min(width, height)
    left, top = (width - side) // 2, (height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    image = image.resize((COVER_SIZE, COVER_SIZE), Image.Resampling.LANCZOS)
    image = ImageEnhance.Color(image).enhance(1.15)  # LEDs look pale otherwise
    raw = image.tobytes()
    pixels = bytearray()
    for i in range(0, len(raw), 3):
        r, g, b = raw[i], raw[i + 1], raw[i + 2]
        pixels += struct.pack("<H", ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3))
    return base64.b64encode(bytes(pixels)).decode(), _palette(image)
