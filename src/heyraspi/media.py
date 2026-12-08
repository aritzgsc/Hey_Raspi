"""Música local y captura puntual de cámara, iniciadas desde el panel."""

import asyncio
import re
import secrets
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from threading import Event
from typing import Annotated, Any

import av
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from heyraspi.voice.service import laptop_devices

AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".flac", ".m4a"}
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class TrackDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    artist: str = Field(default="", max_length=80)
    tags: list[Tag] = Field(default_factory=list, max_length=8)


def words(value: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", value.casefold())
    return re.findall(r"[a-z0-9]+", "".join(c for c in plain if not unicodedata.combining(c)))


class MusicPlayer:
    def __init__(self, directory: Path):
        self.directory = directory / "music"
        self.directory.mkdir(exist_ok=True)
        self.last_track: str | None = None
        self.stream: Any = None
        self.finished = Event()
        self.lock = asyncio.Lock()

    @property
    def playing(self) -> str | None:
        return self.last_track if self.stream is not None and not self.finished.is_set() else None

    def tracks(self) -> list[dict]:
        items = []
        for track in sorted(self.directory.glob("*")):
            if track.suffix.lower() not in AUDIO_EXTENSIONS:
                continue
            meta = track.with_suffix(".json")
            try:
                details = TrackDetails.model_validate_json(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                details = TrackDetails(name=track.name[:120])
            items.append({"id": track.stem, **details.model_dump()})
        return items[:100]

    def file(self, track_id: str) -> Path:
        if re.fullmatch(r"[a-f0-9]{24}", track_id):
            for track in self.directory.glob(track_id + ".*"):
                if track.suffix.lower() in AUDIO_EXTENSIONS and track.is_file():
                    return track
        raise ValueError("La pista no está disponible")

    def save_details(self, track_id: str, details: TrackDetails) -> None:
        target = self.file(track_id).with_suffix(".json")
        pending = target.with_suffix("." + secrets.token_hex(5) + ".tmp")
        try:
            pending.write_text(details.model_dump_json(), encoding="utf-8")
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)

    def select(self, query: str = "", style: str = "") -> dict | None:
        items = self.tracks()
        query_words = " ".join(words(query))
        named = [
            item
            for item in items
            if query_words
            and (
                query_words == item["id"]
                or query_words in " ".join(words(item["name"] + " " + item["artist"]))
            )
        ]
        if named:
            items = named
        style_text = style if named else query + " " + style
        if style_text.strip():
            wanted = set(words(style_text)) - {"musica", "de", "algo", "estilo", "del", "tipo"}
            items = [
                item for item in items if wanted and wanted <= set(words(" ".join(item["tags"])))
            ]
        if not items or (
            named
            and len(items) > 1
            and any(query_words not in " ".join(words(item["artist"])) for item in items)
        ):
            return None
        for index, item in enumerate(items):
            if item["id"] == self.last_track:
                return items[(index + 1) % len(items)]
        return items[0]

    def decode(self, track: Path) -> np.ndarray:
        converter = av.AudioResampler(format="s16", layout="stereo", rate=44100)
        chunks = []
        frames = 0
        format_name = {".ogg": "ogg", ".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".m4a": "mov"}[
            track.suffix.lower()
        ]
        try:
            with av.open(str(track), format=format_name) as source:
                for frame in source.decode(audio=0):
                    for pcm in converter.resample(frame):
                        samples = pcm.to_ndarray().reshape(-1, 2)
                        frames += len(samples)
                        if frames > 44100 * 600:
                            raise ValueError(
                                "La pista supera los diez minutos admitidos en esta fase"
                            )
                        chunks.append(samples)
        except (av.FFmpegError, IndexError) as exc:
            raise ValueError("No se pudo leer el audio de esa pista.") from exc
        if not chunks:
            raise ValueError("El archivo no contiene una pista de audio")
        return np.concatenate(chunks)

    def play(self, track_id: str, volume=0.6, output_device=None) -> None:
        import sounddevice as sd

        audio = self.decode(self.file(track_id))
        np.multiply(audio, volume, out=audio, casting="unsafe")
        offset = 0
        finished = Event()

        def play_frames(output, frames, _time, _status):
            nonlocal offset
            block = audio[offset : offset + frames]
            output.fill(0)
            output[: len(block)] = block
            offset += len(block)
            if offset >= len(audio):
                raise sd.CallbackStop

        self.stop()
        stream = None
        try:
            stream = sd.OutputStream(
                samplerate=44100,
                device=output_device if output_device is not None else laptop_devices()[1],
                channels=2,
                dtype="int16",
                callback=play_frames,
                finished_callback=finished.set,
            )
            stream.start()
        except sd.PortAudioError as exc:
            if stream is not None:
                stream.close()
            raise ValueError("No se pudo abrir la salida de audio para música.") from exc
        self.last_track, self.finished, self.stream = track_id, finished, stream

    def stop(self) -> None:
        stream, self.stream = self.stream, None
        if stream is not None:
            stream.close()


async def cameras() -> list[str]:
    executable = shutil.which("ffmpeg")
    if not executable or sys.platform != "win32":
        return []
    result = await asyncio.to_thread(
        subprocess.run,
        [executable, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        capture_output=True,
        timeout=7,
        creationflags=0x08000000,
    )
    return re.findall(r'"([^"\r\n]+)" \(video\)', result.stderr.decode(errors="replace"))[:8]


async def snapshot(name: str) -> bytes:
    devices = await cameras()
    if name not in devices:
        raise ValueError("Selecciona una cámara USB disponible")
    executable = shutil.which("ffmpeg")
    if not executable:
        raise ValueError("FFmpeg no está disponible")
    result = await asyncio.to_thread(
        subprocess.run,
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "dshow",
            "-i",
            "video=" + name,
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ],
        capture_output=True,
        timeout=10,
        creationflags=0x08000000,
    )
    if (
        result.returncode
        or not result.stdout.startswith(b"\xff\xd8")
        or len(result.stdout) > 4_000_000
    ):
        raise ValueError("No se pudo abrir la cámara. Comprueba los permisos de Windows.")
    return result.stdout
