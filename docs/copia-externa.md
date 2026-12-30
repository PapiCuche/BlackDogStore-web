# Copia externa cifrada (SEC-OPEN-02)

Cada noche, `deploy/backup.sh` guarda en el servidor la base de datos y los archivos
subidos. Si se pierde el servidor, se pierden también esas copias. La copia externa
saca cada noche una copia **cifrada** a un almacenamiento de otro proveedor.

## 1. Cómo funciona

- **Cifrado con `age`, con claves post-cuánticas** (`age1pq1…`). El servidor sólo
  tiene la clave **pública**: puede cifrar, pero no descifrar. Si alguien entra en el
  servidor, puede leer la base de ese día, pero no las copias de los días anteriores.
  Las claves clásicas de `age` (`age1…` sin `pq`) se rechazan, porque una copia dura
  años y esas claves podrían llegar a romperse.
- **La clave privada la guarda el propietario, fuera del servidor**, en dos sitios
  (ver §3). **Sin ella, ninguna copia se puede abrir. Nadie puede recuperarla.**
- **Subida con `rclone`** a un bucket compatible con S3. Después de subir cada
  archivo, el script lo vuelve a descargar y compara su sha256. Sólo entonces anota
  `backups/OFFSITE_LAST_OK`.
- **El script nunca borra nada en el bucket.** Dos reglas del propio bucket deciden
  cuánto tiempo se guarda cada copia:
  - un **candado** (retención): en R2, nadie puede borrar ni sobrescribir una
    copia durante 35 días, ni siquiera con las claves del servidor;
  - un **ciclo de vida**: el bucket borra solo las copias de más de 90 días.
- `deploy/healthcheck.sh` avisa si la última subida comprobada tiene más de 30 horas.

Cada noche se suben tres archivos a `<bucket>/prod-02/<fecha>/`:

- `db-<fecha>.sql.gz.age`: la base de datos;
- `evidence-<fecha>.tar.gz.age`: fotos, imágenes y evidencias;
- `manifest-<fecha>.txt`: sha256 y tamaño de cada archivo, antes y después de cifrar.

**Fuera de la copia queda `deploy/.env.production`.** Sin su `SECRET_KEY` y sus
claves de cifrado, una base restaurada no abre los secretos que guarda (SUNAT,
pagos, correo). Ese archivo va en el gestor de contraseñas del propietario, aparte.

## 2. Lo que hace el propietario en el proveedor (una vez)

Recomendado: **Cloudflare R2**. Es otro proveedor que Lightsail, así que perder la
cuenta de AWS no se lleva las copias. Incluye 10 GB gratis y no cobra por descargar.

1. **R2 › Create bucket.** Elige un nombre propio y la ubicación automática.
2. **Settings › Bucket lock rules › Add rule:** prefijo `prod-02/`, retención de
   **35 días**.
3. **Settings › Object lifecycle rules › Add rule:** prefijo `prod-02/`, borrar los
   objetos después de **90 días**. Tienen que ser más días que los del candado.
4. **R2 › Manage API tokens › Create API token:** permiso **Object Read & Write**,
   limitado a **ese bucket**. Copia el *Access Key ID* y el *Secret Access Key*: se
   muestran una sola vez. No los envíes por chat ni por correo: se escriben en el
   paso 5.
5. En Amazon S3 se hace lo mismo con *Object Lock* (modo *compliance*, 35 días), una
   regla de ciclo de vida y un usuario IAM que sólo pueda hacer `s3:PutObject`,
   `s3:GetObject` y `s3:ListBucket` en ese bucket. **Diferencia con R2:** S3 no
   rechaza una escritura sobre una copia existente. Guarda una versión nueva y
   conserva la anterior. Al restaurar en S3, usa la versión **más antigua** de cada
   archivo.

## 3. La clave de cifrado (en el equipo del propietario)

```sh
age-keygen -pq -o ~/blackdog-copia-externa.key   # crea la clave PRIVADA (archivo 600)
age-keygen -y ~/blackdog-copia-externa.key       # imprime la PÚBLICA: age1pq1…
```

- Guarda la **privada** (el archivo entero) en el gestor de contraseñas. Guarda una
  segunda copia fuera de línea: una memoria USB en un lugar seguro, o la clave
  impresa en papel.
- La **privada nunca va al servidor**, ni al repositorio, ni a un chat.
- Lo único que se entrega es la **pública** (`age1pq1…`). No es secreta.
- Opcional: una segunda clave para otra persona de confianza. Las dos públicas van al
  servidor, y cualquiera de las dos privadas abre las copias.

## 4. Instalación en el servidor (necesita un GO del propietario)

Desde la raíz del repositorio, con el usuario `deploy`:

```sh
sh deploy/offsite_install_tools.sh     # age y rclone en ~/.local/bin, versiones y sha256 fijados, sin sudo
sh deploy/offsite_configure.sh         # proveedor, bucket, claves del bucket (no se ven) y claves públicas
sh deploy/offsite_backup.sh            # primera subida: debe terminar con OFFSITE_DONE rc=0
```

Desde la consola SSH del navegador de Lightsail, que entra como `ubuntu`:
`sudo -u deploy -H sh deploy/offsite_configure.sh`.

`offsite_configure.sh` sube un archivo de prueba, lo vuelve a leer e intenta
borrarlo. El resultado correcto es que el bucket **rechace** el borrado. Si lo
permite, el script avisa: el candado del paso 2.2 falta.

Después se añade al `crontab` la línea preparada de `deploy/crontab.example`. Corre a
las 04:20, y otra vez a las 09:20 por si la primera falló. Si la copia ya subió,
no hace nada.

Archivos que crea en el servidor. Son sólo de `deploy` y git no los ve:

- `deploy/rclone.conf`
- `deploy/offsite.env`
- `deploy/offsite-recipients.txt`

## 5. Comprobar que se puede restaurar (cada mes)

En el equipo del propietario, con la clave privada:

1. Descarga la carpeta de una fecha desde el panel del bucket.
2. Ejecuta:

   ```sh
   sh deploy/offsite_verify.sh --identity ~/blackdog-copia-externa.key ~/Descargas/<fecha>
   ```

El script comprueba lo siguiente:

- el sha256 de cada archivo cifrado;
- que la clave los descifra;
- el sha256 de lo descifrado;
- que el volcado de la base termina completo;
- que el archivo de fotos y evidencias se lee entero.

Debe terminar con `OFFSITE_VERIFY_OK`. Lo descifrado se borra al terminar.

**¿Es la copia auténtica?** El servidor tiene las claves públicas y las del bucket.
Un intruso en el servidor podría subir una copia falsa con una fecha nueva, y esa
copia también se descifraría bien. `offsite_verify.sh` comprueba que una copia está
entera, no quién la hizo. Por eso, después de un incidente:

- restaura una copia de una fecha **anterior** al incidente;
- si puedes, compara el sha256 de su manifiesto (`shasum -a 256 manifest-<fecha>.txt`)
  con el `manifest_sha256=` que `offsite_backup.sh` escribió esa noche en
  `backups/offsite_backup.log`. Sirve una copia de ese registro guardada fuera del
  servidor.

Para una restauración real, añade `--keep <carpeta>`. Los dos archivos quedan
descifrados en esa carpeta, listos para `sh deploy/restore.sh` en el servidor nuevo.
Bórralos después: llevan datos de clientes.

## 6. Qué protege y qué no

**Protege:**

- la pérdida del disco, del servidor o de la cuenta de Lightsail;
- un intruso en el servidor que quiera borrar o leer las copias anteriores.

**No protege:**

- **La pérdida de la clave privada:** sin ella las copias no sirven. Por eso se
  guarda en dos sitios.
- **Los datos de entre copias:** una copia diaria pierde, como mucho, lo de un día.
- **Una copia falsa subida desde un servidor tomado:** se descifra bien. Restaura
  una fecha anterior al incidente (§5).
- **Una cuenta del proveedor tomada por otra persona,** después de que venza el
  candado. Por eso la cuenta del bucket necesita su propia contraseña y su propio
  segundo factor.
