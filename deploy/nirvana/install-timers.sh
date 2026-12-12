#!/usr/bin/env bash
# CropFresh FPI — install the backup and health systemd units on the VM.
#
# From /opt/cropfresh:
#   bash deploy/nirvana/install-timers.sh
#
# Installs the four unit files from deploy/nirvana/ into /etc/systemd/system,
# reloads systemd, enables both timers and runs the health check once to prove
# the wiring. Idempotent: re-run it after editing any unit file.
set -euo pipefail
cd "$(dirname "$0")/../.."

APP_DIR="$(pwd)"
UNITS=(fpi-backup.service fpi-backup.timer fpi-health.service fpi-health.timer)
log() { echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ -f .env ] || die ".env missing at $APP_DIR (run deploy/nirvana/pg18-abs.sh first)"
[ "$APP_DIR" = "/opt/cropfresh" ] ||
    log "note: the units hardcode /opt/cropfresh; this checkout is $APP_DIR"

for u in "${UNITS[@]}"; do
    [ -f "deploy/nirvana/$u" ] || die "missing deploy/nirvana/$u"
done

if [ "$(id -u)" -eq 0 ]; then SUDO=(); else SUDO=(sudo); fi

log "installing units into /etc/systemd/system"
for u in "${UNITS[@]}"; do
    "${SUDO[@]}" install -m 0644 "deploy/nirvana/$u" "/etc/systemd/system/$u"
done

"${SUDO[@]}" systemctl daemon-reload

log "enabling timers"
"${SUDO[@]}" systemctl enable fpi-backup.timer fpi-health.timer
"${SUDO[@]}" systemctl restart fpi-backup.timer fpi-health.timer

log "scheduled timers"
"${SUDO[@]}" systemctl list-timers --all 'fpi-*' --no-pager

log "running the health check once"
"${SUDO[@]}" systemctl start fpi-health.service ||
    die "fpi-health.service failed: journalctl -u fpi-health.service -n 50 --no-pager"

"${SUDO[@]}" systemctl is-active fpi-backup.timer fpi-health.timer
log "timers installed: backup 02:00 IST daily, health every 15 min"
