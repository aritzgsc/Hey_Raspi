"""Selecciona los modelos y el motor del portátil sin sobrescribir otros ajustes."""

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
KEYS = {"HEYRASPI_STT_MODEL", "HEYRASPI_LLM_MODEL", "HEYRASPI_LLM_WEIGHTS"}
MOTOR_KEYS = {
    "HEYRASPI_LLM_SERVER",
    "HEYRASPI_LLM_GPU_LAYERS",
    "HEYRASPI_LLM_THREADS",
    "HEYRASPI_RESEARCH_WEIGHTS",
    "HEYRASPI_LLM_CACHE_MB",
    "HEYRASPI_LLM_SWA_FULL",
}


def apply_profile(root: Path, name: str) -> None:
    presets = root / ".local/voice-profiles/profiles.json"
    profile = json.loads(presets.read_text(encoding="utf-8")).get(name)
    if not isinstance(profile, dict) or not KEYS <= profile.keys() <= KEYS | MOTOR_KEYS:
        raise ValueError("El perfil local no está disponible")
    if any(
        not isinstance(value, str) or not value or "\r" in value or "\n" in value
        for value in profile.values()
    ):
        raise ValueError("El perfil local contiene un ajuste no válido")
    stt = root / profile["HEYRASPI_STT_MODEL"] / "model.bin"
    llm = root / profile["HEYRASPI_LLM_WEIGHTS"]
    if not stt.is_file() or not llm.is_file():
        raise ValueError("Faltan los pesos de este perfil")

    if "HEYRASPI_LLM_SERVER" in profile and not (root / profile["HEYRASPI_LLM_SERVER"]).is_file():
        raise ValueError("Falta el motor de este perfil")
    if "HEYRASPI_LLM_GPU_LAYERS" in profile:
        if (
            not profile["HEYRASPI_LLM_GPU_LAYERS"].isdigit()
            or not 0 <= int(profile["HEYRASPI_LLM_GPU_LAYERS"]) <= 999
        ):
            raise ValueError("La aceleración del perfil no es válida")

    if "HEYRASPI_LLM_THREADS" in profile and profile["HEYRASPI_LLM_THREADS"] not in {
        "1",
        "2",
        "3",
        "4",
    }:
        raise ValueError("El perfil requiere entre uno y cuatro hilos")
    if (
        "HEYRASPI_RESEARCH_WEIGHTS" in profile
        and not (root / profile["HEYRASPI_RESEARCH_WEIGHTS"]).is_file()
    ):
        raise ValueError("Faltan los pesos del modelo de síntesis")

    if "HEYRASPI_LLM_CACHE_MB" in profile and (
        not profile["HEYRASPI_LLM_CACHE_MB"].isdigit()
        or not 0 <= int(profile["HEYRASPI_LLM_CACHE_MB"]) <= 1024
    ):
        raise ValueError("Caché del perfil fuera de rango")
    if "HEYRASPI_LLM_SWA_FULL" in profile and profile["HEYRASPI_LLM_SWA_FULL"] not in {
        "true",
        "false",
    }:
        raise ValueError("La configuración de caché de atención no es válida")

    env = root / ".env"
    original = env.read_bytes()
    content = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in content else "\n"
    changed = []
    found = set()
    for line in content.splitlines(keepends=True):
        key, separator, _ = line.partition("=")
        if separator and key.strip() in profile:
            key = key.strip()
            changed.append(f"{key}={profile[key]}{newline}")
            found.add(key)
        else:
            changed.append(line)
    if changed and not changed[-1].endswith(("\r", "\n")):
        changed.append(newline)
    changed.extend(f"{key}={profile[key]}{newline}" for key in sorted(profile.keys() - found))

    with NamedTemporaryFile(dir=presets.parent, prefix="profile-", delete=False) as stream:
        pending = Path(stream.name)
        stream.write("".join(changed).encode("utf-8"))
    try:
        if env.read_bytes() != original:
            raise ValueError(".env se modificó durante el cambio. Vuelve a intentarlo.")
        os.replace(pending, env)
    finally:
        pending.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("assistant", "responsive", "fast", "previous"))
    args = parser.parse_args()
    try:
        apply_profile(ROOT, args.profile)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print("Perfil configurado. Cierra Raspi y vuelve a abrir arrancar.cmd.")


if __name__ == "__main__":
    main()
