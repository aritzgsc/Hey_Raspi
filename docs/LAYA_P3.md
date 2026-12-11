# LAYA RASPI P3 — entrenamiento, integración y evaluación

[Portada](../README.md) · [Arquitectura](../ARCHITECTURE.md) · [Instalación](DEPLOYMENT.md) · [Rendimiento](../reports/README.md)

**Perfil de entrega, 11 de diciembre de 2026.** P3 es un modelo de selección de opciones finitas especializado en el asistente doméstico. No es un modelo generativo entrenado desde cero: se ajustó el checkpoint original de [Laya PT/ES](https://huggingface.co/telepatia-ai/laya-pt-es-typed), revisión `0f23acdf2c4325107ebb20e0b12886b39da41734`, con encoder mmBERT multilingüe y 321.908.995 parámetros. Se conserva la arquitectura del modelo base; lo que cambia son los pesos ajustados, el corpus y el uso del selector en la aplicación. Qwen3.5-0.8B Q4_0 sigue siendo el modelo generativo auxiliar.

## Corpus y entrenamiento

| División | Decisiones | Uso |
| --- | ---: | --- |
| Entrenamiento | 40.000 | Ajustar pesos |
| Desarrollo | 2.400 | Seleccionar checkpoint |
| Calibración | 2.400 | Estudiar temperatura y umbrales |
| Test | 4.000 | Evaluación final independiente de la selección |
| **Total** | **48.800** | No son 48.800 conversaciones |

El corpus se genera de manera determinista, sin API ni conversaciones personales. Se separan las plantillas y peticiones normalizadas entre divisiones. El conjunto de entrenamiento comprende 31.600 peticiones, 29.552 textos únicos y 502 grupos de plantillas; las decisiones se distribuyen en 22 etapas (18.000 de modo, 6.000 de familia, 6.000 de operación y 10.000 auxiliares). Los seis modos —acción, plan, charla, aclaración, no actuar y sin capacidad— tienen 3.000 ejemplos cada uno. Hay 35.554 decisiones baseline y 4.446 compactas. Las auxiliares incluyen referencias, alcance, destino, polaridad y revisión; no todas se usan como decisores en producción.

Se empleó Google Colab con GPU, PyTorch, SDK Laya 0.3.11 y Transformers 4.x. El entrenamiento parte de PT/ES original, no de P2. Semilla 863219; cinco épocas, batch efectivo 32, microbatch 8 (reducible si falta VRAM), AdamW, acumulación de gradientes, clipping, suavizado sobre opciones válidas, ponderación moderada de clases y precisión mixta. Se descongelan progresivamente las últimas 4, 8, 8, 12 y 12 capas del encoder; tasas de aprendizaje diferenciadas para encoder y cabezas. El checkpoint se elige con desarrollo: cadena exacta, F1 macro de modo, familia, operación y auxiliares, recall mínimo de modo y penalización por errores de riesgo. El mejor fue época 5, actualización 1.200 de esa época, puntuación de desarrollo 0,78806 (no equivale a una tasa de aciertos).

El cuaderno original contiene el generador del corpus, las dependencias, el benchmark histórico P2, los scripts de entrenamiento, evaluación y exportación. Se conserva sin salidas, credenciales ni pesos. Sus últimas instrucciones de laboratorio son las de la campaña original, no el despliegue actual.

- [Cuaderno reproducible de Colab](../training/p3/HEY_RASPI_LAYA_P3_40k.ipynb)
- [Manifiesto del corpus, distribución y SHA-256](../training/p3/dataset_manifest.json)
- [Métricas agregadas y configuración exacta](../training/p3/metrics.json)

El cuaderno exporta el mejor checkpoint a ONNX FP32 y compara tokenización y probabilidades con PyTorch. El ZIP de entrega del entrenamiento contiene `ready-p3` (runtime y pesos) y `p3-lab` (laboratorio original). Instalar `ready-p3` como `.local/models/laya-p3/`, no los checkpoints de entrenamiento. La licencia y procedencia de los pesos base se consultan en el repositorio del modelo original; su ajuste no implica que deban publicarse en Git.

## Cómo funciona en Raspi

| Etapa | Responsabilidad |
| --- | --- |
| Entrada | Texto o transcripción STT; sesión, identidad y contexto pertinente. |
| P3 | Selección cerrada `modo → familia → operación`, cuando corresponde; seis modos, nueve familias y 22 herramientas posibles en el catálogo baseline. |
| Argumentos y referencias | Vinculación contra entidades disponibles, aclaraciones, referencias a resultados confirmados, fechas, cantidades y condiciones. |
| Qwen | Recuperación de decisiones no resueltas, argumentos abiertos, planificación, revisión semántica y conversación/síntesis según la petición. |
| Núcleo y herramientas | Esquemas, catálogo, permisos, dependencias, condiciones, confirmaciones, ejecución y comprobación de recibos/fuentes. |
| Respuesta | Resultados verificados, errores, aclaraciones o conversación; no afirmar éxito sin evidencia. |

P3 recibe una pregunta de elección, opciones etiquetadas con su descripción y un estado JSON compacto. En una petición nueva, el estado baseline contiene la petición actual y las familias disponibles; las referencias se recuperan cuando son pertinentes. El orden, texto y serialización del contrato son parte de la entrada entrenada. Cambiarlos sin validación puede degradar el modelo incluso si los pesos son idénticos. El código nativo reside en [laya.py](../src/heyraspi/llm/laya.py), [laya_ptes_runtime.py](../src/heyraspi/llm/laya_ptes_runtime.py), [laya_pilot_contract.py](../src/heyraspi/brain/laya_pilot_contract.py) y [laya_pilot.py](../src/heyraspi/brain/laya_pilot.py). No requiere los adaptadores experimentales ni PyTorch en la Raspberry.

ONNX Runtime usa `CPUExecutionProvider`, cuatro hilos intraoperación y uno interoperación. Verifica los hashes de los ficheros, la firma de entradas del grafo y los fixtures de paridad antes de utilizarlo. Se aplica softmax con las temperaturas incluidas en la exportación, un umbral de puntuación de 0,62 y margen mínimo de 0,12. Estas puntuaciones no son una garantía de corrección: si faltan datos o la decisión no alcanza el umbral, se usa recuperación acotada o aclaración. Los revisores del corpus P3 no demostraron suficiente fiabilidad (por ejemplo, había cobertura desequilibrada de `media.play`); RC3 delegó la revisión semántica de escrituras en Qwen y conservó las comprobaciones del ejecutor. La revisión selectiva posterior evita esa inferencia cuando la correspondencia completa es verificable por código. No se adoptó un nuevo umbral de calibración porque ningún candidato satisfizo los criterios de error/cobertura fijados.

La integración se refactorizó después de observar que los buenos resultados aislados no se trasladaban a la aplicación. Se reutilizó el contrato baseline en el código de producción, se acotó el uso del historial, se separó intención de argumentos/revisión, se evitaron argumentos inventados y se incorporaron comprobaciones de destinos, cantidades, referencias y planes. Esto no es una segunda campaña de entrenamiento: el modelo P3 permanece inalterado.

## Revisión semántica selectiva (commit 32)

El modelo, su entrenamiento, sus pesos y su contrato baseline permanecen intactos. P3 sigue seleccionando modo, familia y herramienta. El módulo `deterministic_review.py` reutiliza los analizadores completos de órdenes, cantidades, inventario y memoria, y comprueba la equivalencia de los argumentos. Puede completar literalmente las diez herramientas de escritura (luces, persianas simuladas, temporizadores, memoria, compra y música) y algunos argumentos de lectura. Esto no implica que toda formulación de esas herramientas sea certificable: las órdenes indirectas, ambiguas, filtros musicales abiertos y planes no demostrables conservan la recuperación o revisión de Qwen. También se certifican planes completos sencillos y condiciones explícitas de sensor cuando cada destino, comparación, umbral y dependencia coincide.

La certificación no se basa solo en la puntuación del modelo. Una discrepancia literal se rechaza; una ausencia de prueba no autoriza la escritura. La ruta directa conserva el catálogo, esquema, permisos, confirmaciones, preflight, ejecución, dependencias y recibos reales. Qwen sigue disponible para dudas, argumentos abiertos, conversación e investigación. La API distingue `review_policy.backend=deterministic` de `qwen` y conserva `qwen_roles`, `model_turns`, `write_review` y los tiempos.

**Validación:** los resultados de abajo pertenecen a RC3 y no se atribuyen a la revisión selectiva. La nueva política añade pruebas unitarias de correspondencia, alcance y rechazo. La auditoría con pesos reales y la repetición física/personal deben verificarse antes de publicar nuevas métricas de rendimiento o precisión.

## Evaluación

### Modelo aislado: selección, no ejecución

| Medida | Resultado |
| --- | ---: |
| Test nuevo, 4.000 decisiones top-1 | 3.604/4.000 (90,10 %) |
| Test nuevo, aceptadas correctas / erróneas / abstenciones | 3.438 / 260 / 302 |
| Exactitud entre aceptadas | 92,97 % |
| Cascada libre, 1.800 peticiones top-1 | 1.554/1.800 (86,33 %) |
| Cascada libre, aceptadas correctas / erróneas / abstenciones | 1.470 / 117 / 213 |
| Test histórico de P2, mismo conjunto de 2.000 decisiones | P2: 72,70 %; P3: 90,35 % |

La cascada libre usa las ramas predichas, no las etiquetas correctas para elegir el siguiente menú. El test histórico es una regresión, no un test nuevo. La evaluación sintética incluye errores aceptados y decisiones no accionables que llegan a acción/plan (80 aceptadas en la cascada libre); no ejecuta herramientas ni demuestra seguridad física. Los diagnósticos de aceptación originales no se superaron todos. No se debe confundir top-1, cobertura y exactitud entre decisiones aceptadas con porcentaje de peticiones completas del asistente.

### Laboratorio en Pi 5, ONNX baseline, cuatro hilos

| Suite | Top-1 | Correctas aceptadas | Errores aceptados | Abstenciones | Mediana por petición |
| --- | ---: | ---: | ---: | ---: | ---: |
| Smoke | 8/8 | 8 | 0 | 0 | 1,546 s |
| Basic | 24/24 | 24 | 0 | 0 | 1,786 s |
| Holdout | 28/28 | 25 | 0 | 3 | 1,829 s |
| Challenge | 42/47 | 37 | 2 | 8 | 1,780 s |

Basic y holdout suman 52/52 top-1, 49/52 aceptadas correctas y tres abstenciones. Smoke es un subconjunto, no se suma de nuevo. El desafío detectó errores de negación y órdenes múltiples. Estas pruebas no ejecutan Qwen, argumentos reales ni herramientas.

### Aplicación con los modelos reales

| Auditoría HTTP | Casos completos | Turnos | Escrituras inesperadas detectadas | HTTP p50 | HTTP p95 | Llamadas Qwen |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| RC inicial | 9/14 | 17 | 0 | 7,468 s | 15,776 s | 26 |
| RC2 | 13/14 | 17 | 0 | 4,926 s | 8,708 s | 15 |
| RC3 final | 14/14 | 17 | 0 | 4,994 s | 8,810 s | 17 |

El evaluador se hizo más exigente durante las iteraciones (argumentos, pista seleccionada, brillo leído); el RC inicial incluía un falso positivo en noticias. Los resultados son pruebas de regresión, no validación estadística independiente. En RC3: 44 llamadas a Laya, mediana 624,95 ms por llamada. El arranque frío de ONNX es más lento; no se debe confundir el tiempo de una decisión con el de la petición completa o con la latencia de voz. La auditoría usa la API real, ambos modelos reales, una vivienda temporal y proveedores de ensayo.

### Prueba manual de la vivienda personal

28 peticiones en la interfaz real, domótica simulada y servicios externos reales; 24 correctas a la primera (85,7 %), tres parciales y un fallo completo según la evaluación de las respuestas transcritas. Se cuenta como correcta la aclaración ante una persiana singular cuando hay dos compatibles. Se comprobó el grupo de 18 luces, referencia y brillo al 40 %, ocho persianas, búsqueda histórica, noticias con fuentes, meteorología, bolsa, calendario, reproducción y parada musical, temporizadores, cálculo, sensor, plan condicionado, dos operaciones en un plan, negación y ausencia de capacidad. No se observó ninguna escritura no solicitada en esa sesión.

Limitaciones conservadas para una versión futura:

- El plural «las luces de una habitación» puede requerir precisar el conjunto.
- Añadir a la compra puede necesitar reformulación; marcar productos como comprados falló en ambas formulaciones ensayadas.
- «Mi habitación» puede necesitar nombre explícito en una condición.
- La síntesis libre de Qwen es limitada; la cotización puede estar retrasada y los titulares dependen del proveedor.

No se declara un 100 % general de funcionamiento. La prueba manual no acredita hardware físico ni STT/TTS: son comprobaciones separadas en [hardware](HARDWARE_PRUEBAS.md) y [voz](VOICE.md). Para la entrega se conserva RC3 sin modificar los pesos ni relajar los controles para ocultar estos fallos.

## Reproducir la auditoría

Con los modelos instalados según [instalación](DEPLOYMENT.md) y Raspi detenido, ejecuta desde la raíz en Linux (ajusta `llama-server` si está en otra ruta):

```sh
PYTHONPATH=src \
HEYRASPI_BRAIN=laya \
HEYRASPI_DECISION_MODEL=p3 \
HEYRASPI_LAYA_PROTOCOL=pilot1 \
HEYRASPI_DECISION_CONTRACT=baseline \
HEYRASPI_QWEN_CONTRACT=baseline \
.venv/bin/python bench/laya_app_audit.py \
  --llama "$HOME/tools/llama.cpp/build/bin/llama-server" \
  --weights .local/models/candidates/Qwen3.5-0.8B-Q4_0.gguf \
  --laya .local/models/laya-p3 \
  --corpus bench/p3_regression_cases.json \
  --out .local/p3-audit \
  --threads 4 --require-pass
```

La auditoría crea datos temporales; `summary.json` contiene los agregados y `turns.jsonl` los turnos completos. El corpus está versionado en [p3_regression_cases.json](../bench/p3_regression_cases.json). La paridad con los CSV originales del laboratorio puede repetirse con [p3_route_parity.py](../bench/p3_route_parity.py) si se conservan/regeneran `p3-lab`, `models/p3` y los CSV en una carpeta de ensayo separada; no hacen falta para arrancar el asistente. Los resultados agregados se conservan en Git, no las trazas de conversaciones personales, los modelos, los certificados privados ni la configuración de viviendas.
