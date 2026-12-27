from __future__ import annotations

import os
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext

router = APIRouter(tags=["voice_gateway"])


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    locale: str = "en-IN"


def format_for_speech(markdown_text: str) -> str:
    """Strip markdown, code spans, URLs, and brackets for natural TTS playback."""
    cleaned = re.sub(r"```.*?```", "", markdown_text, flags=re.S)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]*)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]*)\*", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


@router.post("/api/voice/transcribe")
async def transcribe_audio(
    _user: AuthUserContext = Depends(require_bearer_user),
) -> dict[str, object]:
    if not os.getenv("VOICE_STT_API_KEY", "").strip():
        raise AppError(
            code="VOICE_NOT_SUPPORTED",
            message="Cloud STT provider is not configured. Use browser Web Speech API adapter.",
            status_code=501,
        )
    raise AppError(
        code="VOICE_NOT_SUPPORTED",
        message="Cloud STT adapter slot ready for Whisper/Deepgram key integration.",
        status_code=501,
    )


@router.post("/api/voice/synthesize")
async def synthesize_speech(
    _payload: SynthesizeRequest,
    _user: AuthUserContext = Depends(require_bearer_user),
) -> dict[str, object]:
    if not os.getenv("VOICE_TTS_API_KEY", "").strip():
        raise AppError(
            code="VOICE_NOT_SUPPORTED",
            message="Cloud TTS provider is not configured. Use browser Web Speech API adapter.",
            status_code=501,
        )
    raise AppError(
        code="VOICE_NOT_SUPPORTED",
        message="Cloud TTS adapter slot ready for ElevenLabs/Deepgram key integration.",
        status_code=501,
    )
