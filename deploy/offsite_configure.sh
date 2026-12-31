#!/bin/sh
# Configura la copia externa (SEC-OPEN-02). Lo ejecuta el PROPIETARIO, una vez.
#
# EN EL SERVIDOR, desde la raíz del repositorio y con el usuario de las copias:
#   sudo -u deploy -H sh deploy/offsite_configure.sh       (desde la consola SSH de Lightsail)
#   sh deploy/offsite_configure.sh                         (si ya entraste como deploy)
#
# Pregunta, en este orden: el proveedor del bucket, su dirección, el nombre del
# bucket, la carpeta, las dos claves de acceso del bucket (la secreta no se ve
# al escribirla) y las claves PÚBLICAS de age (age1pq1…). Ver docs/copia-externa.md.
#
# Escribe, sólo legibles por su dueño y fuera de git:
#   deploy/rclone.conf               las claves de acceso del bucket
#   deploy/offsite-recipients.txt    las claves públicas
#   deploy/offsite.env               dónde se guardan las copias
# y prueba el bucket: sube un archivo pequeño, lo vuelve a leer e intenta
# borrarlo. Lo bueno es que el borrado lo RECHACE (el candado del bucket
# protege las copias); si lo permite, avisa.
#
# Las claves no se pasan a ningún comando como argumento (no aparecen en la lista
# de procesos) ni se imprimen.

umask 077
set -eu
PATH="${HOME:-/nonexistent}/.local/bin:$PATH"
RCLONE="${RCLONE:-rclone}"
RCONF=deploy/rclone.conf
RECIPIENTS=deploy/offsite-recipients.txt
CONF=deploy/offsite.env
NAME=bds-offsite

die() { printf '\nOFFSITE_CONFIGURE_FAIL %s\n' "$*"; exit 1; }
ask() { printf '%s' "$1" > /dev/tty; read -r REPLY < /dev/tty || REPLY=""; }
STTY_OLD=""
secret() {
  printf '%s' "$1" > /dev/tty
  STTY_OLD=$(stty -g < /dev/tty)
  stty -echo < /dev/tty
  read -r REPLY < /dev/tty || REPLY=""
  stty "$STTY_OLD" < /dev/tty
  STTY_OLD=""
  printf '\n' > /dev/tty
}
# Un Ctrl-C a mitad no deja la terminal sin eco ni un temporal con la clave del bucket.
TMPC=""; TMPR=""; TMPE=""; PROBE_DIR=""
cleanup() {
  [ -z "$STTY_OLD" ] || stty "$STTY_OLD" < /dev/tty 2>/dev/null || true
  rm -f ${TMPC:+"$TMPC"} ${TMPR:+"$TMPR"} ${TMPE:+"$TMPE"}
  [ -z "$PROBE_DIR" ] || rm -rf "$PROBE_DIR"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
plain() { case "$1" in *[!A-Za-z0-9._-]*|'') return 1 ;; esac; }

[ -f docker-compose.prod.yml ] || die "ejecútalo desde la raíz del repositorio (/srv/blackdogstore)"
$RCLONE version > /dev/null 2>&1 || die "falta rclone: sh deploy/offsite_install_tools.sh"
for f in "$RCONF" "$CONF"; do
  if [ -e "$f" ]; then
    ask "$f ya existe. ¿Reemplazarlo? Escribe SI: "
    [ "$REPLY" = "SI" ] || die "cancelado; no se cambió nada"
  fi
done

echo "Proveedor del bucket:"
echo "  1) Cloudflare R2 (recomendado)"
echo "  2) Amazon S3"
echo "  3) Otro compatible con S3"
ask "Elige 1, 2 o 3: "
case "$REPLY" in
  1) PROVIDER=Cloudflare
     ask "Account ID de Cloudflare (32 caracteres, en R2 › Overview): "
     printf '%s' "$REPLY" | grep -Eq '^[0-9a-f]{32}$' || die "el Account ID son 32 caracteres hexadecimales"
     ENDPOINT="https://$REPLY.r2.cloudflarestorage.com"; REGION=auto ;;
  2) PROVIDER=AWS
     ask "Región del bucket (por ejemplo sa-east-1): "
     plain "$REPLY" || die "región no válida"
     ENDPOINT=""; REGION=$REPLY ;;
  3) PROVIDER=Other
     ask "Dirección del servicio (https://…): "
     printf '%s' "$REPLY" | grep -Eq '^https://[A-Za-z0-9.-]+(:[0-9]+)?/?$' || die "la dirección debe empezar por https://"
     ENDPOINT=$REPLY
     ask "Región (Enter si no tiene): "
     REGION=${REPLY:-auto}; plain "$REGION" || die "región no válida" ;;
  *) die "opción no válida" ;;
esac

ask "Nombre del bucket: "
plain "$REPLY" || die "nombre de bucket no válido"
BUCKET=$REPLY
ask "Carpeta dentro del bucket [prod-02]: "
FOLDER=${REPLY:-prod-02}
plain "$FOLDER" || die "carpeta no válida"

ask "Access Key ID del bucket: "
KEY_ID=$REPLY
plain "$KEY_ID" || die "Access Key ID no válido"
secret "Secret Access Key (no se ve al escribir): "
KEY_SECRET=$REPLY
[ -n "$KEY_SECRET" ] || die "la clave secreta está vacía"
case "$KEY_SECRET" in *[!A-Za-z0-9+/=_-]*) die "la clave secreta tiene caracteres inesperados" ;; esac

echo "Pega las claves PÚBLICAS de age (líneas age1pq1…), una por línea. Línea vacía para terminar:"
KEYS=""
while :; do
  ask "> "
  [ -n "$REPLY" ] || break
  printf '%s' "$REPLY" | grep -Eq '^age1pq1[0-9a-z]+$' || die "eso no es una clave pública age1pq1… (¿pegaste la privada? NUNCA va al servidor)"
  KEYS="$KEYS$REPLY
"
done
[ -n "$KEYS" ] || die "hace falta al menos una clave pública"

# Se escriben a un temporal y se mueven al final: si algo falla, no queda una configuración a medias.
TMPC="$RCONF.new.$$"; TMPR="$RECIPIENTS.new.$$"; TMPE="$CONF.new.$$"
{
  printf '[%s]\n' "$NAME"
  printf 'type = s3\nprovider = %s\n' "$PROVIDER"
  printf 'access_key_id = %s\n' "$KEY_ID"
  printf 'secret_access_key = %s\n' "$KEY_SECRET"
  [ -z "$ENDPOINT" ] || printf 'endpoint = %s\n' "$ENDPOINT"
  printf 'region = %s\n' "$REGION"
  printf 'acl = private\nno_check_bucket = true\n'
} > "$TMPC"
KEY_SECRET=""
{ printf '# Claves PÚBLICAS de age para la copia externa. Nunca una privada.\n'; printf '%s' "$KEYS"; } > "$TMPR"
{
  printf '# Copia externa (deploy/offsite_backup.sh). Ver docs/copia-externa.md.\n'
  printf 'OFFSITE_REMOTE=%s:%s/%s\n' "$NAME" "$BUCKET" "$FOLDER"
  printf 'OFFSITE_RECIPIENTS=%s\n' "$RECIPIENTS"
  printf 'OFFSITE_RCLONE_CONFIG=%s\n' "$RCONF"
} > "$TMPE"
chmod 600 "$TMPC" "$TMPR" "$TMPE"

echo "Probando el bucket…"
PROBE_DIR=$(mktemp -d)
PROBE="probe-$(date +%Y%m%d-%H%M%S).txt"
printf 'Black Dog Store: prueba de la copia externa\n' > "$PROBE_DIR/$PROBE"
TARGET="$NAME:$BUCKET/$FOLDER/_probe/$PROBE"
$RCLONE --config "$TMPC" copyto "$PROBE_DIR/$PROBE" "$TARGET" || { die "no se pudo subir al bucket: revisa la dirección, el nombre y las claves"; }
[ "$($RCLONE --config "$TMPC" cat "$TARGET")" = "$(cat "$PROBE_DIR/$PROBE")" ] || { die "se subió, pero no se pudo volver a leer igual"; }
if $RCLONE --config "$TMPC" deletefile "$TARGET" > /dev/null 2>&1 \
   && ! $RCLONE --config "$TMPC" cat "$TARGET" > /dev/null 2>&1; then
  LOCK="ATENCIÓN: el bucket PERMITIÓ borrar. Activa su candado (docs/copia-externa.md §2) antes de confiar en él."
else
  LOCK="Bien: el bucket rechazó el borrado (el candado protege las copias)."
fi
mv "$TMPC" "$RCONF"
mv "$TMPR" "$RECIPIENTS"
mv "$TMPE" "$CONF"
TMPC=""; TMPR=""; TMPE=""
echo
echo "Configuración guardada: $CONF, $RCONF (600), $RECIPIENTS."
echo "$LOCK"
echo "Siguiente paso: sh deploy/offsite_backup.sh   (debe terminar con OFFSITE_DONE rc=0)"
echo "OFFSITE_CONFIGURE_OK remote=$NAME:$BUCKET/$FOLDER"
