from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.modules.asr import extract, recognition
from app.modules.asr import router as voice_router
from app.modules.items.models import Item
from app.modules.series.models import MeetingStatus
from tests.factories import add_member, make_meeting, make_series, make_user

AUDIO = {"audio": ("sample.webm", b"audio", "audio/webm")}


@pytest.fixture
def live_voice(db, world, monkeypatch):
    monkeypatch.setenv("ASR_ENABLED", "true")
    get_settings.cache_clear()
    meeting = make_meeting(db, world.series, status=MeetingStatus.LIVE)
    return f"/api/v1/meetings/{meeting.id}/voice"


def test_voice_requires_authentication(client, live_voice):
    assert client.post(live_voice, files=AUDIO).status_code == 401


def test_voice_checks_owner_and_live_status(authed, db, world, live_voice):
    other = make_user(db)
    foreign = make_meeting(db, make_series(db, other), status=MeetingStatus.LIVE)
    assert authed.post(f"/api/v1/meetings/{foreign.id}/voice", files=AUDIO).status_code == 404
    response = authed.post(f"/api/v1/meetings/{world.meeting.id}/voice", files=AUDIO)
    assert response.status_code == 409
    assert response.json()["code"] == "MEETING_NOT_LIVE"


def test_voice_draft_contains_transcript_without_creating_item(
    authed, db, world, live_voice, monkeypatch
):
    add_member(db, world.series, world.person)
    count = db.scalar(select(func.count()).select_from(Item))

    def fake_transcribe(audio, media_type, model, cache_dir):
        assert audio == b"audio"
        assert media_type == "audio/webm"
        assert model == "small"
        return "Подготовить отчёт"

    def fake_extract(transcript, members, today):
        assert members == {str(world.person.id): world.person.full_name}
        assert today == datetime.now(ZoneInfo(world.series.timezone)).date()
        first = {
            "text": transcript,
            "assignee_id": str(world.person.id),
            "due_date": None,
            "done_criteria": None,
            "manual": True,
        }
        return [first, first | {"text": "Обновить договор", "assignee_id": None}]

    monkeypatch.setattr(voice_router, "transcribe", fake_transcribe)
    monkeypatch.setattr(extract, "extract", fake_extract)
    response = authed.post(live_voice, files=AUDIO)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "transcript": "Подготовить отчёт",
        "text": "Подготовить отчёт",
        "assignee_id": str(world.person.id),
        "due_date": None,
        "done_criteria": None,
        "manual": True,
        "decisions": [
            {
                "text": "Подготовить отчёт",
                "assignee_id": str(world.person.id),
                "due_date": None,
                "done_criteria": None,
                "manual": True,
            },
            {
                "text": "Обновить договор",
                "assignee_id": None,
                "due_date": None,
                "done_criteria": None,
                "manual": True,
            },
        ],
    }
    assert db.scalar(select(func.count()).select_from(Item)) == count


def test_reviewed_voice_keeps_cleared_fields(authed, live_voice, world, db):
    add_member(db, world.series, world.person)
    path = live_voice.removesuffix("voice") + "items"
    body = {"raw_text": f"{world.person.full_name} подготовить отчёт завтра", "reviewed_voice": {}}
    response = authed.post(path, json=body)
    assert response.status_code in (200, 201), response.text
    item = response.json()
    assert item["source"] == "asr"
    assert item["status"] == "draft"
    assert item["assignee"] is None
    assert item["due_date"] is None
    assert item["what"] == body["raw_text"]


def test_voice_limits_payload_and_rejects_unsupported_audio(authed, live_voice, monkeypatch):
    monkeypatch.setattr(voice_router, "MAX_AUDIO_BYTES", 16)
    monkeypatch.setattr(voice_router, "MAX_REQUEST_BYTES", 512)
    large = authed.post(live_voice, files={"audio": ("audio.webm", b"x" * 17, "audio/webm")})
    assert large.status_code == 413
    multipart = b'--clip\r\nContent-Disposition: form-data; name="audio"; filename="clip.webm"\r\n'
    multipart += b"Content-Type: audio/webm\r\n\r\n"
    huge = authed.post(
        live_voice,
        content=iter([multipart, b"x" * 512, b"\r\n--clip--\r\n"]),
        headers={"Content-Type": "multipart/form-data; boundary=clip"},
    )
    assert huge.status_code == 413
    wrong = authed.post(live_voice, files={"audio": ("audio.wav", b"data", "audio/wav")})
    assert wrong.status_code == 415
    malformed = authed.post(
        live_voice, content=b"", headers={"Content-Type": "multipart/form-data"}
    )
    assert malformed.status_code == 422


def test_voice_returns_retry_after_when_busy(authed, live_voice):
    capacity = voice_router._capacity(1)
    assert capacity.acquire(blocking=False)
    try:
        response = authed.post(live_voice, files=AUDIO)
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0
    finally:
        capacity.release()


def test_voice_can_be_disabled(authed, live_voice, monkeypatch):
    monkeypatch.setenv("ASR_ENABLED", "false")
    get_settings.cache_clear()
    response = authed.post(live_voice, files=AUDIO)
    assert response.status_code == 503
    assert response.json()["code"] == "ASR_DISABLED"


@pytest.mark.parametrize(("seconds", "expected"), [(1, "ok"), (301, "AUDIO_TOO_LONG")])
def test_decode_real_ogg_enforces_duration(seconds, expected):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    audio = BytesIO()
    with av.open(audio, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=48_000)
        stream.layout = "mono"
        for _ in range(seconds):
            frame = av.AudioFrame.from_ndarray(
                np.zeros((1, 48_000), dtype=np.int16), format="s16", layout="mono"
            )
            frame.sample_rate = 48_000
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))
    if expected == "ok":
        samples = recognition._decode(audio.getvalue(), "audio/ogg")
        assert samples.shape == (recognition.SAMPLE_RATE,)
    else:
        with pytest.raises(ValidationFailed) as error:
            recognition._decode(audio.getvalue(), "audio/ogg")
        assert error.value.code == expected


def test_missing_recognition_dependency_is_unavailable(monkeypatch):
    def no_dependency(*args):
        raise ImportError("Missing decoder")

    monkeypatch.setattr(recognition, "_decode", no_dependency)
    with pytest.raises(recognition.VoiceUnavailable):
        recognition.transcribe(b"audio", "audio/ogg", "small", "")


def test_fragment_transcript_and_silence(authed, live_voice, monkeypatch):
    path = live_voice + "/transcript"
    monkeypatch.setattr(voice_router, "transcribe", lambda *args: "Дима обновит договор")
    response = authed.post(path, files=AUDIO)
    assert response.status_code == 200, response.text
    assert response.json() == {"transcript": "Дима обновит договор"}

    def silence(*args):
        raise ValidationFailed("Речь не распознана", code="NO_SPEECH")

    monkeypatch.setattr(voice_router, "transcribe", silence)
    assert authed.post(path, files=AUDIO).json() == {"transcript": ""}


def test_window_decisions_use_members_and_meeting_date(authed, db, world, live_voice, monkeypatch):
    add_member(db, world.series, world.person)
    calls = []

    def fake_window(before, text, after, members, today):
        calls.append((before, text, after, members, today))
        return [
            {
                "text": "Обновить договор",
                "assignee_id": str(world.person.id),
                "due_date": None,
                "done_criteria": None,
                "manual": True,
            }
        ]

    monkeypatch.setattr(extract, "extract_window", fake_window)
    body = {"before": "Раньше.", "text": "Обновить договор.", "after": "Потом."}
    response = authed.post(live_voice + "/decisions", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["decisions"][0]["text"] == "Обновить договор"
    ((before, text, after, members, today),) = calls
    assert (before, text, after) == ("Раньше.", "Обновить договор.", "Потом.")
    assert members == {str(world.person.id): world.person.full_name}
    assert today == datetime.now(ZoneInfo(world.series.timezone)).date()
    assert authed.post(live_voice + "/decisions", json={"text": ""}).status_code == 422


def test_window_decisions_need_live_meeting(authed, world):
    path = f"/api/v1/meetings/{world.meeting.id}/voice/decisions"
    response = authed.post(path, json={"text": "Обновить договор."})
    assert response.status_code in (409, 503)
