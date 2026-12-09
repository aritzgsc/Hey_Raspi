#!/bin/sh
# Preparación sin probar en Pi. No actúa sin --apply y solo sobre una Pi 5 real.
set -eu
MODE="${1:---plan}"
if [ "$MODE" = "--plan" ]; then
  printf '%s\n' 'SIN PROBAR EN HARDWARE' 'Plan: comprobar Pi 5 y sistema de 64 bits; instalar paquetes oficiales; crear usuarios; copiar servicios; no activar voz/modelos ni cortafuegos sin configuración.'
  exit 0
fi
if [ "$MODE" != "--apply" ]; then printf '%s\n' 'Uso: install_pi.sh --plan | --apply'; exit 2; fi
if [ "$(id -u)" -ne 0 ]; then printf '%s\n' 'Ejecuta esta preparación como administrador en la Pi.'; exit 1; fi
if ! test -r /proc/device-tree/model || ! tr -d '\000' </proc/device-tree/model | grep -q 'Raspberry Pi 5'; then
  printf '%s\n' 'Se rechaza la instalación: este equipo no se ha identificado como Raspberry Pi 5.'; exit 1
fi
if [ "$(getconf LONG_BIT)" != 64 ]; then printf '%s\n' 'Se requiere un sistema de 64 bits.'; exit 1; fi
SOURCE=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$SOURCE" != /opt/heyraspi ]; then
  printf '%s\n' 'Copia primero este repositorio limpio a /opt/heyraspi. No se sobrescriben automáticamente instalaciones existentes.'; exit 1
fi
apt-get update
apt-get install -y --no-install-recommends python3-venv mosquitto mosquitto-clients ffmpeg libportaudio2 nftables avahi-daemon
getent group heyraspi >/dev/null || groupadd --system heyraspi
for service in core web voice plugin; do
  id "heyraspi-$service" >/dev/null 2>&1 || useradd --system --no-create-home --gid heyraspi --shell /usr/sbin/nologin "heyraspi-$service"
done
usermod -a -G audio heyraspi-voice
usermod -a -G audio heyraspi-web
if getent group gpio >/dev/null; then
  usermod -a -G gpio heyraspi-web
else
  printf '%s\n' 'Aviso: no existe el grupo gpio; el botón/LED no funcionará como servicio hasta revisar permisos de /dev/gpiochip.'
fi
install -d -m 0770 -o heyraspi-core -g heyraspi /var/lib/heyraspi
install -d -m 0750 -o root -g heyraspi /etc/heyraspi
if ! test -e /var/lib/heyraspi/heyraspi.sqlite; then
  install -m 0660 -o heyraspi-core -g heyraspi /dev/null /var/lib/heyraspi/heyraspi.sqlite
fi
if ! test -x /opt/heyraspi/.venv/bin/python; then python3 -m venv /opt/heyraspi/.venv; fi
/opt/heyraspi/.venv/bin/python -m pip install -r requirements-pi.txt
for unit in deploy/systemd/*.service deploy/systemd/*.socket; do install -m 0644 "$unit" /etc/systemd/system/; done
if ! test -f /etc/heyraspi/heyraspi.env; then
  install -m 0640 -o root -g heyraspi deploy/heyraspi.env.example /etc/heyraspi/heyraspi.env
fi
if ! test -f /etc/heyraspi/timer.token; then
  (umask 077; /opt/heyraspi/.venv/bin/python -c 'import secrets; from pathlib import Path; Path("/etc/heyraspi/timer.token").write_text(secrets.token_urlsafe(32) + "\n")')
  chown root:heyraspi /etc/heyraspi/timer.token
  chmod 0640 /etc/heyraspi/timer.token
fi
systemctl daemon-reload
printf '%s\n' 'Archivos preparados. No se han activado unidades ni aplicado nftables.' 'Revisa SETUP_PI.md, las rutas de modelos, el IPC y la red; ejecuta las pruebas en esta Pi antes de habilitar servicios.'
