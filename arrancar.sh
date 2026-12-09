#!/bin/sh
# Arranque interactivo de HEY RASPI en Linux; no instala ni modifica servicios.
set -eu
umask 077

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT"

PYTHON=${HEYRASPI_PYTHON:-"$ROOT/.venv/bin/python"}
if [ ! -x "$PYTHON" ]; then
  printf '%s\n' "No encuentro el Python del entorno virtual: $PYTHON" >&2
  printf '%s\n' "Prepara primero la Raspberry con ./preparar_pi.sh" >&2
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
fi

# Primera ejecución segura: usa la vivienda simulada si el usuario no ha
# elegido explícitamente otro transporte en el entorno o en .env.
if [ -z "${HEYRASPI_TRANSPORT:-}" ]; then
  unset HEYRASPI_TRANSPORT
  if ! grep -Eq '^[[:space:]]*HEYRASPI_TRANSPORT[[:space:]]*=[[:space:]]*[^[:space:]#]' .env; then
    export HEYRASPI_TRANSPORT=memory
  fi
fi

# La inferencia local por CPU puede necesitar más tiempo en la Raspberry.
if [ "$(uname -m)" = "aarch64" ] && [ -z "${HEYRASPI_QWEN_TIMEOUT_S:-}" ]; then
  unset HEYRASPI_QWEN_TIMEOUT_S
  if ! grep -Eq '^[[:space:]]*HEYRASPI_QWEN_TIMEOUT_S[[:space:]]*=[[:space:]]*[^[:space:]#]' .env; then
    export HEYRASPI_QWEN_TIMEOUT_S=60
  fi
fi

exec "$PYTHON" scripts/manage.py run "$@"
