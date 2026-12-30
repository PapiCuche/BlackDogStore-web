#!/bin/sh
# Copia EXTERNA y CIFRADA de la última copia completa (SEC-OPEN-02).
#
# Se ejecuta EN EL SERVIDOR, desde la raíz del repositorio, después de
# `deploy/backup.sh` (ver deploy/crontab.example):
#   sh deploy/offsite_backup.sh
#
# Qué hace, con la copia que nombra `backups/LAST_OK`:
#   1. cifra `db-<fecha>.sql.gz` y `evidence-<fecha>.tar.gz` con `age` para las
#      claves PÚBLICAS de `deploy/offsite-recipients.txt`;
#   2. escribe `manifest-<fecha>.txt` con el sha256 y el tamaño de cada archivo,
#      antes y después de cifrar;
#   3. sube los tres a `<OFFSITE_REMOTE>/<fecha>/` con `rclone`;
#   4. vuelve a descargar cada uno del destino y compara su sha256 con el local;
#   5. sólo entonces anota `backups/OFFSITE_LAST_OK` (lo mira deploy/healthcheck.sh).
#
# En el servidor NO hay ninguna clave que descifre: si alguien entra en el
# servidor, puede leer la base de hoy, pero no las copias de los días anteriores.
# La clave privada la guarda el propietario fuera del servidor. Sin ella, las
# copias no se pueden abrir: ver docs/copia-externa.md.
#
# No borra nada en el destino. Cuánto tiempo se guarda cada copia y que nadie
# la pueda borrar antes lo deciden las reglas del propio bucket (candado y ciclo
# de vida), no este script: así, quien tenga las claves del servidor tampoco
# puede borrar las copias anteriores.
#
# Es idempotente: si la copia de esa fecha ya se subió y se comprobó, no hace
# nada. Termina con 0 si la copia está fuera y comprobada, o con 1 si no.
#
# Configuración, en `deploy/offsite.env` (permisos 600, fuera de git), con
# líneas NOMBRE=valor que no se ejecutan como shell:
#   OFFSITE_REMOTE=bds-offsite:nombre-del-bucket/prod-02
#   OFFSITE_RECIPIENTS=deploy/offsite-recipients.txt   (por defecto)
#   OFFSITE_RCLONE_CONFIG=deploy/rclone.conf           (por defecto; permisos 600)
# La escribe `deploy/offsite_configure.sh`.

umask 077
set -eu

PATH="${HOME:-/nonexistent}/.local/bin:$PATH"
DEST="${BACKUP_DIR:-backups}"
CONF="${OFFSITE_ENV:-deploy/offsite.env}"
AGE="${AGE:-age}"
RCLONE="${RCLONE:-rclone}"
# Las marcas de «ya subida» de más de 40 días se borran: la de la copia de hoy
# es la única que importa, y LAST_OK nunca vuelve a una fecha tan antigua.
MARKS_KEEP_DAYS=40

die() { printf 'OFFSITE_FAIL %s\n' "$*"; exit 1; }
# Un archivo sólo de su dueño: nadie más lo lee ni lo escribe.
private() { [ -f "$1" ] && [ -z "$(find "$1" \( -perm -004 -o -perm -002 -o -perm -040 -o -perm -020 \) 2>/dev/null)" ]; }
# NOMBRE=valor del archivo de configuración, sin comillas. No se ejecuta nada de él.
conf() { sed -n "s/^$1=//p" "$CONF" | tail -n 1 | tr -d "\"'\r"; }
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d' ' -f1; else shasum -a 256 | cut -d' ' -f1; fi; }
size() { wc -c < "$1" | tr -d ' '; }

[ -f "$CONF" ] || die "no está configurada: falta $CONF (ver docs/copia-externa.md)"
private "$CONF" || die "$CONF lo pueden leer o escribir otros usuarios: chmod 600 $CONF"
REMOTE=$(conf OFFSITE_REMOTE)
RECIPIENTS=$(conf OFFSITE_RECIPIENTS)
RECIPIENTS=${RECIPIENTS:-deploy/offsite-recipients.txt}
RCONF=$(conf OFFSITE_RCLONE_CONFIG)
RCONF=${RCONF:-deploy/rclone.conf}
case "$REMOTE" in
  *[!A-Za-z0-9._/:-]*|:*) die "OFFSITE_REMOTE tiene caracteres no admitidos (se espera <remoto>:<bucket>/<carpeta>)" ;;
  *:?*) ;;
  *) die "OFFSITE_REMOTE debe ser <remoto>:<bucket>/<carpeta>" ;;
esac
REMOTE=${REMOTE%/}
[ -f "$RCONF" ] || die "falta $RCONF (las claves del bucket)"
private "$RCONF" || die "$RCONF lo pueden leer o escribir otros usuarios: chmod 600 $RCONF"
[ -f "$RECIPIENTS" ] || die "falta $RECIPIENTS (las claves públicas)"
# Sólo claves públicas post-cuánticas de age (age1pq1…). Las clásicas (age1… de
# X25519) podrían llegar a descifrarse en el futuro, y una copia dura años.
KEYS=$(grep -c '^age1pq1[0-9a-z]*$' "$RECIPIENTS" || true)
OTHER=$(grep -v -e '^#' -e '^[[:space:]]*$' -e '^age1pq1[0-9a-z]*$' "$RECIPIENTS" | wc -l | tr -d ' ')
[ "$KEYS" -ge 1 ] || die "$RECIPIENTS no tiene ninguna clave pública age1pq1…"
[ "$OTHER" -eq 0 ] || die "$RECIPIENTS tiene $OTHER línea(s) que no son claves age1pq1… (las clásicas age1… no se admiten)"
$AGE --version > /dev/null 2>&1 || die "no encuentro age (sh deploy/offsite_install_tools.sh)"
$RCLONE version > /dev/null 2>&1 || die "no encuentro rclone (sh deploy/offsite_install_tools.sh)"

[ -f "$DEST/LAST_OK" ] || die "no hay ninguna copia completa en $DEST (sh deploy/backup.sh)"
STAMP=$(tr -d ' \r\n' < "$DEST/LAST_OK")
printf '%s' "$STAMP" | grep -Eq '^[0-9]{8}-[0-9]{6}$' || die "$DEST/LAST_OK no tiene una fecha válida"
DB="db-$STAMP.sql.gz"
EV="evidence-$STAMP.tar.gz"
MAN="manifest-$STAMP.txt"
[ -f "$DEST/$DB" ] || die "falta $DEST/$DB"
[ -f "$DEST/$EV" ] || die "falta $DEST/$EV"

MARKS="$DEST/offsite"
mkdir -p "$MARKS"
if [ -f "$MARKS/SENT-$STAMP" ]; then
  printf 'OFFSITE_DONE rc=0 stamp=%s already=yes\n' "$STAMP"
  exit 0
fi

# Lo cifrado se prepara aquí y se borra al terminar, pase lo que pase.
WORK="$MARKS/.staging-$STAMP"
rm -rf "$WORK"
mkdir "$WORK"
trap 'rm -rf "$WORK"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for name in "$DB" "$EV"; do
  $AGE -e -R "$RECIPIENTS" -o "$WORK/$name.age" "$DEST/$name" || die "no se pudo cifrar $name"
  [ -s "$WORK/$name.age" ] || die "el cifrado de $name quedó vacío"
done

{
  printf '# Black Dog Store, copia externa %s\n' "$STAMP"
  printf '# <tipo> <sha256> <bytes> <archivo>; «plain» es el archivo antes de cifrar\n'
  for name in "$DB" "$EV"; do
    printf 'plain %s %s %s\n' "$(sha < "$DEST/$name")" "$(size "$DEST/$name")" "$name"
    printf 'age %s %s %s\n' "$(sha < "$WORK/$name.age")" "$(size "$WORK/$name.age")" "$name.age"
  done
} > "$WORK/$MAN"

rc() { $RCLONE --config "$RCONF" "$@"; }
# El manifiesto se sube el último: si está en el destino, los otros dos también.
for name in "$DB.age" "$EV.age" "$MAN"; do
  rc copyto "$WORK/$name" "$REMOTE/$STAMP/$name" || die "no se pudo subir $name a $REMOTE/$STAMP/"
done
TOTAL=0
for name in "$DB.age" "$EV.age" "$MAN"; do
  want=$(sha < "$WORK/$name")
  got=$(rc cat "$REMOTE/$STAMP/$name" | sha)
  [ "$got" = "$want" ] || die "$name en el destino no coincide con lo que se subió"
  TOTAL=$((TOTAL + $(size "$WORK/$name")))
done

: > "$MARKS/SENT-$STAMP"
printf '%s\n' "$STAMP" > "$DEST/OFFSITE_LAST_OK"
find "$MARKS" -maxdepth 1 -type f -name 'SENT-*' -mtime +"$MARKS_KEEP_DAYS" -delete
printf 'OFFSITE_DONE rc=0 stamp=%s files=3 bytes=%s keys=%s remote=%s/%s/\n' "$STAMP" "$TOTAL" "$KEYS" "$REMOTE" "$STAMP"
