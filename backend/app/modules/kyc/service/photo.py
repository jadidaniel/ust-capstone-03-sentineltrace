"""Photo intake and quality checks for the face triage path (FR-KYC-04), ported from the prototype.

Accepts PNG or JPEG only, re-encodes to a metadata-free PNG, and rejects photos that are too small,
too dark or bright, blank or blurred. The photo is held in memory for the check and is never stored.
"""

from __future__ import annotations

import io

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

from app.modules.kyc.schemas import KycInputError


def _fail(field_name: str, reason: str) -> KycInputError:
    return KycInputError({field_name: reason})


MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_PHOTO_SIDE = 4000
MIN_PHOTO_SIDE = 200
MAX_PHOTO_ASPECT = 2.0
PHOTO_MIN_STDDEV = 12.0  # greyscale standard deviation below this is blank or flat
PHOTO_MEAN_RANGE = (20.0, 235.0)  # greyscale mean outside this is too dark or too bright
PHOTO_MIN_EDGE_VAR = (
    20.0  # variance of the FIND_EDGES response (at most 512 px side) below this is blurred
)
PHOTO_ANALYSIS_SIDE = 512
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def check_photo_quality(img: Image.Image) -> None:
    """Offline quality checks for a customer photo. Raises ``KycInputError`` on field ``photo``."""
    width, height = img.size
    if min(width, height) < MIN_PHOTO_SIDE:
        raise _fail(
            "photo",
            f"photo is too small; it must be at least {MIN_PHOTO_SIDE}x{MIN_PHOTO_SIDE} pixels",
        )
    if max(width, height) / min(width, height) > MAX_PHOTO_ASPECT:
        raise _fail("photo", "photo aspect ratio must be at most 2:1")
    grey = img.convert("L")
    grey.thumbnail((PHOTO_ANALYSIS_SIDE, PHOTO_ANALYSIS_SIDE))
    stat = ImageStat.Stat(grey)
    mean, stddev = stat.mean[0], stat.stddev[0]
    if mean < PHOTO_MEAN_RANGE[0]:
        raise _fail("photo", "photo is too dark")
    if mean > PHOTO_MEAN_RANGE[1]:
        raise _fail("photo", "photo is too bright")
    if stddev < PHOTO_MIN_STDDEV:
        raise _fail("photo", "photo is blank or has too little detail")
    w, h = grey.size
    edges = grey.filter(ImageFilter.FIND_EDGES).crop(
        (1, 1, w - 1, h - 1)
    )  # drop the filter's border ring
    if ImageStat.Stat(edges).var[0] < PHOTO_MIN_EDGE_VAR:
        raise _fail("photo", "photo is too blurred")


def sanitize_photo(raw: bytes, *, check_quality: bool = True) -> bytes:
    """Accept only PNG or JPEG under the size limit; return a re-encoded PNG with no metadata.

    ``check_quality`` runs the offline quality checks; it is meant for customer uploads. Watchlist reference
    photos are flat placeholders and are never passed through this function with quality checks on.
    """
    if not raw:
        raise _fail("photo", "photo is empty")
    if len(raw) > MAX_PHOTO_BYTES:
        raise _fail("photo", "photo is larger than 2 MB")
    if not (raw.startswith(PNG_MAGIC) or raw.startswith(JPEG_MAGIC)):
        raise _fail("photo", "photo must be a PNG or JPEG image")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            if max(img.size) > MAX_PHOTO_SIDE:
                raise _fail("photo", "photo dimensions are too large")
            clean = img.convert("RGB")
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise _fail("photo", "photo could not be decoded") from None
    if check_quality:
        check_photo_quality(clean)
    out = io.BytesIO()
    clean.save(out, format="PNG")  # re-encode: drops EXIF, comments and any trailing data
    return out.getvalue()
