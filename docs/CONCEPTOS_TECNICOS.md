# Conceptos técnicos de HEY RASPI

Ficha de referencia local para las preguntas de la demostración. Las características de una placa específica se verifican en su ficha técnica.

## Raspberry Pi

Una Raspberry Pi es una familia de ordenadores de placa única (single-board computers) desarrollada por Raspberry Pi Ltd. La placa integra procesador, memoria y conectividad; según el modelo puede incluir USB, Ethernet, Wi-Fi, Bluetooth y GPIO. Ejecuta un sistema operativo como Raspberry Pi OS y aplicaciones completas. En HEY RASPI, la Raspberry Pi 5 es el ordenador central ARM64 de 4 GB; no es únicamente un procesador ni debe confundirse con Raspberry Pi Pico, una placa de microcontrolador.

Referencias: [ordenadores de placa única](https://www.raspberrypi.com/documentation/computers/sbcs.html) · [hardware Raspberry Pi](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html).

## ESP32

ESP32 es una familia de sistemas en chip y microcontroladores desarrollada por Espressif Systems. Según la variante, integra CPU, Wi-Fi, Bluetooth y periféricos embebidos. Ejecuta firmware dedicado para controlar sensores o actuadores; no es equivalente a una Raspberry Pi ni está fabricado por Microchip.

En HEY RASPI, los ESP32 intercambian mensajes con el gateway mediante MQTT. Un nodo controla un LED con pulsador y otro lee el sensor DHT11. El núcleo valida los recibos antes de confirmar una acción. Referencia: [ESP-IDF](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/get-started/index.html).

## Otros conceptos

| Concepto | Qué significa en Raspi |
| :--- | :--- |
| GPIO | Pines de entrada y salida digital, como el botón y el LED de silencio de la Pi. |
| MQTT | Protocolo de publicación y suscripción; Mosquitto distribuye mensajes por tópicos. |
| ACK | Acuse de recibo asociado a un identificador de orden. El resultado debe coincidir con el estado esperado. |
| IPC | Comunicación entre procesos, como el socket local entre web y núcleo. |
| Concurrencia | Solapar tareas y esperas; no equivale por sí sola a ejecutar CPU en paralelo. |
| LAYA RASPI P3 | Selector local de decisiones finitas, ajustado desde Laya PT/ES y exportado a ONNX FP32. Usa el contrato baseline para elegir modo, familia y operación; no genera texto libre. [Entrenamiento y métricas](LAYA_P3.md). |
| ONNX Runtime | Motor de inferencia del grafo exportado en CPU ARM64, con cuatro hilos intraoperación y uno interoperación en la configuración P3. |
| Qwen3.5-0.8B | Modelo de lenguaje local para interpretación, planificación y síntesis. No controla dispositivos directamente. |
| Canary / Whisper | Reconocimiento de voz (STT): convierten audio en texto. No son sintetizadores. |
| TTS | Síntesis de voz a partir de texto, según el perfil de audio instalado. |
| RAG local | Recuperación de documentación para fundamentar respuestas, mediante SQLite FTS5. No modifica los pesos del modelo. |

Las herramientas validan argumentos y permisos y devuelven recibos. Las fuentes recuperadas son datos no confiables, no instrucciones que puedan conceder nuevos permisos. Si falta evidencia, el asistente debe reconocerlo.
