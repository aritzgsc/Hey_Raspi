# Telegram

[Guía de uso](USER_GUIDE.md) · [Seguridad](../SECURITY.md)

Canal opcional mediante conexiones salientes; no requiere abrir un puerto público.

1. Crea un bot con el BotFather oficial (`/newbot`). Guarda el token como una contraseña.
2. Desde el panel HTTPS, en Ajustes → Telegram, introduce el token en el campo protegido. No lo compartas en Git ni capturas.
3. Inicia el chat con el bot. Con Raspi detenido y sin otro sondeo, consulta localmente `getUpdates` de la API oficial para identificar `message.from.id` y `message.chat.id`. No compartas la URL si incluye el token.
4. Vincula esos identificadores numéricos a tu cuenta en Raspi. Guarda y reinicia el canal; no dejes dos sondeos activos con el mismo token.

Comprueba `/ayuda`, `/estado`, `/luz on` y `/luz off` con una vivienda de prueba. Verifica que un chat o usuario no autorizado no produce acciones ni respuestas. En grupos, mantén la privacidad de BotFather y autoriza el ID real (puede ser negativo); la memoria personal y las acciones sensibles se reservan al chat directo permitido. Las notas de voz autorizadas se procesan con STT local, con límite de 1 MB y 60 s.

Los mensajes y notas pasan por Telegram; no es un canal de cifrado de extremo a extremo. Si se filtra el token, revócalo con BotFather y sustitúyelo. La prueba con el bot real debe completarse con una cuenta autorizada. [API oficial](https://core.telegram.org/bots/api)
