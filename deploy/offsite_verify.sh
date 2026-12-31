#!/bin/sh
# Comprueba que una copia EXTERNA se puede abrir y está entera (SEC-OPEN-02).
#
# Se ejecuta donde esté la clave PRIVADA, normalmente en el equipo del
# propietario, nunca en el servidor:
#
#   sh deploy/offsite_verify.sh --identity ~/blackdog-copia-externa.key ORIGEN [--keep CARPETA]
#
# ORIGEN es una de estas dos cosas:
#   · una carpeta con los tres archivos de una copia (descargados del bucket):
#     db-<fecha>.sql.gz.age, evidence-<fecha>.tar.gz.age y manifest-<fecha>.txt;
#   · un remoto de rclone, `bds-offsite:bucket/prod-02` (toma la fecha más
#     reciente) o `bds-offsite:bucket/prod-02/<fecha>` (esa fecha). Hace falta
#     `rclone` con ese remoto configurado y permiso de lectura.
#
# Qué comprueba: el sha256 de cada archivo cifrado según el manifiesto; que se
# descifran con la clave; el sha256 de lo descifrado; que el volcado de la base
# está completo; y que el archivo de imágenes y evidencias se puede leer entero.
#
# Lo descifrado lleva datos de clientes: se escribe en una carpeta temporal sólo
# del usuario y se borra al terminar. Con `--keep CARPETA` se deja en esa carpeta,
# lista para `sh deploy/restore.sh CARPETA/db-….sql.gz CARPETA/evidence-….tar.gz`.
#
# No cambia nada en el origen. Termina con 0 si la copia está bien, o con 1.

umask 077
set -eu

PATH="${HOME:-/nonexistent}/.local/bin:$PATH"
AGE="${AGE:-age}"
RCLONE="${RCLONE:-rclone}"
RCLONE_CONF="${OFFSITE_RCLONE_CONFIG:-}"

die() { printf 'OFFSITE_VERIFY_FAIL %s\n' "$*"; exit 1; }
usage() { die "uso: sh deploy/offsite_verify.sh --identity ARCHIVO_DE_CLAVE ORIGEN [--keep CARPETA]"; }
private() { [ -f "$1" ] && [ -z "$(find "$1" \( -perm -004 -o -perm -002 -o -perm -040 -o -perm -020 \) 2>/dev/null)" ]; }
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d' ' -f1; else shasum -a 256 | cut -d' ' -f1; fi; }
size() { wc -c < "$1" | tr -d ' '; }
rc() { if [ -n "$RCLONE_CONF" ]; then $RCLONE --config "$RCLONE_CONF" "$@"; else $RCLONE "$@"; fi; }

IDENTITY=""
ORIGIN=""
KEEP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --identity) [ $# -ge 2 ] || usage; IDENTITY=$2; shift 2 ;;
    --keep) [ $# -ge 2 ] || usage; KEEP=$2; shift 2 ;;
    -*) usage ;;
    *) [ -z "$ORIGIN" ] || usage; ORIGIN=$1; shift ;;
  esac
done
[ -n "$IDENTITY" ] && [ -n "$ORIGIN" ] || usage
[ -f "$IDENTITY" ] || die "no existe la clave $IDENTITY"
private "$IDENTITY" || die "la clave $IDENTITY la pueden leer otros usuarios: chmod 600 $IDENTITY"
$AGE --version > /dev/null 2>&1 || die "no encuentro age"
if [ -n "$KEEP" ]; then
  [ ! -e "$KEEP" ] || [ -z "$(ls -A "$KEEP" 2>/dev/null)" ] || die "$KEEP ya existe y no está vacía"
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/bds-offsite-verify.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$TMP/in" "$TMP/out"

if [ -d "$ORIGIN" ]; then
  SRC=$ORIGIN
else
  case "$ORIGIN" in *:*) ;; *) die "$ORIGIN no es una carpeta ni un remoto de rclone" ;; esac
  $RCLONE version > /dev/null 2>&1 || die "no encuentro rclone"
  ORIGIN=${ORIGIN%/}
  last=${ORIGIN##*/}
  if ! printf '%s' "$last" | grep -Eq '^[0-9]{8}-[0-9]{6}$'; then
    listing=$(rc lsf --dirs-only "$ORIGIN") || die "no se pudo listar $ORIGIN (¿está configurado ese remoto? OFFSITE_RCLONE_CONFIG=…)"
    last=$(printf '%s\n' "$listing" | tr -d '/' | grep -E '^[0-9]{8}-[0-9]{6}$' | sort | tail -n 1)
    [ -n "$last" ] || die "no hay ninguna copia con fecha en $ORIGIN"
    ORIGIN="$ORIGIN/$last"
  fi
  rc copy "$ORIGIN" "$TMP/in" || die "no se pudo descargar $ORIGIN"
  SRC="$TMP/in"
fi

set -- "$SRC"/manifest-*.txt
[ $# -eq 1 ] && [ -f "$1" ] || die "en $SRC tiene que haber exactamente un manifest-<fecha>.txt"
MAN=$1
STAMP=$(basename "$MAN" .txt | sed 's/^manifest-//')
printf '%s' "$STAMP" | grep -Eq '^[0-9]{8}-[0-9]{6}$' || die "el manifiesto no tiene una fecha válida"
DB="db-$STAMP.sql.gz"
EV="evidence-$STAMP.tar.gz"

# want <tipo> <archivo>: el sha256 y el tamaño que anotó el manifiesto.
want() { awk -v t="$1" -v n="$2" '$1 == t && $4 == n {print $2, $3}' "$MAN"; }

for name in "$DB" "$EV"; do
  [ -f "$SRC/$name.age" ] || die "falta $name.age"
  expected=$(want age "$name.age")
  [ -n "$expected" ] || die "el manifiesto no anota $name.age"
  [ "$(sha < "$SRC/$name.age") $(size "$SRC/$name.age")" = "$expected" ] || die "$name.age no coincide con el manifiesto (dañado o cambiado)"
  $AGE -d -i "$IDENTITY" -o "$TMP/out/$name" "$SRC/$name.age" || die "$name.age no se descifra con esta clave"
  expected=$(want plain "$name")
  [ -n "$expected" ] || die "el manifiesto no anota $name"
  [ "$(sha < "$TMP/out/$name") $(size "$TMP/out/$name")" = "$expected" ] || die "$name descifrado no coincide con el manifiesto"
done

gzip -t "$TMP/out/$DB" 2>/dev/null || die "$DB no es un gzip entero"
gzip -dc "$TMP/out/$DB" | tail -n 20 | grep -q "PostgreSQL database dump complete" || die "$DB no termina como un volcado completo"
gzip -t "$TMP/out/$EV" 2>/dev/null || die "$EV no es un gzip entero"
FILES=$(tar -tzf "$TMP/out/$EV" 2>/dev/null | grep -vc '/$' || true)
tar -tzf "$TMP/out/$EV" > /dev/null 2>&1 || die "$EV no se puede leer entero"

if [ -n "$KEEP" ]; then
  mkdir -p "$KEEP"
  mv "$TMP/out/$DB" "$TMP/out/$EV" "$KEEP/"
  printf 'Descifrado en %s (lleva datos de clientes: bórralo al terminar).\n' "$KEEP"
fi
printf 'OFFSITE_VERIFY_OK stamp=%s db_bytes=%s evidence_files=%s\n' "$STAMP" "$(want plain "$DB" | cut -d' ' -f2)" "$FILES"
