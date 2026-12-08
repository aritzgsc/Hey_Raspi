"""Prepara grabaciones CC0 y arranca el altavoz oficial Spotify Connect."""

import argparse
import getpass
import hashlib
import os
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = (
    (
        "56884a3b41974595b01c9201",
        "Goldberg_Variations_01_Aria.ogg",
        "70e465253efee94dada9e0f545b7eda68966d8744ba6d1bf64a2d081fc65a1f3",
        "Variaciones Goldberg · Aria",
        ["Clásica", "Piano", "Tranquila", "Estudiar", "Instrumental", "Classical"],
    ),
    (
        "56884a3b41974595b01c9202",
        "Goldberg_Variations_05_Variatio_4_a_1_Clav.ogg",
        "649a00919c384e1ddd273d81c868c4004cf792dab6dccb27b477476086a9c9fe",
        "Variaciones Goldberg · Variación 4",
        ["Clásica", "Piano", "Barroca", "Classical"],
    ),
)


def install_samples(data: Path | None = None) -> int:
    from heyraspi.media import MusicPlayer, TrackDetails

    data = data or Path(os.getenv("HEYRASPI_DATA_DIR", str(ROOT / ".local/state")))
    data.mkdir(parents=True, exist_ok=True)
    music = MusicPlayer(data)
    for track_id, filename, sha256, name, tags in SAMPLES:
        target = music.directory / (track_id + ".ogg")
        if not target.exists():
            local = ROOT / ".local/music-samples" / filename
            if local.is_file():
                audio = local.read_bytes()
            else:
                from urllib.parse import quote

                prefix = hashlib.md5(filename.encode(), usedforsecurity=False).hexdigest()[:2]
                request = urllib.request.Request(
                    f"https://upload.wikimedia.org/wikipedia/commons/{prefix[0]}/{prefix}/{quote(filename)}",
                    headers={"User-Agent": "HEY-RASPI/0.1 (grabaciones CC0 de Open Goldberg)"},
                )
                with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 -- HTTPS fijo.
                    audio = response.read(24_000_001)
            if not audio.startswith(b"OggS") or hashlib.sha256(audio).hexdigest() != sha256:
                print(f"La grabación no coincide con el original esperado. {filename}")
                return 1
            temporary = target.with_suffix("." + secrets.token_hex(5) + ".tmp")
            try:
                temporary.write_bytes(audio)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        if not target.with_suffix(".json").exists():
            music.save_details(
                track_id, TrackDetails(name=name, artist="J. S. Bach · Kimiko Ishizaka", tags=tags)
            )
        print(f"Disponible en Música · {name}")
    return 0


def soloist(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Altavoz local de Spotify Connect")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--device-name", default="Raspi · Spotify Connect")
    parser.add_argument("--volume", type=int, default=40)
    args = parser.parse_args(argv)
    if not args.device_name.strip() or len(args.device_name) > 48 or not 0 <= args.volume <= 100:
        parser.error("Usa un nombre de hasta 48 caracteres y volumen de 0 a 100")
    folder = ROOT / ".local/soloist"
    executable = folder / ("soloist.exe" if sys.platform == "win32" else "soloist")
    if not executable.is_file():
        print("Guarda el ejecutable oficial de Spotify Soloist en .local/soloist.")
        return 1
    if args.version:
        return subprocess.call([str(executable), "--version"])
    key = os.getenv("SOLOIST_API_KEY") or getpass.getpass("Clave de Spotify Soloist: ")
    if not key.strip():
        print("Spotify necesita una clave de Soloist.")
        return 1
    print(
        "Selecciona el altavoz en Spotify. Pulsa Ctrl+C en esta ventana para pararlo.", flush=True
    )
    try:
        return subprocess.call(
            [
                str(executable),
                "--device-name",
                args.device_name,
                "--api-key",
                key.strip(),
                "--data-dir",
                str(folder / "data"),
                "--cache-dir",
                str(folder / "cache"),
                "--cache-size",
                "256",
                "--initial-volume",
                str(args.volume),
            ]
        )
    except KeyboardInterrupt:
        return 130
