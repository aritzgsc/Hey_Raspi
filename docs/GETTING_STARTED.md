# Primeros pasos con HEY RASPI

## Arrancar el panel

- **Windows:** con el entorno preparado, abre `arrancar.cmd` y accede a http://127.0.0.1:8765. Es un modo local de desarrollo con datos ficticios.
- **Raspberry Pi:** desde la raíz, ejecuta `./arrancar_vivienda.sh personal` (simulación, puerto 8766) o `./arrancar_vivienda.sh fisica --hardware` (MQTT y GPIO, puerto 8765). Abre la URL HTTPS que muestra la consola. Detén una vivienda con Ctrl+C antes de abrir la otra.
- Si falta preparar el equipo, sigue la guía de instalación `docs/DEPLOYMENT.md`.

## Primer acceso

Crea la cuenta administradora con la clave inicial que indica el lanzador y una contraseña de al menos 12 caracteres, o inicia sesión si ya tienes cuenta. Para acceder desde otro equipo de la red doméstica, instala y comprueba la CA pública según `docs/HTTPS.md`; no expongas el panel a Internet.

## Prueba rápida

1. En Dispositivos, registra una luz simulada.
2. En Conversación, pide que se encienda y comprueba el recibo y el estado de la luz.
3. En Ajustes → Voz y audio, configura el perfil y el micrófono si vas a utilizar voz.

La escucha del navegador y la de la Raspberry son independientes. Para más información, consulta `docs/USER_GUIDE.md` y `docs/HARDWARE_PRUEBAS.md`.
