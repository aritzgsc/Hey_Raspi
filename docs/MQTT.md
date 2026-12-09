# Contrato MQTT

[Montaje físico](HARDWARE_PRUEBAS.md) · [Arquitectura](../ARCHITECTURE.md)

![Red MQTT y direcciones de los mensajes](assets/raspi-montaje.svg)

El gateway y los nodos intercambian mensajes bajo `heyraspi/v1/nodes/<id>`. Mosquitto escucha en 1883 en el modo físico. Cada nodo utiliza sus credenciales y ACL, que limitan la escritura a su espacio de tópicos.

| Sufijo | Publica | Formato |
| --- | --- | --- |
| `availability` | ESP32 | `online` al conectar y Last Will `offline`; retenidos. |
| `state/light` | Nodo de luz | JSON con `on` booleano, `brightness` 0–100 y `ts`; retenido. En el montaje de encendido/apagado se usan 0 y 100. |
| `telemetry/sensor` | Nodo sensor | JSON con `temperature`, `humidity`, `ts`; `simulated` ausente o `false` en el nodo físico. No retenido. |
| `cmd/light` | Gateway | JSON con `cmd_id`, `action` (`on`, `off`, `get` en el montaje), `value` nulo y `ts`; QoS 1, no retenido. |
| `ack/light` | Nodo de luz | JSON con `cmd_id`, `result: "ok"`, `state` (`on`, `brightness` y, si está presente, `ts`), `ts`; no retenido. |

Usa fechas ISO 8601 con zona horaria. El contrato de simulación admite `set_brightness`; valida las capacidades reales antes de enviar una acción. El simulador rechaza órdenes caducadas (más de 15 s) o adelantadas más de 5 s; los identificadores permiten deduplicación. Un ACK solo confirma la orden si corresponde al nodo, entidad e identificador y al estado esperado. Una lectura posterior no prueba por sí sola el efecto causal de una orden que perdió su ACK.

- `APPLIED`: aplicación confirmada por el recibo adecuado.
- `OFFLINE`: dispositivo no disponible antes de la orden.
- `UNKNOWN`: no hay evidencia suficiente del efecto (por ejemplo, se perdió el ACK).

## Ejemplo: encender la luz

![Secuencia de una orden MQTT y su ACK](assets/raspi-mqtt.svg)

Si el ACK no llega, el resultado no se convierte en éxito por observar un estado posterior. El núcleo puede reintentar una orden absoluta con el mismo identificador y consultar el estado por separado.

## Simulación y pruebas

`HEYRASPI_TRANSPORT=memory` selecciona un doble en memoria. El modo MQTT simulado usa un broker local y nodos Python; no equivale a un montaje físico. En Windows, el broker de desarrollo requiere los binarios locales bajo `.local/mosquitto/`.

```sh
python -m pytest tests/test_mqtt.py -q
python simulators/node_sim/run.py --config ARCHIVO_PRIVADO.json --latency 0.2
```

El archivo privado contiene `node_id`, `host`, `port` y `password`; no se sube a Git. Añade `--drop-ack` al simulador para comprobar incertidumbre. [Montaje real](HARDWARE_PRUEBAS.md)
