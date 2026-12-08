"""Image validation, EXIF normalization, safe preview generation, and replaceable vision adapter."""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from PIL import Image, ImageOps, ImageStat

from backend.app.config import Settings
from backend.app.services.pdf_pipeline import store_upload_bytes

IMAGE_EXTRACTOR_NAME = "medisense_image_adapter"
IMAGE_EXTRACTOR_VERSION = "1.0.0"

_ALLOWED_IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


@dataclass
class ImageExtractionResult:
    content_hash: str
    storage_key: str
    preview_key: str
    size_bytes: int
    mime_type: str
    width: int
    height: int
    image_format: str
    color_mode: str
    mean_luminance: float
    description: str
    model_name: str
    model_version: str
    limitations: str
    quality_flags: list[str]
    duration_ms: float


class VisionAdapter:
    """Replaceable medical-image descriptive adapter (experimental in zero-budget demo mode)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def describe(self, metadata: dict[str, Any]) -> tuple[str, str, str, list[str]]:
        """Return (description, model_name, model_version, quality_flags) without diagnosing."""
        if self.settings.model_mode == "demo" or not self.settings.llm_api_key:
            desc = (
                f"Experimental image preprocessing completed ({metadata['image_format']} "
                f"{metadata['width']}x{metadata['height']}, mode={metadata['color_mode']}, "
                f"mean_luminance={metadata['mean_luminance']}). "
                "Live vision model inference is not enabled in demo mode; visual interpretation "
                "requires qualified human review."
            )
            return (
                desc,
                "pillow-preprocess-metadata-only",
                "1.0.0",
                [
                    "experimental_vision_adapter",
                    "vision_model_unavailable",
                    "requires_human_review",
                ],
            )
        # Hook for future live multimodal VLM call when configured
        desc = (
            f"Preprocessed image ({metadata['width']}x{metadata['height']}); "
            "live VLM adapter requires explicit endpoint configuration."
        )
        return (
            desc,
            "configured-vision-placeholder",
            "1.0.0",
            ["experimental_vision_adapter", "requires_human_review"],
        )


def process_image_upload(
    payload: bytes,
    filename: str,
    content_type: str | None,
    settings: Settings,
    *,
    vision_adapter: VisionAdapter | None = None,
) -> ImageExtractionResult:
    """Validate image signature/dimensions, store original immutably, and generate safe preview."""
    start = time.perf_counter()
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image extension; allowed: .png, .jpg, .jpeg, .webp",
        )
    if not payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty image uploaded")
    if len(payload) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Image exceeds {settings.max_upload_mb} MB limit",
        )

    try:
        with Image.open(io.BytesIO(payload)) as img:
            img.verify()
        with Image.open(io.BytesIO(payload)) as img:
            fmt = (img.format or "").upper()
            if fmt not in _ALLOWED_IMAGE_FORMATS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Unsupported image format: {fmt or 'unknown'}",
                )
            normalized = ImageOps.exif_transpose(img)
            width, height = normalized.size
            if width * height > settings.max_image_pixels:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Image dimensions exceed {settings.max_image_pixels} pixel limit",
                )
            gray = normalized.convert("L")
            mean_lum = round(float(ImageStat.Stat(gray).mean[0]), 2)
            preview = normalized.convert("RGB")
            preview.thumbnail((512, 512))
            preview_buf = io.BytesIO()
            preview.save(preview_buf, format="PNG")
            preview_bytes = preview_buf.getvalue()
            color_mode = normalized.mode
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or unreadable image file",
        ) from exc

    # Store original immutable bytes + safe resized PNG preview separately
    storage_key, content_hash = store_upload_bytes(payload, ext, settings)
    preview_key, _ = store_upload_bytes(preview_bytes, ".png", settings)

    adapter = vision_adapter or VisionAdapter(settings)
    meta = {
        "width": width,
        "height": height,
        "image_format": fmt,
        "color_mode": color_mode,
        "mean_luminance": mean_lum,
    }
    description, model_name, model_version, flags = adapter.describe(meta)
    limitations = (
        "Automated image descriptions are experimental, non-diagnostic, and must not be used "
        "for clinical interpretation without qualified professional review."
    )
    elapsed = round((time.perf_counter() - start) * 1000, 2)
    return ImageExtractionResult(
        content_hash=content_hash,
        storage_key=storage_key,
        preview_key=preview_key,
        size_bytes=len(payload),
        mime_type=content_type or f"image/{fmt.lower()}",
        width=width,
        height=height,
        image_format=fmt,
        color_mode=color_mode,
        mean_luminance=mean_lum,
        description=description,
        model_name=model_name,
        model_version=model_version,
        limitations=limitations,
        quality_flags=flags,
        duration_ms=elapsed,
    )
