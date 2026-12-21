import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from functools import lru_cache
from threading import BoundedSemaphore
from zoneinfo import ZoneInfo

from anyio import fail_after
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.core.config import get_settings
from app.core.db import SessionDep
from app.core.errors import AppError, Conflict, RateLimited, ValidationFailed, errors
from app.core.security import CurrentUser
from app.modules.asr.recognition import AUDIO_FORMATS, VoiceUnavailable, transcribe
from app.modules.series import service as series_service
from app.modules.series.models import MeetingStatus

router = APIRouter()
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_AUDIO_BYTES + 16 * 1024


class AudioTooLarge(AppError):
    status = 413
    title = "Content Too Large"
    code = "AUDIO_TOO_LARGE"


class UnsupportedAudio(AppError):
    status = 415
    title = "Unsupported Media Type"
    code = "UNSUPPORTED_AUDIO"


class UploadTimedOut(AppError):
    status = 408
    title = "Request Timeout"
    code = "AUDIO_UPLOAD_TIMEOUT"


class MultipartTooLarge(MultiPartException):
    pass


class MemoryMultipartParser(MultiPartParser):
    # Size is capped while reading the request. Spooled files stay in memory.
    spool_max_size = MAX_REQUEST_BYTES


class VoiceDecision(BaseModel):
    text: str
    assignee_id: uuid.UUID | None
    due_date: date | None
    done_criteria: str | None
    manual: bool


class VoiceDraft(VoiceDecision):
    """Первое предложение в полях верхнего уровня, все предложения фрагмента - в decisions."""

    transcript: str
    decisions: list[VoiceDecision]


class VoiceTranscript(BaseModel):
    """Расшифровка одного фрагмента длинной записи; пустая, если в нём только тишина."""

    transcript: str


class VoiceWindow(BaseModel):
    """Кусок расшифровки для разбора. Поручения берутся только из text.

    before и after - соседние предложения: по ним модель понимает, о чём речь, а поручение,
    сказанное на стыке, достаётся тому окну, в котором оно закончилось.
    """

    before: str = Field(default="", max_length=2000)
    text: str = Field(min_length=1, max_length=4000)
    after: str = Field(default="", max_length=2000)


class VoiceDecisions(BaseModel):
    decisions: list[VoiceDecision]


@lru_cache(maxsize=4)
def _capacity(size: int) -> BoundedSemaphore:
    return BoundedSemaphore(size)


async def _bounded_stream(request: Request) -> AsyncIterator[bytes]:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REQUEST_BYTES:
            raise MultipartTooLarge("Audio upload is too large")
        yield chunk


async def _read_upload(request: Request) -> tuple[bytes, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "multipart/form-data":
        raise UnsupportedAudio("Отправьте multipart/form-data с полем audio")
    size = request.headers.get("content-length")
    if (
        size is not None
        and size.isascii()
        and size.isdigit()
        and (len(size) > 8 or int(size) > MAX_REQUEST_BYTES)
    ):
        raise AudioTooLarge("Запись превышает 10 МиБ")
    try:
        with fail_after(30):
            form = await MemoryMultipartParser(
                request.headers, _bounded_stream(request), max_files=1, max_fields=0
            ).parse()
    except TimeoutError:
        raise UploadTimedOut("Истекло время загрузки записи") from None
    except MultipartTooLarge:
        raise AudioTooLarge("Запись превышает 10 МиБ") from None
    except (MultiPartException, ValueError):
        raise ValidationFailed("Некорректный multipart", code="INVALID_AUDIO") from None
    try:
        upload = form.get("audio")
        if not isinstance(upload, UploadFile) or upload.size == 0:
            raise ValidationFailed("Добавьте аудиозапись", code="EMPTY_AUDIO")
        if upload.size is not None and upload.size > MAX_AUDIO_BYTES:
            raise AudioTooLarge("Запись превышает 10 МиБ")
        media_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
        if media_type not in AUDIO_FORMATS:
            raise UnsupportedAudio("Поддерживаются WebM, Ogg и MP4")
        return await upload.read(), media_type
    finally:
        await form.close()


def _draft(audio: bytes, media_type: str, members: dict[str, str], today: date) -> VoiceDraft:
    from app.modules.asr.extract import extract

    settings = get_settings()
    transcript = transcribe(audio, media_type, settings.asr_model, settings.asr_model_dir)
    decisions = extract(transcript, members, today)
    return VoiceDraft(transcript=transcript, decisions=decisions, **decisions[0])


_AUDIO_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["audio"],
                    "properties": {"audio": {"type": "string", "format": "binary"}},
                },
            },
        },
    },
}


async def _live_series(db: SessionDep, user: CurrentUser, meeting_id: uuid.UUID):
    settings = get_settings()
    if not settings.asr_enabled:
        raise VoiceUnavailable("Голосовой ввод выключен", code="ASR_DISABLED")
    meeting, series = await run_in_threadpool(
        series_service.get_owned_meeting, db, user, meeting_id
    )
    series_service.archived_guard(series)
    if meeting.status != MeetingStatus.LIVE:
        raise Conflict("Встреча не идёт", code="MEETING_NOT_LIVE")
    return series


def _transcript(audio: bytes, media_type: str) -> str:
    settings = get_settings()
    try:
        return transcribe(audio, media_type, settings.asr_model, settings.asr_model_dir)
    except ValidationFailed as error:
        if error.code == "NO_SPEECH":
            return ""
        raise


@router.post(
    "/meetings/{meeting_id}/voice/transcript",
    tags=["meetings"],
    summary="Распознать фрагмент длинной записи",
    response_model=VoiceTranscript,
    responses=errors(401, 404, 408, 409, 413, 415, 422, 429, 503),
    openapi_extra=_AUDIO_BODY,
)
async def voice_transcript(
    meeting_id: uuid.UUID, request: Request, db: SessionDep, user: CurrentUser
) -> VoiceTranscript:
    await _live_series(db, user, meeting_id)
    capacity = _capacity(get_settings().asr_max_concurrent)
    if not capacity.acquire(blocking=False):
        raise RateLimited("Распознавание занято, попробуйте ещё раз", retry_after=3)
    try:
        audio, media_type = await _read_upload(request)
        return VoiceTranscript(transcript=await run_in_threadpool(_transcript, audio, media_type))
    finally:
        capacity.release()


@router.post(
    "/meetings/{meeting_id}/voice/decisions",
    tags=["meetings"],
    summary="Выделить поручения из куска расшифровки",
    response_model=VoiceDecisions,
    responses=errors(401, 404, 409, 422, 503),
)
async def voice_decisions(
    meeting_id: uuid.UUID, window: VoiceWindow, db: SessionDep, user: CurrentUser
) -> VoiceDecisions:
    from app.modules.asr.extract import extract_window

    series = await _live_series(db, user, meeting_id)
    persons = await run_in_threadpool(series_service.member_persons, db, series.id)
    members = {str(person.id): person.full_name for person in persons}
    today = datetime.now(ZoneInfo(series.timezone)).date()
    found = await run_in_threadpool(
        extract_window, window.before, window.text, window.after, members, today
    )
    return VoiceDecisions(decisions=found)


@router.post(
    "/meetings/{meeting_id}/voice",
    tags=["meetings"],
    summary="Распознать голосовой черновик решения",
    response_model=VoiceDraft,
    responses=errors(401, 404, 408, 409, 413, 415, 422, 429, 503),
    openapi_extra=_AUDIO_BODY,
)
async def voice(
    meeting_id: uuid.UUID, request: Request, db: SessionDep, user: CurrentUser
) -> VoiceDraft:
    settings = get_settings()
    series = await _live_series(db, user, meeting_id)
    capacity = _capacity(settings.asr_max_concurrent)
    if not capacity.acquire(blocking=False):
        raise RateLimited("Распознавание занято, попробуйте ещё раз", retry_after=3)
    try:
        audio, media_type = await _read_upload(request)
        persons = await run_in_threadpool(series_service.member_persons, db, series.id)
        members = {str(person.id): person.full_name for person in persons}
        today = datetime.now(ZoneInfo(series.timezone)).date()
        return await run_in_threadpool(_draft, audio, media_type, members, today)
    finally:
        capacity.release()
