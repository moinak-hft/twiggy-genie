"""Transcribe short, authenticated drafts. No filesystem writes or network downloads."""

import threading
from functools import lru_cache
from importlib.util import find_spec
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .auth import RateLimit

RATE = 16000
MAX_BYTES = 2 * RATE * 16  # 15 second UI timer plus one second of scheduling slack
_busy = threading.Lock()


@lru_cache(maxsize=1)
def available():
    if not find_spec("faster_whisper"):
        return False
    from huggingface_hub import try_to_load_from_cache

    return all(
        isinstance(try_to_load_from_cache("Systran/faster-whisper-tiny", name), str)
        for name in ("model.bin", "config.json", "tokenizer.json")
    )


@lru_cache(maxsize=1)
def model():
    from faster_whisper import WhisperModel

    return WhisperModel(
        "tiny", device="cpu", compute_type="int8", local_files_only=True
    )


def decode(pcm, lang):
    if not available():
        raise HTTPException(503, "Voice model unavailable. Please type your request.")
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    if np.abs(samples).max() < 0.004:
        raise HTTPException(422, "No speech detected. Please try again.")
    if not _busy.acquire(blocking=False):
        raise HTTPException(429, "Voice is busy. Please try again shortly.")
    try:
        segments, _ = model().transcribe(
            samples,
            language=lang,
            beam_size=3,
            condition_on_previous_text=False,
            temperature=0,
        )
        text = " ".join(
            s.text.strip() for s in segments if s.no_speech_prob < 0.7
        ).strip()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            503, "Couldn’t transcribe. Please type your request."
        ) from exc
    finally:
        _busy.release()
    if not 1 <= len(text) <= 600:
        raise HTTPException(422, "Try a shorter, clearer recording.")
    return {"text": text}


def voice_routes(current_user):
    router = APIRouter(prefix="/api/voice")

    @router.get("")
    def capabilities():
        return {"local": available()}

    @router.post(
        "/transcribe", dependencies=[Depends(current_user), Depends(RateLimit(12))]
    )
    async def transcript(request: Request, lang: Literal["en", "hi"] = "en"):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Expected mono 16 kHz PCM.")
        pcm = bytearray()
        async for part in request.stream():
            if len(pcm) + len(part) > MAX_BYTES:
                raise HTTPException(413, "Record up to 15 seconds.")
            pcm.extend(part)
        if len(pcm) < RATE // 2 or len(pcm) % 2:
            raise HTTPException(422, "Incomplete recording.")
        return await run_in_threadpool(decode, pcm, lang)

    return router
