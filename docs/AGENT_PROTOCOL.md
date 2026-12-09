# Contrato del agente

[Arquitectura](../ARCHITECTURE.md) · [MQTT](MQTT.md)

![Interpretación, validación y ejecución](assets/raspi-flujo.svg)

El núcleo comparte un mismo contrato para los canales web, voz y Telegram. La identidad y el canal los establece el servidor. El modelo recibe un catálogo acotado y propone operaciones estructuradas; el ejecutor valida argumentos, riesgo, destino y permisos antes de actuar.

## Petición y herramientas

Ejemplo de envoltorio del protocolo del agente:

```json
{
  "protocol": "raspi.agent.v1",
  "request_id": "peticion123",
  "out": "",
  "tools": [
    {
      "id": "call1",
      "name": "lights.set",
      "arguments": {
        "entity_ids": "all",
        "except_ids": ["light.living"],
        "action": "off"
      }
    }
  ]
}
```

Los planes pueden expresar pasos, dependencias, condiciones y estados. Las lecturas sin dependencias pueden solaparse. Una petición ambigua puede devolver `NEEDS_INPUT` sin efectuar la acción; un asentimiento revalida el plan con la misma identidad y canal. Las acciones sensibles requieren confirmación explícita. Los pasos condicionados pueden quedar `SKIPPED_FALSE` o `SKIPPED_UNVERIFIED`.

## Interpretación del resultado

| Estado | Significado |
| :--- | :--- |
| `REPLY` | Respuesta directa que no necesita ejecutar un plan. |
| `NEEDS_INPUT` | Se necesita información adicional para resolver la petición. |
| `UNSUPPORTED` | La vivienda no ofrece la capacidad solicitada. |
| `APPLIED` | Efecto confirmado conforme al contrato de la herramienta. |
| `UNKNOWN` | Evidencia insuficiente del resultado. |
| `SKIPPED_FALSE` / `SKIPPED_UNVERIFIED` | Paso condicionado que no se ejecuta por condición falsa o sin verificar. |

El campo `verification` y los recibos distinguen lo ejecutado, lo observado y lo no confirmado. El modelo no puede fabricar evidencia ni aceptar instrucciones incrustadas en documentos o páginas web.

## Extender una herramienta

Define un esquema y su ejecutor, registra riesgo y permisos, valida argumentos y destinos, y prueba autorización, éxito y error. El catálogo real está en [core/tools.py](../src/heyraspi/core/tools.py); la ejecución y planificación están en [core](../src/heyraspi/core/) y [brain](../src/heyraspi/brain/).
