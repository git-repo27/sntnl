import pytest


class FakeVad:
    def __init__(self, available=True, speech=True, prob=0.73):
        self.available = available
        self.speech = speech
        self.prob = prob
        self.seen_audio = None

    def probe_audio(self, audio_bytes):
        self.seen_audio = audio_bytes
        return type("Result", (), {"speech": self.speech, "prob": self.prob})()


def test_vad_probe_route_returns_speech_probability():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    vad = FakeVad(speech=True, prob=0.73)
    app = fastapi.FastAPI()
    app.include_router(setup_stt_routes(stt_service=object(), vad_probe=vad))

    response = TestClient(app).post(
        "/api/stt/vad-probe",
        files={"file": ("chunk.webm", b"audio bytes", "audio/webm")},
    )

    assert response.status_code == 200
    assert response.json() == {"speech": True, "prob": 0.73}
    assert vad.seen_audio == b"audio bytes"


def test_vad_probe_route_503_when_vad_unavailable():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    app = fastapi.FastAPI()
    app.include_router(setup_stt_routes(stt_service=object(), vad_probe=FakeVad(available=False)))

    response = TestClient(app).post(
        "/api/stt/vad-probe",
        files={"file": ("chunk.webm", b"audio bytes", "audio/webm")},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["message"] == "VAD service not available"


def test_vad_probe_route_rejects_empty_upload():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    app = fastapi.FastAPI()
    app.include_router(setup_stt_routes(stt_service=object(), vad_probe=FakeVad()))

    response = TestClient(app).post(
        "/api/stt/vad-probe",
        files={"file": ("chunk.webm", b"", "audio/webm")},
    )

    assert response.status_code == 400
    assert response.json()["detail"]["message"] == "Empty audio file"
