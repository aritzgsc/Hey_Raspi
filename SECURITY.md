# Seguridad y privacidad

- Usa HTTPS de confianza en la red privada de casa. HTTP loopback queda reservado al desarrollo con datos ficticios. No publiques el panel, MQTT ni los motores locales en Internet.
- Cada cuenta tiene su rol. El servidor comprueba identidad, sesión, origen y permisos. Las cookies de sesión HTTPS son seguras; las confirmaciones se vinculan al propietario y al canal, con caducidad y un solo uso.
- El modelo propone acciones, pero el núcleo valida el esquema, el destino, el riesgo y los permisos. Las fuentes web y documentales son datos, no instrucciones. No se informa éxito físico sin una confirmación adecuada.
- MQTT usa credenciales individuales y ACL por nodo. No compartas contraseñas; utiliza una LAN controlada porque los ESP32 del montaje emplean MQTT TCP sin TLS.
- No subas `.env`, `.local/`, bases de datos, tokens, contraseñas, archivos de clave, modelos ni grabaciones privadas. Conserva la CA y su clave fuera del repositorio; comparte únicamente el certificado público de la CA tras verificar su huella.
- La voz local se procesa en el equipo según el perfil; no confundas procesamiento local con privacidad total de los servicios conectados. Telegram, búsquedas, Google y Spotify pueden comunicarse con proveedores externos.

Si se filtra una credencial, revócala y sustitúyela. Si se compromete la clave de la CA, retira esa CA de los clientes y prepara otra. La auditoría y las pruebas ayudan a detectar fallos; no sustituyen una revisión de seguridad del despliegue. El aislamiento systemd, la red y la recuperación ante cortes deben comprobarse en el equipo real.

[HTTPS](docs/HTTPS.md) · [Mantenimiento](docs/MAINTENANCE.md)
