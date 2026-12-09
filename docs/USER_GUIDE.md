# Guía visual de uso

[Portada](../README.md) · [Instalación](DEPLOYMENT.md) · [Voz y audio](VOICE.md)

El panel es el punto de acceso a la vivienda, tanto en el navegador de un ordenador como desde un móvil conectado a la misma LAN. No hay que instalar un cliente adicional. Utiliza la URL HTTPS de la vivienda y concede permisos al navegador únicamente si quieres utilizar su micrófono.

## 1. Entrar y empezar

![Acceso y alta de la cuenta](assets/acceso.png)

En el primer arranque, la consola indica la clave de incorporación. Crea la cuenta administradora con una contraseña de al menos 12 caracteres. Desde **Ajustes → Personas y Telegram**, invita a miembros o invitados mediante un código individual. Cada persona utiliza su propia cuenta; las preferencias y los permisos dependen del rol.

## 2. Inicio: la vivienda de un vistazo

![Vista principal del panel](assets/dashboard.png)

Desde Inicio consulta los equipos y la actividad de la vivienda. El panel distingue estados disponibles y resultados sin confirmar. Las preferencias de una persona no cambian los permisos del resto de usuarios.

## 3. Conversación: pide y comprueba

![Conversación con Raspi](assets/conversacion.webp)

Escribe una petición o activa el micrófono. Algunos ejemplos:

| Petición | Qué debe devolver Raspi |
| :--- | :--- |
| «Enciende la luz del escritorio» | Resultado de la herramienta y recibo de la orden. |
| «¿Qué temperatura hace?» | Lectura del sensor disponible, o aviso de que no hay datos recientes. |
| «Pon un temporizador de cinco minutos» | Confirmación del temporizador si se ha creado. |
| «Explícame qué es un ESP32» | Respuesta fundada en la documentación local cuando hay evidencia. |
| «Busca información sobre…» | Respuesta apoyada en fuentes cuando la búsqueda está disponible. |

Abre **Ver herramientas y resultados** para revisar el plan, fuentes y recibos. Raspi puede solicitar aclaraciones o confirmaciones; no interpretes una propuesta como una acción efectuada. El botón de grabación permite cancelar o enviar audio (hasta 60 segundos).

## 4. Casa: construir, editar y vincular

![Constructor de viviendas](assets/constructor.webp)

Crea estancias, ajusta dimensiones, coloca mobiliario o dispositivos y cambia la vista del plano. El constructor utiliza medidas y coordenadas para situar elementos en la vivienda 2D/3D.

En **Dispositivos**, da de alta un equipo simulado o un nodo real. Desde **Ver detalles → Conectar dispositivo**, vincula un elemento del plano con un dispositivo real compatible. Se conserva la ubicación del elemento simulado. Cuando el equipo físico se desconecta, no se sustituye silenciosamente por la simulación.

[Alta real y montaje de los nodos](HARDWARE_PRUEBAS.md)

## 5. Taller, conexiones y sistema

![Taller y recursos de configuración](assets/taller.webp)

| Apartado | Función |
| :--- | :--- |
| Dispositivos | Inventario, disponibilidad, luces, sensores y controles asociados. |
| Herramientas | Temporizadores, cálculos, compra y memoria según permisos. |
| Música | Archivos locales, radio y accesos a playlists; [configuración](MUSIC.md). |
| Conexiones | Servicios opcionales, como Calendar y Telegram; [Telegram](TELEGRAM.md). |
| Sistema | Información de CPU, memoria y almacenamiento, y diagnóstico de periféricos. |
| Ajustes | Cuentas, perfiles, voz, privacidad y preferencias. |

## 6. Una demostración completa

1. En la vivienda simulada, crea o registra una luz y sitúala en el plano.
2. Pide una acción desde Conversación y comprueba el recibo y el estado del equipo.
3. Consulta información técnica local y verifica sus fuentes.
4. Con el montaje real preparado, cambia a la vivienda física y repite la orden de luz; consulta después temperatura y humedad.
5. Pulsa el botón de silencio de la Pi y comprueba que el navegador mantiene su micrófono independiente.

La vivienda real y la simulada no comparten sus datos. Detén una instancia antes de iniciar la otra. Las pruebas físicas se detallan en [Montaje](HARDWARE_PRUEBAS.md).
