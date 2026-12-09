# Mantenimiento

[Instalación](DEPLOYMENT.md) · [Seguridad](../SECURITY.md)

## Datos y copias

No borres `.env`, `.local/houses/`, `.local/state/`, `.local/models/`, las claves ni los recursos de una instalación para resolver un fallo. `.venv/` es regenerable; las cuentas y configuraciones no lo son.

Con Raspi detenido y el entorno virtual activo, selecciona el directorio de datos de la vivienda correspondiente mediante la configuración habitual. Para una copia SQLite cifrada, prepara la carpeta de destino y ejecuta:

```sh
python scripts/backup.py .local/backups/heyraspi.enc
python scripts/backup.py .local/backups/heyraspi.enc --restore
```

La restauración se crea separada en `restored.sqlite`; no reemplaza automáticamente la base activa. Conserva `secret.key` por un canal separado y protegido: se necesita para descifrar. Una copia completa debe incluir también la configuración, recursos, CA y modelos que correspondan a esa vivienda. Para sustituir una base activa, detén los servicios y verifica la copia y su auditoría.

## Diagnóstico rápido

| Síntoma | Comprobación |
| --- | --- |
| Panel no abre | Mensaje del lanzador, puerto correcto y `core.log` en el directorio de datos. |
| HTTPS falla | [Certificado y dirección](HTTPS.md); no elimines la CA. |
| Voz lenta o sin sonido | Selección de periféricos, preparación de modelos y `python scripts/manage.py audio-diagnose`. |
| Nodo no responde | ID, IP de la Pi, credenciales, Wi-Fi, hora y tópicos; revisa ACK y disponibilidad. |
| Contraseña olvidada | Con la vivienda correcta seleccionada y detenida: `python scripts/reset_password.py TU_USUARIO`. |
| Servicio externo no conecta | Credenciales, red y requisitos del proveedor. El núcleo local puede seguir funcionando. |

## Herramientas

`make.cmd clean --dry-run` previsualiza cachés regenerables; `make.cmd clean` las retira. En Linux usa `.venv/bin/python scripts/manage.py clean --dry-run` y `make clean`. No elimina modelos ni datos. `make.cmd verify-audit` o el equivalente Linux comprueba la auditoría de la base seleccionada. Repite [las pruebas](../CONTRIBUTING.md) al cambiar código o dependencias.
