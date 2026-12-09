"""Comprueba qué micrófono se está usando y mide su nivel sin guardar el audio."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sounddevice as sd

from heyraspi.voice.diagnostics import pcm_levels
from heyraspi.voice.service import laptop_devices


def saved_input_device(database: Path) -> int | None:
    """Lee la entrada elegida en Ajustes sin abrir la base de datos para escritura."""
    if not database.is_file():
        return None
    try:
        uri = database.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            row = connection.execute(
                "SELECT value FROM setting WHERE key='app.preferences'"
            ).fetchone()
        if row is None:
            return None
        preferences_data = json.loads(row[0])
        if not isinstance(preferences_data, dict):
            return None
        value = preferences_data.get("input_device")
        return value if type(value) is int and value >= 0 else None
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=int, help="Índice PortAudio del micrófono")
    parser.add_argument("--seconds", type=float, default=3.0, help="Duración de la muestra (0,5–8 s)")
    parser.add_argument("--list-only", action="store_true", help="Mostrar dispositivos sin capturar audio")
    args = parser.parse_args()
    if not 0.5 <= args.seconds <= 8:
        parser.error("--seconds debe estar entre 0,5 y 8")

    devices = list(sd.query_devices())
    hosts = list(sd.query_hostapis())
    default_input = sd.default.device[0]
    if default_input is not None and default_input < 0:
        default_input = None
    database_dir = Path(
        os.getenv("HEYRASPI_DATA_DIR") or str(ROOT / ".local/state")
    ).expanduser()
    saved_input = saved_input_device(database_dir / "heyraspi.sqlite")
    app_input, _ = laptop_devices()
    configured_input = os.getenv("HEYRASPI_INPUT_DEVICE", "").strip()
    if args.device is not None:
        selected, selected_by = args.device, "argumento --device"
    elif saved_input is not None:
        selected, selected_by = saved_input, "Ajustes → Voz y audio"
    else:
        selected = app_input
        selected_by = (
            "HEYRASPI_INPUT_DEVICE"
            if configured_input.isdecimal() and selected == int(configured_input)
            else "selector de HEY RASPI"
        )

    print("Micrófonos disponibles:")
    for index, device in enumerate(devices):
        if not device["max_input_channels"]:
            continue
        host = hosts[device["hostapi"]]["name"]
        marker = (
            " [seleccionado]"
            if index == selected
            else " [predeterminado]"
            if index == default_input
            else ""
        )
        print(
            f"  {index}: {device['name']} · {host} · "
            f"{device['max_input_channels']} canales · "
            f"{int(device['default_samplerate'])} Hz{marker}"
        )
    if args.list_only:
        return 0

    if selected is None or not 0 <= selected < len(devices):
        parser.error("No hay micrófono predeterminado; indica --device con un índice válido")
    device = devices[selected]
    if not device["max_input_channels"]:
        parser.error(f"El dispositivo {selected} no tiene entrada de micrófono")

    rate = int(device["default_samplerate"])
    channels = min(2, int(device["max_input_channels"]))
    print(f"\nCapturando {args.seconds:g} s desde [{selected}] {device['name']}.")
    print("Habla con volumen normal durante toda la captura.")
    print("El audio se analiza en memoria y no se guarda ni se envía a ningún servicio.")
    try:
        audio = sd.rec(
            int(rate * args.seconds),
            samplerate=rate,
            channels=channels,
            dtype="int16",
            device=selected,
            blocking=True,
        )
        levels = pcm_levels(audio, rate)
    except (sd.PortAudioError, OSError, ValueError) as exc:
        parser.exit(1, f"No se pudo medir el micrófono: {exc}\n")

    print(
        json.dumps(
            {
                "device_index": selected,
                "device_name": device["name"],
                "selected_by": selected_by,
                **levels,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print("\nGuía: RMS muy bajo durante el habla suele indicar poca ganancia o el micrófono equivocado;")
    print("picos próximos a 0 dBFS y saturación indican que conviene bajar la ganancia.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
