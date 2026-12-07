"""Prueba acotada de llama.cpp ya instalado, sin cambiar Ollama ni descargar modelos."""

import argparse
import json
import platform
import socket
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    server, model = args.server.resolve(strict=True), args.model.resolve(strict=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = [
        str(server),
        "--model",
        str(model),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--ctx-size",
        "1024",
        "--threads",
        "2",
        "--parallel",
        "1",
        "--n-gpu-layers",
        "0",
        "--no-mmproj",
        "--no-webui",
        "--no-warmup",
        "--reasoning",
        "off",
        "--alias",
        "heyraspi-probe",
    ]
    root = Path(__file__).resolve().parents[1]
    with (root / ".local/llamacpp-server.log").open("w", encoding="utf-8") as log:
        start = time.perf_counter()
        report = {
            "date": datetime.now(UTC).isoformat(),
            "machine": platform.node(),
            "os": platform.platform(),
            "command": command,
            "scope": "PC; prueba local de texto, no medida de Pi",
            "status": "failed",
        }
        process = subprocess.Popen(
            command,
            cwd=server.parent,
            stdout=log,
            stderr=log,
            creationflags=0x08000000 if platform.system() == "Windows" else 0,
        )
        phase = "carga"
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=28, trust_env=False
            ) as client:
                while time.perf_counter() - start < 35:
                    if process.poll() is not None:
                        raise RuntimeError("El proceso de llama.cpp terminó durante la carga")
                    try:
                        if client.get("/health", timeout=1).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.15)
                else:
                    raise TimeoutError("La carga no terminó dentro del plazo")
                report["load_s"] = time.perf_counter() - start
                phase = "generación"
                begun = time.perf_counter()
                response = client.post(
                    "/v1/chat/completions",
                    json={
                        "model": "heyraspi-probe",
                        "messages": [
                            {
                                "role": "system",
                                "content": "Responde en español con un objeto JSON que tenga solo la clave text.",
                            },
                            {"role": "user", "content": "Saluda con dos palabras."},
                        ],
                        "max_tokens": 32,
                        "temperature": 0,
                        "stream": False,
                        "response_format": {"type": "json_object"},
                    },
                )
                response.raise_for_status()
                report["generation_s"] = time.perf_counter() - begun
                reply = json.loads(response.json()["choices"][0]["message"]["content"])
                if (
                    not isinstance(reply, dict)
                    or set(reply) != {"text"}
                    or not isinstance(reply["text"], str)
                    or not reply["text"].strip()
                ):
                    raise ValueError("La respuesta no cumple el contrato de texto")
                report["reply"] = reply["text"]
                report["status"] = "passed"
        except (OSError, RuntimeError, ValueError, KeyError, IndexError, httpx.HTTPError) as exc:
            report["phase"] = phase
            report["error"] = type(exc).__name__
            report["error_detail"] = str(exc)[:400]
        finally:
            report["elapsed_s"] = time.perf_counter() - start
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            (root / "reports/llamacpp_probe.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
