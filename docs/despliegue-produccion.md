# Despliegue en producción

Cómo publicar Black Dog Store en internet con dominio propio, cómo actualizarla y
cómo no perder datos. Todo lo de aquí se ensayó en local con Docker antes de
escribirlo; lo que no se pudo ensayar se dice.

Complementa a [requisitos-operativos-produccion.md](requisitos-operativos-produccion.md),
que explica por qué existe `TRUSTED_PROXY_COUNT`.

## 1. Qué se despliega

Un servidor (VPS) con Docker Compose y cuatro contenedores:

```
internet ──443──> Caddy ──┬── /api/*   ──> Django (gunicorn)
                          └── lo demás ──> Next.js
                                           Django ──> PostgreSQL
```

| Pieza | Archivo | Qué hace |
|---|---|---|
| Caddy | `deploy/Caddyfile` | HTTPS automático (Let's Encrypt), redirige el puerto 80 |
| Next.js | `frontend/Dockerfile.prod` | La tienda y el panel, compilados una vez |
| Django | `backend/Dockerfile.prod` | La API, con gunicorn y sin privilegios |
| PostgreSQL | `docker-compose.prod.yml` | La base de datos, en el volumen `pgdata` |

Sólo Caddy publica puertos (80 y 443). Django, Next y PostgreSQL viven en la red
privada de Docker y no son alcanzables desde internet. Caddy no empieza a atender
hasta que Django y Next responden a su comprobación de salud.

### La dirección del visitante

Hay exactamente **un** proxy delante de Django: Caddy. No hay CDN ni otro proxy.

1. El visitante se conecta a Caddy.
2. Caddy descarta el `X-Forwarded-For`, el `X-Forwarded-Proto` y el
   `X-Forwarded-Host` que traiga la petición y escribe los suyos con la dirección
   real de la conexión.
3. Django lee esa dirección porque `TRUSTED_PROXY_COUNT=1`.

Esa dirección es la que cuentan los límites de peticiones y la que queda en el
registro. Si algún día se pone otro proxy delante (un CDN, un balanceador), hay
que subir `TRUSTED_PROXY_COUNT` en la misma cantidad; si no, todos los visitantes
compartirían la dirección de ese proxy.

### Un solo proceso de Django

El backend corre con un proceso de gunicorn y ocho hilos. Es deliberado: los
límites de peticiones se cuentan en la memoria del proceso, y con un proceso son
exactos. **No subas el número de procesos (`--workers`) sin antes poner una caché
compartida**: cada proceso contaría por su lado y los límites se multiplicarían
(THROTTLE-CACHE-01).

### Dónde vive cada archivo

| Qué | Dónde | Quién lo ve |
|---|---|---|
| Fotos de producto subidas desde el panel o en una carga masiva | Volumen `evidence`, bajo `companies/<id>/storefront/` | Público, por `/api/storefront/images/<id>` |
| Fotos de producto que son una URL externa | En el host que elijas; tiene que figurar en `NEXT_PUBLIC_IMAGE_HOSTS` | Público |
| Logotipos de la tienda | URL en la configuración de la empresa | Público |
| Imágenes de la tienda (hero, categorías, servicio, ubicación, campañas) subidas desde el panel | Volumen `evidence`, bajo `companies/<id>/storefront/` | Público, por `/api/storefront/images/<id>` |
| Evidencias del servicio técnico | El mismo volumen `evidence`, o un almacenamiento S3 privado | Sólo personal con permiso, a través de la API |

**Mismo volumen, distinta autorización.** Las imágenes de la tienda y las
evidencias comparten almacén, pero no permiso. Una imagen de la tienda la sirve
la API a cualquiera, con su transparencia y con caché de un año: su dirección no
cambia nunca de contenido. Una evidencia nunca tiene URL pública: con el volumen
se sirve por la API tras comprobar el permiso; con S3, por un enlace firmado que
caduca a los cinco minutos.

**Caddy no sirve archivos.** No hay ningún `file_server` ni ninguna ruta `/media`:
publicar la carpeta para servir las imágenes de la tienda publicaría también las
evidencias. Todo archivo sale por la API, que es quien decide. El ensayo lo
comprueba pidiendo las claves reales del almacén por cinco rutas de archivo.

El volumen se llama `evidence` por lo primero que guardó. Hoy es **todo el
almacén de archivos**: fotos de producto, imágenes de la tienda, logotipos de los
comprobantes y evidencias. Perderlo es perder todo eso; la copia de seguridad lo
incluye entero (§6.1).

### Tamaño máximo de una petición

Ninguna petición entra sin tope. Lo que exceda el suyo recibe 413 y no llega
entero a la aplicación.

| Ruta | Tope | Por qué |
|---|---|---|
| Carga masiva de productos (libro + imágenes) | 111 MiB | 10 MB del libro y 100 MB de imágenes en una sola petición |
| Foto de evidencia del servicio técnico | 26 MiB | La pantalla acepta fotos de hasta 25 MB |
| Libro de stock, de equipos o a inspeccionar | 11 MiB | El libro admite 10 MB |
| Imagen de la tienda o de un producto | 9 MiB | La pantalla acepta hasta 8 MB |
| Revisión administrativa de un comprobante 1033 | 16 MiB | Hasta 3 evidencias de 5 MiB y los campos |
| Webhook de WhatsApp | 3 MiB | El máximo que documenta Meta |
| Notificación de pago | 128 KiB | Una notificación pesa unos pocos kilobytes |
| Todo lo demás, API y páginas | 1 MiB | Ninguna petición normal se acerca |

El tope se aplica tres veces: en Caddy, en Django antes de leer el cuerpo y en la
pantalla, que es la que sabe explicarlo. Caddy compara lo que la petición anuncia
con el tope de su ruta y responde él mismo, sin llamar a ninguna aplicación; a un
cuerpo que no anunció su tamaño lo corta al llegar al tope. La tabla vive en
`backend/store/request_limits.py` y `deploy/Caddyfile` la repite; una prueba
falla si dejan de coincidir. **Quien suba un límite por variable de entorno
(`STOREFRONT_IMAGE_MAX_UPLOAD_BYTES`, `SERVICE_EVIDENCE_MAX_UPLOAD_BYTES`,
`IMPORT_IMAGES_MAX_TOTAL_BYTES`, `FISCAL_REVIEW_EVIDENCE_MAX_BYTES`) tiene que subirlo también en `deploy/Caddyfile`.**

**Release con cambio de `deploy/Caddyfile`** (por ejemplo, el tope `fiscal_review` de la revisión administrativa
1033). El archivo entra al contenedor como bind mount de **un solo archivo**: `git` lo reemplaza con un inodo nuevo y
el contenedor sigue viendo el viejo, así que `caddy reload` (o `docker compose restart caddy`) relee la versión
anterior sin avisar (trampa de R4.5). El release **recrea** el contenedor y comprueba el archivo que está usando
(`$C` es el mismo `docker compose …` de §6):

```sh
$C up -d --no-deps --force-recreate caddy
$C exec caddy grep -c '@limit_fiscal_review' /etc/caddy/Caddyfile   # tiene que decir 2 (matcher y handle)
```

Si dice 0, Caddy sigue con el archivo anterior: la ruta de revisión cortaría en 1 MiB. No se da el release por
terminado hasta que diga 2.

Además Caddy no espera indefinidamente: 15 segundos para las cabeceras, 15
minutos para el cuerpo (una carga masiva por una conexión lenta) y 2 minutos
para una conexión sin uso.

**Caddy lee el cuerpo entero antes de pasarlo** allí donde Django lo leería sin
saber quién llama: la ruta general, la notificación de pago y el webhook de
WhatsApp. Django atiende con ocho hilos, y un cuerpo que no termina de llegar
ocuparía uno mientras dure. En las rutas de archivos no hace falta: Django no
lee el cuerpo hasta haber comprobado la sesión, la cabecera CSRF y el permiso.

**Por qué la API no pasa por el proxy interno de Next.** Ese proxy descarta a
propósito las cabeceras que identifican al cliente. Detrás de él, Django vería a
todos los visitantes con la misma dirección y compartirían los límites de
peticiones: cinco inicios de sesión por minuto para toda la tienda. Caddy escribe
la dirección real y Django la lee con `TRUSTED_PROXY_COUNT=1`.

## 2. Qué hay que contratar y cuánto cuesta

Contrato del piloto aprobado con `GO AWS` el 2026-10-07: Lightsail en
`sa-east-1a`, Ubuntu 24.04, 4 GB RAM, 2 vCPU, 80 GB SSD, plan IPv4 US$24/mes.
Static IP adjunta `54.94.236.23`; sin snapshots automáticos ni otros servicios AWS.
El dominio `blackdogstoreperu.com` ya está comprado. Los demás costes son estimados.

| Concepto | Opción sugerida | Costo aproximado |
|---|---|---|
| Servidor | Lightsail con 2 vCPU, 4 GB de RAM, 80 GB SSD, Ubuntu 24.04 | US$24 al mes |
| Dominio | `.com` o `.pe` | US$10–15 al año (`.com`); US$40–60 al año (`.pe`) |
| Correo saliente (SMTP) | Un proveedor transaccional con plan gratuito o el correo del dominio | US$0–6 al mes |
| Copia externa | Almacenamiento de objetos (unos pocos MB) | US$0–1 al mes |

Total estimado: **US$24–31 al mes** más el dominio.

Con menos de 4 GB de RAM la compilación del frontend puede quedarse sin memoria.

## 3. Datos que sólo tú puedes dar

| Dato | Para qué | Dónde va |
|---|---|---|
| Dominio | La dirección de la tienda | `SITE_DOMAIN` |
| Servidor SMTP: host, puerto, usuario, contraseña (o contraseña de aplicación), remitente y si cifra con STARTTLS (587) o desde el primer byte (465) | Invitar personal, verificar cuentas, recuperar contraseñas, avisos de pedido | **Panel › Configuración › Integraciones › Correo SMTP** |
| Correo que recibe los pedidos | Aviso de cada pedido pagado | `ORDER_NOTIFICATION_EMAIL` |
| Credenciales de Izipay, y cuál de sus dos productos es | Cobrar en línea | **Integraciones › Pagos** (`docs/pagos-equipos-documentos.md` §1) |
| Dónde se alojan las fotos de producto | Que la web pueda mostrarlas | `NEXT_PUBLIC_IMAGE_HOSTS` |
| Número de WhatsApp Business, plantillas aprobadas, token, secreto de la aplicación y token de verificación | Avisos al cliente por WhatsApp (opcional) | **Integraciones › WhatsApp Business › la empresa** |
| ID de cliente OAuth de Google, con el dominio como origen autorizado | «Continuar con Google» (opcional) | **Integraciones › Inicio de sesión con Google** |
| Credenciales SOL y certificado digital | Facturación electrónica, entorno BETA (opcional) | **Integraciones › SUNAT** |

Lo que va al **panel** lo escribe un usuario MASTER después de arrancar, lo prueba ahí
mismo y lo activa: no hay que editar ningún archivo ni reiniciar nada
([integraciones-y-secretos.md](integraciones-y-secretos.md)). Las variables de entorno
de siempre (`EMAIL_*`, `IZIPAY_*`, `WHATSAPP_*`, `GOOGLE_OAUTH_CLIENT_ID`, `FISCAL_*`)
siguen funcionando como respaldo de una instalación que no haya usado el panel.

### Cómo entregar esos datos

**Los secretos no viajan por chat, por correo ni por una captura.** Los de arranque
van directos al archivo `deploy/.env.production` del servidor (§4.2), que sólo lee su
dueño y no está en el repositorio. Los de las integraciones los escribe el propio
dueño, con su cuenta MASTER, en el panel: se guardan cifrados y no vuelven a
mostrarse. Quien ayude a configurar necesita saber *qué* está puesto, no *cuánto
vale*; para el archivo está:

```sh
python3 deploy/preflight.py                 # qué falta y qué se contradice
python3 deploy/preflight.py --smtp          # además entra al servidor de correo (no envía nada)
python3 deploy/preflight.py --smtp-send-to yo@midominio.pe   # además entrega un mensaje de prueba
python3 deploy/preflight.py --dns --server-ip <IP del servidor>
```

Responde línea a línea —`OK`, `BLOCKED/OWNER-DATA` (falta y sólo tú puedes
darlo), `BLOCKED/OPTIONAL` (falta y la tienda publica sin ello), `ATENCIÓN` (se
contradice o es inseguro)— y **nunca imprime un valor**: dice nombres de
variables. Lo que escribe sí se puede pegar en un chat.

Un archivo sin correo y sin pasarela termina en `CONFIGURACIÓN: SUFICIENTE PARA
ARRANCAR`: los dos siguen saliendo como `BLOCKED/OWNER-DATA`, con la indicación de
que se escriben en el panel **antes de abrir la tienda**. Después de arrancar, quien
dice si ya están es `deploy/healthcheck.sh` (§6.1.4), no este programa.

Lee el archivo como lo leen Docker Compose y Django —un comentario tras un valor
no es parte del valor; una línea como `EMAIL_USE_TLS=` vacía cuenta como «no»; un
«$» dentro de una contraseña lo sustituiría Compose si no va entre comillas
simples—, y sólo entra al servidor de correo si la conexión va cifrada.

Sabe a cuál de los dos productos de Izipay pertenecen las claves y rechaza un
juego mezclado: claves de los dos productos, TEST con PRODUCCIÓN, la clave
pública de otra tienda, producción apuntando a un sandbox, o una dirección de
notificación en otro dominio. No dice que la tienda esté lista: comprueba un
archivo, no el pago de prueba en la pasarela ni el ensayo.

Sin Izipay la tienda funciona (catálogo, carrito, panel, punto de venta) pero no
cobra en línea. Sin correo el backend **arranca** —se configura después, en el
panel— pero no se puede invitar a nadie ni recuperar una contraseña: los envíos
fallan con un error anotado y `healthcheck.sh` da la alarma hasta que se configure.
Nunca se escribe un correo —con sus enlaces de un solo uso— en el registro del
contenedor. Lo que sí impide arrancar es dejar `EMAIL_BACKEND` puesto con
`EMAIL_HOST` vacío: o el correo está entero en el archivo, o no está.

## 4. Publicar por primera vez

### 4.1 Dominio y servidor

En CHECKPOINT 2 el servidor ya existe: `blackdogstore-prod-01`. `GO AWS` no
autoriza DNS ni apertura pública. Antes de DNS, mostrar registros actuales y los
dos A propuestos hacia la Static IP; esperar `GO DNS`, mantener DNS only y no
cambiar nameservers. No abrir HTTP/HTTPS durante la preparación. Para un
despliegue controlado posterior, definir el acceso administrativo y ACME antes de
abrir puertos; la apertura a clientes requiere orden separada.

1. Compra el dominio y crea dos registros DNS de tipo `A` hacia la IP del servidor:
   uno para el dominio y otro para `www`.
2. En el servidor, abre sólo los puertos 22, 80 y 443.
3. Instala Docker con el plugin Compose y clona el repositorio.

Espera a que el DNS responda antes de seguir: Caddy pide el certificado al
arrancar y Let's Encrypt limita los intentos fallidos.

### 4.2 Variables

```sh
cp deploy/.env.production.example deploy/.env.production
chmod 600 deploy/.env.production
```

Rellena `deploy/.env.production`. Genera los tres secretos en el propio servidor:

```sh
python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # SECRET_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # POSTGRES_PASSWORD
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"   # APP_CONFIG_ENCRYPTION_KEY
```

`APP_CONFIG_ENCRYPTION_KEY` es la **clave raíz del almacén de secretos**: cifra todo lo
que se guarde en Configuración › Integraciones. No está en la base de datos ni se cambia
desde el panel. Con eso, el dominio y la dirección de los avisos de pedido, el archivo
basta para arrancar; el correo y la pasarela se pueden dejar para el panel.

Ese archivo no se sube al repositorio. No reutilices los valores de desarrollo.
Cuando lo tengas, `python3 deploy/preflight.py` dice qué falta (§3).

**Correo, si lo pones en el archivo y no en el panel.** Con STARTTLS, el caso habitual: `EMAIL_PORT=587` y `EMAIL_USE_TLS=1`.
Si el proveedor sólo ofrece el puerto 465: `EMAIL_PORT=465`, `EMAIL_USE_TLS=0` y
`EMAIL_USE_SSL=1`. Nunca los dos, y nunca ninguno: la contraseña viajaría en
claro. La tienda espera al servidor de correo 10 segundos (`EMAIL_TIMEOUT`); si
no responde, la petición sigue y el fallo queda en el registro.

**Descargas del inventario.** `ADMIN_EXPORT_RATE` (opcional) es cuántas descargas del
inventario puede pedir una persona: `6/min` si no se pone, que alcanza para bajar los
cinco archivos seguidos. Formato número/periodo (`s`, `min`, `hour`, `day`). Un valor
mal escrito no detiene el servidor: usa `6/min` y deja una línea en el registro de
arranque; `python3 deploy/preflight.py` lo marca antes de publicar.

**Hora del servidor.** La tienda trabaja en la hora de Lima sea cual sea la del
servidor: los documentos y el panel la muestran bien. Las tareas programadas
(§6) sí usan la hora del servidor. Para que «la copia de las 3:15» sea a las
3:15 de Lima: `sudo timedatectl set-timezone America/Lima`.

**Guarda una copia de `deploy/.env.production` fuera del servidor**, en un gestor
de contraseñas. La copia de seguridad no lo incluye (§6.1). Sin su `SECRET_KEY`
no basta con restaurar la base: las sesiones abiertas caducan y **los enlaces de
seguimiento ya enviados a los clientes dejan de abrir**. Sin su
`POSTGRES_PASSWORD` no se puede leer el volumen de la base. Y **sin su
`APP_CONFIG_ENCRYPTION_KEY` las credenciales guardadas en el panel no se pueden
leer**: habría que escribirlas otra vez (cómo cambiarla y qué hacer si se pierde:
[integraciones-y-secretos.md](integraciones-y-secretos.md) §9). Guarda esa copia en
un sitio distinto del de las copias de la base de datos.

**Rotar `SECRET_KEY`.** Además de lo anterior (sesiones y enlaces de seguimiento), las comprobaciones de equipos
ofrecidos en parte de pago guardan los identificadores sólo como un resumen con una clave derivada de `SECRET_KEY`
(`trade_in_eligibility.digest`, una por empresa). Con otra clave, los resúmenes ya guardados dejan de coincidir: un IMEI
de una comprobación abierta **antes** de la rotación no se detecta como duplicado **después**. No hay datos que
recuperar ni que migrar (los identificadores completos nunca se guardan); conviene cerrar las comprobaciones abiertas
antes de rotar, o revisarlas a mano.

### 4.3 Arranque

Todos los comandos, desde la raíz del repositorio:

```sh
C="docker compose -f docker-compose.prod.yml $(grep -qs '^CRM_SITE_HOST=.' deploy/.env.production && echo '-f deploy/compose.crm-ingress.yml') --env-file deploy/.env.production"   # con el CRM en el servidor, su override se añade solo

$C build
$C up -d postgres
$C run --rm backend python manage.py migrate --noinput
$C run --rm backend python manage.py bootstrap_pilot_store           # dice qué haría
$C run --rm backend python manage.py bootstrap_pilot_store --apply   # lo hace
$C run --rm backend python manage.py check --deploy
$C up -d
$C ps
```

La base es **PostgreSQL vacío y `migrate`**, nada más. No se copia `db.sqlite3`, no se
restaura un volcado de desarrollo y no se ejecuta ninguna semilla: `seed_demo_users` se
niega con `DEBUG=0`. Qué deja `migrate` y qué hace `bootstrap_pilot_store` está en la
sección 5.

`check --deploy` debe mostrar un único aviso, `security.W008`
(`SECURE_SSL_REDIRECT`). Es el esperado: la redirección a HTTPS la hace Caddy, y
Django recibe además llamadas internas de Next por HTTP que una redirección
rompería.

No hace falta `collectstatic`: Django no sirve ningún archivo estático en
producción. La API responde sólo JSON y el admin de Django no existe allí.

El backend **no arranca** si `FRONTEND_URL` o `CHECKOUT_RETURN_URL` faltan o
apuntan a `localhost`. El archivo de Compose las arma a partir de `SITE_DOMAIN`,
así que basta con que el dominio sea el real.

Las migraciones **no** se aplican solas al arrancar. Algunas cambian datos, y
aplicarlas es una decisión de cada despliegue.

### 4.4 Primer administrador

Las cuentas de demostración no existen en producción y el comando que las crea se
niega a ejecutarse con `DEBUG=0`.

Una base nueva no tiene ningún usuario. El primero se crea a mano, en el servidor:

```sh
$C exec backend python manage.py createsuperuser
```

El comando pregunta el usuario, el correo y la contraseña, y la contraseña no se ve al
escribirla. No la pongas en un archivo, en una variable ni en un mensaje: no hay
contraseña inicial en el repositorio, en las migraciones ni en `.env.production`. Usa
una larga y única.

Esa cuenta es **MASTER** (`is_superuser`): administra la plataforma y es la única que
ve **Configuración › Integraciones**. No pertenece a ninguna empresa y no le hace falta:
entra en `https://<dominio>/auth`, abre el panel, **elige la empresa** y puede
configurarla entera. Lo que no es, sin pertenecer a ella: no aparece en **Personal**, no
puede figurar como vendedor de una venta de caja y no tiene comisión.

En este orden:

1. **Correo**, en Configuración › Integraciones: guardar, «Probar conexión» —con un
   mensaje de prueba a tu propia dirección— y activar. Sin él las invitaciones no salen.
2. **Pasarela**: elige el producto de Izipay que tengas, escribe sus claves de TEST y
   pruébalas ahí mismo.
3. **La empresa**: razón social, RUC, dirección, WhatsApp y la portada.
4. **Personal › Invitar**, con el rol, el área y las sucursales de cada persona. Quien
   recibe la invitación pone su propia contraseña; nadie escribe la de otro.

Para el trabajo diario, invítate a ti también con tu correo personal y un rol de la
empresa, y deja la cuenta MASTER para configurar: ve los secretos de las integraciones.

### 4.5 Comprobaciones

```sh
curl -I http://<dominio>/                     # 308 hacia https
curl -s -o /dev/null -w "%{http_code}\n" https://<dominio>/                       # 200
curl -s -o /dev/null -w "%{http_code}\n" https://<dominio>/api/categories         # 200
curl -s -o /dev/null -w "%{http_code}\n" https://<dominio>/api/dev/demo-accounts  # 404
# Las imágenes subidas desde el panel se sirven por el optimizador de Next, que
# convierte con `sharp` (dependencia opcional: si no se instaló, sale 500).
docker compose -f docker-compose.prod.yml exec frontend node -e "require('sharp')"   # sin error
curl -s -o /dev/null -w "%{http_code} %{content_type}\n" -H 'Accept: image/webp' \
  "https://<dominio>/_next/image?url=%2Fapi%2Fstorefront%2Fimages%2F<id>&w=640&q=75"  # 200 image/webp
```

`<id>` es el de cualquier imagen colocada en la portada (`hero_image_url` en
`/api/storefront/config`). El ensayo (`deploy/rehearsal_smoke.mjs`) hace la misma
petición y la omite, avisando, si la tienda no tiene ninguna.

Y en el navegador: iniciar sesión y abrir el panel. El catálogo está vacío hasta que
cargues el real (sección 5); añadir un producto al carrito se comprueba después.

## 5. Datos iniciales

Una base nueva nace de `migrate`. Esto es lo que trae, medido en el ensayo (paso 3b,
«PRODUCTION FRESH DATABASE CHECK»):

| Qué | Cuánto | De dónde |
|---|---|---|
| Usuarios, membresías, invitaciones | 0 | — |
| Clientes, equipos, órdenes de servicio | 0 | — |
| Pedidos, pagos, carritos, reseñas | 0 | — |
| Movimientos de stock, documentos fiscales | 0 | — |
| Integraciones configuradas, contextos y conversiones de medición | 0 | — |
| Roles, áreas, estados de reparación, series internas, lista de control de calidad | 5 · 7 · 12 · 2 · 1 | migraciones; son estructura, se quedan |
| La empresa piloto, su sucursal y su configuración | 1 · 1 · 1 | migraciones `0015` y `0028` |
| Portada: texto, 5 preguntas frecuentes, 8 servicios y la campaña «iPhone 18 Pro Max» | publicada | migraciones `0075` y `0078` |
| **Tres productos de ejemplo, con 10, 15 y 20 unidades** | 3 | migración `0002`: **no son reales** |

**Los tres productos de ejemplo se retiran antes de cargar nada.** Los escribió la
primera migración cuando la tienda era un prototipo; publicada tal cual, la tienda
ofrecería 45 unidades que no existen, sin una sola línea de Kardex. Para eso está el
paso de la sección 4.3:

```sh
$C run --rm backend python manage.py bootstrap_pilot_store           # dice qué haría
$C run --rm backend python manage.py bootstrap_pilot_store --apply   # lo hace
```

- Retira los productos de ejemplo sólo si están los tres, cada uno **exactamente** como
  lo dejó la migración, nada los referencia y la base no se ha usado.
- Deja a la tienda piloto con sus categorías aprobadas, en este orden: iPhone, Mac,
  iPad, Apple Watch, Accesorios. Las que existen no se tocan.
- **Se niega y no cambia nada** si quedan uno o dos de los tres productos, si alguien
  editó uno, movió su stock o lo metió en un carrito, o si ya hay clientes, pedidos o
  movimientos. Dice qué encontró, y eso se revisa a mano.
- **No toca una tienda que ya funciona.** Hecho una vez, no tiene nada que hacer. Si
  después la tienda quita una categoría, el comando no la repone: se niega.
- **Sólo se ejecuta con `DEBUG=0`.** Con `DEBUG` activo se niega, también sin `--apply`:
  no es un comando para una base de desarrollo.
- No crea ningún usuario.
- Es de la tienda piloto y de nadie más. Una empresa nueva no hereda sus categorías,
  su campaña ni ningún producto.

Después: `Product=0 | BranchStock=0 | StockMovement=0`.

Lo que hay que cargar, con la cuenta MASTER o con quien tenga el rol:

- **Catálogo y existencias reales.** Desde el panel, producto a producto o con la carga
  masiva ([imagenes-y-evidencias.md](imagenes-y-evidencias.md)). Cada unidad entra con
  su movimiento en el Kardex.
- **Fotos de producto.** Se suben desde el panel.
- **Usuarios.** Ninguno viene de desarrollo: las cuentas de demostración tienen la
  contraseña publicada en el repositorio y no existen en producción.
- **Pedidos.** Ninguno. Los de desarrollo son pruebas.

El orden completo de un primer arranque:

1. PostgreSQL vacío.
2. `migrate --noinput`.
3. `bootstrap_pilot_store --apply`.
4. `check --deploy` y levantar la aplicación.
5. `createsuperuser`: el MASTER (sección 4.4).
6. Entrar, configurar el correo, la pasarela y la empresa.
7. Invitar al personal y darle rol, área y sucursales.
8. Cargar el catálogo y las existencias reales.
9. Recorrer la sección 11.
10. Abrir el tráfico, por orden del propietario.

## 6. Copias de seguridad

### 6.1 Copia en el servidor

```sh
sh deploy/backup.sh
```

Deja en `backups/` un volcado completo de PostgreSQL y un archivo con todo el
almacén —fotos de producto, imágenes de la tienda, logotipos y evidencias del
servicio técnico; el archivo se llama `evidence-…` por el volumen—, y borra las
copias con más de 14 días.

| Qué | ¿Va en la copia? |
|---|---|
| Base de datos (productos, stock, equipos con serie, ventas, clientes, reparaciones, usuarios, configuración de cada empresa) | Sí, `db-….sql.gz` |
| Fotos de producto, imágenes de la tienda, logotipos, evidencias | Sí, `evidence-….tar.gz` |
| `deploy/.env.production` (claves y contraseñas) | **No.** Se guarda aparte (§4.2) |
| Certificados de Caddy | No. Caddy los vuelve a pedir |
| El código | No. Está en el repositorio |

Cada parte se escribe con otro nombre y sólo se renombra si quedó entera y se
puede leer: un archivo `db-…` o `evidence-…` en la carpeta es siempre una copia
completa. Si una parte falla, el guion termina con error y no toca
`backups/LAST_OK`, que guarda la hora de la última copia completa.

### 6.1.0 Las tareas programadas, de una vez

`deploy/crontab.example` trae las líneas de esta sección —copia, sesiones,
imágenes sin uso, avisos de WhatsApp, conversiones de compra, pagos sin
notificación, apartados web vencidos (DC2), ofertas de proveedor vencidas (DC3) y
comprobación de estado—. Para instalarlas
en el `crontab` del usuario que administra el servidor:

```sh
sed "s|/ruta/al/repositorio|$(pwd)|g" deploy/crontab.example | crontab -
```

Ese comando reemplaza el `crontab` de ese usuario. Las subsecciones siguientes
explican cada línea.

La copia, cada noche:

```
15 3 * * * cd /ruta/al/repositorio && sh deploy/backup.sh >> backups/backup.log 2>&1
```

### 6.1.1 Limpieza de sesiones caducadas

Cada inicio y cada renovación de sesión deja una fila en la base. Las caducadas
no se borran solas. Una vez al día, en el mismo `crontab`, después de la copia:

```
45 3 * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py flushexpiredtokens >> backups/flushexpiredtokens.log 2>&1
```

Lo ejecuta el contenedor `backend`, que ya está encendido; no hace falta otro
servicio. Para comprobarlo:

```sh
tail backups/flushexpiredtokens.log        # sin errores
$C exec backend python manage.py shell -c "from rest_framework_simplejwt.token_blacklist.models import OutstandingToken as T; from django.utils import timezone as z; print(T.objects.filter(expires_at__lt=z.now()).count())"
```

El segundo comando debe imprimir `0` justo después de la limpieza.

### 6.1.2 Limpieza de imágenes sin uso

Al reemplazar una imagen de la tienda, la anterior se borra sola si nadie más la
usa. Lo que queda son las subidas que nunca se guardaron (se cerró el formulario
sin guardar). Una vez al día:

```
55 3 * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py cleanup_storefront_images >> backups/cleanup_storefront_images.log 2>&1
```

Sólo borra imágenes con cero referencias en toda la plataforma y con más de 24
horas (`--older-than-hours`). `--dry-run` las lista sin borrar. Cada borrado
queda en el registro de auditoría de su empresa.

Esta misma limpieza retira las imágenes de una **carga masiva de productos** que
se previsualizó y no se aplicó: por eso entre previsualizar y aplicar hay, como
mucho, esas 24 horas. Sin la tarea programada esas imágenes no se borran nunca.
Las evidencias del servicio técnico no pasan por aquí: no se limpian.

Los límites de imágenes (por archivo, por producto, por carga masiva) y lo que
hay que comprobar antes de publicar una versión con imágenes están en
[imagenes-y-evidencias.md](imagenes-y-evidencias.md) §5.

### 6.1.3 Avisos por WhatsApp pendientes

El primer intento de un aviso por WhatsApp ocurre al confirmarse la operación que lo
causa. Lo que no salió entonces —un fallo que admite reintento, o un proceso
interrumpido— lo envía esta tarea. Una vez por minuto:

```
* * * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py send_pending_notifications >> backups/send_pending_notifications.log 2>&1
```

Es seguro ejecutarla dos veces a la vez y nunca envía un mensaje dos veces. Con
`WHATSAPP_PROVIDER=disabled` (el valor del archivo de ejemplo) no hay nada que
enviar y la tarea no hace falta. Cómo se enlazan las credenciales de cada empresa
y qué registra en Meta: [seguimiento-whatsapp-equipos.md](seguimiento-whatsapp-equipos.md) §4.1.

### 6.1.3b Conversiones de compra pendientes

Si un usuario MASTER activó Google Analytics, Meta o TikTok con envío desde el
servidor ([analytics-marketing.md](analytics-marketing.md)), cada compra confirmada
se envía a esos proveedores nada más confirmarse el pago. Lo que no aceptaron
entonces —estaban caídos, o el proceso se interrumpió— lo reenvía esta tarea, cada
cinco minutos:

```
*/5 * * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py send_pending_conversions >> backups/send_pending_conversions.log 2>&1
```

Es seguro ejecutarla dos veces a la vez y nunca cuenta una venta dos veces: cada
reintento lleva el mismo identificador. Sin ninguna de esas integraciones activa
no hay nada que enviar. Un fallo aquí no afecta a ningún pedido.

### 6.1.3c Pagos sin notificación

Con «Mi Cuenta Web» activo, esta tarea pregunta a la pasarela por los pagos que siguen
esperando su notificación y paga los que estén cobrados
([pagos-equipos-documentos.md](pagos-equipos-documentos.md) §1.5). Cada cinco minutos,
no más seguido:

```
*/5 * * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py reconcile_payments >> backups/reconcile_payments.log 2>&1
```

**Claves de TEST y `PAYMENTS_PUBLIC_TEST`.** Con claves de TEST —en la consola o en el
archivo de variables— sólo un MASTER puede pagar. `PAYMENTS_PUBLIC_TEST=1` abre los pagos
de TEST a cualquiera: es para instalaciones de prueba y **no va en
`deploy/.env.production`**. `deploy/preflight.py` lo marca como ATENCIÓN con cualquier
valor que no sea vacío, `0`, `false`, `no` u `off` (la aplicación da por encendido
cualquier número distinto de cero), y la comprobación de estado (`ops_status`) da
ATENCIÓN mientras esté encendido en un servidor que no es de desarrollo. El preflight
dice de las claves de TEST del archivo que «no son para una tienda publicada»
(la tienda arranca; faltan las de PRODUCCIÓN) y rechaza una `MICUENTAWEB_API_URL` que no
sea la oficial, igual que la aplicación.

Es seguro ejecutarla dos veces a la vez: un pedido se paga una sola vez. Con el otro
producto de Izipay, o sin pagos esperando, no hace nada. Lo que imprime es una cuenta:
ni claves ni datos de compradores.

### 6.1.3d Borradores de recepción vencidos

«Recibir mercadería» guarda solo, en el servidor, lo que se va escribiendo (INV-DRAFT-01):
una recarga ya no pierde los equipos escaneados. Cada borrador es de una persona en una
empresa, contiene series e IMEI y vence `RECEIPT_DRAFT_TTL_SECONDS` después de su último
guardado (86400 = 24 h por defecto; se cambia en `deploy/.env.production`). La pantalla
nunca recupera uno vencido (se borra al leerlo), y confirmar la recepción o pulsar
«Descartar» lo borra. Esta tarea barre los que nadie volvió a abrir. Una vez por hora:

```
37 * * * * cd /ruta/al/repositorio && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py purge_receipt_drafts >> backups/purge_receipt_drafts.log 2>&1
```

Es idempotente y sólo imprime cuántos borró. No toca stock, equipos, Kardex ni etiquetas.

### 6.1.3e Cotizaciones vencidas

Una cotización aprobada, enviada o aceptada cuyo último día de vigencia ya pasó (hora de Lima) se **ve** «Vencida»
y no se puede enviar, responder ni convertir aunque esta tarea no corra. La tarea sólo deja ese estado guardado
(para los reportes y el filtro por estado), con una línea de auditoría `sales_quote_expired` por cotización. Una
vez por hora:

```
41 * * * * cd /ruta/al/repositorio && mkdir -p backups && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py expire_sales_quotes >> backups/expire_sales_quotes.log 2>&1
```

- Imprime una sola línea por pasada: `Cotizaciones vencidas: <n>`. Si falla termina con error y lo último del
  registro es el error; lo que ya marcó queda marcado (cada cotización es su propia transacción) y la pasada
  siguiente termina el resto.
- Es idempotente: una segunda pasada, o dos a la vez, no marca nada dos veces ni repite la auditoría. Nunca toca
  borradores, rechazadas, convertidas ni reemplazadas, y **no borra nada**.
- `--dry-run` sólo cuenta las que marcaría (`Cotizaciones por vencer: <n> …`); `--company <slug>`, sólo esa empresa.
- `sh deploy/healthcheck.sh` la vigila **sólo cuando existe `backups/expire_sales_quotes.log`**: avisa si no hubo
  pasada en 2 horas (`QUOTES_MAX_AGE_MINUTES`) o si la última no terminó con la línea de resumen.
- **Un despliegue cerca del minuto :41.** Si un despliegue (o un `up -d`) recrea `backend` justo cuando toca la
  pasada, esa hora el registro termina con algo como `service "backend" is not running` y el healthcheck dice
  `ATENCIÓN cotizaciones vencidas: la última pasada falló` hasta el siguiente :41 (hasta 4 correos, y el postcheck
  del despliegue sale con `healthcheck_rc=1`). No es un fallo de la tarea. Al terminar el despliegue, lanza una
  pasada con la misma redirección; añade una línea de resumen y el aviso desaparece:
  ```sh
  $C exec -T backend python manage.py expire_sales_quotes >> backups/expire_sales_quotes.log 2>&1
  ```
  Los kits de despliegue muestran `healthcheck.sh | tail -N`, que puede dejar fuera ese aviso: busca las líneas
  `ATENCIÓN` con `grep '^ATENCIÓN'`.
- El registro crece una línea por hora (unos 250 KB al año): como los demás registros de tareas en `backups/`,
  no necesita rotación.
- Una cotización marcada «Vencida» no vuelve atrás: se renueva con «Revisar» (escribe la revisión siguiente con
  vigencia nueva y deja la vencida como constancia).

### 6.1.3f Cotizaciones de recepción vencidas (TRADE-IN VALUATION PRO, al desplegar `0198`)

Una cotización de recepción **emitida** vence en un **instante exacto**: la emisión más las horas de la empresa, 96 por
omisión. Desde ese momento la API ya la muestra «Vencida» y no deja responderla, aunque esta tarea no corra. La tarea
sólo guarda ese estado, con una línea de auditoría `trade_in_quote_expired` por cotización. **La línea de crontab se
añade con el GO del despliegue que lleve `0198`**: en `deploy/` no cambia nada; es una línea más del crontab del
servidor, una vez por hora:

```
43 * * * * cd /ruta/al/repositorio && mkdir -p backups && docker compose -f docker-compose.prod.yml --env-file deploy/.env.production exec -T backend python manage.py expire_trade_in_quotes >> backups/expire_trade_in_quotes.log 2>&1
```

- Una línea por pasada: `Cotizaciones de recepción vencidas: <n>`. Es idempotente: dos pasadas a la vez no marcan nada
  dos veces. Cada cotización es su propia transacción.
- `--dry-run` sólo cuenta; `--company <slug>` limita a una empresa.
- `deploy/healthcheck.sh` todavía **no** vigila este registro. Si se quiere vigilar, va en un cambio propio de
  `deploy/` con su GO.
- Una vencida no vuelve atrás: se renueva con «Revisar».

### 6.1.3g Tickets de cotización de recepción (TRADE-IN VALUATION PRO, al desplegar `0199`)

`0199_trade_in_quote_print` es aditiva: `PrintJob.trade_in_quote` (nula, `db_default` NULL), el tipo
`trade_in_quote_ticket` y la regla de destino reescrita como `print_job_target_matches_kind_v3` (toda fila que escribe
la versión anterior la cumple). No añade líneas al `crontab`.

*Volver atrás desde 0199* — **antes** de cambiar los contenedores, y otra vez justo antes de `$C up -d`:

```sh
$C exec -T backend python manage.py cancel_trade_in_quote_print_jobs           # cuenta
$C exec -T backend python manage.py cancel_trade_in_quote_print_jobs --apply   # cancela
```

- Sólo toca tickets de cotización de recepción **sin terminar o fallidos** (pendientes, imprimiéndose o fallidos: un
  fallido se podría reintentar desde la pantalla anterior). Deja una línea de auditoría por empresa. Es idempotente.
- Si aun así queda alguno, la cola de la versión anterior lo cancela sola (no tiene pedido) y sigue con los demás.
- La migración **se deja aplicada**. Deshacerla exige que no quede ningún ticket de recepción, ni siquiera cancelado:
  la guarda `refuse_reverse_with_trade_in_tickets` lo detiene y dice qué fila borrar.

### 6.1.3h Envío incierto de comprobantes (SUNAT G5, al desplegar `0200`)

`0200_fiscal_submission_unknown` sólo cambia el esquema:
- añade el estado `submission_unknown` (sólo opciones, sin SQL);
- añade dos columnas en `store_fiscalsubmissionattempt` (`discarded_cdr`, nula, y `discarded_cdr_sha256`, con
  `db_default ''`) y un CHECK de 256 KiB.

**No reescribe ninguna fila.** La versión anterior sigue atendiendo entre `migrate` y el cambio de contenedores, y no
sabe leer `submission_unknown`. No añade líneas al `crontab`.

*Después del cambio de contenedores* — marca de una vez los envíos inciertos que dejó la versión anterior:

```sh
$C exec -T backend python manage.py fiscal_submission_unknown --mark           # cuenta
$C exec -T backend python manage.py fiscal_submission_unknown --mark --apply   # marca
```

- Marca como `submission_unknown` cada comprobante sin veredicto cuyo último intento quedó incierto o abandonado.
- Es idempotente y vuelve a comprobar cada fila bajo su bloqueo. Sólo imprime cuentas.
- **Mientras no se corra**, una de esas filas antiguas sigue en `submission_error` y la vista contable la nombra
  «Error de envío: se reintenta el mismo documento». No se reenvía igualmente: el envío lee la duda del último
  intento, se niega y en ese momento la marca.

*Volver atrás sólo con el código* (lo normal) — la versión anterior no lee `submission_unknown`, y esta versión lo
escribe. En este orden:

1. Detén el backend de esta versión, para que no escriba ningún `submission_unknown` nuevo:
   `$C stop backend`.
2. Devuelve esas filas a `submission_error` con **la imagen de esta versión**, todavía compilada:
   ```sh
   $C run --rm --no-deps backend python manage.py fiscal_submission_unknown --unmark           # cuenta
   $C run --rm --no-deps backend python manage.py fiscal_submission_unknown --unmark --apply   # devuelve
   ```
   Equivale a esta sentencia, que sirve también si ya compilaste la imagen anterior (así la web pasa menos tiempo
   detenida):
   ```sh
   $C exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "UPDATE store_fiscaldocument SET status='"'"'submission_error'"'"' WHERE status='"'"'submission_unknown'"'"';"'
   ```
3. Arranca la versión anterior: `git checkout <commit anterior>`, `$C build` (si no lo hiciste ya) y `$C up -d`.
   La migración **se deja aplicada**: la versión anterior ignora las dos columnas.

No se pierde nada: la versión anterior (FISCAL-PROD-02, ya en producción) lee la duda de ese mismo último intento.

**Si te saltas el paso 2** (medido en la revisión de #467) y queda algún `submission_unknown` con la versión anterior:
- su contabilidad (`DOCUMENT_STATUS[...]` sin respaldo) responde **HTTP 500** en las vistas contables que lo
  incluyen;
- su `fiscal_preflight` no lo ve, y la cola dice que no hay nada pendiente cuando sí lo hay;
- **no hay emisión duplicada**: lee la duda del último intento y no lo transmite otra vez.

Se arregla en cuanto corres la sentencia del paso 2.

*Deshacer también el esquema* — después de detener el backend nuevo (paso 1), con los tiempos máximos que pide la
migración:

```sh
$C run --rm --no-deps -e PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s' backend python manage.py migrate store 0199_trade_in_quote_print
```

- El reverso hace lo mismo que el paso 2.
- Antes se niega mientras haya un CDR descartado guardado, sus bytes **o sólo su huella**, porque se borrarían las
  columnas.
- Como todo nodo desde `0189`, pasa primero las guardas de tickets de cotización.

*Un 1033 genuino no tiene salida todavía.* SUNAT responde 1033 («El comprobante fue registrado previamente con otros
datos») cuando ya guarda **ese número con otro contenido**, por ejemplo un correlativo reusado tras una restauración o
una migración. Entonces:
- el comprobante queda en `submission_unknown` y ninguna consulta aplica un veredicto, salvo que el CDR traiga el
  hash de nuestra firma (`DocumentHash`). **No está verificado** que los CDR de `getStatusCdr` de SUNAT lo traigan:
  hace falta un CDR real de BETA o de producción;
- la venta queda **bloqueada**: «Emitir» reutiliza ese comprobante, porque sólo un rechazo libera la venta;
- el preflight de producción queda en **NO-GO** («cola»).

No existe, a propósito, ningún reenvío automático ni manual: es regla del propietario. No se toca la base.
Desde la migración `0202_fiscal_administrative_review` (`docs/adr-fiscal-1033-review.md`) el contador lo verifica
en el portal de SUNAT y el MASTER **registra la revisión administrativa** en el panel del comprobante, con el
identificador escrito como confirmación y, si hay, la captura o el PDF. Esa revisión **no** acepta ni rechaza, no
cambia el estado, no reenvía y no libera el número: el preflight sigue en NO-GO y sólo muestra «revisado
administrativamente». Sustituir el comprobante por otro con número nuevo **no** está implementado (decisión
pendiente del propietario). Anota el comprobante y avisa al propietario.

### 6.1.4 Saber que algo va mal

```sh
sh deploy/healthcheck.sh
```

Una línea por comprobación: `OK`, `NOTA` (conviene saberlo; es un día normal) o
`ATENCIÓN`. Termina con error sólo si alguna dice `ATENCIÓN`. No cambia nada:
sólo mira.

| Qué puede ir mal | Cómo se detecta |
|---|---|
| Un contenedor caído o que no pasa su comprobación | `docker compose ps`, los cuatro servicios |
| La tienda o la API no responden | Se piden `https://<dominio>/` y `/api/categories`: ambas deben dar 200. Única excepción (P2 · F5a): con el diseño V4 elegido en el panel, `/` da 307 hacia `/v4`; se acepta sólo esa redirección, se sigue una vez y `/v4` debe dar 200 |
| La base de datos no responde | `pg_isready` |
| Una actualización se quedó a medias | Migraciones sin aplicar |
| Una notificación de pago que no coincidía con el pedido | Intentos de pago con fallo de integridad, últimas 24 h |
| La pasarela cobró dos veces el mismo pedido | Intentos «Cobro duplicado», últimas 24 h: hay que devolverlo desde el panel de la pasarela |
| La pasarela tiene algo que la tienda no puede decidir | Intentos con una respuesta sin decidir (dos cobros, un reembolso o un importe parcial bajo una referencia), últimas 24 h |
| La pasarela contestó algo que no se pudo leer | Intentos con una respuesta que habla de otra tienda o no tiene la forma esperada, últimas 24 h |
| Quedan cobros abiertos con otra tienda u otro entorno | Intentos abiertos con una configuración que ya no es la que cobra: no se consultan; hay que mirarlos en aquella cuenta |
| Los pagos están en pausa | **Nota**: un MASTER pausó los pagos nuevos; la tienda no abre ninguno hasta que los reanude |
| Un cliente pagó y la tienda no se enteró | **Nota, no alarma**: cuántos pagos siguen sin respuesta de la pasarela. Lo habitual es un comprador que no terminó. Con «Mi Cuenta Web», `reconcile_payments` se lo pregunta a la pasarela cada cinco minutos (§6.1.3c) |
| WhatsApp dejó de funcionar | Tres o más mensajes sin entregar en 24 h y ninguno entregado. Uno suelto es una nota: suele ser un número sin WhatsApp |
| Nadie está enviando los avisos | Mensajes sin enviar desde hace más de 15 minutos |
| La tienda no puede enviar correo, o no puede cobrar | Sin correo activo (ni en el panel ni en el entorno); sin pasarela activa o sin sus credenciales completas |
| Las conversiones de compra no salen | Tres o más sin enviar en 24 h y ninguna enviada, o alguna esperando más de 30 minutos. Una suelta es una nota |
| Lo configurado en el panel no se puede leer | Falta la clave raíz, o no es la que cifró lo guardado |
| Una integración activa dejó de pasar su prueba | El resultado de la última «Probar la configuración en uso» |
| Las copias dejaron de hacerse | `backups/LAST_OK` con más de 26 horas |
| Las cotizaciones dejaron de marcarse vencidas | Sólo si existe `backups/expire_sales_quotes.log` (desde que su línea está en el `crontab`): sin pasada en 2 horas, o la última no terminó con «Cotizaciones vencidas: <n>» |
| El disco se llena | Más del 90 % usado |

Las de la aplicación (migraciones, pagos, WhatsApp e integraciones) las informa ella
misma (`python manage.py ops_status`, sólo lectura, sin datos de clientes). De las
integraciones escribe además una línea con cuáles corren y desde dónde —`consola` o
`entorno`—, sin ningún servidor, usuario ni clave.

En el `crontab`, cada 15 minutos. No imprime nada si todo está bien; si algo
falla, imprime las líneas `ATENCIÓN`, y cron las envía al correo de `MAILTO` si
el servidor puede enviar correo. El registro completo queda en
`backups/healthcheck.log`.

Esto vigila desde dentro. **Si el servidor entero se cae, no avisa nadie**: para
eso hace falta un vigilante externo (cualquier servicio de «uptime») que pida
`https://<dominio>/api/categories` cada pocos minutos. Esa dirección consulta la
base de datos: si responde 200, Caddy, Django y PostgreSQL están arriba.

**Los registros no crecen sin límite.** Cada contenedor guarda como mucho 5
archivos de 10 MB (`docker compose logs`). El registro de acceso no guarda lo que
una dirección puede llevar: el enlace de seguimiento de una reparación, el token
de una invitación, un IMEI o un documento escritos en un buscador.

### 6.2 Copia externa

Una copia en el mismo servidor no protege si se pierde el servidor.
`deploy/offsite_backup.sh` saca cada noche la última copia, cifrada con `age` para
claves públicas post-cuánticas, a un bucket de otro proveedor. Después comprueba
lo subido. El bucket lleva un candado para que nadie borre las copias: ni siquiera
quien tenga las claves del servidor. El proveedor, la clave privada y la instalación
los decide el propietario: [copia-externa.md](copia-externa.md).

### 6.3 Respaldo de los datos locales

Antes de publicar, guarda lo que hay hoy en desarrollo:

```sh
sh deploy/backup-local-data.sh /ruta/al/repo/backend/db.sqlite3
```

Abre la base en sólo lectura y deja una copia íntegra (productos, usuarios,
pedidos, stock y movimientos), `stock.csv`, `products.csv` y un resumen que marca
qué cuentas son de demostración.

### 6.4 Restaurar

```sh
sh deploy/restore.sh backups/db-AAAAMMDD-HHMMSS.sql.gz backups/evidence-AAAAMMDD-HHMMSS.tar.gz
```

Reemplaza la base actual por la de la copia. Comprueba que los dos archivos
existen y se pueden leer, pide escribir `RESTAURAR`, y antes de tocar nada guarda
una copia de lo que hay.

En un servidor nuevo: instalar Docker, clonar el repositorio, poner el
`deploy/.env.production` guardado (§4.2), seguir §4.3 hasta `$C up -d` —con la
base recién creada y sus migraciones— y entonces `sh deploy/restore.sh` con los
dos archivos. El ensayo lo hace tal cual en otro proyecto de Docker con los
volúmenes vacíos (§9, paso 19b). **Nunca se prueba una restauración sobre la
tienda en marcha**: se prueba en otro servidor, o en este equipo con el ensayo.

**Prueba la restauración una vez** antes de necesitarla: una copia que nunca se ha
restaurado no se sabe si sirve.

## 6.5 Impresoras de la tienda

El servidor no imprime: deja el ticket en una cola y un programa pequeño dentro de la
red de cada local —el agente— lo entrega a la térmica. El agente llama al servidor por
HTTPS; **no se abre ningún puerto del local**.

1. En el panel, **Administración › Impresoras**: da de alta la térmica con su dirección
   en la red del local (por ejemplo `192.168.1.50`, puerto 9100) y crea un agente para
   esa sucursal. Su token se muestra una sola vez.
2. En un equipo del local que quede encendido, copia `backend/print_agent/agent.py` y
   `config.example.json`, pon la dirección de la tienda y el token en `config.json` y
   ejecuta `python3 agent.py --config config.json`. Sólo necesita Python 3.9.
3. Desde ese momento cada venta confirmada de ese local sale sola por la impresora,
   también las cobradas desde un teléfono.

El detalle —garantías, límites y cómo dejarlo como servicio— está en
`backend/print_agent/README.md`. Un agente perdido se revoca en el panel.

## 7. Actualizar la web

```sh
C="docker compose -f docker-compose.prod.yml $(grep -qs '^CRM_SITE_HOST=.' deploy/.env.production && echo '-f deploy/compose.crm-ingress.yml') --env-file deploy/.env.production"   # con el CRM en el servidor, su override se añade solo

sh deploy/backup.sh                 # 1. copia antes de tocar nada
git pull                            # 2. código nuevo
$C build                            # 3. imágenes nuevas (la web sigue en línea)
$C run --rm backend python manage.py migrate --plan   # 4. qué migraciones hay
$C run --rm backend python manage.py migrate --noinput
$C up -d                            # 5. reemplaza los contenedores
$C ps
```

Si algo sale mal: `git checkout <commit anterior>`, `$C build`, `$C up -d`. Si
además una migración cambió datos, restaura la copia del paso 1.

**INVENTORY-UNIFIED-01 (migraciones `0122` y `0123`).** `0122` sólo añade una opción al
tipo de carga; `0123` añade `CompanySettings.publication_requires_image`, apagada y con
valor por defecto en la base (`ALTER TABLE … ADD COLUMN … boolean DEFAULT false NOT NULL`),
así que la versión anterior sigue guardando la configuración mientras `migrate` corre.
Ninguna cambia datos. Para volver atrás basta con los contenedores de la imagen anterior
(`git checkout <commit anterior>`, `$C build`, `$C up -d`): las migraciones **se dejan
aplicadas** —la versión anterior no lee esa columna— y no hace falta restaurar la copia.
Deshacer `0123` (`migrate store 0122`) borraría la columna y la elección de cada empresa.

**ORDER-CANCEL-01 (migración `0124`).** Crea la tabla `store_ordercancellation` (un
registro por pedido cancelado) y añade el tipo `order_cancel_return` a las opciones del
Kardex, que no genera SQL. No cambia datos. Para volver atrás: los contenedores de la imagen
anterior (`git checkout <commit anterior>`, `$C build`, `$C up -d`) y **la migración se deja
aplicada**: la versión anterior no lee esa tabla. Ojo: con la versión anterior, un pedido ya
cancelado se ve «Cancelado» pero su despacho vuelve a poder moverse y sus PDF dejan de
descargarse; sus movimientos `order_cancel_return` se siguen leyendo en el Kardex. Deshacer
`0124` (`migrate store 0123`) borraría los registros de cancelación.

**DEVICE-COMMERCE-01 · DC1 (`0126`–`0129`): quién puede ver costos.** `0126` sólo da
«Ver costos y márgenes» (`costs.view`) a un rol `Administrador` que nadie editó; una empresa
que personalizó ese rol se queda sin nadie que vea costos, y desde ahí sólo su gestor de
roles o un MASTER puede otorgarlo. **Después de `migrate`, corre**
`$C run --rm backend python manage.py costs_view_report` (sólo lectura, sólo cuentas: no
nombra empresas ni cambia nada). Si alguna cifra no es 0, otórgalo a mano donde
corresponda (Accesos › Roles de la empresa) tras confirmarlo con el propietario. `0129`
marca como «costo pendiente» el stock que ya había sin promedio
(`BranchStock.uncosted_quantity = quantity`): es el único dato que escribe.

**DEVICE-COMMERCE-01 · DC2 (`0130`–`0133`): equipos por unidad y apartados web.** Las
cuatro son aditivas (columnas nulas o con `db_default`, tablas nuevas vacías) y la versión
anterior sigue escribiendo mientras `migrate` corre. **Antes de publicar, mide cuánto
tardan contra el tamaño real de producción**: `0131` da a cada fila de `store_stockunit` su
`public_id` (`gen_random_uuid()`, volátil: PostgreSQL reescribe la tabla) y `0132` cambia
índices de `store_orderitem`; cuenta las filas (`SELECT count(*) FROM store_stockunit;` y
`… store_orderitem;`) y ensaya `migrate` sobre una copia restaurada si son muchas. Después
de `migrate`, añade al `crontab` la línea `release_expired_unit_holds` de
`deploy/crontab.example` (cada cinco minutos).

*Volver atrás desde DC2* — en este orden, **antes** de cambiar los contenedores:

1. Pausa los pagos en la consola de integraciones (sólo MASTER, «Pausar pagos nuevos»;
   ver PAY-PAUSE-ENV si se cobra sólo con variables del servidor): no se abre ningún
   formulario nuevo.
2. Pedidos web pendientes de pago con equipos elegidos: la versión anterior no sabe
   venderlos. Lístalos (simulación, no cambia nada) y luego cancélalos:
   ```sh
   $C exec -T backend python manage.py cancel_pending_unit_orders           # lista
   $C exec -T backend python manage.py cancel_pending_unit_orders --apply   # cancela
   ```
   Un formulario que ya estaba abierto todavía puede cobrarse: ese pago lo revisa una
   persona (devolución o venta a mano).
3. Todos los apartados web de vuelta al estante (la versión anterior no los vence: se
   quedarían apartados para siempre). Cada uno deja su línea de Kardex y su registro:
   ```sh
   $C exec -T backend python manage.py release_expired_unit_holds --all-web
   ```
4. **Quita del `crontab` la línea `release_expired_unit_holds`**: la versión anterior no
   tiene ese comando.
5. `git checkout <commit anterior>`, `$C build`, `$C up -d`. Las migraciones `0130`–`0133`
   **se dejan aplicadas**. Deshacer `0132` se niega si algún pedido tiene dos líneas de
   equipo de un mismo producto, en vez de perder una.

**DEVICE-COMMERCE-01 · DC3 (`0134`): proveedores y venta bajo pedido.** Aditiva: dos
tablas nuevas vacías (`store_supplier`, `store_supplieroffer` — con una oferta por proveedor,
variante y vigencia y un CHECK que exige cantidad confirmada para comprometer) y columnas con `db_default`
o nulas en `store_product` (`sale_mode` 'stock'), `store_orderitem` (origen, oferta, plazo,
estado de abastecimiento) y `store_cartitem` (`supply_origin` 'own'). No reescribe datos y
la versión anterior sigue escribiendo mientras corre. Ningún producto se vende bajo pedido
hasta que alguien le pone el modo «Stock o bajo pedido» y carga una oferta. Después de
`migrate`, añade al `crontab` la línea `expire_supplier_offers` de
`deploy/crontab.example` (cada hora; la tienda ya ignora las ofertas vencidas aunque no
corra).

*Volver atrás desde DC3* — en este orden, **antes** de cambiar los contenedores:

1. Pausa los pagos en la consola de integraciones (como para DC2).
2. Pedidos pendientes de pago con líneas bajo pedido: la versión anterior las vendería del
   estante. Lístalos y cancélalos:
   ```sh
   $C exec -T backend python manage.py cancel_pending_on_order_orders           # lista
   $C exec -T backend python manage.py cancel_pending_on_order_orders --apply   # cancela
   ```
   El mismo comando **también vacía las líneas de carrito tomadas bajo pedido** (la versión
   anterior las leería como de estante y las vendería sin stock): la simulación dice cuántas
   hay («Líneas de carrito bajo pedido: N») y `--apply` las borra («Quitadas: N»), con una
   fila de auditoría por empresa (`on_order_cart_lines_removed_before_rollback`).
3. Pedidos ya PAGADOS con líneas bajo pedido sin recibir (filtro «Abastecimiento» del panel
   de pedidos): la versión anterior los verá como faltante de stock. Recíbelos antes de
   volver atrás, o anótalos para resolverlos a mano (recepción de compra + salida, o
   reembolso). **No uses «Reprocesar salida» en la versión anterior** sobre ellos: los
   vendería del estante.
4. **Quita del `crontab` la línea `expire_supplier_offers`**.
5. `git checkout <commit anterior>`, `$C build`, `$C up -d`. La migración `0134` **se deja
   aplicada** (la versión anterior no lee sus columnas; sus `db_default` la cubren). Deshacerla
   borraría proveedores, ofertas y el origen de las líneas vendidas.

**DEVICE-COMMERCE-01 · decisiones del propietario (`0135`).** Aditiva: columnas de
`CompanySettings` (minutos de apartado 15/45/60, `web_on_order_over_stock` false) y de
`store_orderitem` (`supply_chosen_over_stock` false, `supply_choice_reason` ''), todas con
`db_default` igual al comportamiento anterior. **Se deja aplicada** al volver atrás.

*Volver atrás a una versión anterior a DC1 con `0126`–`0135` aplicadas, y regresar.* La
versión anterior no sabe de costos: escribe sus líneas de Kardex sin costo (`cost_source`
'', el `db_default`) y **cambia la cantidad del estante sin tocar `average_cost` ni
`uncosted_quantity`**. Al regresar, un estante podría contar como «de costo conocido»
unidades que entraron sin costo. Por eso:

1. Anota la hora (con zona) en que la versión anterior quedó en línea: es `--since`.
2. Al regresar a esta versión (después de `$C up -d`), mira qué estantes quedaron así
   (sólo lectura, no cambia nada):
   ```sh
   $C exec -T backend python manage.py uncosted_after_rollback --since 2026-10-20T14:00:00-05:00
   ```
3. Si lista estantes, márcalos:
   ```sh
   $C exec -T backend python manage.py uncosted_after_rollback --since 2026-10-20T14:00:00-05:00 --apply
   ```
   Bajo el bloqueo de cada estante, lo que entró sin costo desde `--since` pasa a «costo
   pendiente» (nunca más que el stock; como si cada salida se hubiera llevado unidades de
   costo conocido, así la parte conocida nunca se exagera), y el promedio se vacía si ya no
   queda nada de costo conocido. **No inventa ningún costo** y no recalcula el promedio.
   Marca esas líneas como `unknown`, así que repetirlo no cambia nada, y deja una fila de
   auditoría por estante (`uncosted_recomputed_after_rollback`). Los equipos (costo por
   unidad) sólo se listan: revisa su costo en Inventario › Equipos.
4. Si prefieres no escribir: el informe del paso 2 es la lista para revisar a mano (Kardex
   del producto en esa sucursal desde esa hora; registra una entrada con costo o deja el
   estante como está, sabiendo que su margen será sólo estimado).

**Fusión con #119/#121 (COMMERCE-ADMIN-UX-01), resuelto.** La devolución de un pedido
cancelado (`order_cancel_return`) se escribe con `order=`, así que vuelve al costo de su
salida; está probado (`test_order_cancel_dc`). No hace falta nada antes de desplegar.

**SALES-NOTE-CONTROL-01 (`0125`), fusión (`0136`) y reembolsos (`0137`).** Las tres son
aditivas y no escriben datos: `0125` añade columnas a `store_salesnote` (las de texto con
`db_default`) y la tabla `store_salesnoteremark`; `0136` es una fusión vacía de las dos ramas
de `0123`; `0137` añade a `store_ordercancellation` `was_paid` (`db_default` true),
`goods_returned` y `holds_released` (`db_default`), y crea `store_orderrefund` (vacía). La
versión `04640cf` sigue funcionando mientras migra. Orden en producción (desde `0135`):
`migrate` aplica `0124`, `0125`, `0136` y `0137`, con `lock_timeout` como siempre
(`0124` y `0137` sólo crean tablas o columnas con valor por defecto).

*Volver atrás* — contenedores de la imagen anterior y **las migraciones se dejan aplicadas**.
Con la versión anterior: los pedidos sin pagar y las ventas POS ya cancelados se ven
«Cancelado» (su stock y sus apartados ya se devolvieron); los reembolsos registrados no se
ven ni se pueden confirmar (siguen en la tabla); las comisiones anuladas siguen anuladas.
Antes de volver, apunta los reembolsos pendientes (Órdenes › Reembolso: pendiente) para
seguirlos a mano. Deshacer `0137` (`migrate store 0136`) borraría los reembolsos registrados.

**SALES-QUOTE-01 (`0189_sales_quote`, sobre `0188_variant_safe`): cotizaciones comerciales.** Aditiva: dos
tablas nuevas vacías (`store_salesquote`, `store_salesquoteitem`), `Order.source_quote` y `PrintJob.sales_quote`
(nulas, `db_default` NULL), una opción más en dos listas de valores y la regla de destino de los trabajos de
impresión reescrita como `print_job_target_matches_kind_v2` (toda fila que escribe la versión anterior la cumple).
Da las capacidades `sales.quotes.*` a los roles existentes. Después de `migrate`, añade al `crontab` la línea
`expire_sales_quotes` de `deploy/crontab.example` (cada hora).

*Volver atrás desde SALES-QUOTE-01* — en este orden, **antes** de cambiar los contenedores:

1. La cola de impresión de la versión anterior se detiene ante un ticket de cotización (no tiene pedido). Cuéntalos y
   cancélalos:
   ```sh
   $C exec -T backend python manage.py cancel_sales_quote_print_jobs           # cuenta
   $C exec -T backend python manage.py cancel_sales_quote_print_jobs --apply   # cancela
   ```
2. **Quita del `crontab` la línea `expire_sales_quotes`** y renombra `backups/expire_sales_quotes.log` (por
   ejemplo a `expire_sales_quotes.log.retirado-<fecha>`): mientras exista, `deploy/healthcheck.sh` espera una
   pasada cada hora.
3. `git checkout <commit anterior>` y `$C build`. **Justo antes de `$C up -d`, vuelve a ejecutar
   `cancel_sales_quote_print_jobs --apply`**: mientras compilabas, alguien pudo pedir otro ticket de cotización.
   Después, `$C up -d`. La migración **se deja aplicada**: la versión anterior no lee sus tablas ni sus columnas.
   Las ventas ya convertidas siguen siendo ventas normales.
4. Si la versión anterior ya está en marcha y aun así queda un ticket de cotización (ese código no tiene el
   comando), cancélalos directamente en la base; sólo toca tickets de cotización sin terminar:
   ```sh
   $C exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "UPDATE store_printjob SET status='"'"'cancelled'"'"' WHERE kind='"'"'sales_quote_ticket'"'"' AND status IN ('"'"'pending'"'"','"'"'printing'"'"');"'
   ```
   Es la misma sentencia que `UPDATE store_printjob SET status='cancelled' WHERE kind='sales_quote_ticket' AND
   status IN ('pending','printing');`, escrita para que el usuario y la base los lea el propio contenedor (como en
   `deploy/backup.sh`).
5. **Sólo si además hay que deshacer el esquema** (pierde datos: cotizaciones, parte de pago, archivo de variantes,
   márgenes, inspección y fotos confirmadas de seminuevos; ver el runbook de la release). La regla de impresión
   anterior a `0189` no admite tickets de cotización, ni siquiera cancelados. Por eso `0192`, `0191`, `0190` y
   `0189` **se niegan a volver atrás** mientras exista uno, antes de deshacer nada (ensayo R13). Así tampoco se
   pierde nada si una vuelta atrás se detuvo a medio camino. Bórralos primero y después revierte:
   ```sh
   $C exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DELETE FROM store_printjob WHERE kind='"'"'sales_quote_ticket'"'"';"'
   $C run --rm --no-deps backend python manage.py migrate store 0186_label_printing
   ```

**Si `migrate` se detiene con «REGISTER-RACE-01: N correo(s) tienen más de una cuenta»**
no ha cambiado nada: la regla de «un correo, una cuenta» no se puede crear mientras haya
duplicados, y la migración no fusiona ni borra. La web anterior sigue en línea. Lista
las cuentas con `$C run --rm backend python manage.py list_duplicate_emails` (sólo
lectura), decide con el propietario cuál se conserva en cada grupo y vuelve a migrar.

`docker compose down` conserva los datos. **`docker compose down -v` los borra**:
elimina el volumen de la base de datos y el de los archivos (evidencias e
imágenes de la tienda).

## 8. Seguridad

Ya resuelto por el código o por esta configuración:

- `DEBUG` vale `0` y no puede cambiarse desde el archivo de variables.
- Sin `SECRET_KEY` real, `ALLOWED_HOSTS` y `CORS_ALLOWED_ORIGINS`, Django se niega a
  arrancar.
- Los accesos de demostración responden 404 y la tarjeta de `/auth` no se pinta.
- Una imagen subida se recodifica a partir de sus píxeles: sólo PNG, JPEG o WebP,
  hasta 8 MB. Un SVG, un GIF o un HTML con extensión de imagen se rechazan, y el
  nombre original no llega al almacén.
- Las evidencias no se entregan sin sesión ni a quien no trabaja en la empresa,
  aunque compartan volumen con las imágenes públicas.
- Las páginas renuncian a cámara, micrófono y ubicación (`Permissions-Policy`).
- Las cookies de sesión son `Secure` y `HttpOnly`; las peticiones que modifican
  exigen CSRF y un origen del propio dominio.
- El admin de Django no existe en producción: con `DEBUG=0` el backend no registra
  esa ruta, y además Caddy sólo envía `/api/*` a Django. Lo que haga falta se hace
  desde el panel de la aplicación o con `$C exec backend python manage.py shell`
  en el servidor.
- Renovar la sesión tiene un límite de 30 por minuto y dirección, y cada intento
  de inicio de sesión queda en el registro (`$C logs backend | grep login_`), sin
  la contraseña.
- La tienda y el panel no se pueden incrustar en otro sitio, y las páginas que
  reciben un enlace de un solo uso no lo entregan a terceros.
- Los límites de peticiones se cuentan por la dirección real del cliente. Una
  cabecera `X-Forwarded-For` falsa no los evita.
- El enlace de seguimiento de una reparación no se puede adivinar, no revela el
  número de orden y muestra la serie y el IMEI enmascarados. La página no se
  indexa y no entrega su dirección a otros sitios.
- Ninguna credencial de WhatsApp vive en la base de datos ni sale por la API: se
  guarda el nombre de la variable, y sólo con el prefijo `WHATSAPP_`. El webhook
  sólo acepta llamadas firmadas.
- «Continuar con Google» se verifica en el servidor y abre la sesión de siempre; no
  se guarda ningún token de Google.

- Ninguna petición entra sin tope de tamaño (§1), y un cuerpo que no termina de
  llegar no ocupa a Django: Caddy lo lee antes.
- Los registros no guardan enlaces de seguimiento, tokens de invitación, el token
  de verificación de WhatsApp ni lo que se escribe en un buscador (IMEI,
  documento, teléfono), y no crecen sin límite.
- Una imagen de producción no lleva claves, certificados, copias ni la
  configuración real del agente de impresión aunque estén junto al código.

Pendiente, y conviene saberlo:

- **Un solo proceso de Django.** Los límites se cuentan en la memoria del proceso,
  así que el backend corre con un proceso y varios hilos. Suficiente para una
  tienda; crecer pide antes una caché compartida (THROTTLE-CACHE-01).
- **Facturación electrónica apagada** (`FISCAL_ENABLED=0`). Encenderla necesita
  certificado digital y credenciales SOL, y es una fase aparte.
- El uso único del intento de «Continuar con Google» y el bloqueo de intentos al
  vincular una orden se cuentan en la memoria del proceso, como los límites
  (THROTTLE-CACHE-01): valen con el proceso único de esta instalación.
- El inicio de sesión no exige token CSRF ni rechaza por origen (LOGIN-CSRF-01,
  baja). Las operaciones con sesión sí: un origen ajeno recibe 403.
- Un inicio de sesión fallido deja en el registro lo que se escribió como usuario
  (nunca la contraseña). Sirve para investigar un ataque; quien escriba su
  contraseña en la casilla del usuario la deja ahí.
- Si un cliente paga y la notificación de la pasarela no llega, con «Mi Cuenta Web» lo
  recoge `reconcile_payments` (§6.1.3c); con el otro producto de Izipay el pedido queda
  esperando. `deploy/healthcheck.sh` anota cuántos pagos siguen sin respuesta, sin dar
  la alarma: no se distingue de una compra abandonada. Si un cliente dice que pagó hace
  días: `reconcile_payments --reference <referencia del pago>`, o el panel de la pasarela.
- Un equipo con serie se vende diciendo cuál: en caja, con el lector o a mano; en un
  pedido web, al entregarlo (SERIAL-PICK-01,
  [seguimiento-whatsapp-equipos.md](seguimiento-whatsapp-equipos.md) §5). Un pedido web
  pagado **antes** de este cambio y aún sin entregar pedirá identificar su equipo, y sus
  documentos no nombrarán ninguno hasta entonces. Si un pedido se entregó en mano sin
  marcarlo «entregado», márcalo **antes** de desplegar, o habrá que identificar su equipo
  después. Conviene no cobrar en caja durante el `migrate`: una venta de la versión
  anterior que entre en esos segundos queda sin su equipo registrado.

## 9. Qué se ensayó

El ensayo es un guion y se puede repetir:

```sh
sh deploy/rehearsal.sh
```

Construye las dos imágenes sin caché, arranca PostgreSQL vacío, recorre la tienda
a través de Caddy como lo haría un cliente y lo desmonta todo. Usa un proyecto de
Docker, unos puertos y un dominio reservados (`bds-rehearsal`, 18080/18443,
`tienda.test`) y un certificado interno de Caddy. No sale a Internet, no envía
correo y no cobra. Termina con `ENSAYO: OK` o con el número de fallos.

Última pasada: 2026-10-06, sobre `4c291a6` (rama `chore/external-production-config-01`,
`master` `7829685` incorporado, árbol limpio). Resultado: `ENSAYO: OK` — 131 comprobaciones
del guion y 49 pasos de navegador, 0 fallos. Los commits posteriores sólo tocan
documentación.

El ensayo necesita la red para construir las imágenes y el equipo despierto de principio a
fin: con el portátil en reposo, una pasada falló porque `npm ci` se cortó a mitad.

La pasada anterior sobre `master` (`78ad79c`) dio `ENSAYO: 7 FALLO(S)`, los siete
por una sola comprobación del propio guion, que seguía pidiendo a la portada una
variante de hero que la V3 no tiene. La aplicación no fallaba en nada de lo demás.

| # | Comprobación | Resultado |
|---|---|---|
| 1 | Construcción sin caché | Dos imágenes. Sin `.env` ni base dentro; el backend corre sin root (uid 10001); el frontend no lleva ningún secreto en su entorno ni en los archivos que sirve; el backend no lleva claves ni copias |
| 2–3 | PostgreSQL 16 vacío y migraciones | 122 migraciones de `store` aplicadas, 0 pendientes; `makemigrations --check` sin cambios |
| 3b | **Base de producción nueva** («PRODUCTION FRESH DATABASE CHECK») | Tras `migrate`, sin semillas: 0 usuarios, 0 cuentas de demostración y 0 datos operativos (16 tablas medidas); una sola empresa, la piloto, con su sucursal y su campaña publicada. `bootstrap_pilot_store` informa sin escribir, retira los tres productos de ejemplo (`Product=0 \| BranchStock=0 \| StockMovement=0`), deja las cinco categorías aprobadas y no tiene nada que hacer la segunda vez |
| 4 | Arranque | Backend y frontend sanos; sólo Caddy publica puertos; un proceso de gunicorn; ningún error en el registro de arranque; tope de tamaño y rechazo por longitud anunciada en las ocho rutas de Caddy; tiempos de espera; los cuatro contenedores rotan su registro |
| 4b | Servidor de correo del ensayo | En la red interna, sin puertos publicados: guarda los mensajes y no reenvía nada |
| 5 | Ajustes efectivos | `DEBUG=False`; cookies `Secure` y `HttpOnly`; un proxy de confianza; sólo JSON; sin admin de Django; el correo sale por SMTP, no al registro; la tienda en hora de Lima con el contenedor y la base en UTC |
| 6 | Datos de demostración y primer administrador | `seed_demo_users` se niega; ninguna cuenta `dev_`; la ruta responde 404. Tras `createsuperuser`: un usuario, MASTER, sin membresía. El producto que el ensayo necesita lo crea él, con su movimiento de stock inicial |
| 7 | Rutas por Caddy | Tienda, ficha, carrito, checkout, panel y API: 200. `/admin/login/`, `/static/admin/…`, `/media/…` y `/private-media/…` no llegan a Django ni a un archivo. Host desconocido: sin respuesta |
| 8 | Cabeceras | HSTS una sola vez, `nosniff`, `X-Frame-Options: DENY`, política de contenido, `Permissions-Policy`; `no-referrer` en las páginas con token; no se anuncia el servidor |
| 9–10 | Carrito, cotización, CORS | Añadir y cotizar: 200. CORS sólo para el origen propio |
| 11 | **Imágenes de la tienda** | Cinco PNG sin fondo subidos (hero, categoría, servicio, ubicación, campaña): 200 para cualquiera, `image/png`, transparencia intacta, caché inmutable |
| 11 | **Evidencia privada, en el mismo volumen** | Sin sesión: 401. Con sesión de quien no trabaja en la empresa: no se entrega. Quien trabaja en ella: 200, sin caché pública |
| 11 | **Sin rutas de archivo** | Las claves reales del almacén (una imagen y una evidencia) pedidas por `/media/`, `/private-media/`, `/app/private-media/`, `/api/media/` y `/static/`: ninguna se sirve |
| 11 | Subidas rechazadas | SVG, SVG y HTML con extensión `.png`, GIF, PNG truncado y archivo de 9 MB: rechazados. Nombre con `../`: la dirección no lo conserva. Sin sesión: 401 |
| 11b | **Límites de tamaño** | 2 MiB anunciados al inicio de sesión o a una página, 300 MiB a una ruta cualquiera o a la carga masiva, 10 MiB a una imagen, 30 MiB a una evidencia y 200 KiB a la notificación de pago: 413 sin esperar el cuerpo. Un cuerpo real de 2 MiB: 413 con un mensaje que la pantalla entiende. Una imagen de 3 MiB y una evidencia de 10 MiB: aceptadas |
| 11b | **Cuerpos que no terminan de llegar** | Con nueve peticiones a medio enviar a una ruta cualquiera, a la notificación de pago o al webhook de WhatsApp, la API responde en menos de un segundo |
| 11b | **Notificación de pago** (claves generadas en el ensayo) | Sin firma, con firma inventada o con el importe cambiado tras firmar: 400. Bien firmada, de un pago que la tienda no abrió: no paga nada, y repetida responde igual. La del producto de Izipay que no está configurado: 404 |
| 11b | **Equipo con serie** | Registrar un equipo: stock +1 y tablero +1. Venderlo: queda «vendido», stock −1, tablero −1. Venderlo otra vez: «stock insuficiente». El mismo IMEI no entra dos veces. Por cantidad no se ajusta |
| 11b | **Documentos** | Nota de venta A4 y ticket de 80 mm: PDF con la serie y el IMEI del equipo vendido. Comprobante de pedido: PDF |
| 11b | **Seguimiento** | El enlace abre sin sesión, sin indexar y sin referente; IMEI enmascarado; alterado responde 404 |
| 11b | **WhatsApp apagado, Google sin configurar** | La orden se crea igual y no queda ningún mensaje enviado ni pendiente; la pantalla dice qué falta. Google se anuncia apagado, su entrada responde 404 y el acceso con usuario sigue |
| 11b | **Registros** | Tras todo lo anterior no contienen el enlace de seguimiento, ningún IMEI usado, la contraseña del administrador, la clave de la pasarela ni tokens de sesión |
| 11c | **Correo por SMTP** | Registrarse pide verificar el correo y sin verificar no se entra; el mensaje llega con el remitente configurado; su enlace verifica la cuenta y vale una sola vez; la contraseña se recupera por correo y se entra con la nueva; pedirlo para un correo que no existe responde igual y no envía nada |
| 11c | **Consola de integraciones** | Un MASTER ve las seis integraciones, con el correo y la pasarela «configurados mediante entorno»; una persona sin empresa y un visitante sin sesión no la ven ni escriben en ella (403 / 401). El MASTER configura **otro** servidor de correo, que ninguna variable nombra: guardado como borrador nada cambia; sin probarlo no se activa; probado y activado, **el siguiente registro sale por él, con su remitente, sin reiniciar nada**. Una contraseña equivocada no pasa la prueba y no sustituye a la sana. Apagado, no sale ningún correo por ninguno de los dos servidores. Revocado, el correo vuelve a ser el del entorno. Un correo sin cifrar hacia otro equipo no se copia a la consola. Ninguna contraseña aparece en una respuesta, en la auditoría ni en los registros |
| 11c | **Servidor de correo caído, que rechaza la contraseña, o que deja de responder** | La tienda contesta igual: al momento en los dos primeros casos y, en el tercero, tras esperar lo que dice `EMAIL_TIMEOUT`. Los tres fallos quedan anotados; el registro no contiene los enlaces de los correos, las contraseñas escritas ni la contraseña del correo |
| 12 | Navegador real | Portada, catálogo, ficha, carrito, checkout, servicios, nosotros, contacto y acceso a 390 y 1440 px: sin desbordes, sin imágenes rotas y sin errores de script. Las cinco imágenes de la tienda a 320, 390, 768 y 1440 px, en claro y en oscuro. Seguimiento de una reparación sin sesión. Sin botón de Google. Categorías con teclado. Sesión, panel y catorce pantallas del panel, entre ellas equipos, cargas masivas, impresoras y mensajería |
| 13 | CSRF | Con sesión, desde un origen ajeno o sin token: 403 |
| 14 | Tareas programadas | `flushexpiredtokens`, `send_pending_notifications` y `cleanup_storefront_images --dry-run` corren; la limpieza no toca nada colocado |
| 15 | Límites | Inicio de sesión: 429 desde el sexto intento aunque cambie `X-Forwarded-For`; Django ve la dirección real. Renovación: 429 desde la número 31. Otro cliente no hereda el límite |
| 16 | Apagar y encender | Los mismos datos y los mismos archivos; imágenes y evidencias responden igual |
| 17 | Reconstruir y recrear contenedores | Lo mismo |
| 16–17 | Lo que más importa conservar | Tras apagar, reconstruir y recrear: la foto de producto y el enlace de seguimiento siguen funcionando; equipos, equipos vendidos y notas de venta, los mismos |
| 18 | `deploy/backup.sh` | Volcado completo y archivo con fotos de producto, imágenes de la tienda y evidencias |
| 18b | `deploy/healthcheck.sh` | Todo sano: 0. Con el backend detenido: error, y nombra el contenedor y la API. Al encenderlo: 0 otra vez |
| 18b | Registro de Caddy con el backend caído | Anota el fallo (502) sin la dirección de la petición: no aparece el enlace de seguimiento pedido |
| 19 | **Prueba de recuperación**: daño y `deploy/restore.sh` | Se borran todos los archivos y se crea una cuenta nueva; tras restaurar, datos y archivos son los de la copia —equipos, ventas, notas y enlaces de seguimiento incluidos—, la foto de producto se sirve, el enlace abre y la cuenta posterior no existe |
| 19b | **Restauración en un servidor nuevo** | Otro proyecto de Docker, volúmenes vacíos y el mismo archivo de variables: pila recién creada y migrada, que empieza sin usuarios ni archivos; `restore.sh` con la copia; datos y archivos iguales a los de la copia, imágenes públicas y evidencias privadas como antes, la foto de producto se sirve y el enlace de seguimiento abre |
| 21 | Desmontaje | No queda ningún contenedor, volumen, imagen ni archivo de variables |

Observado y anotado: el inicio de sesión no rechaza por origen. Desde un origen
ajeno, con credenciales erróneas, responde 401 y no 403. Las operaciones con
sesión sí rechazan un origen ajeno (LOGIN-CSRF-01, baja).

`check --deploy` avisa de `SECURE_SSL_REDIRECT` (W008). Es deliberado: la
redirección a HTTPS la hace Caddy, que es quien termina TLS; hacerla también en
Django rompería la comprobación de salud interna.

No se puede ensayar en local: el certificado público de Let's Encrypt (necesita
el dominio real); que el proveedor de correo real acepte las credenciales y que
el mensaje llegue al buzón —el ensayo envía por SMTP a un servidor propio, sin
cifrar—; el cobro con Izipay —el ensayo comprueba la notificación con claves
propias, no la pasarela—; el envío por WhatsApp y el acceso con Google.

## 10. Lista de publicación

Qué falta para publicar, y de quién depende.

- **LISTO** (CODE READY): está en el código y pasó el ensayo.
- **FALTAN DATOS** (BLOCKED/CREDENTIALS, o `BLOCKED/OWNER-DATA` en `preflight.py`): sólo el
  propietario puede darlos.
- **FALTA INFRAESTRUCTURA** (BLOCKED/INFRA): hay que contratarla o configurarla fuera
  del código.
- **OPCIONAL** (OPTIONAL): la tienda publica sin ello.

| | Qué | Estado | Dónde |
|---|---|---|---|
| ☐ | Dominio | FALTA INFRAESTRUCTURA | §2, §4.1 |
| ☐ | DNS (`A` del dominio y de `www` al servidor) | FALTA INFRAESTRUCTURA | §4.1 |
| ☐ | TLS | LISTO: Caddy lo pide solo cuando el DNS responde | §4.1 |
| ☐ | Servidor (VPS, 4 GB de RAM, puertos 22, 80 y 443) | FALTA INFRAESTRUCTURA | §2, §4.1 |
| ☐ | PostgreSQL | LISTO: contenedor y volumen `pgdata` | §1 |
| ☐ | Volumen de archivos (fotos de producto, tienda, evidencias) | LISTO: sobrevive a reinicio, reconstrucción y restauración | §1, §9 |
| ☐ | Variables y secretos (`deploy/.env.production`) y su copia fuera del servidor | FALTAN DATOS | §4.2 |
| ☐ | SMTP | FALTAN DATOS: servidor, usuario y contraseña. Sin él el backend no arranca | §3 |
| ☐ | Migraciones | LISTO: paso explícito de cada despliegue; el estado avisa si quedan sin aplicar | §4.3, §7 |
| ☐ | Primer administrador | LISTO: `createsuperuser` | §4.4 |
| ☐ | Tareas programadas | LISTO: `deploy/crontab.example` | §6.1.0 |
| ☐ | Copias de seguridad | LISTO: `deploy/backup.sh`, con prueba de recuperación | §6.1, §9 |
| ☐ | Copia externa | FALTAN DATOS: el destino | §6.2 |
| ☐ | Comprobación de estado | LISTO: `deploy/healthcheck.sh` | §6.1.4 |
| ☐ | Vigilante externo y correo de avisos (`MAILTO`) | FALTA INFRAESTRUCTURA | §6.1.4 |
| ☐ | Registros | LISTO: rotan y no guardan tokens ni datos de búsqueda | §6.1.4 |
| ☐ | Izipay, validado en TEST | FALTAN DATOS: cuál de los dos productos y sus claves de TEST. Sin eso no hay prueba contra la pasarela real | `pagos-equipos-documentos.md` §1 |
| ☐ | Izipay, producción | FALTAN DATOS: claves de producción, después del pago de prueba | `pagos-equipos-documentos.md` §1.3 |
| ☐ | WhatsApp | OPCIONAL · FALTAN DATOS: número, plantillas aprobadas y credenciales. Apagado no rompe nada | `seguimiento-whatsapp-equipos.md` §4.1 |
| ☐ | «Continuar con Google» | OPCIONAL · FALTAN DATOS: ID de cliente OAuth. Sin él el botón no aparece | `seguimiento-whatsapp-equipos.md` §7 |
| ☐ | Facturación electrónica (SUNAT) | OPCIONAL · FALTAN DATOS: certificado y credenciales SOL. Va apagada (`FISCAL_ENABLED=0`); encenderla es una fase aparte | §8 |
| ☐ | Impresoras de tienda | OPCIONAL: se dan de alta en el panel y se instala el agente en el local | §6.5 |
| ☐ | Catálogo, existencias, fotos y precios reales | FALTAN DATOS: tras `bootstrap_pilot_store --apply` la tienda nace sin productos | §5 |
| ☐ | Volver atrás | LISTO: copia antes de actualizar, `git checkout` del commit anterior y, si una migración cambió datos, `restore.sh` | §7 |
| ☐ | Repetir `sh deploy/rehearsal.sh` sobre el commit que se publica | LISTO: es un comando | §9 |

Antes de cobrar de verdad: un pago completo en TEST con la tienda ya publicada, hecho
con la sesión de MASTER iniciada (sólo MASTER paga con claves de TEST). Es
la única forma de ver llegar una notificación real de la pasarela.

## 11. Antes de abrir la tienda: qué tiene que estar comprobado

Publicar es una decisión del propietario. Esto es lo que tiene que ser verdad
antes de tomarla, y cómo se comprueba cada cosa.

| Qué | Cómo se comprueba | Hoy |
|---|---|---|
| El código está verde | Suites completas y CI sobre el commit que se publica | Hecho |
| El ensayo está verde | `sh deploy/rehearsal.sh` sobre ese mismo commit: `ENSAYO: OK` | Hecho (§9) |
| El archivo de variables basta para arrancar | `python3 deploy/preflight.py`: ningún `ATENCIÓN`, y de `BLOCKED/OWNER-DATA` sólo lo que se escribe en el panel | `BLOCKED/OWNER-DATA` |
| Las integraciones están activas | `sh deploy/healthcheck.sh` en el servidor: la línea `integraciones` sin `ATENCIÓN`, con el correo y la pasarela activos | `BLOCKED/OWNER-DATA`: no hay servidor |
| El servidor está listo | §4.3 en el servidor: contenedores sanos, `check --deploy` con su único aviso | `BLOCKED/OWNER-DATA`: no hay servidor |
| El correo sale y llega | Integraciones › Correo SMTP: «Probar conexión» con un mensaje de prueba a tu dirección, y un registro de prueba en la tienda: los dos mensajes están en el buzón | `BLOCKED/OWNER-DATA`: no hay SMTP |
| Izipay cobra en TEST | Integraciones › Pagos: «Probar conexión» con las claves de TEST dice «Correcto»; y un pago completo en TEST con la tienda publicada: el pedido queda pagado por la notificación (`pagos-equipos-documentos.md` §1.4) | `BLOCKED/OWNER-DATA`: no se sabe qué producto ni hay claves de TEST |
| La copia se puede restaurar | `backup.sh` en el servidor y `restore.sh` en OTRO servidor o en este equipo | Hecho en el ensayo (§9, pasos 18–19b); falta el destino externo |
| Las tareas y la vigilancia están puestas | `crontab -l` muestra las seis líneas; `sh deploy/healthcheck.sh` termina bien; hay un vigilante externo | `BLOCKED/OWNER-DATA`: no hay servidor |
| No hay secretos fuera de su sitio | `deploy/.env.production` con `chmod 600`, copia —con su clave raíz— en un gestor de contraseñas y no junto a las copias de la base, nada en Git | Pendiente de crearlo |

**Listo para publicar** cuando todas las filas están hechas. WhatsApp, «Continuar
con Google» y SUNAT no cuentan: la tienda publica sin ellos y se encienden
después.

**No listo** mientras falte cualquiera de estas: Izipay sin validar en TEST si se
va a cobrar en línea, una copia cuya restauración no se ha probado, el correo
sin funcionar, el ensayo en rojo, un secreto expuesto o migraciones sin aplicar.

Lo que nunca se hace sin una orden expresa del propietario: apuntar el DNS
público al servidor, cobrar con claves de producción, enviar mensajes de
WhatsApp a clientes o emitir comprobantes a SUNAT.

### Los datos que faltan, exactamente

Los de arranque van en `deploy/.env.production` del servidor. Los de las
integraciones —correo, Izipay, Google, WhatsApp, SUNAT— los escribe el propietario
en **Panel › Configuración › Integraciones** con su cuenta MASTER; la columna
«Variable» dice además con qué nombre se pondrían en el archivo, que sigue valiendo
como respaldo. Los que no son secretos basta con decirlos.

| Dato | Se puede decir en claro | Variable de respaldo |
|---|---|---|
| Dominio | Sí | `SITE_DOMAIN` |
| Proveedor del servidor, su IP y el usuario SSH | Sí (la clave SSH, no) | — |
| Quién gestiona el DNS | Sí | — |
| Destino de la copia externa | Sí (sus credenciales, no) | — |
| SMTP: host, puerto y si es STARTTLS o TLS implícito | Sí | `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS` / `EMAIL_USE_SSL` |
| SMTP: usuario y contraseña | **No** | `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` |
| Dirección remitente y dirección que recibe los pedidos | Sí | `DEFAULT_FROM_EMAIL`, `ORDER_NOTIFICATION_EMAIL` |
| Izipay: cuál de los dos productos | Sí | `PAYMENT_PROVIDER` |
| Izipay «SDK web / Checkout», TEST: código de comercio y clave pública | Sí (son públicos) | `IZIPAY_MERCHANT_CODE`, `IZIPAY_PUBLIC_KEY` |
| Izipay «SDK web / Checkout», TEST: API key, clave hash y dirección del token | **No** (la dirección sí) | `IZIPAY_API_KEY`, `IZIPAY_HASH_KEY`, `IZIPAY_TOKEN_URL` |
| Izipay «Mi Cuenta Web», TEST: usuario y clave pública | Sí (son públicos) | `MICUENTAWEB_SHOP_ID`, `MICUENTAWEB_PUBLIC_KEY` |
| Izipay «Mi Cuenta Web», TEST: contraseña y clave HMAC-SHA-256 | **No** | `MICUENTAWEB_PASSWORD`, `MICUENTAWEB_HMAC_KEY` |
| Izipay, producción | **No**. Después del pago de prueba | las mismas |
| Google: ID de cliente OAuth (opcional) | Sí (es público) | `GOOGLE_OAUTH_CLIENT_ID` |
| WhatsApp: token, secreto de la aplicación y token de verificación (opcional) | **No** | `WHATSAPP_TOKEN_…`, `WHATSAPP_SECRET_…`, `WHATSAPP_VERIFY_…` |
| WhatsApp: Phone Number ID y nombres de las plantillas (opcional) | Sí | `configure_whatsapp` y el panel |
