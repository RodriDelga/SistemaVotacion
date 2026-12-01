# Alta de votantes

La app **Alta de votantes** usa la clave administrativa de FastAPI. Recoge el nombre completo, estado y municipio o alcaldía, y guía la lectura de la tarjeta RFID/NFC, el rostro y la huella. FastAPI normaliza la región con las mismas reglas que utiliza al mostrar las candidaturas.

## Demostración en Windows o en la Raspberry Pi

Desde la raíz del proyecto, con `customtkinter` y `Pillow` instalados en el entorno de Python:

```bash
python -m voter_enrollment --demo
```

Entra con `demo`, escribe datos ficticios y sigue los botones de captura. El padrón de demostración vive en memoria. La demo usa capturas simuladas.

## Alta con los lectores

1. Instala las [dependencias de Python](../requirements.txt), incluida `pyserial`.
2. Compila y carga el sketch de huellas correspondiente a tu red. Conserva el archivo [fingerprint_enrollment.h](../firmware/fingerprint_enrollment.h) junto a las carpetas de sketches dentro de `firmware/`. Puedes usar la [variante normal](../firmware/fingerprint_esp32/fingerprint_esp32.ino) o [la variante Tec](../firmware/fingerprint_esp32_Tec/fingerprint_esp32_Tec.ino). Provéelas con la configuración local de cada placa.
3. Conecta por USB a la Raspberry Pi el **ESP32 de huellas** y cierra su monitor serie. El PN532 continúa por Wi-Fi y la cámara sigue conectada a la Pi. Usa el puerto detectado en el formulario o introduce su ruta.
4. Cierra la interfaz de votación mientras registras personas porque ambas apps comparten los lectores. Mantén FastAPI disponible en la Pi con su configuración habitual y la urna desbloqueada. La API necesita esta versión del proyecto.
5. Carga el entorno en la terminal gráfica de la Pi y abre el formulario.

```bash
source .venv/bin/activate
set -a
source .env
set +a
env -u ADMIN_KEY -u DATABASE_URL python -m voter_enrollment
```

La app pide la misma clave `ADMIN_KEY` que usa el panel administrativo. Con FastAPI en la misma Pi se conecta a `http://127.0.0.1:8000`. Si necesitas seleccionar otro puerto, agrega `--api-url http://127.0.0.1:PUERTO`. Para una API en otro equipo usa su dirección HTTPS. Puedes seleccionar el puerto del ESP32 en la ventana o arrancar con `--serial-port /dev/ttyUSB0`, ajustando el nombre al equipo.

1. Escribe el nombre y la región. Usa el estado y municipio que correspondan a las candidaturas registradas.
2. Pulsa **Escanear tarjeta** y acerca la tarjeta al PN532.
3. Pulsa **Capturar rostro** con la persona mirando de frente y una sola cara en cámara.
4. Pulsa **Capturar huella** y sigue las indicaciones. El lector solicita dos muestras del mismo dedo.
5. Revisa los datos y pulsa **Guardar votante**. Espera el número de registro antes de empezar otro.

## Seguridad y recuperación

- La app comprueba la firma HMAC de la lectura NFC. El backend comprueba la clave administrativa en cada consulta y en el guardado. El alta conserva las restricciones de tarjeta y posición de huella únicas.
- La cámara se procesa en la Pi. FastAPI recibe un vector facial cifrado con AES-256-GCM. La plantilla de huella se guarda en el lector y el padrón conserva su posición.
- Antes de almacenar una huella, el firmware comprueba las posiciones ocupadas en el lector y la app descarta las del padrón. Si el lector no confirma su inventario, detiene el alta. El modo de alta consulta los modelos mediante las operaciones documentadas por el fabricante. [Manual del módulo R307](https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2018/05/r307-fingerprint-module-user-manual.pdf)
- Si se corta la conexión después de pulsar **Guardar votante**, la app conserva los datos para reintentar el mismo registro. Si la huella ya quedó en el lector y aún no tiene votante, puede recuperarse con dos lecturas del mismo dedo. Una huella asignada a otro registro se rechaza.
- Para pruebas académicas, usa padrón de pruebas y capturas autorizadas. Conserva las claves y la evidencia biométrica dentro del entorno privado de la casilla.

La compilación de firmware y las pruebas de la app se pueden realizar con datos ficticios. La captura real necesita probarse en el montaje con su cámara, PN532 y sensor dactilar.
