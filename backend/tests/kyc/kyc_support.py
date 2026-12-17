"""Helpers for the KYC tests: synthetic data only, built at runtime."""

import io
import random
from datetime import date

from PIL import Image, ImageDraw, ImageFilter

from app.modules.ai_gateway.guardrails.middleware import aadhaar_ok, iban_ok
from app.modules.kyc.service import StaticWatchlist
from app.modules.kyc.service.screening import WatchEntry

TODAY = date(2026, 12, 17)


def watchlist() -> StaticWatchlist:
    """Synthetic list entries (same shapes as data/watchlist_profiles.csv)."""
    return StaticWatchlist(
        (
            WatchEntry(
                "WL-002",
                "Desmond Argent Trading Co",
                ("D. Argent Trading",),
                ("7 Mill Row, Sampleford",),
                ("YY",),
                "ENTITY",
                "SANCTIONED",
                "WL-002.png",
            ),
            WatchEntry(
                "WL-006",
                "Ilse Marrow Kantor",
                ("Ilse M. Kantor", "Ilse Marrow-Kantor"),
                ("9 Pine Crescent, Fictionville", "21 Quarry Road, Testport"),
                ("ZZ", "XX"),
                "INDIVIDUAL",
                "PEP",
                "WL-006.png",
            ),
        ),
        "synthetic-v1",
    )


def form(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "full_name": "Priya Sample",
        "mobile": "+91 98765 43210",
        "address": "1 Test Street, Nowhere",
        "country": "IN",
        "document_type": "passport",
        "issuing_country": "IN",
        "document_expiry": "2030-01-01",
        "kyc_status": "verified",
        "product": "savings",
        "channel": "branch",
    }
    base.update(overrides)
    return base


def synthetic_aadhaar_shape() -> str:
    """A made-up 11-digit prefix plus the check digit so the guardrail detector recognises it."""
    prefix = "".join(str((i * 7 + 3) % 10) for i in range(11))
    digits = next(prefix + str(d) for d in range(10) if aadhaar_ok(prefix + str(d)))
    return f"{digits[:4]} {digits[4:8]} {digits[8:]}"


def synthetic_pan_shape() -> str:
    return "ABCDE" + "1234" + "F"


def synthetic_iban_shape() -> str:
    body = "TEST" + "0" * 6 + "12345678"
    check = 98 - int("".join(str(int(ch, 36)) for ch in body + "GB00")) % 97
    iban = f"GB{check:02d}{body}"
    assert iban_ok(iban)
    return iban


ID_SHAPES = {
    "aadhaar": synthetic_aadhaar_shape,
    "pan": synthetic_pan_shape,
    "iban": synthetic_iban_shape,
}


def photo_png(size: tuple[int, int] = (256, 256), seed: int = 1) -> bytes:
    """A synthetic textured test card that passes the photo quality checks."""
    rng = random.Random(seed)  # noqa: S311  # test data, not a secret
    w, h = size
    base = Image.linear_gradient("L").resize(size).convert("RGB")
    draw = ImageDraw.Draw(base)
    draw.ellipse((w * 0.25, h * 0.15, w * 0.75, h * 0.85), fill=(190, 150, 120))
    draw.rectangle((w * 0.4, h * 0.65, w * 0.6, h * 0.7), fill=(120, 40, 40))
    noise = Image.new("RGB", size)
    noise.putdata([(v, v, v) for v in (rng.randrange(256) for _ in range(w * h))])
    img = Image.blend(base, noise, 0.25).filter(ImageFilter.GaussianBlur(0.4))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


class WidthEmbedder:
    """A fake face embedder: the vector depends on the image width, so tests control matches."""

    def embed(self, png: bytes) -> list[float] | None:
        width = Image.open(io.BytesIO(png)).size[0]
        if width == 999:
            return None
        return [1.0, 0.0] if width == 256 else [0.0, 1.0]
