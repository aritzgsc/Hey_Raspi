"""Núcleo, llama.cpp y panel reales con una cuenta y datos desechables."""

import json
import os
import platform
import secrets
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    data = ROOT / ".local" / ("llm-web-" + secrets.token_hex(5))
    data.mkdir(parents=True)
    env = {**os.environ, "HEYRASPI_DATA_DIR": str(data), "HEYRASPI_TRANSPORT": "mqtt"}
    report = {
        "date": datetime.now(UTC).isoformat(),
        "machine": platform.node(),
        "os": platform.platform(),
        "command": "python scripts/llm_web_smoke.py",
        "scope": "PC; sin Pi",
        "status": "failed",
    }
    prompt = "¿De qué color suele ser el cielo despejado?"
    with (data / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "scripts/manage.py", "run", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=log,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/api/v1", timeout=21, trust_env=False
            ) as client:
                start = time.perf_counter()
                while time.perf_counter() - start < 15:
                    if process.poll() is not None:
                        raise RuntimeError("El panel no arrancó")
                    try:
                        if client.get("/setup", timeout=0.5).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.15)
                else:
                    raise TimeoutError("El panel no arrancó a tiempo")
                credentials = {"username": "llm_test", "password": secrets.token_urlsafe(24)}
                client.post(
                    "/setup/admin",
                    json={**credentials, "setup_token": (data / "setup.token").read_text().strip()},
                ).raise_for_status()
                login = client.post("/auth/login", json=credentials)
                login.raise_for_status()
                csrf = login.json()["csrf"]
                while time.perf_counter() - start < 45:
                    state = client.get("/system/metrics").json()["model_status"]
                    if state == "ready":
                        break
                    if state in {"disabled", "unavailable"}:
                        raise RuntimeError("El modelo no está disponible")
                    time.sleep(0.25)
                else:
                    raise TimeoutError("El modelo no terminó de prepararse")
                report["model_ready_s"] = time.perf_counter() - start
                request_start = time.perf_counter()
                response = client.post(
                    "/chat", json={"text": prompt}, headers={"X-CSRF-Token": csrf}
                )
                response.raise_for_status()
                reply = response.json()
                report.update(
                    request=prompt, reply=reply, request_s=time.perf_counter() - request_start
                )
                if reply.get("state") != "REPLY" or "azul" not in reply.get("text", "").casefold():
                    raise ValueError("No se obtuvo la respuesta esperada del modelo")
                report["status"] = "passed"
        except (OSError, ValueError, RuntimeError, KeyError, httpx.HTTPError) as exc:
            report.update(error=type(exc).__name__, error_detail=str(exc)[:300])
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=8)
    (ROOT / "reports/llm_web_smoke.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
