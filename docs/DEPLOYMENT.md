# Instalación y arranque

[Portada](../README.md) · [Guía de uso](USER_GUIDE.md)

## Windows (desarrollo local)

Instala Git y Python 3.13 o posterior. Desde la raíz de la copia del proyecto, en PowerShell:

```powershell
python --version
.\make.cmd setup
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$env:HEYRASPI_TRANSPORT = "memory"
.\arrancar.cmd
```

Abre [http://127.0.0.1:8765](http://127.0.0.1:8765). Este modo usa datos ficticios; no es el acceso doméstico. El primer arranque muestra el alta de administrador. Si se necesita la clave inicial, consulta la ruta de `setup.token` que imprime la consola (por defecto, `.local/state/setup.token`).

## Raspberry Pi 5

El equipo de referencia tiene 4 GB, Raspberry Pi OS de 64 bits basado en Debian 13 y Python 3.13. Comprueba `uname -m` (aarch64) y `python3 --version`. Desde la raíz de la copia:

```sh
sudo apt update
sudo apt install -y git python3-venv libportaudio2 ffmpeg mosquitto mosquitto-clients util-linux
./preparar_pi.sh
```

El script crea el entorno virtual y utiliza `requirements-pi.txt`. Si algún paquete ARM64 falla, resuelve el error antes de continuar. No uses `sudo pip`.

| Vivienda | Comando | Puerto |
| --- | --- | --- |
| Personal, simulada | `./arrancar_vivienda.sh personal` | 8766 |
| Física, ESP32 y GPIO | `./arrancar_vivienda.sh fisica --hardware` | 8765 |

Abre la URL HTTPS que imprime la consola. Las viviendas tienen datos separados en `.local/houses/`; se ejecuta una cada vez. Si hay varias IP privadas, añade `--host IP_PRIVADA`. Para detener, pulsa Ctrl+C. Sigue [HTTPS](HTTPS.md) antes de acceder desde otro equipo y [hardware](HARDWARE_PRUEBAS.md) para el montaje real.

## Perfil local de IA

Los pesos no se incluyen en el repositorio. Empieza por texto y simulación. Para reproducir el perfil de referencia, ajusta el archivo `.env` con rutas válidas:

```dotenv
HEYRASPI_BRAIN=laya
HEYRASPI_LAYA_PROTOCOL=pilot1
HEYRASPI_LAYA_DIR=.local/models/laya-p1
HEYRASPI_LAYA_THREADS=1
HEYRASPI_LLM_BACKEND=llamacpp
HEYRASPI_QWEN_TIMEOUT_S=60
```

Laya P1 necesita `model_fp16.onnx`, `model_fp16.onnx_data` y `tokenizer.json` en su carpeta. Los pesos específicos del perfil piloto no vienen con el código. `scripts/install_laya.py` prepara los pesos base fijados; no presupongas que sustituyen al perfil P1. `scripts/install_qwen35_08b.py` descarga el GGUF Qwen3.5-0.8B Q4_0 con verificación de hash. Configura `HEYRASPI_LLM_WEIGHTS` con su ruta y `HEYRASPI_LLM_SERVER` con el ejecutable local de llama-server cuando sea necesario. Consulta [voz](VOICE.md) para los modelos de audio.

## Servicios opcionales

El directorio `deploy/` contiene plantillas de systemd, Mosquitto y cortafuegos. Para una instalación de servicios en `/opt/heyraspi`, inspecciona primero `sh deploy/install_pi.sh --plan`; solo usa `--apply` tras revisar su efecto. Las unidades tienen entorno e aislamiento propios. El perfil de referencia de la demostración utiliza los lanzadores interactivos; los servicios requieren validación aparte.
