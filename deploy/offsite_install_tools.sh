#!/bin/sh
# Instala `age` y `rclone` para la copia externa (SEC-OPEN-02), sin sudo.
#
# Se ejecuta EN EL SERVIDOR con el usuario que corre las copias (deploy):
#   sh deploy/offsite_install_tools.sh           instala o confirma las versiones fijadas
#   sh deploy/offsite_install_tools.sh --check   sólo dice qué hay, no descarga nada
#
# Descarga las versiones FIJADAS abajo desde sus publicaciones en GitHub,
# comprueba el sha256 de cada archivo contra el valor escrito aquí (si no
# coincide, no instala nada) y deja los binarios en ~/.local/bin. No toca el
# sistema ni ningún otro programa.
#
# Para cambiar de versión: actualizar la versión y los sha256 de las dos
# arquitecturas, comprobados contra la publicación oficial (rclone publica
# SHA256SUMS firmado; age, el digest de cada archivo en GitHub).

set -eu
umask 022

AGE_VERSION=v1.4.0
AGE_SHA256_amd64=63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd
AGE_SHA256_arm64=2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436
RCLONE_VERSION=v1.76.1
RCLONE_SHA256_amd64=76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31
RCLONE_SHA256_arm64=3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698

BIN="${OFFSITE_BIN:-$HOME/.local/bin}"
die() { printf 'TOOLS_FAIL %s\n' "$*"; exit 1; }

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) ARCH=amd64 ;;
  Linux-aarch64|Linux-arm64) ARCH=arm64 ;;
  *) die "sólo para Linux x86_64 o arm64 (esto es $(uname -s) $(uname -m))" ;;
esac
if [ "$ARCH" = amd64 ]; then
  AGE_SHA=$AGE_SHA256_amd64; RCLONE_SHA=$RCLONE_SHA256_amd64
else
  AGE_SHA=$AGE_SHA256_arm64; RCLONE_SHA=$RCLONE_SHA256_arm64
fi

have_age() { [ -x "$BIN/age" ] && [ "$("$BIN/age" --version 2>/dev/null)" = "$AGE_VERSION" ]; }
have_rclone() { [ -x "$BIN/rclone" ] && "$BIN/rclone" version 2>/dev/null | head -n 1 | grep -qx "rclone $RCLONE_VERSION"; }

if [ "${1:-}" = "--check" ]; then
  printf 'age:    %s (fijada %s)\n' "$([ -x "$BIN/age" ] && "$BIN/age" --version 2>/dev/null || echo 'no instalado')" "$AGE_VERSION"
  printf 'rclone: %s (fijada %s)\n' "$([ -x "$BIN/rclone" ] && "$BIN/rclone" version 2>/dev/null | head -n 1 || echo 'no instalado')" "$RCLONE_VERSION"
  if have_age && have_rclone; then echo "TOOLS_OK"; else echo "TOOLS_MISSING"; exit 1; fi
  exit 0
fi

command -v curl > /dev/null || die "hace falta curl"
command -v sha256sum > /dev/null || die "hace falta sha256sum"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$BIN"

fetch() {  # fetch <url> <archivo> <sha256>
  curl -fsSL --proto '=https' --tlsv1.2 -o "$TMP/$2" "$1" || die "no se pudo descargar $1"
  got=$(sha256sum "$TMP/$2" | cut -d' ' -f1)
  [ "$got" = "$3" ] || die "$2: sha256 $got, se esperaba $3. No se instala nada."
}

if have_age; then
  echo "age $AGE_VERSION ya está en $BIN"
else
  f="age-$AGE_VERSION-linux-$ARCH.tar.gz"
  fetch "https://github.com/FiloSottile/age/releases/download/$AGE_VERSION/$f" "$f" "$AGE_SHA"
  tar -xzf "$TMP/$f" -C "$TMP" age/age
  install -m 0755 "$TMP/age/age" "$BIN/age.new" 2>/dev/null || { cp "$TMP/age/age" "$BIN/age.new"; chmod 0755 "$BIN/age.new"; }
  mv "$BIN/age.new" "$BIN/age"
  echo "age $AGE_VERSION instalado en $BIN"
fi

if have_rclone; then
  echo "rclone $RCLONE_VERSION ya está en $BIN"
else
  f="rclone-$RCLONE_VERSION-linux-$ARCH.zip"
  fetch "https://github.com/rclone/rclone/releases/download/$RCLONE_VERSION/$f" "$f" "$RCLONE_SHA"
  member="rclone-$RCLONE_VERSION-linux-$ARCH/rclone"
  if command -v unzip > /dev/null; then
    unzip -q -o "$TMP/$f" "$member" -d "$TMP"
  else
    python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract(sys.argv[2], sys.argv[3])' "$TMP/$f" "$member" "$TMP"
  fi
  cp "$TMP/$member" "$BIN/rclone.new"
  chmod 0755 "$BIN/rclone.new"
  mv "$BIN/rclone.new" "$BIN/rclone"
  echo "rclone $RCLONE_VERSION instalado en $BIN"
fi

have_age || die "age no responde con la versión $AGE_VERSION"
have_rclone || die "rclone no responde con la versión $RCLONE_VERSION"
echo "TOOLS_OK"
