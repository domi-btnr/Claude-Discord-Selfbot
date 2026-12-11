from __future__ import annotations

import base64
import io
import math
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

# Standard resolution tier from the Claude vision docs: at most 1568 px per
# edge and 1568 visual tokens (one per 28x28 patch). Anything larger is
# downscaled by the API anyway.
MAX_EDGE = 1568
MAX_TOKENS = 1568

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")

# Guards against decompression bombs and huge downloads.
MAX_PIXELS = 40_000_000
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


@dataclass(frozen=True, slots=True)
class PreparedImage:
    data_b64: str
    mime_type: str
    width: int
    height: int


def _count_tokens(width: int, height: int) -> int:
    return math.ceil(width / 28) * math.ceil(height / 28)


def resized_size(width: int, height: int) -> tuple[int, int]:
    """Largest aspect-preserving size within the limits (Claude vision docs)."""

    def fits(w: int, h: int) -> bool:
        return (
            math.ceil(w / 28) * 28 <= MAX_EDGE
            and math.ceil(h / 28) * 28 <= MAX_EDGE
            and _count_tokens(w, h) <= MAX_TOKENS
        )

    if fits(width, height):
        return width, height
    if height > width:
        new_h, new_w = resized_size(height, width)
        return new_w, new_h

    aspect_ratio = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect_ratio), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect_ratio), 1)


def is_image(filename: str, content_type: str | None) -> bool:
    if content_type and content_type.startswith("image/"):
        return True
    return filename.lower().endswith(IMAGE_EXTENSIONS)


def prepare_image(raw: bytes) -> PreparedImage | None:
    """First frame, resized and re-encoded; None if it is not an image."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            source = Image.open(io.BytesIO(raw))
        with source:
            # The header is read lazily, so this check runs before decoding.
            if source.width * source.height > MAX_PIXELS:
                return None
            source.seek(0)  # first frame of GIFs / animated WebPs
            image = ImageOps.exif_transpose(source.copy())
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return None

    width, height = resized_size(*image.size)
    if (width, height) != image.size:
        image = image.resize((width, height), Image.Resampling.LANCZOS)

    has_alpha = image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    )
    buffer = io.BytesIO()
    if has_alpha:
        image.convert("RGBA").save(buffer, format="PNG", optimize=True)
        mime_type = "image/png"
    else:
        image.convert("RGB").save(buffer, format="JPEG", quality=85)
        mime_type = "image/jpeg"

    return PreparedImage(
        data_b64=base64.b64encode(buffer.getvalue()).decode("ascii"),
        mime_type=mime_type,
        width=width,
        height=height,
    )
