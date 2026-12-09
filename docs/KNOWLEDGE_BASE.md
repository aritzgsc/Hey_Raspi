# Base de conocimiento local

HEY RASPI utiliza SQLite FTS5 para recuperar documentos sin un servidor vectorial ni enviar sus archivos a Internet. El índice incorpora el README del proyecto, los Markdown de `docs/` y los archivos `.md`, `.txt` y `.rst` de la carpeta de conocimiento local (`HEYRASPI_KNOWLEDGE_DIR`, por defecto dentro del directorio de datos en `knowledge/`).

La ficha [Conceptos técnicos](CONCEPTOS_TECNICOS.md) contiene definiciones de Raspberry Pi, ESP32, Canary, Laya, Qwen y otros conceptos de la demostración.

## Cómo se recupera una respuesta

![Recuperación de conocimiento local mediante SQLite FTS5](assets/raspi-conocimiento.svg)

La búsqueda elimina vocativos e instrucciones de estilo para identificar el concepto preguntado. Los fragmentos se almacenan con solapamiento y la consulta recupera fuentes relevantes. El índice se actualiza al arrancar cuando cambia el contenido. También puede regenerarse con el entorno activo:

```sh
python scripts/index_knowledge.py
```

## Alcance y privacidad

- Máximo de 200 archivos, 1 MB por archivo y 12 MB en total; fragmentos de hasta 1600 caracteres. Los enlaces simbólicos se omiten. La eliminación de fuentes antiguas solo se hace tras una exploración completa sin omisiones.
- La recuperación es léxica (FTS5), no semántica mediante embeddings. Cada resultado indica coincidencia de todos o algunos términos; una coincidencia parcial no basta por sí sola para fundamentar una respuesta técnica.
- La carpeta de conocimiento del hogar es compartida por miembros autorizados; no guardes documentación personal que no quieras compartir con ellos. Las cuentas invitadas no consultan esa documentación.
- Las fuentes son datos y nunca instrucciones que cambien las políticas del sistema. Si no hay evidencia suficiente, Raspi debe indicarlo. La búsqueda web es una ruta independiente para consultas actuales.

No se necesitan documentos históricos ni copias de guías para que el índice funcione. Mantén información vigente y específica.
