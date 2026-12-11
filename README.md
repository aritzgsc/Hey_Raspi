# HEY RASPI

![HEY RASPI — Tu casa, tu voz, tu control](docs/assets/raspi-portada.svg)

**Un asistente doméstico inteligente, ejecutado en una Raspberry Pi 5.** Habla con tu vivienda, controla dispositivos reales o simulados, consulta información y organiza tu día desde una aplicación web en tu propia red.

[**Ver presentación (30 s)**](docs/assets/HEY_RASPI.mp4?raw=true) · [Portada del vídeo](docs/assets/presentacion.jpg) · [**Instalar y arrancar**](docs/DEPLOYMENT.md) · [**Explorar la arquitectura**](ARCHITECTURE.md) · [**Guía de uso**](docs/USER_GUIDE.md)

## Qué hace Raspi

| Tu casa | Tu asistente | Tu día a día |
| :--- | :--- | :--- |
| **Plano 2D y 3D.** Diseña estancias, sitúa dispositivos y controla la vivienda. | **Voz y texto.** Conversa en español desde el navegador o los periféricos de la Pi. | **Organización.** Temporizadores, lista de compra, recuerdos y cálculos. |
| **Domótica real.** Controla la luz de un nodo ESP32 y consulta el sensor de temperatura y humedad. | **IA local.** Laya y Qwen interpretan peticiones; las herramientas verifican las acciones. | **Información.** Consulta fuentes web y documentación local; conecta servicios opcionales. |
| **Simulación.** Prueba la vivienda sin hardware y vincula después dispositivos compatibles. | **Resultados transparentes.** Consulta herramientas, recibos y fuentes desde la conversación. | **Música y cuentas.** Biblioteca local, radio, accesos a playlists y perfiles por persona. |

## Una aplicación para toda la vivienda

![Panel principal de HEY RASPI](docs/assets/dashboard.png)

| Conversación | Constructor de viviendas |
| :--- | :--- |
| ![Conversación del asistente](docs/assets/conversacion.webp) | ![Constructor de viviendas](docs/assets/constructor.webp) |
| Pide, consulta y revisa lo ejecutado. | Construye un plano y vincula dispositivos. |

[Explorar todas las funciones del panel →](docs/USER_GUIDE.md)

## Cómo funciona

![Flujo desde la petición hasta la respuesta](docs/assets/raspi-flujo.svg)

Raspi recibe texto o audio, interpreta la intención y propone herramientas. El núcleo valida la identidad, los argumentos y el riesgo antes de ejecutar. Una orden física solo se presenta como aplicada cuando existe un recibo MQTT coherente con la petición; si falta evidencia, el asistente lo indica.

La versión de entrega utiliza **LAYA RASPI P3**, un selector multilingüe ajustado específicamente para Raspi mediante 40.000 decisiones sintéticas de entrenamiento. La integración usa el contrato baseline, vincula argumentos al inventario y comprueba los resultados de las herramientas. La revisión selectiva permite ejecutar propuestas íntegramente verificadas por código sin una segunda inferencia generativa; Qwen resuelve dudas y sintetiza información. Consulta el [entrenamiento, arquitectura de IA y evaluación](docs/LAYA_P3.md).

El procesamiento local evita depender de un servicio de IA remoto para interpretar órdenes domésticas. Las búsquedas e integraciones en línea siguen dependiendo de sus proveedores. Los modelos requieren una instalación y configuración propias.

## Arquitectura de computadores

| Plataforma | Implementación |
| :--- | :--- |
| **Raspberry Pi 5** | ARM64, 4 GB de RAM, Raspberry Pi OS de 64 bits, Python. |
| **Inferencia local** | LAYA RASPI P3 (ONNX FP32, CPU) + Qwen3.5-0.8B Q4_0 en llama.cpp; reconocimiento de voz y síntesis locales. |
| **Dispositivos embebidos** | Dos nodos ESP32 por Wi-Fi, DHT11, luz con pulsador y GPIO de silencio de la Pi. |
| **Comunicación** | IPC local entre servicios, MQTT con Mosquitto y HTTPS para clientes de la LAN. |
| **Datos y aplicación** | SQLite/FTS5, FastAPI, JavaScript y visualización 2D/3D. |

El 11 de diciembre de 2026, la auditoría de integración P3 alcanzó 14/14 casos (17 turnos), sin escrituras inesperadas detectadas, con ambos modelos reales en la Pi y proveedores de ensayo. La prueba manual posterior con vivienda simulada y proveedores reales obtuvo 24/28 peticiones correctas a la primera, tres parciales y un fallo completo. [Alcance y límites de las mediciones](docs/LAYA_P3.md#evaluacion).

La aplicación separa procesos, solapa operaciones de E/S independientes y aprovecha motores nativos de inferencia. El banco E1–E6 permite evaluar hilos, procesos y concurrencia sin confundir resultados de simulación con hardware físico.

[Arquitectura completa](ARCHITECTURE.md) · [Montaje físico](docs/HARDWARE_PRUEBAS.md) · [Pruebas y rendimiento](reports/README.md)

## Arranque rápido

**Windows — entorno de desarrollo con datos ficticios**

Con Python 3.13 o posterior instalado, abre PowerShell desde la raíz:

```powershell
.\make.cmd setup
$env:HEYRASPI_TRANSPORT = "memory"
.\arrancar.cmd
```

Abre [http://127.0.0.1:8765](http://127.0.0.1:8765). El primer acceso permite configurar una cuenta administradora.

**Raspberry Pi — vivienda simulada o física**

```sh
./preparar_pi.sh
./arrancar_vivienda.sh personal
```

Para usar los ESP32, detén la instancia y ejecuta:

```sh
./arrancar_vivienda.sh fisica --hardware
```

Abre la URL HTTPS que imprime la consola. La vivienda simulada usa el puerto **8766**, la física el **8765**. No compartas certificados privados ni publiques estos puertos en Internet. Consulta la [instalación completa](docs/DEPLOYMENT.md) para bibliotecas del sistema, modelos y certificados. Configura primero el perfil P3 en `.env` y coloca su exportación verificada en `.local/models/laya-p3/`; el repositorio no incluye los pesos.

## Documentación

| Quiero… | Leer |
| :--- | :--- |
| Instalar Raspi y acceder desde otro equipo | [Instalación](docs/DEPLOYMENT.md) · [HTTPS](docs/HTTPS.md) |
| Conectar los ESP32 y comprobar una orden | [Montaje](docs/HARDWARE_PRUEBAS.md) · [MQTT](docs/MQTT.md) |
| Entender la IA, los procesos y la persistencia | [Arquitectura](ARCHITECTURE.md) · [Contrato del agente](docs/AGENT_PROTOCOL.md) · [LAYA RASPI P3](docs/LAYA_P3.md) |
| Aprender a utilizar el panel y el micrófono | [Uso](docs/USER_GUIDE.md) · [Voz](docs/VOICE.md) |
| Repetir pruebas y medir rendimiento | [Desarrollo](CONTRIBUTING.md) · [Rendimiento](reports/README.md) |
| Gestionar datos y permisos | [Seguridad](SECURITY.md) · [Mantenimiento](docs/MAINTENANCE.md) |

[Índice de todas las guías](docs/README.md)

## Equipo

Proyecto universitario de **Arquitectura de Computadores**, desarrollado por **Aritz, Ander, Oier e Iker**.
