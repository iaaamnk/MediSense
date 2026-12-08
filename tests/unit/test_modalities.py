"""Unit tests for P4 image and audio pipelines."""

import io
import struct
import wave

import pytest
from fastapi import HTTPException
from PIL import Image

from backend.app.config import Settings
from backend.app.services.audio_pipeline import (
    AudioAdapter,
    TranscriptSegment,
    process_audio_upload,
)
from backend.app.services.image_pipeline import process_image_upload


def make_synthetic_png(width: int = 64, height: int = 64) -> bytes:
    img = Image.new("RGB", (width, height), color=(120, 140, 160))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_synthetic_wav(duration_sec: float = 0.5, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * n_frames, *([0] * n_frames)))
    return buf.getvalue()


def test_image_pipeline_valid_and_invalid(test_settings: Settings):
    png = make_synthetic_png(128, 96)
    res = process_image_upload(png, "chest_demo.png", "image/png", test_settings)
    assert res.width == 128
    assert res.height == 96
    assert res.image_format == "PNG"
    assert "experimental_vision_adapter" in res.quality_flags
    assert "requires_human_review" in res.quality_flags
    assert (test_settings.upload_dir / res.storage_key).exists()
    assert (test_settings.upload_dir / res.preview_key).exists()

    with pytest.raises(HTTPException) as exc:
        process_image_upload(b"NOT_AN_IMAGE", "bad.png", "image/png", test_settings)
    assert exc.value.status_code == 400


def test_audio_pipeline_wav_and_low_confidence(test_settings: Settings):
    wav_bytes = make_synthetic_wav(duration_sec=1.0)
    res = process_audio_upload(wav_bytes, "consult.wav", "audio/wav", test_settings)
    assert res.audio_format == "WAV"
    assert res.duration_seconds == 1.0
    assert res.sample_rate == 8000
    assert "asr_model_unavailable" in res.quality_flags
    assert res.segments == []

    class FakeAsrAdapter(AudioAdapter):
        def transcribe(self, payload, audio_format, duration_seconds):
            return (
                [
                    TranscriptSegment(0.0, 0.5, "Follow up blood pressure.", 0.92),
                    TranscriptSegment(0.5, 1.0, "[inaudible medication dose]", 0.41),
                ],
                "fake-asr",
                "0.1",
                ["experimental_audio_adapter"],
            )

    res2 = process_audio_upload(
        wav_bytes,
        "consult2.wav",
        "audio/wav",
        test_settings,
        audio_adapter=FakeAsrAdapter(test_settings),
    )
    assert len(res2.segments) == 2
    assert len(res2.low_confidence_segments) == 1
    assert "low_confidence_segments" in res2.quality_flags

    with pytest.raises(HTTPException) as bad_ext:
        process_audio_upload(b"RIFF0000WAVE", "bad.exe", "application/octet-stream", test_settings)
    assert bad_ext.value.status_code == 400
