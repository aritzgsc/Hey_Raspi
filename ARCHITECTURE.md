# Arquitectura de HEY RASPI

[Portada](README.md) · [Montaje físico](docs/HARDWARE_PRUEBAS.md) · [Pruebas y rendimiento](reports/README.md)

HEY RASPI es un sistema doméstico distribuido: una Raspberry Pi concentra la lógica de control, inferencia, persistencia e interfaz; los nodos embebidos ejecutan tareas específicas de entrada y salida. La red local une ambos niveles.

![Arquitectura general: servicios, IA y dispositivos](docs/assets/raspi-arquitectura.svg)

## 1. Componentes

| Componente | Responsabilidad | Implementación |
| :--- | :--- | :--- |
| Núcleo | Identidad, permisos, herramientas, ejecución y auditoría | [`core/`](src/heyraspi/core/) |
| Cerebro e inferencia | Intenciones, argumentos, planes y respuestas | [`brain/`](src/heyraspi/brain/) · [`llm/`](src/heyraspi/llm/) |
| Aplicación | Sesiones, API, plano, conversación y sistema | [`web/`](src/heyraspi/web/) |
| Audio | Captura, activación, STT y TTS | [`voice/`](src/heyraspi/voice/) |
| Gateway | Inventario, simulación y transporte MQTT | [`gateway/`](src/heyraspi/gateway/) |
| Persistencia | Cuentas, configuración, memoria y auditoría SQLite | [`memory/`](src/heyraspi/memory/) |
| Periféricos | GPIO de silencio y comunicación con nodos | [`hardware/`](src/heyraspi/hardware/) |
| Integraciones | Fuentes web, meteorología, agenda y documentos | [`integrations/`](src/heyraspi/integrations/) |

La aplicación utiliza una Raspberry Pi 5 ARM64 con 4 GB. En una instalación de referencia, LAYA RASPI P3, ajustado desde Laya PT/ES (321.908.995 parámetros), actúa como selector local ONNX FP32 en CPU con cuatro hilos; Qwen3.5-0.8B Q4_0 se ejecuta mediante llama.cpp. Los pesos no están incluidos en el repositorio y deben configurarse de acuerdo con la [instalación](docs/DEPLOYMENT.md).

## 2. Del lenguaje a la acción

![Interpretación, validación y ejecución](docs/assets/raspi-flujo.svg)

**P3** clasifica decisiones acotadas: modo, familia y operación. La integración nativa usa las mismas preguntas, orden de opciones y serialización baseline que el laboratorio, con el catálogo realmente disponible. La primera clasificación de una petición nueva no arrastra indiscriminadamente los turnos anteriores. Las referencias y aclaraciones se vinculan al estado de la sesión y al inventario antes de volver a decidir.

**Qwen** recupera decisiones no resueltas, completa argumentos no vinculables literalmente, revisa propuestas no certificadas y sintetiza fuentes o conversación. La política selectiva de P3 usa analizadores completos y el inventario para certificar la correspondencia de una propuesta. Si se demuestra, no hay una revisión generativa redundante; una discrepancia literal no se autoriza. Los casos no demostrables conservan la revisión existente. El núcleo verifica siempre catálogo, esquema, identidad, riesgo, autorización, dependencias y recibos; la revisión semántica no sustituye estas comprobaciones.

```mermaid
flowchart TD
    A[Texto o STT] --> B[Peticion actual y contexto pertinente]
    B --> C[P3 ONNX: modo / familia / operacion]
    C --> D[Argumentos, referencias y plan]
    D --> J{Correspondencia completa verificable?}
    J -->|Si| F[Nucleo: esquema, permisos y condiciones]
    J -->|No demostrada| E[Qwen local: recuperacion / revision / sintesis]
    J -->|Discrepancia| I[Aclaracion / conversacion / no actuar]
    E --> F
    F --> G[Herramientas y gateway]
    G --> H[Recibos, fuentes y respuesta]
    C --> I[Aclaracion / conversacion / no actuar]
    F --> I
```

El [documento de P3](docs/LAYA_P3.md) describe el modelo, su entrenamiento, la integración y sus límites.

Ejemplo: «Apaga la luz del escritorio y dime qué temperatura hace».

1. El sistema identifica las entidades y los argumentos de las herramientas.
2. El núcleo comprueba que la orden está autorizada y que los dispositivos existen.
3. Las lecturas que no dependen entre sí pueden solaparse; las acciones condicionadas esperan sus dependencias.
4. El gateway obtiene el estado o envía una orden MQTT identificada. La respuesta se fundamenta en las lecturas y los recibos, no en la suposición del modelo.

Si hay ambigüedad, se pide una aclaración. Si una acción requiere confirmación, no se ejecuta hasta recibir una autorización válida. Consulta el [contrato del agente](docs/AGENT_PROTOCOL.md) y el [contrato MQTT](docs/MQTT.md).

## 3. Procesos, memoria y concurrencia

El diagrama general reúne los servicios principales. El núcleo y la web intercambian peticiones mediante IPC local; el plugin Temporizador se ejecuta en un proceso separado.

| Concepto de la asignatura | Aplicación en Raspi |
| :--- | :--- |
| Procesos e IPC | Núcleo y web separados. Socket Unix en Linux y transporte local en desarrollo Windows. El plugin temporizador se ejecuta mediante un proceso independiente o socket configurado. |
| Concurrencia de E/S | `asyncio` permite esperar varias operaciones de red y RPC sin bloquear la ejecución de todas las tareas. |
| Paralelismo | Los motores de inferencia utilizan hilos nativos. Los ensayos de hilos y procesos comparan aceleración, eficiencia y sobrecostes. |
| Dependencias | Una orden condicionada no se ejecuta antes de obtener su lectura. La inferencia, STT y TTS comparten recursos limitados. |
| Persistencia | SQLite conserva el estado local; FTS5 recupera documentos. Cada vivienda tiene sus datos y cada cuenta sus permisos. |
| Sistemas embebidos | Los ESP32 realizan control y adquisición, mientras la Pi procesa las órdenes y coordina la comunicación. |

Con cuatro GB de RAM conviene medir conjuntamente inferencia, audio, web y núcleo. Preparar modelos puede reducir la carga inicial percibida, pero no elimina el coste de memoria. Una operación con más hilos no es necesariamente más eficiente: hay dependencias, sincronización y recursos compartidos.

## 4. Domótica física y simulada

![Topología de red y periféricos](docs/assets/raspi-montaje.svg)

- **Vivienda personal:** gateway de simulación, puerto web 8766. Permite construir y probar sin nodos físicos.
- **Vivienda física:** MQTT, GPIO y ESP32 registrados, puerto web 8765. La luz publica estado y ACK; el DHT11 publica telemetría periódica.
- **Aislamiento:** credenciales MQTT y ACL por nodo, datos separados por vivienda y un único lanzador activo para evitar competir por audio, GPIO y modelos.

`APPLIED` significa que hay un recibo apropiado; `OFFLINE` que el equipo no está disponible antes de la orden; `UNKNOWN` que falta evidencia del efecto. Las persianas pueden probarse en simulación; no se afirma que exista un actuador físico de persiana comprobado.

## 5. Rendimiento y validación

![Mediciones de hilos y MQTT en el portátil de referencia](docs/assets/raspi-rendimiento.svg)

El banco E1–E6 permite comparar cargas de CPU, solapamiento de etapas, concurrencia MQTT y procesos. La aceleración se calcula como **S(p) = T(1) / T(p)** y la eficiencia como **E(p) = S(p) / p**. El gráfico muestra mediciones existentes de portátil, no latencias de voz ni mediciones de Raspberry Pi. El [informe de rendimiento](reports/README.md) explica el contexto y cómo repetirlas.

Las pruebas unitarias, el recorrido web, las mediciones y la demostración con hardware físico son comprobaciones complementarias; ninguna sustituye a las demás. La auditoría P3 de 14 casos y 17 turnos ejecuta el asistente por HTTP con los dos modelos reales y servicios de ensayo. La prueba manual con servicios reales se documenta por separado en [LAYA RASPI P3](docs/LAYA_P3.md#evaluacion).

## 6. Seguridad y límites

Las decisiones de permisos las aplica el servidor. El modelo no obtiene autoridad adicional por leer un documento ni puede declarar por sí solo el éxito de un actuador. La red doméstica usa HTTPS para el panel y MQTT con ACL para los nodos. Las integraciones externas necesitan conexión y credenciales propias; los modelos y los datos privados se preparan fuera de Git.

[Seguridad](SECURITY.md) · [Guía de voz](docs/VOICE.md) · [Mantenimiento](docs/MAINTENANCE.md)
