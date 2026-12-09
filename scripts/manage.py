"""Comandos del proyecto: sin instalaciones globales ni cambios en el sistema."""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))


def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                if key.startswith("HEYRASPI_"):
                    os.environ.setdefault(key.strip(), value.strip().strip('"'))


def main() -> int:
    parser = argparse.ArgumentParser(description="HEY RASPI: desarrollo local sin hardware")
    parser.add_argument(
        "command",
        nargs="?",
        default="help",
        choices=[
            "help",
            "clean",
            "check-docs",
            "setup",
            "test",
            "lint",
            "run",
            "demo",
            "demo-voz",
            "demo-agente",
            "bench-dry",
            "bench",
            "audit",
            "verify-audit",
            "audio",
            "audio-diagnose",
            "telegram",
            "e2e",
            "music-samples",
            "soloist",
        ],
    )
    parser.add_argument("--open", action="store_true", help="Abrir el panel en el navegador")
    parser.add_argument("--host", help="IPv4 concreta de la LAN (automática para las viviendas)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--ssl-certfile", help="Certificado HTTPS confiable para los clientes")
    parser.add_argument("--ssl-keyfile", help="Clave privada del certificado HTTPS")
    args, extra = parser.parse_known_args()
    command = args.command
    if command == "help":
        parser.print_help()
        print("\nAbrir Raspi: arrancar.cmd | Limpiar cachés: make.cmd clean --dry-run")
        print("Guías: README.md y docs/README.md")
        return 0
    if command == "clean":
        from project_clean import main as clean_main

        return clean_main(extra)
    if command == "check-docs":
        return subprocess.call(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/test_documentation.py",
                "-q",
                "-p",
                "no:cacheprovider",
                *extra,
            ]
        )
    if command not in {"setup", "test", "lint", "e2e", "audit"}:
        load_env()
    if command == "setup":
        options = [sys.executable, "-m", "pip", "install", "-r", "requirements.lock"]
        if (ROOT / ".local/wheels").exists():
            options[4:4] = ["--no-index", "--find-links", str(ROOT / ".local/wheels")]
        return subprocess.call(options)
    if command == "test":
        return subprocess.call([sys.executable, "-m", "pytest", *extra])
    if command == "lint":
        for tool in [
            ["ruff", "check", "src", "tests", "scripts", "bench"],
            ["ruff", "format", "--check", "src", "tests", "scripts", "bench"],
            ["mypy", "src"],
        ]:
            result = subprocess.call([sys.executable, "-m", *tool])
            if result:
                return result
        return 0
    if command == "run":
        import uvicorn
        from cryptography import x509
        from cryptography.exceptions import InvalidSignature
        from local_https import DEFAULT_DIR, allowed_hosts, ensure, lan_host, local_name

        from heyraspi.web.app import create_app

        household = os.getenv("HEYRASPI_LAN_HTTPS") == "1"
        try:
            args.host = args.host or (lan_host() if household else "127.0.0.1")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
        if bool(args.ssl_certfile) != bool(args.ssl_keyfile):
            parser.error("Indica ambos archivos HTTPS: --ssl-certfile y --ssl-keyfile")
        if args.ssl_certfile and not (
            Path(args.ssl_certfile).is_file() and Path(args.ssl_keyfile).is_file()
        ):
            parser.error("No se encuentran los archivos HTTPS")
        try:
            from local_https import local_address

            address = local_address("127.0.0.1" if args.host == "localhost" else args.host)
            # Never serve real LAN sessions on HTTP. Keep the legacy loopback
            # development runner (including the existing OAuth loopback tests).
            require_tls = household or not address.is_loopback or bool(args.ssl_certfile)
            if require_tls:
                if not args.ssl_certfile:
                    cert, key = ensure(DEFAULT_DIR, args.host)
                    args.ssl_certfile, args.ssl_keyfile = str(cert), str(key)
                hosts = allowed_hosts(args.ssl_certfile, args.ssl_keyfile, args.host)
                os.environ["HEYRASPI_WEB_TLS_REQUIRED"] = "1"
                os.environ["HEYRASPI_WEB_ALLOWED_HOSTS"] = ",".join(hosts)
        except (
            ValueError,
            OSError,
            RuntimeError,
            ImportError,
            InvalidSignature,
            x509.ExtensionNotFound,
        ) as exc:
            parser.error(f"HTTPS: {exc}")
        if os.getenv("HEYRASPI_TRANSPORT") == "mqtt-physical":
            if address.is_loopback or not args.ssl_certfile:
                parser.error("El modo físico requiere una dirección LAN y HTTPS")
            os.environ["HEYRASPI_MQTT_LAN_HOST"] = str(address)
        scheme = "https" if args.ssl_certfile else "http"
        directory = Path(os.getenv("HEYRASPI_DATA_DIR", str(ROOT / ".local/state"))).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        ready = directory / ("core-ready-" + secrets.token_hex(5) + ".json")
        env = {**os.environ, "HEYRASPI_DATA_DIR": str(directory), "HEYRASPI_CORE_READY": str(ready)}
        from heyraspi.processes import ChildJob

        job = ChildJob()
        with (directory / "core.log").open("a", encoding="utf-8") as log:
            core = subprocess.Popen(
                [sys.executable, "scripts/core_service.py"],
                env=env,
                stdout=log,
                stderr=log,
                creationflags=0x08000000 if os.name == "nt" else 0,
            )
            try:
                job.add(core)
                for _ in range(100):
                    if ready.exists():
                        break
                    if core.poll() is not None:
                        raise RuntimeError(
                            "El núcleo no pudo iniciar. Revisa .local/state/core.log"
                        )
                    time.sleep(0.1)
                if not ready.exists():
                    raise RuntimeError("El núcleo no ha respondido")
                os.environ["HEYRASPI_DATA_DIR"] = str(directory)
                os.environ["HEYRASPI_CORE_ENDPOINT"] = json.loads(ready.read_text())["endpoint"]
                app = create_app()
                if args.open:
                    import threading
                    import webbrowser

                    setup = (directory / "setup.token").read_text().strip()
                    fragment = (
                        "#setup=" + setup
                        if not app.state.store.rows("SELECT id FROM person WHERE role='admin'")
                        else ""
                    )
                    threading.Timer(
                        1, lambda: webbrowser.open(f"{scheme}://{args.host}:{args.port}" + fragment)
                    ).start()
                print(f"HEY RASPI: {scheme}://{args.host}:{args.port} (solo red local)")
                if require_tls:
                    if Path(args.ssl_certfile).resolve() == (DEFAULT_DIR / "server.crt").resolve():
                        from local_https import report

                        report(DEFAULT_DIR, args.host, args.port)
                        if local_name() in hosts and not address.is_loopback:
                            print(f"Si mDNS resuelve: https://{local_name()}:{args.port}")
                    else:
                        print("Certificado HTTPS externo: comprueba la confianza en cada cliente.")
                else:
                    print("HTTP loopback: solo desarrollo local con datos ficticios.")
                print(f"Primer arranque: la clave está en {directory / 'setup.token'}")
                uvicorn.run(
                    app,
                    host=args.host,
                    port=args.port,
                    log_level="warning",
                    access_log=False,
                    ssl_certfile=args.ssl_certfile,
                    ssl_keyfile=args.ssl_keyfile,
                    proxy_headers=False,
                )
            finally:
                if core.poll() is None:
                    core.terminate()
                    core.wait(timeout=5)
                job.close()
        return 0
    if command == "demo":
        from heyraspi.core.engine import Engine
        from heyraspi.core.models import Identity
        from heyraspi.gateway.simulated import SimulatedGateway
        from heyraspi.memory.store import Store

        store = Store(ROOT / ".local/demo.sqlite")
        gateway = SimulatedGateway()
        gateway.add_node("desk", "Escritorio", "Estudio")
        result = asyncio.run(
            Engine(store, gateway).handle(
                Identity("demo", "member", "web"), "enciende la luz del escritorio"
            )
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        store.close()
        return 0 if result["state"] == "APPLIED" else 1
    if command == "demo-agente":
        return subprocess.call([sys.executable, "scripts/demo_agent.py", *extra])
    if command == "demo-voz":
        model = os.getenv("HEYRASPI_STT_MODEL", "")
        if not model:
            parser.error("Configura HEYRASPI_STT_MODEL con un modelo local")
        return subprocess.call([sys.executable, "scripts/voice_smoke.py", model, *extra])
    if command == "audio":
        import sounddevice as sd

        print(sd.query_devices())
        return 0
    if command == "audio-diagnose":
        return subprocess.call([sys.executable, "scripts/diagnose_audio.py", *extra])
    if command in {"bench-dry", "bench"}:
        flags = ["--dry"] if command == "bench-dry" else []
        if os.getenv("HEYRASPI_LLM_MODEL") and "--skip-models" not in extra:
            flags.append("--with-models")
        return subprocess.call([sys.executable, "bench/run.py", *flags, *extra])
    if command == "verify-audit":
        from heyraspi.memory.store import Store

        store = Store(os.getenv("HEYRASPI_DATA_DIR", ".local/state") + "/heyraspi.sqlite")
        valid = store.verify_audit()
        store.close()
        print("Auditoría íntegra" if valid else "Auditoría manipulada")
        return 0 if valid else 1
    if command == "audit":
        return subprocess.call(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "-r",
                "requirements.lock",
                "--disable-pip",
                "--no-deps",
                *extra,
            ]
        )
    if command == "e2e":
        dedicated = ROOT / (
            ".local/e2e-env/Scripts/python.exe" if os.name == "nt" else ".local/e2e-env/bin/python"
        )
        return subprocess.call(
            [str(dedicated) if dedicated.exists() else sys.executable, "tests/e2e/run.py"]
        )
    if command == "music-samples":
        from music_setup import install_samples

        return install_samples()
    if command == "soloist":
        from music_setup import soloist

        return soloist(extra)
    if command == "telegram":
        from heyraspi.channels.telegram import run_configured

        asyncio.run(run_configured(ROOT / ".local/state"))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
