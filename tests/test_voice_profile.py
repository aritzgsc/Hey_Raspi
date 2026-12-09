import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from voice_profile import apply_profile

REFERENCE = {
    "HEYRASPI_STT_MODEL": "old-stt",
    "HEYRASPI_LLM_WEIGHTS": "old-llm",
    "HEYRASPI_LLM_MODEL": "qwen3.5:4b",
}
FAST = {
    "HEYRASPI_STT_MODEL": "new-stt",
    "HEYRASPI_LLM_WEIGHTS": "new-llm",
    "HEYRASPI_LLM_MODEL": "qwen3.5:2b-q4_K_M",
}


def test_switch_and_rollback_preserve_unrelated_settings(tmp_path):
    env = tmp_path / ".env"
    presets = tmp_path / ".local/voice-profiles/profiles.json"
    presets.parent.mkdir(parents=True)
    presets.write_text(json.dumps({"previous": REFERENCE, "fast": FAST}))
    for profile in (REFERENCE, FAST):
        directory = tmp_path / profile["HEYRASPI_STT_MODEL"]
        directory.mkdir()
        (directory / "model.bin").touch()
        (tmp_path / profile["HEYRASPI_LLM_WEIGHTS"]).touch()
    original = "# perfil\r\nHEYRASPI_INPUT_DEVICE=3\r\n" + "".join(
        f"{key}={value}\r\n" for key, value in REFERENCE.items()
    )
    env.write_bytes(original.encode())
    apply_profile(tmp_path, "fast")
    fast = env.read_bytes().decode()
    assert fast.startswith("# perfil\r\nHEYRASPI_INPUT_DEVICE=3\r\n")
    for key, value in FAST.items():
        assert f"{key}={value}\r\n" in fast
    apply_profile(tmp_path, "previous")
    assert env.read_bytes().decode() == original


def test_invalid_profile_does_not_change_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text("HEYRASPI_OUTPUT_DEVICE=4\n")
    presets = tmp_path / ".local/voice-profiles/profiles.json"
    presets.parent.mkdir(parents=True)
    presets.write_text(json.dumps({"fast": FAST}))
    with pytest.raises(ValueError, match="pesos"):
        apply_profile(tmp_path, "fast")
    assert env.read_text() == "HEYRASPI_OUTPUT_DEVICE=4\n"
