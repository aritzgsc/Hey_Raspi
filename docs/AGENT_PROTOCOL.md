# Contrato del agente

[Arquitectura](../ARCHITECTURE.md) · [MQTT](MQTT.md)

![Interpretación, validación y ejecución](assets/raspi-flujo.svg)

El núcleo comparte un mismo contrato para los canales web, voz y Telegram. La identidad y el canal los establece el servidor. El modelo recibe un catálogo acotado y propone operaciones estructuradas; el ejecutor valida argumentos, riesgo, destino y permisos antes de actuar.

## Contrato de decisión P3

El envoltorio de decisión (pregunta cerrada, opciones etiquetadas y estado JSON) no es el protocolo de ejecución `raspi.agent.v1`. La clasificación baseline de P3 se comparte con el laboratorio en [laya_pilot_contract.py](../src/heyraspi/brain/laya_pilot_contract.py). La aplicación vincula entidades, valores, referencias y condiciones y, cuando hace falta, utiliza Qwen para completar o revisar la propuesta. Con P3, la política de revisión selectiva registra `review_policy.backend` y `review_policy.reason`. Una correspondencia literal completa registra `semantic_review_backend=deterministic` y `write_review=not_required`; no es un recibo de ejecución. Las discrepancias bloquean el cambio y las propuestas no demostrables conservan la revisión de Qwen. Los permisos, el preflight y los ACK no cambian. El [modelo P3](LAYA_P3.md) no puede ejecutar herramientas por sí solo.

Una puntuación alta no demuestra que la intención se haya interpretado correctamente; `APPLIED` acredita el resultado de la herramienta, no la interpretación de toda la petición.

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
