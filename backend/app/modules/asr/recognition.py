from functools import lru_cache
from io import BytesIO
from threading import Lock
from typing import TYPE_CHECKING

from app.core.errors import AppError, ValidationFailed

if TYPE_CHECKING:
    import numpy as np
    from faster_whisper import WhisperModel

# Браузер шлёт фрагменты по 2 минуты; запас на нахлёст и медленную сеть.
MAX_AUDIO_SECONDS = 300
SAMPLE_RATE = 16_000
AUDIO_FORMATS = {"audio/webm": "matroska", "audio/ogg": "ogg", "audio/mp4": "mov"}
_model_lock = Lock()


class VoiceUnavailable(AppError):
    status = 503
    title = "Service Unavailable"
    code = "ASR_UNAVAILABLE"


def _deny_external_io(*args: object) -> None:
    raise PermissionError("External media references are disabled")


def _too_long() -> ValidationFailed:
    return ValidationFailed("Фрагмент длиннее 5 минут", code="AUDIO_TOO_LONG")


def _decode(audio: bytes, media_type: str) -> "np.ndarray":
    import av
    import numpy as np

    chunks = []
    duration = 0.0
    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    try:
        with av.open(
            BytesIO(audio),
            format=AUDIO_FORMATS[media_type],
            io_open=_deny_external_io,
            options={"enable_drefs": "0", "use_absolute_path": "0"},
        ) as container:
            if (
                container.duration is not None
                and container.duration > MAX_AUDIO_SECONDS * av.time_base
            ):
                raise _too_long()
            if len(container.streams.audio) != 1:
                raise ValidationFailed("Нужна одна аудиодорожка", code="INVALID_AUDIO")
            stream = container.streams.audio[0]
            stream.codec_context.thread_count = 1
            for frame in container.decode(stream):
                if not 8_000 <= frame.sample_rate <= 192_000 or len(frame.layout.channels) > 8:
                    raise ValidationFailed(
                        "Параметры аудио не поддерживаются", code="INVALID_AUDIO"
                    )
                duration += frame.samples / frame.sample_rate
                if duration > MAX_AUDIO_SECONDS + 1e-9:
                    raise _too_long()
                # Временные метки из файла не нужны для последовательного распознавания.
                frame.pts = None
                chunks.extend(piece.to_ndarray()[0] for piece in resampler.resample(frame))
            if duration:
                chunks.extend(piece.to_ndarray()[0] for piece in resampler.resample(None))
    except (av.error.FFmpegError, ValueError, OSError):
        raise ValidationFailed("Не удалось прочитать аудиозапись", code="INVALID_AUDIO") from None
    if not chunks:
        raise ValidationFailed("В записи нет звука", code="EMPTY_AUDIO")
    return np.concatenate(chunks)


@lru_cache(maxsize=1)
def _model(name: str, cache_dir: str) -> "WhisperModel":
    from faster_whisper import WhisperModel

    return WhisperModel(name, device="cpu", compute_type="int8", download_root=cache_dir or None)


def transcribe(audio: bytes, media_type: str, model: str, cache_dir: str) -> str:
    try:
        samples = _decode(audio, media_type)
        with _model_lock:
            recognizer = _model(model, cache_dir)
        segments, _ = recognizer.transcribe(samples, language="ru", vad_filter=True, beam_size=1)
        transcript = " ".join(segment.text.strip() for segment in segments).strip()
    except ValidationFailed:
        raise
    except Exception:
        raise VoiceUnavailable("Распознавание речи временно недоступно") from None
    if not transcript:
        raise ValidationFailed("Речь не распознана", code="NO_SPEECH")
    return transcript
