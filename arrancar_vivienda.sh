#!/bin/sh
# Arranca una de las dos viviendas aisladas de la demostración.
set -eu
umask 077

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$#" -lt 1 ]; then
  printf '%s\n' "Uso: ./arrancar_vivienda.sh fisica|personal [opciones de arrancar.sh]" >&2
  exit 2
fi

HOUSE=$1
shift

case "$HOUSE" in
  fisica)
    export HEYRASPI_DATA_DIR="$ROOT/.local/houses/fisica"
    PORT=8765
    if [ "${1:-}" = "--hardware" ]; then
      shift
      export HEYRASPI_TRANSPORT=mqtt-physical
      export HEYRASPI_GPIO_MUTE=1 HEYRASPI_GPIO_BUTTON_PIN=27 HEYRASPI_GPIO_LED_PIN=17
      export HEYRASPI_GPIO_LED_ACTIVE_HIGH=true GPIOZERO_PIN_FACTORY=lgpio
    fi
    ;;
  personal)
    export HEYRASPI_DATA_DIR="$ROOT/.local/houses/personal"
    export HEYRASPI_TRANSPORT=memory
    # El pulsador protege el micrófono de la Pi, también con domótica simulada.
    if [ -r /proc/device-tree/model ] && grep -q '^Raspberry Pi' /proc/device-tree/model; then
      : "${HEYRASPI_GPIO_MUTE:=1}" "${HEYRASPI_GPIO_BUTTON_PIN:=27}" "${HEYRASPI_GPIO_LED_PIN:=17}"
      : "${HEYRASPI_GPIO_LED_ACTIVE_HIGH:=true}" "${GPIOZERO_PIN_FACTORY:=lgpio}"
      export HEYRASPI_GPIO_MUTE HEYRASPI_GPIO_BUTTON_PIN HEYRASPI_GPIO_LED_PIN
      export HEYRASPI_GPIO_LED_ACTIVE_HIGH GPIOZERO_PIN_FACTORY
    fi
    PORT=8766
    ;;
  *)
    printf '%s\n' "Vivienda no válida. Usa fisica o personal." >&2
    exit 2
    ;;
esac

export HEYRASPI_LAN_HTTPS=1
mkdir -p "$HEYRASPI_DATA_DIR"
# Keep the lock across exec, so a second house cannot claim the audio/GPIO/models.
if ! command -v flock >/dev/null 2>&1; then
  printf '%s\n' "No se encuentra flock (util-linux). Es necesario para impedir dos viviendas simultáneas." >&2
  exit 1
fi
exec 9>"$ROOT/.local/houses/.active.lock"
if ! flock -n 9; then
  printf '%s\n' "Ya hay una vivienda en ejecución. Detenla con Ctrl+C antes de abrir otra." >&2
  exit 75
fi
exec "$ROOT/arrancar.sh" --port "$PORT" "$@"
