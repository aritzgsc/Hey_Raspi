import numpy as np
import pytest

from heyraspi.voice.capture import PCMConverter, microphone_pcm


@pytest.mark.parametrize("rate", [44100, 48000])
def test_stereo_conversion_preserves_duration_and_speech_band_frequency(rate):
    signal = (12000 * np.sin(2 * np.pi * 1000 * np.arange(rate // 5) / rate)).astype(np.int16)
    stereo = np.column_stack([signal, signal])
    converter = PCMConverter(rate, 2)
    pcm = (
        converter.convert(stereo[: rate // 10])
        + converter.convert(stereo[rate // 10 :])
        + converter.finish()
    )
    mono = np.frombuffer(pcm, dtype=np.int16)
    assert len(mono) == 3200
    frequency = np.argmax(abs(np.fft.rfft(mono))) * 16000 / len(mono)
    assert 995 <= frequency <= 1005
    assert np.max(abs(mono)) > 8000


def test_callback_capture_uses_native_format_and_closes(monkeypatch):
    import sounddevice as sd

    opened = []

    class Stream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            opened.append(self)
            self.closed = False

        def __enter__(self):
            assert self.kwargs["samplerate"] == 48000
            assert self.kwargs["channels"] == 2
            for _ in range(3):
                self.kwargs["callback"](np.full((4800, 2), 1000, dtype=np.int16), 4800, None, None)
            return self

        def __exit__(self, *_):
            self.closed = True

    monkeypatch.setattr(
        sd,
        "query_devices",
        lambda *_: {"hostapi": 4, "default_samplerate": 48000, "max_input_channels": 2},
    )
    monkeypatch.setattr(sd, "query_hostapis", lambda *_: {"name": "Windows WDM-KS"})
    monkeypatch.setattr(sd, "InputStream", Stream)
    data = b"".join(microphone_pcm(20, seconds=0.3))
    assert len(data) == 16000 * 2 * 0.3
    assert opened[0].closed


def test_integrated_audio_is_found_after_device_indices_change(monkeypatch):
    import sounddevice as sd

    from heyraspi.voice.service import laptop_devices

    devices = [
        {
            "name": "Varios micrófonos (Realtek HD Audio Mic input)",
            "hostapi": 1,
            "max_input_channels": 2,
            "max_output_channels": 0,
        },
        {
            "name": "Varios micrófonos (Realtek)",
            "hostapi": 0,
            "max_input_channels": 2,
            "max_output_channels": 0,
        },
        {
            "name": "Altavoces (Realtek Audio)",
            "hostapi": 0,
            "max_input_channels": 0,
            "max_output_channels": 8,
        },
        {"name": "Pantalla USB", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
    ]
    monkeypatch.setenv("HEYRASPI_INPUT_DEVICE", "20")
    monkeypatch.setenv("HEYRASPI_OUTPUT_DEVICE", "1")
    monkeypatch.setattr(sd, "query_devices", lambda: devices)
    monkeypatch.setattr(sd, "query_hostapis", lambda: [{"name": "MME"}, {"name": "Windows WDM-KS"}])
    monkeypatch.setattr(sd, "default", type("Defaults", (), {"device": (1, 3)})())
    assert laptop_devices() == (0, 3)


@pytest.mark.parametrize("windows_mapper", [False, True])
def test_headset_microphone_uses_windows_default_playback(monkeypatch, windows_mapper):
    import sounddevice as sd

    from heyraspi.voice.service import laptop_devices

    devices = [
        {
            "name": "Micrófono (G432 Gaming Headset)",
            "hostapi": 0,
            "max_input_channels": 1,
            "max_output_channels": 0,
        },
        {
            "name": "Varios micrófonos (Realtek HD Audio Mic input)",
            "hostapi": 1,
            "max_input_channels": 2,
            "max_output_channels": 0,
        },
        {
            "name": "Micrófono 1 (G432 Gaming Headset)",
            "hostapi": 1,
            "max_input_channels": 1,
            "max_output_channels": 0,
        },
        {
            "name": "Altavoces (Realtek Audio)",
            "hostapi": 0,
            "max_input_channels": 0,
            "max_output_channels": 8,
        },
    ]
    devices.extend(
        [
            {
                "name": "Altavoces (G432 Gaming Headset)",
                "hostapi": 0,
                "max_input_channels": 0,
                "max_output_channels": 8,
            },
            {
                "name": "LG ULTRAWIDE (HD Audio)",
                "hostapi": 0,
                "max_input_channels": 0,
                "max_output_channels": 2,
            },
        ]
    )
    if windows_mapper:
        devices.append(
            {
                "name": "Microsoft Sound Mapper - Output",
                "hostapi": 0,
                "max_input_channels": 0,
                "max_output_channels": 2,
            }
        )
    monkeypatch.delenv("HEYRASPI_INPUT_DEVICE", raising=False)
    monkeypatch.delenv("HEYRASPI_OUTPUT_DEVICE", raising=False)
    monkeypatch.setattr(sd, "query_devices", lambda: devices)
    monkeypatch.setattr(sd, "query_hostapis", lambda: [{"name": "MME"}, {"name": "Windows WDM-KS"}])
    monkeypatch.setattr(sd, "default", type("Defaults", (), {"device": (0, 5)})())
    assert laptop_devices() == (2, 6 if windows_mapper else 5)
    monkeypatch.setenv("HEYRASPI_OUTPUT_DEVICE", "3")
    assert laptop_devices() == (2, 3)


def test_linux_audio_selection_uses_default_or_first_available_device(monkeypatch):
    import sys
    from types import SimpleNamespace

    from heyraspi.voice import service

    if service.os.name == "nt":
        pytest.skip("La selección de dispositivos Linux se prueba en Linux.")

    devices = [
        {"name": "Monitor HDMI", "max_input_channels": 0, "max_output_channels": 0},
        {"name": "USB headset microphone", "max_input_channels": 1, "max_output_channels": 0},
        {"name": "Bluetooth speaker", "max_input_channels": 0, "max_output_channels": 2},
    ]
    fake_sounddevice = SimpleNamespace(
        query_devices=lambda: devices,
        query_hostapis=lambda: [],
        default=SimpleNamespace(device=(-1, -1)),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sounddevice)
    monkeypatch.delenv("HEYRASPI_INPUT_DEVICE", raising=False)
    monkeypatch.delenv("HEYRASPI_OUTPUT_DEVICE", raising=False)

    assert service.laptop_devices() == (1, 2)


def test_pcm_levels_reports_silence_and_clipping():
    from heyraspi.voice.diagnostics import pcm_levels

    silence = pcm_levels(np.zeros((1600, 1), dtype=np.int16), 16000)
    assert silence["duration_seconds"] == 0.1
    assert silence["rms_dbfs"] == -120
    assert silence["peak_dbfs"] == -120
    assert silence["silent_frames_percent"] == 100
    assert silence["clipped_samples_percent"] == 0

    clipped = pcm_levels(np.array([[-32768, 32767]], dtype=np.int16), 16000)
    assert clipped["peak_dbfs"] == 0
    assert clipped["clipped_samples_percent"] == 100


def test_pcm_levels_reports_stereo_channel_imbalance():
    from heyraspi.voice.diagnostics import pcm_levels

    audio = np.column_stack(
        [np.full(1600, 16384, dtype=np.int16), np.zeros(1600, dtype=np.int16)]
    )
    result = pcm_levels(audio, 16000)
    assert result["channels"] == 2
    assert result["channel_rms_dbfs"] == [-6.0, -120]
    assert result["silent_frames_percent"] == 0


def test_pcm_levels_rejects_invalid_audio():
    from heyraspi.voice.diagnostics import pcm_levels

    with pytest.raises(ValueError):
        pcm_levels(np.zeros((0, 1), dtype=np.int16), 16000)
    with pytest.raises(ValueError):
        pcm_levels(np.zeros((100, 1), dtype=np.float32), 16000)
    with pytest.raises(ValueError):
        pcm_levels(np.zeros((100, 3), dtype=np.int16), 16000)


def test_audio_diagnostic_reads_saved_device_from_read_only_database(tmp_path):
    import json
    import sqlite3

    from scripts.diagnose_audio import saved_input_device

    database = tmp_path / "heyraspi.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE setting(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO setting VALUES(?,?)",
            ("app.preferences", json.dumps({"input_device": 7})),
        )

    assert saved_input_device(database) == 7
    assert saved_input_device(tmp_path / "missing.sqlite") is None
    with pytest.raises(sqlite3.OperationalError):
        uri = database.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            connection.execute("UPDATE setting SET value='{}'")
