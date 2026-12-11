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

## Perfil local de IA: LAYA RASPI P3

La versión de entrega utiliza el modelo P3 ajustado para HEY RASPI y Qwen3.5-0.8B. **Los pesos no se incluyen en Git**. El modo de desarrollo sin estos pesos no equivale al perfil evaluado en la Raspberry.

1. Obtén la exportación `LAYA_RASPI_P3_ONNX.zip` producida por el [cuaderno de entrenamiento](../training/p3/HEY_RASPI_LAYA_P3_40k.ipynb). Extrae su directorio `ready-p3` como `.local/models/laya-p3/`. No renombres archivos internos ni mezcles pesos de P1/P2. Debe contener `model.onnx`, sus datos externos si figuran en el manifiesto, `tokenizer.json`, `runtime.json` y `SHA256.json`.
2. Prepara llama.cpp para CPU ARM64 y el ejecutable `llama-server`. `scripts/install_qwen35_08b.py` descarga el GGUF Qwen3.5-0.8B Q4_0 con verificación de hash. El lanzador necesita su ruta real y el archivo de pesos.
3. Configura `.env` (no se versiona). Desde la raíz, las rutas relativas siguientes son válidas si los modelos se han instalado como se indica:

```dotenv
HEYRASPI_BRAIN=laya
HEYRASPI_DECISION_MODEL=p3
HEYRASPI_LAYA_PROTOCOL=pilot1
HEYRASPI_DECISION_CONTRACT=baseline
HEYRASPI_QWEN_CONTRACT=baseline
HEYRASPI_LAYA_DIR=.local/models/laya-p3
HEYRASPI_LAYA_THREADS=4
HEYRASPI_LLM_BACKEND=llamacpp
HEYRASPI_LLM_MODEL=qwen3.5-0.8b
HEYRASPI_LLM_SERVER=/ruta/al/llama-server
HEYRASPI_LLM_WEIGHTS=.local/models/candidates/Qwen3.5-0.8B-Q4_0.gguf
HEYRASPI_QWEN_TIMEOUT_S=60
```

`pilot1` es el nombre histórico del protocolo del cerebro, **no** el nombre del modelo. P3 se identifica mediante `HEYRASPI_DECISION_MODEL=p3` y su manifiesto. El código de P3 utiliza el contrato baseline de forma nativa; las variables de contrato mantienen la configuración de los ensayos. El runtime valida hashes y paridad de tokenización e inferencia al cargar el modelo. PyTorch se usa para entrenamiento fuera de la Pi, no para el runtime ONNX de P3. `scripts/install_laya.py` prepara los pesos base antiguos: **no instala P3**. No es necesario instalar P1 ni P2 para usar la versión de entrega.

En una instalación ya preparada basta con detener el asistente y ejecutar `./arrancar_vivienda.sh personal` o `./arrancar_vivienda.sh fisica --hardware`. No ejecutes ambas simultáneamente. Consulta [voz](VOICE.md) para Canary, Whisper, Piper y los recursos de activación del navegador. La primera carga de ONNX puede tardar sensiblemente más que una petición con el modelo preparado.

Para repetir la auditoría con los modelos reales y datos de ensayo, consulta [P3 y sus pruebas](LAYA_P3.md#reproducir-la-auditoria).

## Servicios opcionales

El directorio `deploy/` contiene plantillas de systemd, Mosquitto y cortafuegos. Para una instalación de servicios en `/opt/heyraspi`, inspecciona primero `sh deploy/install_pi.sh --plan`; solo usa `--apply` tras revisar su efecto. Las unidades tienen entorno e aislamiento propios. El perfil de referencia de la demostración utiliza los lanzadores interactivos; los servicios requieren validación aparte.
