import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def test_canary_uses_language_and_pcm_limits(monkeypatch):
    from heyraspi.voice.backends import CanarySTT

    model = MagicMock()
    stream = model.create_stream.return_value
    stream.result.text = " No enciendas la luz. "
    factory = MagicMock(return_value=model)
    monkeypatch.setitem(
        sys.modules,
        "sherpa_onnx",
        SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_nemo_canary=factory)),
    )
    stt = CanarySTT("local-model", language="en")
    assert factory.call_args.kwargs["src_lang"] == "en"
    assert factory.call_args.kwargs["tgt_lang"] == "en"
    assert stt.transcribe(b"\x00\x01" * 1600) == "No enciendas la luz."
    assert stream.accept_waveform.call_args.args[0] == 16000
    with pytest.raises(ValueError):
        stt.transcribe(b"\x00" * (16000 * 2 * 12 + 2))


async def test_spoken_prompt_preserves_continuous_listening(tmp_path):
    from heyraspi.core.engine import Engine
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store
    from heyraspi.voice.service import VoiceService

    store = Store(tmp_path / "voice.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        service = VoiceService(engine)
        service.continuous = True
        pipeline = MagicMock()
        pipeline.tts.speak = MagicMock()
        service.pipeline = pipeline
        await service.notify("Te escucho.")
        assert service.continuous is True
        assert service.state == "WAKE_LISTENING"
        assert not service.muted
        assert not store.rows(
            "SELECT value FROM setting WHERE key='voice.continuous' AND value='false'"
        )
    finally:
        store.close()


def test_voice_configuration_selects_fast_engine_and_language(tmp_path, monkeypatch):
    from heyraspi.memory.store import Store
    from heyraspi.preferences import save_value
    from heyraspi.voice import service

    store = Store(tmp_path / "preferences.sqlite")
    fast, accurate = MagicMock(), MagicMock()
    monkeypatch.setattr(service, "CanarySTT", fast)
    monkeypatch.setattr(service, "WhisperSTT", accurate)
    monkeypatch.setenv("HEYRASPI_STT_MODEL", "existing-whisper")
    canary_dir = tmp_path / "canary-int8"
    canary_dir.mkdir()
    for name in service.CANARY_FILES:
        (canary_dir / name).write_bytes(b"model")
    monkeypatch.setenv("HEYRASPI_CANARY_MODEL", str(canary_dir))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace())
    try:
        save_value(store, "app.preferences", {"stt_engine": "canary", "language": "en"})
        assert service.configured_stt(store) is fast.return_value
        assert fast.call_args.kwargs["language"] == "en"
        accurate.assert_not_called()
        save_value(store, "app.preferences", {"stt_engine": "whisper", "language": "es"})
        assert service.configured_stt(store) is accurate.return_value
        accurate.assert_called_once_with("existing-whisper")
        assert accurate.return_value.language == "es"
    finally:
        store.close()


def test_canary_preflight_does_not_require_whisper_model(tmp_path, monkeypatch):
    from heyraspi.memory.store import Store
    from heyraspi.preferences import save_value
    from heyraspi.voice import service

    store = Store(tmp_path / "canary-preflight.sqlite")
    model_dir = tmp_path / "canary-int8"
    model_dir.mkdir()
    for name in service.CANARY_FILES:
        (model_dir / name).write_bytes(b"model")
    monkeypatch.setenv("HEYRASPI_CANARY_MODEL", str(model_dir))
    monkeypatch.delenv("HEYRASPI_STT_MODEL", raising=False)
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace())
    try:
        save_value(store, "app.preferences", {"stt_engine": "canary"})
        assert service.stt_configuration_error(store) == ""
    finally:
        store.close()


def test_canary_preflight_explains_missing_model(tmp_path, monkeypatch):
    from heyraspi.memory.store import Store
    from heyraspi.preferences import save_value
    from heyraspi.voice import service

    store = Store(tmp_path / "canary-missing.sqlite")
    monkeypatch.setenv("HEYRASPI_CANARY_MODEL", str(tmp_path / "missing-canary"))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace())
    try:
        save_value(store, "app.preferences", {"stt_engine": "canary"})
        error = service.stt_configuration_error(store)
        assert error and "scripts/install_canary.py" in error
    finally:
        store.close()


async def test_voice_can_prepare_without_microphone_or_speaker(tmp_path, monkeypatch):
    import numpy as np

    from heyraspi.core.engine import Engine
    from heyraspi.gateway.simulated import SimulatedGateway
    from heyraspi.memory.store import Store
    from heyraspi.voice import service

    store = Store(tmp_path / "prepare.sqlite")
    engine = Engine(store, SimulatedGateway())
    voice = service.VoiceService(engine)
    stt = MagicMock()
    tts = MagicMock()
    tts.warmup = MagicMock()
    monkeypatch.setattr(service, "configured_stt", lambda *a: stt)
    monkeypatch.setattr(service, "configured_tts", lambda *a: tts)
    monkeypatch.setenv("HEYRASPI_STT_MODEL", "existing-local")
    import sounddevice

    monkeypatch.setattr(sounddevice, "play", lambda *a, **k: pytest.fail("No debe reproducir"))
    monkeypatch.setattr(
        sounddevice, "InputStream", lambda *a, **k: pytest.fail("No debe abrir el micrófono")
    )
    try:
        await voice.warmup()
        assert voice.preparation_status()["state"] == "ready"
        assert voice.muted
        assert voice.pipeline is not None
        assert stt.transcribe.call_count == 1
        assert not np.frombuffer(stt.transcribe.call_args.args[0], np.int16).any()
        tts.speak.assert_not_called()
        await voice.warmup()
        assert stt.transcribe.call_count == 1
    finally:
        await voice.close()
        store.close()


def test_silero_endpoint_crops_background_and_bounds_rolling_vad(monkeypatch):
    import types

    import numpy as np

    from heyraspi.voice import capture
    from heyraspi.voice.backends import SileroEndpoint

    source = np.concatenate(
        [
            np.zeros(16000, dtype=np.int16),
            np.full(16000, 4000, dtype=np.int16),
            np.zeros(16000, dtype=np.int16),
        ]
    )
    # Simula los tamaños variables que puede producir el remuestreo de PortAudio.
    sizes = (700, 2500, 1200, 900, 3000, 1700, 800, 2300)
    blocks = []
    offset = 0
    index = 0
    while offset < len(source):
        size = sizes[index % len(sizes)]
        blocks.append(source[offset : offset + size])
        offset += size
        index += 1
    calls = []

    def get_speech_timestamps(samples, options, sampling_rate):
        calls.append(len(samples))
        active = np.flatnonzero(np.abs(samples) > 0.02)
        if not len(active):
            return []
        return [{"start": int(active[0]), "end": int(active[-1]) + 1}]

    vad = types.ModuleType("faster_whisper.vad")
    vad.VadOptions = lambda **kwargs: kwargs
    vad.get_speech_timestamps = get_speech_timestamps
    parent = types.ModuleType("faster_whisper")
    parent.__path__ = []
    monkeypatch.setitem(sys.modules, "faster_whisper", parent)
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", vad)
    monkeypatch.setattr(
        capture,
        "microphone_pcm",
        lambda *args, **kwargs: (block.tobytes() for block in blocks),
        raising=False,
    )

    audio = SileroEndpoint().capture()

    samples = np.frombuffer(audio, dtype=np.int16)
    assert len(samples) == 16000 + 1600 + 2400
    assert samples[0] == 0 and samples[-1] == 0
    assert np.max(np.abs(samples)) == 4000
    assert len(calls) > 2
    assert all(length <= SileroEndpoint.WINDOW_SAMPLES for length in calls[:-1])
    assert 32000 + 8800 < calls[-1] < len(source)
