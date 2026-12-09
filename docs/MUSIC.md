# Música y cuentas conectadas

[Guía de uso](USER_GUIDE.md) · [Voz y audio](VOICE.md)

En **Música → Tu biblioteca**, un administrador puede añadir audio y editar etiquetas. Las órdenes de voz seleccionan pistas de esa biblioteca local; la salida se comparte en el equipo de Raspi. `make.cmd music-samples` (o `python scripts/manage.py music-samples` con el entorno activo) instala muestras verificadas. La radio en el panel requiere conexión a Internet.

**Spotify:** guarda enlaces de playlists desde tu cuenta y utiliza el reproductor oficial del panel o el cliente oficial. Spotify Connect es una integración distinta: requiere el ejecutable Soloist en `.local/soloist/`, la clave propia y los requisitos del proveedor. Comprueba `make.cmd soloist --version` y arranca con `make.cmd soloist`. No entregues la clave al repositorio. No se usa Spotify para controlar música por voz. [Soloist](https://developer.spotify.com/documentation/soloist/tutorials/getting-started)

**Google Calendar:** en Conexiones, una persona administradora prepara las credenciales de aplicación de escritorio; cada usuario autoriza su cuenta con permiso de lectura y puede desvincularla. El alta OAuth nueva desde HTTPS LAN no está implementada; requiere el callback loopback previsto por la integración. No uses HTTP con datos reales ni abras puertos para evitar esa limitación. La voz ambiental no accede a agendas privadas. [OAuth de escritorio](https://developers.google.com/identity/protocols/oauth2/native-app)
