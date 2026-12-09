# Voz y audio

[Guía de uso](USER_GUIDE.md) · [Montaje](HARDWARE_PRUEBAS.md)

![Flujo de audio local](assets/raspi-voz.svg)

Raspi puede recibir audio del micrófono del navegador o de los periféricos de la Pi. Son canales independientes. El audio se transcribe con el modelo local seleccionado; la síntesis utiliza el perfil instalado. El navegador requiere HTTPS de confianza y permiso de micrófono.

## Preparación

1. Conecta el micrófono y empareja el altavoz si es Bluetooth. Comprueba su funcionamiento en el sistema operativo.
2. En **Ajustes → Voz y audio**, elige entrada, salida, reconocimiento y voz. La preparación de modelos no abre el micrófono ni reproduce sonido.
3. En Raspberry Pi con entorno preparado, instala Canary 180M Flash INT8 mediante `.venv/bin/python scripts/install_canary.py`. Se verifica la descarga y se guarda en `.local/models/canary-int8`. Selecciona Canary local y **Preparar ahora**. Whisper local es otra opción si está instalado.

Las voces dependen de los recursos instalados: Dave (español de España), Daniela (español de Argentina), Fenrir y Heart (inglés). Si falta Daniela, el script `scripts/install_daniela.py` prepara sus archivos; los pesos y perfiles se almacenan localmente.

## Activación

- En **Conversación**, pulsa el micrófono, habla y envía la grabación. Puedes cancelarla; el límite es 60 s.
- En la Pi, configura la escucha continua desde Ajustes y utiliza el pulsador Grove para habilitarla o silenciarla. Consulta [el montaje](HARDWARE_PRUEBAS.md). El LED señala la escucha continua o captura manual; no gobierna el micrófono del navegador.
- Para «Oye Raspi» desde la web, con Raspi detenido y el entorno virtual activo, ejecuta `python scripts/install_browser_wake.py`. Instala Vosk pequeño español en los recursos locales ignorados por Git. En HTTPS, inicia sesión como miembro autorizado, activa el icono del micrófono, concede permiso y di «Oye Raspi». El detector se ejecuta en el navegador; el audio ambiental no se envía al servidor. Al silenciar, cerrar sesión o salir de la página se libera el micrófono. El navegador puede suspender pestañas en segundo plano.

## Diagnóstico

```sh
python scripts/manage.py audio
python scripts/manage.py audio-diagnose
```

El segundo comando muestra niveles sin guardar audio; `--list-only` lista dispositivos y `--device N` selecciona una entrada concreta. Las pruebas por archivo (`make demo-voz` o `make.cmd demo-voz` con modelos configurados) no sustituyen una prueba de voz humana y altavoz físico.
