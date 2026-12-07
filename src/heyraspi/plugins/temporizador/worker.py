import json
import os
import secrets
import sys
from pathlib import Path


def main() -> None:
    raw = sys.stdin.buffer.readline(16385)
    if len(raw) > 16384:
        raise ValueError("Petición demasiado grande")
    request = json.loads(raw)
    key = os.getenv("HEYRASPI_PLUGIN_TOKEN", "")
    if directory := os.getenv("CREDENTIALS_DIRECTORY"):
        key = (Path(directory) / "timer.token").read_text().strip()
    if (
        not isinstance(request, dict)
        or not key
        or not secrets.compare_digest(request.get("token", ""), key)
    ):
        raise ValueError("Token de plugin incorrecto")
    if (
        request.get("jsonrpc") != "2.0"
        or request.get("method") != "timer.translate"
        or request.get("deadline_ms") != 5000
    ):
        raise ValueError("Petición de plugin no válida")
    args = request.get("params", {})
    if not isinstance(args, dict):
        raise ValueError("Parámetros de plugin no válidos")
    seconds = args.get("seconds")
    if set(args) != {"seconds"} or type(seconds) is not int or not 1 <= seconds <= 86400:
        raise ValueError("Duración no admitida")
    print(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request["id"],
                "result": {"tool": "timer.set", "arguments": {"seconds": seconds}},
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError):
        print(json.dumps({"error": "Contrato de temporizador no válido"}))
        sys.exit(1)
