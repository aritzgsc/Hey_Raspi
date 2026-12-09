# Pruebas y rendimiento

[Arquitectura](../ARCHITECTURE.md) · [Desarrollo](../CONTRIBUTING.md) · [Montaje físico](../docs/HARDWARE_PRUEBAS.md)

El banco E1–E6 estudia el coste de ejecución, el uso de hilos y procesos y la concurrencia de comunicaciones. Su objetivo es medir cargas concretas, no prometer una latencia universal del asistente.

![Gráficos de aceleración de hilos y concurrencia MQTT](../docs/assets/raspi-rendimiento.svg)

## Resultados de referencia

El [resumen de medidas](bench/summary.json) corresponde al ensayo seco del 8 de noviembre de 2026 en un portátil Windows 10 x64, Intel i5-1135G7, 8 procesadores lógicos, 15,8 GiB de RAM y Python 3.14.7. Se utilizaron dos calentamientos y diez medidas por variante (160 filas en el banco seco).

| Ensayo | Comparación | Resultado en esa carga |
| :--- | :--- | :--- |
| E1 · Hilos | 1 vs. 4 hilos | 0,886 s → 0,418 s; aceleración 2,12×, eficiencia 52,96 %. |
| E2 · Etapas | Serie vs. solapamiento | 2,719 s → 2,534 s. |
| E3 · Trabajo conjunto | Serie vs. paralelo | 13,342 s → 13,045 s. |
| E4 · MQTT | Dos nodos, serie vs. asyncio | 31,12 ms → 15,22 ms; broker real y nodos simulados. |
| E5 · Procesos | 1 vs. 4 procesos | 4,31 ms → 2,78 ms; carga pequeña de ensayo seco. |
| E6 · Carga acotada | Sin comparación de refrigeración | No permite acreditar throttling ni comportamiento térmico sostenido. |

La aceleración se calcula con **S(p) = T(1) / T(p)**. La eficiencia es **E(p) = S(p) / p**. E4 ilustra concurrencia de E/S, no aceleración de cómputo en CPU. Estas cifras no son medidas de Raspberry Pi ni pruebas de latencia con voz humana. Para la entrega, repetid el banco sobre la plataforma que se quiera evaluar y registrad sus condiciones.

## Repetir y validar

| Comando | Qué comprueba |
| :--- | :--- |
| `make test` | Pruebas de contratos, núcleo, permisos, datos e integración. |
| `make lint` | Análisis de estilo y tipos. |
| `make check-docs` | Documentación esencial y enlaces locales. |
| `make bench-dry` | Ejecución del banco con cargas reducidas. |
| `make e2e` | Recorrido web con navegador preparado. |

En Windows utiliza `make.cmd` con los mismos argumentos. El banco está en [`bench/run.py`](../bench/run.py). Para una medida reproducible registra máquina, sistema, perfil de modelos, carga, repeticiones, mediana, mínimos y máximos. No mezcles datos fríos y calientes ni sustituyas pruebas físicas por simulación.
