"""Decisiones cerradas mediante Laya multilingüe ONNX, con inferencia local en CPU."""

import asyncio
import hashlib
import json
import logging
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from onnxruntime import InferenceSession

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LayaDecision:
    choice: str | None
    elapsed_ms: float
    top_probability: float | None
    margin: float | None
    status: str


class Laya:
    MIN_TOP_PROBABILITY = 0.62
    MIN_MARGIN = 0.12

    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = asyncio.Lock()
        self.session: InferenceSession | None = None
        self.failed = False
        self.calibration = None
        self.profile = "p1"
        self.manifest = {}
        metadata = self.folder / "runtime.json"
        requested = os.getenv("HEYRASPI_DECISION_MODEL") == "p3"
        if metadata.is_file():
            info = json.loads(metadata.read_text(encoding="utf-8"))
            if info.get("model_name") == "LAYA RASPI P3":
                if (info.get("protocol") != "laya-0.3.11-choice"
                        or info.get("graph") != "model.onnx" or info.get("verified") is not True):
                    raise ValueError("Exportacion P3 no verificada")
                self.profile = "p3"
                self.manifest = json.loads((folder / "SHA256.json").read_text(encoding="utf-8"))
                if not {"model.onnx", "runtime.json", "tokenizer.json"} <= set(self.manifest):
                    raise ValueError("Manifiesto P3 incompleto")
                if any(Path(name).name != name or name in ("", ".", "..") for name in self.manifest):
                    raise ValueError("Ruta no valida en el manifiesto P3")
        if requested and self.profile != "p3":
            raise ValueError("Se solicito P3, pero HEYRASPI_LAYA_DIR no contiene P3")

    @classmethod
    def configured(cls, data: Path, *, shared: Path | None = None):
        if folder := os.getenv("HEYRASPI_LAYA_DIR"):
            return cls(Path(folder))
        local = cls(data.parent / "models" / "laya")
        return cls(shared) if shared and not local.installed else local

    @staticmethod
    def thread_count() -> int:
        """Devuelve el límite de hilos CPU de Laya sin aceptar valores inseguros."""
        default = "2" if os.getenv("HEYRASPI_BRAIN") in {"v2", "laya"} else "4"
        raw = os.getenv("HEYRASPI_LAYA_THREADS", default).strip()
        try:
            value = int(raw)
        except ValueError:
            log.warning("HEYRASPI_LAYA_THREADS no es un entero; se usarán 4 hilos.")
            return 4
        if not 1 <= value <= 4:
            log.warning("HEYRASPI_LAYA_THREADS debe estar entre 1 y 4; se usarán 4 hilos.")
            return 4
        return value

    @property
    def installed(self) -> bool:
        if self.profile == "p3":
            return not self.failed and all((self.folder / name).is_file() for name in self.manifest)
        return not self.failed and all(
            (self.folder / name).is_file()
            for name in ("model_fp16.onnx", "model_fp16.onnx_data", "tokenizer.json")
        )

    def _predict(
        self, text: str, question: str, options: dict[str, str]
    ) -> tuple[str | None, float | None, float | None]:
        if self.profile == "p3":
            return self._predict_ptes(text, question, options)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        if not options:
            return None, None, None
        if self.session is None:
            settings = ort.SessionOptions()
            settings.intra_op_num_threads = self.thread_count()
            settings.inter_op_num_threads = 1
            calibration = self.folder / "pilot_calibration.json"
            if os.getenv("HEYRASPI_LAYA_PROTOCOL") == "pilot1" and calibration.is_file():
                self.calibration = json.loads(calibration.read_text(encoding="utf-8"))
            self.tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
            self.session = ort.InferenceSession(
                str(self.folder / "model_fp16.onnx"), settings, providers=["CPUExecutionProvider"]
            )
        from heyraspi.brain.laya_pilot_contract import encode_choice

        try:
            ids, positions = encode_choice(self.tokenizer, text, question, options.values())
        except ValueError:
            return None, None, None
        tokens = np.array([ids], dtype=np.int64)
        markers = np.array([positions], dtype=np.int64)
        logits = self.session.run(
            ["logits"],
            {
                "input_ids": tokens,
                "attention_mask": np.ones_like(tokens),
                "marker_pos": markers,
                "marker_mask": np.ones_like(markers, dtype=bool),
                "qtype": np.array([0], dtype=np.int64),
            },
        )[0][0]
        limit = self.MIN_TOP_PROBABILITY
        if self.calibration:
            k = len(options)
            size = "2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+"
            bucket = f"choice:{size}"
            temperature = self.calibration.get("temperature_by_options", {}).get(
                bucket, self.calibration.get("temperature", [1.0])[0]
            )
            cuts = self.calibration.get("min_confidence", {})
            limit = cuts.get(bucket, cuts.get("default", 1.0))
            if not all(
                isinstance(v, (int, float)) and math.isfinite(v) for v in (temperature, limit)
            ):
                raise ValueError("Calibración de Laya no válida")
            logits = logits / min(5.0, max(0.5, temperature))
        weights = np.exp(logits - np.max(logits))
        probabilities = weights / weights.sum()
        best = int(np.argmax(probabilities))
        ordered = np.sort(probabilities)
        top = float(ordered[-1])
        margin = top - float(ordered[-2]) if len(ordered) > 1 else top
        choice = list(options)[best] if top >= limit and margin >= self.MIN_MARGIN else None
        return choice, top, margin

    def _predict_ptes(self, text, question, options):
        from heyraspi.llm.laya_ptes_runtime import predictor

        if not 2 <= len(options) <= 64:
            return None, None, None
        if self.session is None:
            for name, expected in self.manifest.items():
                with (self.folder / name).open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                        raise ValueError(f"SHA256 P3 incorrecto: {name}")
            self.session = predictor(self.folder, threads=self.thread_count())
            log.info("LAYA RASPI P3: ONNX y tokenizer verificados, contrato baseline")
        try:
            answer = self.session(text, {"decision": {
                "type": "choice", "instructions": question, "criteria": options,
            }})["answers"]["decision"]
        except ValueError as exc:
            if str(exc).startswith(("PT/ES: context exceeds checkpoint budget", "PT/ES: invalid sequence")):
                return None, None, None
            raise
        probs = answer["probabilities"]
        if set(probs) != set(options) or any(
            type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1
            for value in probs.values()
        ) or abs(sum(probs.values()) - 1) > 0.01:
            raise ValueError("Probabilidades P3 no validas")
        order = sorted(options, key=probs.get, reverse=True)
        top = float(probs[order[0]])
        margin = top - float(probs[order[1]])
        choice = order[0] if top >= self.MIN_TOP_PROBABILITY and margin >= self.MIN_MARGIN else None
        return choice, top, margin

    async def choose_with_metrics(
        self, text: str, question: str, options: dict[str, str]
    ) -> LayaDecision:
        if not self.installed:
            return LayaDecision(None, 0.0, None, None, "failed" if self.failed else "not_installed")
        async with self.lock:
            if self.failed:
                return LayaDecision(None, 0.0, None, None, "failed")
            started = time.perf_counter()
            try:
                choice, top, margin = await asyncio.to_thread(
                    self._predict, text, question, options
                )
                elapsed = (time.perf_counter() - started) * 1000
                return LayaDecision(
                    choice,
                    round(elapsed, 3),
                    top,
                    margin,
                    "selected" if choice is not None else "abstained",
                )
            except Exception:
                elapsed = (time.perf_counter() - started) * 1000
                self.failed = True
                log.warning("Laya no está disponible en %s", self.folder, exc_info=True)
                return LayaDecision(None, round(elapsed, 3), None, None, "error")

    async def choose(self, text: str, question: str, options: dict[str, str]) -> str | None:
        return (await self.choose_with_metrics(text, question, options)).choice
