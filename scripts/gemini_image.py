"""Gemini image requests through Qijixing only. No redirects or remote file fetches."""
from __future__ import annotations

import base64
import binascii
import io
import re
from pathlib import Path
from typing import Optional

import requests
from PIL import Image

ORIGIN = "https://api.qijixing.fun"
RATIOS = ("1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4", "16:9", "9:16", "21:9")
TIERS = ("1K", "2K", "4K")
SQUARES = {"1024x1024": "1K", "2048x2048": "2K", "4096x4096": "4K"}
FORMATS = ("png", "jpeg", "webp")
DATA_URI = re.compile(r"data:image/(?:jpe?g|png|webp);base64,([A-Za-z0-9+/=\s]+)(?=[)\x22'<>]|$)", re.I)


class ImageResponseError(ValueError):
    """A safe diagnostic excluding raw responses, credentials and links."""


def is_gemini(model: str) -> bool:
    return model.strip().lower().startswith("gemini-")


def endpoint(base_url: str, model: str) -> str:
    if base_url.rstrip("/") not in (ORIGIN, ORIGIN + "/v1", ORIGIN + "/v1beta"):
        raise ValueError("Gemini requires the Qijixing HTTPS API base URL")
    if not re.fullmatch(r"gemini-[A-Za-z0-9._-]+", model):
        raise ValueError("Invalid Gemini model ID")
    return f"/v1beta/models/{model}:generateContent"


def image_config(size, quality, output_format, compression=None, tier=None, ratio=None):
    if quality != "auto" or compression is not None:
        raise ValueError("Gemini requires quality=auto and no output compression")
    if output_format not in (*FORMATS, "auto"):
        raise ValueError("Gemini supports auto, png, jpeg or webp")
    if size != "auto":
        if size not in SQUARES or tier or ratio:
            raise ValueError("Gemini fixed sizes: 1024x1024, 2048x2048 or 4096x4096 alone. "
                             "For a resolution tier and aspect ratio use size=auto.")
        tier, ratio = SQUARES[size], "1:1"
    result = {}
    if tier is not None:
        if tier not in TIERS:
            raise ValueError("Gemini image_size must be 1K, 2K or 4K")
        result["imageSize"] = tier
    if ratio is not None:
        if ratio not in RATIOS:
            raise ValueError("Unsupported Gemini aspect_ratio")
        result["aspectRatio"] = ratio
    return result


def decode(response: requests.Response) -> bytes:
    try:
        parts = response.json()["candidates"][0]["content"]["parts"]
        if not isinstance(parts, list):
            raise TypeError
    except (KeyError, IndexError, TypeError, ValueError):
        raise ImageResponseError("Gemini returned no image candidate") from None
    visible = [p for p in parts if isinstance(p, dict) and not p.get("thought")]
    encoded = None
    for part in visible:
        item = part.get("inlineData") or part.get("inline_data")
        if not isinstance(item, dict):
            continue
        mime = item.get("mimeType") or item.get("mime_type") or ""
        if mime and not str(mime).lower().startswith("image/"):
            continue
        if isinstance(item.get("data"), str) and item["data"]:
            encoded = item["data"]
            break
    if not encoded:
        text = "".join(p["text"] for p in visible if isinstance(p.get("text"), str))
        match = DATA_URI.search(text)
        if not match:
            raise ImageResponseError("Gemini returned no embedded image")
        encoded = match[1]
    try:
        data = base64.b64decode("".join(encoded.split()), validate=True)
        if not data:
            raise ValueError
        return data
    except (ValueError, binascii.Error):
        raise ImageResponseError("Gemini returned invalid base64 image data") from None


def request_image(*, base_url: str, api_key: str, model: str, prompt: str,
                  config: dict, timeout: int, source: Optional[Path] = None) -> bytes:
    url = ORIGIN + endpoint(base_url, model)
    parts = []
    if source:
        raw = source.read_bytes()
        try:
            with Image.open(io.BytesIO(raw)) as img:
                fmt = (img.format or "").lower()
                img.verify()
        except (ValueError, OSError, SyntaxError):
            raise ImageResponseError("Invalid Gemini reference image") from None
        if fmt not in FORMATS:
            raise ImageResponseError("Gemini reference must be PNG, JPEG or WebP")
        parts.append({"inlineData": {"mimeType": "image/" + fmt, "data": base64.b64encode(raw).decode("ascii")}})
    parts.append({"text": prompt})
    generation = {"responseModalities": ["TEXT", "IMAGE"]}
    if config:
        generation["imageConfig"] = config
    response = requests.post(
        url, headers={"x-goog-api-key": api_key},
        json={"contents": [{"role": "user", "parts": parts}], "generationConfig": generation},
        timeout=timeout, allow_redirects=False,
    )
    response.raise_for_status()
    if not 200 <= response.status_code < 300:
        raise ImageResponseError(f"Gemini returned HTTP {response.status_code}, redirect refused")
    return decode(response)


def output_path(path: Path, data: Optional[bytes] = None) -> Path:
    """Resolve auto format for new files and find prior outputs on resume."""
    if path.suffix != ".auto":
        return path
    if data is None:
        for suffix in (".jpg", ".jpeg", ".png", ".webp"):
            existing = path.with_suffix(suffix)
            if existing.exists():
                return existing
        return path
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or "").lower()
            if fmt not in FORMATS:
                raise ImageResponseError("Unsupported Gemini image format")
            img.load()
    except (OSError, SyntaxError):
        raise ImageResponseError("Invalid or incomplete Gemini image") from None
    return path.with_suffix(".jpg" if fmt == "jpeg" else "." + fmt)
