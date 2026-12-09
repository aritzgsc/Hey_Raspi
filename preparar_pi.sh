#!/bin/sh
# Prepara un entorno virtual local. No instala paquetes del sistema ni usa sudo.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT"
PYTHON=${HEYRASPI_PYTHON:-python3}

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  printf '%s\n' "No encuentro Python: $PYTHON" >&2
  exit 1
fi

"$PYTHON" - <<'PY'
import platform
import sys

print(f"Python: {platform.python_version()} ({platform.machine()})")
if sys.version_info < (3, 13):
    raise SystemExit("HEY RASPI necesita Python 3.13 o posterior.")
PY

if [ "$(uname -m)" != "aarch64" ]; then
  printf '%s\n' "Aviso: este equipo no informa aarch64; las ruedas de Raspberry Pi pueden no ser compatibles."
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  printf '%s\n' "Aviso: ffmpeg no está instalado. Instálalo con el gestor de paquetes si vas a usar audio multimedia."
fi

if [ ! -d .venv ]; then
  "$PYTHON" -m venv .venv
fi
if [ ! -x .venv/bin/python ]; then
  printf '%s\n' "El entorno .venv no contiene .venv/bin/python. No se ha borrado ni reemplazado." >&2
  exit 1
fi

.venv/bin/python -m pip install -r requirements-pi.txt
.venv/bin/python -m pip check
printf '%s\n' "Entorno HEY RASPI preparado. Arranca con ./arrancar.sh."
