# HEY RASPI

Asistente doméstico local para Raspberry Pi 5. Integración por componentes del proyecto universitario de Arquitectura de Computadores.

## Componentes incorporados

- Estructura Python, dependencias fijadas y configuración de entorno sin secretos.
- Persistencia SQLite, identidad, permisos, inventario y simulación doméstica.
- Catálogo de herramientas, cálculo, temporizadores, memoria, iluminación y lista de compra.
- Contratos de inferencia local, evaluación de condiciones y compilación de planes.
- Transporte MQTT y GPIO, consultas públicas, conocimiento local y calendario.
- Motor de ejecución, agente, comunicación IPC, voz y canales.
- API, panel web, constructor, navegador y lanzadores para Windows y Raspberry Pi.
- Pruebas de núcleo, interfaz, hardware, recorridos y banco de rendimiento.
- [Arquitectura](ARCHITECTURE.md) y [documentación técnica](docs/README.md).
- [Guía de instalación](docs/DEPLOYMENT.md), [guía de uso](docs/USER_GUIDE.md), [seguridad](SECURITY.md) y [primeros pasos](docs/GETTING_STARTED.md).

## Comprobaciones

Python 3.13 o posterior. Las pruebas requieren el entorno correspondiente a los módulos integrados.

Entorno de desarrollo con simulación:

```powershell
.\make.cmd setup
$env:HEYRASPI_TRANSPORT = "memory"
.\arrancar.cmd
```

Las pruebas de Raspberry Pi y ESP32 requieren el montaje y las dependencias del sistema.

[Banco de rendimiento y pruebas](reports/README.md).

No subir `.env`, `.local`, credenciales, modelos descargados ni datos personales.
