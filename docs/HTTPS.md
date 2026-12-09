# Acceso HTTPS doméstico

[Instalación](DEPLOYMENT.md) · [Seguridad](../SECURITY.md)

El lanzador de vivienda crea el certificado de servidor para la IPv4 privada seleccionada y el nombre local de la Pi. La CA se conserva entre arranques. Usa la URL exacta de la consola; si cambia la IP, reinicia con la dirección correcta. No publiques puertos en el router.

## Confiar en la CA desde un cliente

En la Pi, verifica la huella y comparte únicamente el certificado público `ca.cer` de `.local/https/` por un medio confiable:

```sh
openssl x509 -in .local/https/ca.crt -noout -fingerprint -sha256
```

Compara la huella antes de instalarlo. En Windows impórtalo en **Entidades de certificación raíz de confianza** del usuario actual; en Firefox, en Autoridades si no reconoce la raíz del sistema. En Android usa la instalación de certificado de CA; en iOS instala el perfil y activa la confianza de la raíz en Ajustes de confianza de certificados. En macOS usa Acceso a Llaveros. Las políticas del dispositivo pueden impedirlo.

Conecta el cliente a la misma LAN, abre HTTPS y concede acceso al micrófono solo cuando quieras usarlo. No ignores advertencias del certificado. Si el nombre `.local` no resuelve, utiliza la IP indicada. Puedes reservar la IP mediante DHCP.

## Diagnóstico

Con el entorno virtual activo:

```sh
python scripts/local_https.py check --port 8765
python scripts/local_https.py diagnose --port 8765
```

El diagnóstico de conexión requiere la vivienda arrancada. Usa 8766 para la personal. Comprueba fecha, huella, IP y caducidad. Protege la clave privada de la CA y no la copies al cliente. [Seguridad](../SECURITY.md)
