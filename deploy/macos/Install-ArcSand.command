#!/usr/bin/env bash
# ==============================================================================
# Cyber-Arc - install the local ArcSand sandbox on this Mac
#
# The copy of ArcSand inside Cyber-Arc.app is read-only (it is part of the app bundle).
# This script copies it to a writable folder, then runs the ArcSand installer there, which
# creates .env with fresh random tokens, prepares the "cyber" sandbox image, starts the
# service on http://127.0.0.1:8085 and waits until it reports ready.
#
#   Writable folder:  ~/Library/Application Support/Cyber-Arc/sandbox
#
# Requires Docker Desktop or OrbStack. Safe to run again after an app update: your existing
# .env (tokens) and any data folders are kept.
#
# Environment:
#   ARCSAND_SOURCE_DIR          sandbox folder to install from (default: found automatically)
#   ARCSAND_INSTALL_COPY_ONLY=1 copy and prepare the folder, but do not start Docker or ArcSand
# ==============================================================================
set -euo pipefail

PRODUCT_NAME="Cyber-Arc"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="${HOME}/Library/Application Support/${PRODUCT_NAME}/sandbox"

pause_before_close() {
  if [ "${ARCSAND_INSTALL_NO_PAUSE:-0}" != "1" ] && [ -t 0 ]; then
    read -r -p "Press Return to close this window..." _ || true
  fi
}
die() {
  echo ""
  echo "[ERROR] $*"
  pause_before_close
  exit 1
}

SOURCE=""
for candidate in \
  "${ARCSAND_SOURCE_DIR:-}" \
  "${SCRIPT_DIR}/${PRODUCT_NAME}.app/Contents/Resources/sandbox" \
  "${SCRIPT_DIR}/../Resources/sandbox" \
  "/Applications/${PRODUCT_NAME}.app/Contents/Resources/sandbox" \
  "${HOME}/Applications/${PRODUCT_NAME}.app/Contents/Resources/sandbox"; do
  if [ -n "${candidate}" ] && [ -f "${candidate}/installers/install-mac.command" ]; then
    SOURCE="$(cd "${candidate}" && pwd)"
    break
  fi
done
[ -n "${SOURCE}" ] || die "Could not find the ArcSand files. Open the ${PRODUCT_NAME} disk image (or drag ${PRODUCT_NAME} to Applications) and run Install-ArcSand.command again."

echo "============================================================"
echo "  ${PRODUCT_NAME} - ArcSand sandbox setup"
echo "============================================================"
echo "Source : ${SOURCE}"
echo "Target : ${TARGET}"
echo ""

mkdir -p "${TARGET}"
chmod 700 "${HOME}/Library/Application Support/${PRODUCT_NAME}" 2>/dev/null || true

# Replace the shipped program files, keep everything this Mac created (.env, data, images/).
for item in src templates installers scripts docker-compose.yml docker-compose.offline.yml Dockerfile.api \
            pyproject.toml requirements.lock .python-version .env.example LICENSE NOTICE THIRD-PARTY-LICENSES.md \
            README.md install-templates.txt ARCSAND-VERSION.txt; do
  if [ -e "${SOURCE}/${item}" ]; then
    if [ -e "${TARGET}/${item}" ]; then
      # An earlier copy may be read-only (copied from a disk image); unlock it before replacing.
      chmod -R u+rwX "${TARGET:?}/${item}" 2>/dev/null || true
      rm -rf "${TARGET:?}/${item}" || die "Could not replace ${TARGET}/${item}. Close anything using that folder and run this again."
    fi
    cp -R "${SOURCE}/${item}" "${TARGET}/${item}" || die "Could not copy ${item} to ${TARGET}."
  fi
done
# Files copied out of a read-only disk image or a signed app keep read-only modes; make them
# writable for the owner so the next update can replace them.
chmod -R u+rwX "${TARGET}"
chmod +x "${TARGET}/installers/"*.command "${TARGET}/scripts/"*.sh 2>/dev/null || true
if [ -f "${TARGET}/.env" ]; then
  chmod 600 "${TARGET}/.env"
  echo "[OK] Kept your existing ${TARGET}/.env"
fi
echo "[OK] ArcSand files are ready in ${TARGET}"

if [ "${ARCSAND_INSTALL_COPY_ONLY:-0}" = "1" ]; then
  echo "[INFO] ARCSAND_INSTALL_COPY_ONLY=1: skipping Docker checks and service start."
  exit 0
fi

echo ""
exec /bin/bash "${TARGET}/installers/install-mac.command"
