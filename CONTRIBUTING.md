# Desarrollo y pruebas

Trabaja desde la raíz del proyecto con Python 3.13 o posterior. Los modelos y las credenciales no forman parte del repositorio.

## Entorno

Windows (PowerShell):

```powershell
.\make.cmd setup
.\make.cmd help
```

Linux de desarrollo: `make setup`. En la Raspberry Pi usa `./preparar_pi.sh` y consulta [la instalación](docs/DEPLOYMENT.md).

## Verificación

```powershell
.\make.cmd test -q
.\make.cmd lint
.\make.cmd check-docs
.\make.cmd bench-dry
```

En Linux usa `make test`, `make lint`, `make check-docs` y `make bench-dry` con el entorno de desarrollo preparado. Las pruebas de MQTT real requieren Mosquitto. La comprobación de dependencias (`make audit` o `make.cmd audit`) requiere acceso al proveedor de avisos.

Para el navegador en Windows, crea un entorno dedicado:

```powershell
py -3.11 -m venv .local/e2e-env
.local/e2e-env/Scripts/python.exe -m pip install -r requirements-e2e.lock
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD/.local/playwright"
.local/e2e-env/Scripts/python.exe -m playwright install chromium
.\make.cmd e2e
```

Las pruebas utilizan cuentas y directorios temporales. No ejecutes una demo o prueba sobre datos reales sin revisar su configuración. Para incorporar herramientas: define argumentos y riesgo, valida permisos y destinos, ejecuta a través del núcleo y prueba tanto el éxito como el fallo. Documenta solo el comportamiento actual y los requisitos de instalación.

[Arquitectura](ARCHITECTURE.md) · [Mantenimiento](docs/MAINTENANCE.md)

## Regresiones del perfil P3

Con el entorno preparado, ejecuta `PYTHONPATH=src .venv/bin/python -m pytest -q tests/brain/test_p3_native_contract.py tests/test_laya_app_audit.py tests/test_documentation.py` en Linux. En Windows, utiliza el Python de `.venv/Scripts` y configura `PYTHONPATH=src`. Estas pruebas de contrato no sustituyen la ejecución con pesos reales.

Para repetir la auditoría por HTTP con ambos modelos reales, consulta [la guía P3](docs/LAYA_P3.md#reproducir-la-auditoria). El banco usa una vivienda temporal y proveedores de ensayo; no debe apuntar al directorio de datos personal. No uses el test de entrenamiento para seleccionar pesos ni umbrales.
