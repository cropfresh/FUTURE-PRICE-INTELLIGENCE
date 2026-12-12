#!/usr/bin/env bash
# CropFresh FPI — put PostgreSQL 18 on the ABS data volume, plain plpgsql.
#
# Run once on a fresh Ubuntu 24.04 VM (public docs: apt.postgresql.org):
#   sudo ABS_DEVICE=/dev/vdb bash deploy/nirvana/pg18-abs.sh
#
# What it does, in order, and refuses to continue if any step is not true:
#   1. verifies the block device exists, is not mounted and carries no filesystem
#   2. formats it ext4 (label fpi-abs), mounts at /mnt/abs, pins it in fstab by UUID
#   3. installs PostgreSQL 18 from the PGDG archive (no TimescaleDB anywhere)
#   4. creates cluster "fpi" with its data directory on the ABS mount
#   5. tunes for the VM, binds Postgres to loopback + the private compose bridge
#   6. creates role cropfresh, database market_intel, enables the service
set -euo pipefail

MOUNT="${ABS_MOUNT:-/mnt/abs}"
DEVICE="${ABS_DEVICE:-}"
PGDATA_DIR="$MOUNT/pgdata"
CLUSTER="fpi"
APP_DIR="${FPI_APP_DIR:-/opt/cropfresh}"
DB_NAME="${FPI_DB_NAME:-market_intel}"
DB_ROLE="${FPI_DB_ROLE:-cropfresh}"
# Private bridge the compose stack uses; Postgres listens here and nowhere else.
BRIDGE_IP="${FPI_BRIDGE_IP:-172.28.0.1}"
BRIDGE_CIDR="${FPI_BRIDGE_CIDR:-172.28.0.0/24}"
# Primary address the host itself uses to reach BRIDGE_IP (backups, admin psql).
HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"

log() { echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run with sudo"
[ -n "$DEVICE" ] || die "ABS_DEVICE is required (e.g. /dev/vdb; check with lsblk)"
[ -n "${FPI_DB_PASSWORD:-}" ] || die "FPI_DB_PASSWORD is required (generated: openssl rand -hex 24)"

# ---------------------------------------------------------------- 1. device --
[ -b "$DEVICE" ] || die "$DEVICE is not a block device"
if lsblk -no MOUNTPOINT "$DEVICE" | grep -qv '^$'; then
  die "$DEVICE is mounted; refusing to format"
fi
if [ "$(lsblk -no FSTYPE "$DEVICE")" != "" ] && [ "${ABS_KEEP_FS:-0}" != "1" ]; then
  die "$DEVICE already has a filesystem; set ABS_KEEP_FS=1 to keep it"
fi
log "device $DEVICE: $(lsblk -ndo SIZE,MODEL "$DEVICE")"

# ------------------------------------------------------- 2. format and mount --
if [ "$(lsblk -no FSTYPE "$DEVICE")" = "ext4" ] && [ "${ABS_KEEP_FS:-0}" = "1" ]; then
  log "keeping existing ext4 filesystem on $DEVICE"
else
  log "formatting $DEVICE as ext4 (label fpi-abs)"
  mkfs.ext4 -F -L fpi-abs -m 1 "$DEVICE" >/dev/null
fi
mkdir -p "$MOUNT"
UUID="$(blkid -s UUID -o value "$DEVICE")"
[ -n "$UUID" ] || die "could not read filesystem UUID of $DEVICE"
if ! findmnt -rn "$MOUNT" >/dev/null; then
  mount "$DEVICE" "$MOUNT"
fi
if ! grep -q "UUID=$UUID" /etc/fstab; then
  cp /etc/fstab "/etc/fstab.bak.$(date +%Y%m%d%H%M%S)"
  echo "UUID=$UUID $MOUNT ext4 defaults,noatime,nodiscard 0 2" >> /etc/fstab
fi
log "mounted: $(findmnt -rn -o SOURCE,TARGET,FSTYPE "$MOUNT")"
df -h "$MOUNT" | tail -1

# --------------------------------------------------------------- 3. PG18 --
. /etc/os-release
if ! [ -f /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc ]; then
  install -d /usr/share/postgresql-common/pgdg
  curl -fsSo /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    https://www.postgresql.org/media/keys/ACCC4CF8.asc
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] \
https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq postgresql-18 postgresql-client-18 >/dev/null
log "installed: $(psql --version)"

# ---------------------------------------------------- 4. cluster on ABS --
install -d -o postgres -g postgres -m 0700 "$PGDATA_DIR"
if ! pg_lsclusters -h | awk '{print $1"/"$2}' | grep -qx "18/$CLUSTER"; then
  log "creating cluster $CLUSTER with data directory $PGDATA_DIR"
  pg_createcluster 18 "$CLUSTER" --datadir="$PGDATA_DIR" --start-conf=auto >/dev/null
fi
pg_ctlcluster 18 "$CLUSTER" start || true
CONF_DIR="/etc/postgresql/18/$CLUSTER/conf.d"
mkdir -p "$CONF_DIR"

# --------------------------------------------------------- 5. tuning/hba --
# Sized for the production VM (4 vCPU / 14 GiB). Percentages are read from
# /proc/meminfo, so a resized VM only needs a re-run (or FPI_PG_RAM_GB).
RAM_GB="$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)"
SHARED_BUFFERS="$((RAM_GB * 25 / 100))GB"
CACHE_SIZE="$((RAM_GB * 65 / 100))GB"
[ "$RAM_GB" -ge 16 ] && SHARED_BUFFERS="$((RAM_GB * 30 / 100))GB"
cat > "$CONF_DIR/10-fpi-tuning.conf" <<EOF
# CropFresh FPI — ${RAM_GB}GB RAM, ${DEVICE} ABS
shared_buffers = ${SHARED_BUFFERS}
effective_cache_size = ${CACHE_SIZE}
work_mem = 16MB
maintenance_work_mem = 512MB
max_connections = 60
random_page_cost = 1.1
effective_io_concurrency = 200
wal_compression = on
checkpoint_timeout = 15min
max_wal_size = 4GB
min_wal_size = 512MB
log_min_duration_statement = 2000
log_checkpoints = on
log_lock_waits = on
EOF
cat > "$CONF_DIR/20-fpi-binding.conf" <<EOF
# No public bind: loopback plus the private compose bridge only.
listen_addresses = 'localhost,${BRIDGE_IP}'
EOF

HBA="/etc/postgresql/18/$CLUSTER/pg_hba.conf"
if ! grep -q 'FPI managed rules' "$HBA"; then
  cp "$HBA" "$HBA.bak.$(date +%Y%m%d%H%M%S)"
  cat >> "$HBA" <<EOF

# FPI managed rules — private bridge and loopback only, never 0.0.0.0/0
# HOST_IP: backups run on the host and reach ${BRIDGE_IP} from the primary
# address, so that source needs an explicit rule.
host    ${DB_NAME}   ${DB_ROLE}   ${BRIDGE_CIDR}   scram-sha-256
host    ${DB_NAME}   ${DB_ROLE}   ${HOST_IP}/32    scram-sha-256
host    ${DB_NAME}   ${DB_ROLE}   127.0.0.1/32     scram-sha-256
EOF
fi
pg_ctlcluster 18 "$CLUSTER" restart

# ------------------------------------------------- 6. role, database, secrets --
PG_BIN="$(pg_lsclusters -h | awk -v c="18 $CLUSTER" '$1" "$2==c {print $6}' | head -1)"
psql_super() { runuser -u postgres -- psql -q -v ON_ERROR_STOP=1 -p "$(pg_lsclusters -h | awk -v c="$CLUSTER" '$2==c {print $3}')" "$@"; }

if ! psql_super -Atc "select 1 from pg_roles where rolname='${DB_ROLE}'" | grep -q 1; then
  log "creating role ${DB_ROLE}"
  printf "CREATE ROLE %s LOGIN PASSWORD '%s';\n" "$DB_ROLE" "${FPI_DB_PASSWORD}" | psql_super -d postgres
else
  printf "ALTER ROLE %s PASSWORD '%s';\n" "$DB_ROLE" "${FPI_DB_PASSWORD}" | psql_super -d postgres
fi
if ! psql_super -Atc "select 1 from pg_database where datname='${DB_NAME}'" | grep -q 1; then
  log "creating database ${DB_NAME}"
  psql_super -d postgres -c "CREATE DATABASE ${DB_NAME} OWNER ${DB_ROLE} ENCODING 'UTF8' TEMPLATE template0"
fi
psql_super -d "$DB_NAME" -c "CREATE EXTENSION IF NOT EXISTS plpgsql" >/dev/null

# Operator env for compose: 0600, never printed.
install -d -m 0750 "$APP_DIR"
ENV_FILE="$APP_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
  umask 077
  {
    echo "POSTGRES_USER=${DB_ROLE}"
    echo "POSTGRES_DB=${DB_NAME}"
    echo "POSTGRES_PASSWORD=${FPI_DB_PASSWORD}"
    echo "DATABASE_URL=postgresql://${DB_ROLE}:${FPI_DB_PASSWORD}@${BRIDGE_IP}:5432/${DB_NAME}"
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  log "database credentials written to $ENV_FILE (0600)"
fi

systemctl enable "postgresql@18-$CLUSTER" >/dev/null 2>&1 || systemctl enable postgresql >/dev/null 2>&1 || true

# ------------------------------------------------------------ verification --
pg_isready -h 127.0.0.1 -p 5432 -d "$DB_NAME" >/dev/null || die "postgres is not accepting connections"
log "data directory: $(psql_super -d "$DB_NAME" -Atc 'show data_directory')"
log "listen_addresses: $(psql_super -d "$DB_NAME" -Atc 'show listen_addresses')"
log "extensions: $(psql_super -d "$DB_NAME" -Atc "select coalesce(string_agg(extname, ','), 'none') from pg_extension")"
log "db size: $(psql_super -d "$DB_NAME" -Atc "select pg_size_pretty(pg_database_size('${DB_NAME}'))")"
ss -ltn 2>/dev/null | grep ':5432' || true
