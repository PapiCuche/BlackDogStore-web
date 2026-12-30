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
# nada. Un reintento reutiliza lo ya cifrado y sólo sube lo que falta, porque un
# bucket con candado no deja sobrescribir. Termina con 0 si la copia está fuera y comprobada, o con 1 si no.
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

rc() { $RCLONE --config "$RCONF" "$@"; }
# sha256 de un archivo en el destino; el de un texto vacío si no existe o no se pudo leer.
remote_sha() { rc cat "$REMOTE/$STAMP/$1" 2>/dev/null | sha; }
NONE=$(printf '' | sha)
trap 'exit 130' INT
trap 'exit 143' TERM

# Lo cifrado se prepara en WORK y se GUARDA hasta que la subida termina bien.
# `age` cifra distinto cada vez. Un bucket con candado no deja sobrescribir: un
# reintento con bytes nuevos chocaría con lo que la pasada anterior ya subió.
# Reintentar con los MISMOS archivos cifrados sí funciona. En WORK sólo hay datos
# cifrados (archivos 600). El manifiesto se escribe el último: si está, WORK está
# completo.
WORK="$MARKS/.staging-$STAMP"
find "$MARKS" -maxdepth 1 -type d -name '.staging-*' ! -name ".staging-$STAMP" -mtime +2 -exec rm -rf {} +

ADOPTED=no
if [ ! -f "$WORK/$MAN" ]; then
  # Sin WORK completo, quizá una pasada anterior ya dejó la copia entera en el
  # destino y luego perdió WORK. Se acepta si su manifiesto describe ESTA copia y
  # los archivos cifrados del destino coinciden con él.
  RM="$MARKS/.remote-$MAN"
  if rc cat "$REMOTE/$STAMP/$MAN" > "$RM" 2>/dev/null && [ -s "$RM" ]; then
    for name in "$DB" "$EV"; do
      w=$(awk -v n="$name" '$1 == "plain" && $4 == n {print $2, $3}' "$RM")
      [ "$w" = "$(sha < "$DEST/$name") $(size "$DEST/$name")" ] \
        || { rm -f "$RM"; die "en $REMOTE/$STAMP/ ya hay una copia que NO es la de esta noche ($name distinto); revísala a mano"; }
      w=$(awk -v n="$name.age" '$1 == "age" && $4 == n {print $2}' "$RM")
      [ -n "$w" ] && [ "$(remote_sha "$name.age")" = "$w" ] \
        || { rm -f "$RM"; die "en $REMOTE/$STAMP/ el manifiesto está, pero $name.age no coincide con él; revísala a mano"; }
    done
    ADOPTED_MAN_SHA=$(sha < "$RM")
    rm -f "$RM"
    ADOPTED=yes
  else
    rm -f "$RM"
    rm -rf "$WORK"
    mkdir "$WORK"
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
    } > "$WORK/.$MAN"
    mv "$WORK/.$MAN" "$WORK/$MAN"
  fi
fi

TOTAL=0
MAN_SHA=${ADOPTED_MAN_SHA:--}
if [ "$ADOPTED" = no ]; then
  # El manifiesto se sube el último: si está en el destino, los otros dos también.
  # Lo que ya está en el destino con los mismos bytes no se vuelve a subir.
  for name in "$DB.age" "$EV.age" "$MAN"; do
    want=$(sha < "$WORK/$name")
    got=$(remote_sha "$name")
    [ "$got" = "$want" ] && continue
    [ "$got" = "$NONE" ] || die "en $REMOTE/$STAMP/ ya hay un $name distinto (el candado no deja sobrescribirlo); revísalo a mano"
    rc copyto "$WORK/$name" "$REMOTE/$STAMP/$name" || die "no se pudo subir $name a $REMOTE/$STAMP/"
  done
  for name in "$DB.age" "$EV.age" "$MAN"; do
    want=$(sha < "$WORK/$name")
    got=$(remote_sha "$name")
    [ "$got" = "$want" ] || die "$name en el destino no coincide con lo que se subió"
    TOTAL=$((TOTAL + $(size "$WORK/$name")))
  done
  MAN_SHA=$(sha < "$WORK/$MAN")
fi

: > "$MARKS/SENT-$STAMP"
printf '%s\n' "$STAMP" > "$DEST/OFFSITE_LAST_OK"
rm -rf "$WORK"
find "$MARKS" -maxdepth 1 -type f -name 'SENT-*' -mtime +"$MARKS_KEEP_DAYS" -delete
# El sha256 del manifiesto sirve para reconocer después, fuera del servidor, la copia auténtica de esta noche.
printf 'OFFSITE_DONE rc=0 stamp=%s files=3 bytes=%s keys=%s adopted=%s manifest_sha256=%s remote=%s/%s/\n' \
  "$STAMP" "$TOTAL" "$KEYS" "$ADOPTED" "$MAN_SHA" "$REMOTE" "$STAMP"
