"""Audio validation, duration checks, replaceable ASR adapter, and transcript summary."""

from __future__ import annotations

import io
import time
import wave
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status

from backend.app.config import Settings
from backend.app.services.pdf_pipeline import store_upload_bytes

AUDIO_EXTRACTOR_NAME = "medisense_audio_adapter"
AUDIO_EXTRACTOR_VERSION = "1.0.0"

_ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac"}


@dataclass
class TranscriptSegment:
    start_sec: float
    end_sec: float
    text: str
    confidence: float


@dataclass
class AudioExtractionResult:
    content_hash: str
    storage_key: str
    size_bytes: int
    mime_type: str
    audio_format: str
    duration_seconds: float | None
    sample_rate: int | None
    channels: int | None
    segments: list[TranscriptSegment]
    transcript_summary: str
    low_confidence_segments: list[dict[str, Any]]
    model_name: str
    model_version: str
    quality_flags: list[str]
    duration_ms: float


def _detect_audio_signature(payload: bytes, ext: str) -> str:
    if ext == ".wav" and payload[:4] == b"RIFF" and payload[8:12] == b"WAVE":
        return "WAV"
    if ext == ".mp3" and (payload[:3] == b"ID3" or payload[:2] in {b"\xff\xfb", b"\xff\xf3"}):
        return "MP3"
    if ext == ".ogg" and payload[:4] == b"OggS":
        return "OGG"
    if ext == ".flac" and payload[:4] == b"fLaC":
        return "FLAC"
    if ext == ".m4a" and b"ftyp" in payload[:16]:
        return "M4A"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Invalid or unrecognized audio file signature for {ext}",
    )


class AudioAdapter:
    """Replaceable ASR adapter; never fabricates a transcript when ASR weights are unavailable."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def transcribe(
        self, payload: bytes, audio_format: str, duration_seconds: float | None
    ) -> tuple[list[TranscriptSegment], str, str, list[str]]:
        if self.settings.model_mode == "demo" or not self.settings.llm_api_key:
            return (
                [],
                "asr-unavailable-demo-mode",
                "1.0.0",
                ["experimental_audio_adapter", "asr_model_unavailable", "requires_human_review"],
            )
        return (
            [],
            "configured-asr-placeholder",
            "1.0.0",
            ["experimental_audio_adapter", "requires_human_review"],
        )


def process_audio_upload(
    payload: bytes,
    filename: str,
    content_type: str | None,
    settings: Settings,
    *,
    audio_adapter: AudioAdapter | None = None,
) -> AudioExtractionResult:
    """Validate audio format/signature/size/duration and run replaceable ASR adapter."""
    start = time.perf_counter()
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _ALLOWED_AUDIO_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid audio extension; allowed: .wav, .mp3, .m4a, .ogg, .flac",
        )
    if not payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty audio uploaded")
    if len(payload) > settings.max_audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Audio exceeds {settings.max_audio_mb} MB limit",
        )

    audio_format = _detect_audio_signature(payload, ext)
    duration_seconds: float | None = None
    sample_rate: int | None = None
    channels: int | None = None

    if audio_format == "WAV":
        try:
            with wave.open(io.BytesIO(payload), "rb") as wav:
                sample_rate = wav.getframerate()
                channels = wav.getnchannels()
                frames = wav.getnframes()
                duration_seconds = round(frames / float(sample_rate), 2) if sample_rate else 0.0
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Malformed WAV audio file",
            ) from exc

        if duration_seconds is not None and duration_seconds > settings.max_audio_seconds:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Audio duration exceeds {settings.max_audio_seconds}s limit",
            )

    storage_key, content_hash = store_upload_bytes(payload, ext, settings)
    adapter = audio_adapter or AudioAdapter(settings)
    segments, model_name, model_version, flags = adapter.transcribe(
        payload, audio_format, duration_seconds
    )

    low_conf = [
        {
            "start_sec": seg.start_sec,
            "end_sec": seg.end_sec,
            "confidence": seg.confidence,
            "reason": "low_asr_confidence",
        }
        for seg in segments
        if seg.confidence < 0.75
    ]
    if low_conf and "low_confidence_segments" not in flags:
        flags = [*flags, "low_confidence_segments"]

    if segments:
        # Summary strictly derived from transcript segments only (never hallucinated facts)
        joined = " ".join(s.text.strip() for s in segments if s.text.strip())
        summary = f"Transcript ({len(segments)} segments): {joined[:500]}"
    else:
        summary = (
            f"Audio validated ({audio_format}, duration="
            f"{duration_seconds if duration_seconds is not None else 'unknown'}s). "
            "No transcript generated because live ASR is not enabled."
        )

    elapsed = round((time.perf_counter() - start) * 1000, 2)
    return AudioExtractionResult(
        content_hash=content_hash,
        storage_key=storage_key,
        size_bytes=len(payload),
        mime_type=content_type or f"audio/{audio_format.lower()}",
        audio_format=audio_format,
        duration_seconds=duration_seconds,
        sample_rate=sample_rate,
        channels=channels,
        segments=segments,
        transcript_summary=summary,
        low_confidence_segments=low_conf,
        model_name=model_name,
        model_version=model_version,
        quality_flags=sorted(set(flags)),
        duration_ms=elapsed,
    )
