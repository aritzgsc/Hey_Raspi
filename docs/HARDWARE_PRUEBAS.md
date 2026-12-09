# Montaje físico y pruebas de dispositivos

[Instalación](DEPLOYMENT.md) · [Contrato MQTT](MQTT.md) · [Arquitectura](../ARCHITECTURE.md)

![Topología de la vivienda física](assets/raspi-montaje.svg)

## 1. Material y cableado

| Equipo de referencia | Función | Conexiones |
| :--- | :--- | :--- |
| Raspberry Pi 5 (4 GB) | Núcleo, interfaz, inferencia, voz y broker | LAN, micrófono USB y salida de audio. |
| Pulsador Grove de la Pi | Activar/silenciar escucha física | SIG1 LED: BCM 17 (pin 11); SIG2 botón: BCM 27 (pin 13, activo LOW). |
| ESP32 `nodo01` | Control de luz con pulsador | HUZZAH32: LED GPIO 27, botón GPIO 33. |
| ESP32 `nodo02` | Medición de temperatura y humedad | ESP32-S3 N16R8: DHT11 GPIO 6. |

El Grove de la Pi se alimenta con **3,3 V (pin 1) y GND (pin 6)**. Verifica los modelos exactos de los ESP32 y su pinout antes de conectar, ya que las asignaciones pueden variar con el firmware y la placa. Apaga y desconecta la Pi antes de cambiar conexiones. No apliques 5 V a los GPIO. El pulsador de la Pi utiliza `lgpio` y antirrebote de 20 ms.

## 2. Arrancar la vivienda física

```sh
./arrancar_vivienda.sh fisica --hardware
```

Abre la URL HTTPS que imprime la consola (puerto 8765). El broker Mosquitto escucha en TCP 1883 en la IP privada de la Pi y en loopback. Si otro proceso ocupa el puerto, revisa `.local/houses/fisica/mqtt/broker.log`. Mantén MQTT dentro de una LAN controlada.

## 3. Dar de alta los nodos

1. Abre **Dispositivos → Añadir real → MQTT (Wi-Fi)**.
2. Elige la habitación y capacidad del nodo: luz para `nodo01`; temperatura y humedad para `nodo02`.
3. Copia al firmware el servidor (IPv4 de la Raspberry), puerto 1883, usuario igual al ID del nodo y contraseña individual mostrada por el panel. No compartas las credenciales.
4. Comprueba Wi-Fi, hora UTC sincronizada y reconexión en el monitor serie.

El firmware debe cumplir el [contrato MQTT](MQTT.md). La distribución original del software no incluye el firmware de las placas; comprueba el sketch de la instalación antes de cargarlo o compartirlo. Si cambia la IPv4 de la Pi, actualiza el servidor en los nodos. Para enlazar un dispositivo simulado con uno físico compatible, usa **Ver detalles → Conectar dispositivo**.

## 4. Comprobar el montaje

| Prueba | Acción | Resultado esperado |
| :--- | :--- | :--- |
| Micrófono | Pulsar el Grove de la Pi | Activa o desactiva la escucha física; el LED refleja su estado. El navegador es independiente. |
| Luz manual | Pulsar en `nodo01` | Cambia el LED y se actualiza el estado del panel. |
| Luz remota | Encender/apagar desde el panel | LED físico y ACK correlacionado; resultado `APPLIED`. |
| Sensor | Consultar `nodo02` | Temperatura y humedad coherentes con el monitor serie; lecturas antiguas no se dan por frescas. |
| Desconexión | Desconectar un nodo | Pierde disponibilidad; el otro sigue operativo. Al reconectar llegan datos nuevos. |
| Pérdida de ACK | Activar el modo de prueba del firmware, si existe | Resultado `UNKNOWN`, aunque una lectura posterior observe un estado. |

Registra el resultado real de cada comprobación. El paso de una prueba MQTT automatizada o un GPIO simulado no acredita el montaje eléctrico.
