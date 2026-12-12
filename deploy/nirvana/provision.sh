#!/usr/bin/env bash
# CropFresh FPI — provision the Nirvana Labs resources for the production VM.
#
# API shapes used here are the published ones (docs.nirvanalabs.io, checked
# 2026-12-12); they are the same resources the `nirvana` CLI wraps:
#   nirvana networking:vpcs create        -> POST /v1/networking/vpcs
#   nirvana networking:firewall-rules create
#                                         -> POST /v1/networking/vpcs/{id}/firewall_rules
#   nirvana compute:volumes create        -> POST /v1/compute/volumes
#   nirvana compute:vms create            -> POST /v1/compute/vms
# Writes return 202 + an Operation: poll GET /v1/operations/{id} until done.
#
# Nothing here opens 5432. The database never listens on a public interface:
# it is bound to loopback and the private compose bridge only (pg18-abs.sh).
#
# Usage:
#   export NIRVANA_LABS_API_KEY=...  NIRVANA_PROJECT_ID=...  FPI_SSH_PUBKEY_FILE=~/.ssh/id_ed25519.pub
#   export FPI_ADMIN_CIDR="$(curl -fsS https://ifconfig.me)/32"
#   bash deploy/nirvana/provision.sh --plan     # print the calls, change nothing
#   bash deploy/nirvana/provision.sh            # create (idempotent by name)
set -euo pipefail

API="${NIRVANA_API:-https://api.nirvanalabs.io}"
REGION="${NIRVANA_REGION:-us-sva-2}"
PROJECT="${NIRVANA_PROJECT_ID:-}"
VPC_NAME="${FPI_VPC_NAME:-cropfresh-prod-vpc}"
SUBNET_NAME="${FPI_SUBNET_NAME:-cropfresh-prod-subnet}"
VM_NAME="${FPI_VM_NAME:-cropfresh-fpi-01}"
DB_VOL_NAME="${FPI_DB_VOLUME_NAME:-cropfresh-fpi-pgdata}"
DB_VOL_GB="${FPI_DB_VOLUME_GB:-100}"
INSTANCE_TYPE="${FPI_INSTANCE_TYPE:-n1-standard-2}"
BOOT_GB="${FPI_BOOT_VOLUME_GB:-40}"
OS_IMAGE="${FPI_OS_IMAGE:-ubuntu-noble-2026-05-18}"
ADMIN_CIDR="${FPI_ADMIN_CIDR:-}"
SSH_KEY_FILE="${FPI_SSH_PUBKEY_FILE:-$HOME/.ssh/id_ed25519.pub}"
MODE="apply"

case "${1:-}" in
  --plan) MODE="plan" ;;
  --apply|"") : ;;
  *) echo "usage: $0 [--plan|--apply]" >&2; exit 2 ;;
esac

fail() { echo "ERROR: $*" >&2; exit 1; }
say()  { echo "==> $*"; }

# ---------------------------------------------------------------- preflight --
[ -n "${NIRVANA_LABS_API_KEY:-}" ] || fail "NIRVANA_LABS_API_KEY is not set"
[ -n "$PROJECT" ]                  || fail "NIRVANA_PROJECT_ID is not set"
[ -n "$ADMIN_CIDR" ]               || fail "FPI_ADMIN_CIDR is not set (your public IP/32 for SSH)"
[ -f "$SSH_KEY_FILE" ]             || fail "SSH public key not found: $SSH_KEY_FILE"
command -v jq >/dev/null          || fail "jq is required"
command -v curl >/dev/null        || fail "curl is required"
case "$ADMIN_CIDR" in
  0.0.0.0/0|0.0.0.0) fail "refusing to allow SSH from the whole internet" ;;
esac
SSH_PUBKEY="$(cat "$SSH_KEY_FILE")"
say "project=$PROJECT region=$REGION instance=$INSTANCE_TYPE data=${DB_VOL_GB}GB abs ssh-from=$ADMIN_CIDR"

api() {  # api METHOD PATH [JSON]
  local method="$1" path="$2" body="${3:-}"
  if [ -n "$body" ]; then
    curl -sS -X "$method" "$API$path" \
      -H 'Content-Type: application/json' \
      -H "Authorization: Bearer $NIRVANA_LABS_API_KEY" \
      -d "$body"
  else
    curl -sS -X "$method" "$API$path" -H "Authorization: Bearer $NIRVANA_LABS_API_KEY"
  fi
}

wait_op() {  # wait_op OPERATION_ID
  local id="$1" status=""
  for _ in $(seq 1 90); do
    status="$(api GET "/v1/operations/$id" | jq -r '.status // empty')"
    case "$status" in
      done) return 0 ;;
      failed) fail "operation $id failed"; return 1 ;;
    esac
    sleep 2
  done
  fail "operation $id did not finish (last status: ${status:-unknown})"
}

post() {  # post PATH JSON LABEL -> prints body, waits for the operation
  local path="$1" body="$2" label="$3" out op_id
  if [ "$MODE" = plan ]; then
    say "PLAN POST $path"; echo "$body" | jq .
    echo "null"
    return 0
  fi
  out="$(api POST "$path" "$body")"
  op_id="$(echo "$out" | jq -r '.id // empty')"
  if [ -z "$op_id" ]; then echo "$out" | jq . >&2; fail "$label: no operation id returned"; fi
  say "$label: operation $op_id"
  wait_op "$op_id"
  echo "$out"
}

# ---------------------------------------------------------------------- VPC --
VPC_JSON="$(jq -nc --arg n "$VPC_NAME" --arg p "$PROJECT" --arg r "$REGION" \
  --arg s "$SUBNET_NAME" '{name:$n,project_id:$p,region:$r,subnet_name:$s,tags:["production","cropfresh"]}')"

VPC_ID="$(api GET "/v1/networking/vpcs?project_id=$PROJECT" | jq -r --arg n "$VPC_NAME" \
  '[.items[]? | select(.name==$n)][0].id // empty')"

if [ -z "$VPC_ID" ]; then
  post "/v1/networking/vpcs" "$VPC_JSON" "create vpc $VPC_NAME" >/dev/null
  VPC_ID="$(api GET "/v1/networking/vpcs?project_id=$PROJECT" | jq -r --arg n "$VPC_NAME" \
    '[.items[]? | select(.name==$n)][0].id // empty')"
  [ -n "$VPC_ID" ] || fail "VPC $VPC_NAME not found after create"
fi
say "vpc=$VPC_ID"

if [ "$MODE" = plan ]; then
  say "PLAN: firewall, volume and VM payloads follow"; 
  SUBNET_ID="<subnet-id-from-$VPC_NAME>"; SUBNET_CIDR="<assigned-cidr>"
else
  read -r SUBNET_ID SUBNET_CIDR < <(api GET "/v1/networking/vpcs/$VPC_ID" | jq -r '
    [.subnets[]? | select(.name != null)][0] | "\(.id) \(.cidr)"')
  [ -n "${SUBNET_ID:-}" ] && [ -n "${SUBNET_CIDR:-}" ] || fail "could not read subnet id/CIDR from VPC $VPC_ID"
fi
say "subnet=$SUBNET_ID cidr=$SUBNET_CIDR"

# ------------------------------------------------------------ firewall rules --
# Stateless, allow-only. SSH from the admin IP, 80/443 from the world, and
# nothing else: 5432 stays closed at the cloud edge as well as on the host.
rule() {  # rule NAME SOURCE PORTS
  local name="$1" src="$2" ports="$3"
  local body
  body="$(jq -nc --arg n "$name" --arg p "$PROJECT" --arg v "$VPC_ID" \
    --arg src "$src" --arg dst "$SUBNET_CIDR" --argjson ports "$ports" \
    '{name:$n,project_id:$p,vpc_id:$v,destination_address:$dst,destination_ports:$ports,
      protocol:"tcp",source_address:$src,tags:["production","cropfresh"]}')"
  post "/v1/networking/vpcs/$VPC_ID/firewall_rules" "$body" "firewall $name" >/dev/null
}
if [ "$MODE" = plan ] || [ "$(api GET "/v1/networking/vpcs/$VPC_ID/firewall_rules" | jq '(.items|length) // 0')" -eq 0 ]; then
  rule allow-ssh-admin "$ADMIN_CIDR" '["22"]'
  rule allow-http      "0.0.0.0/0"   '["80"]'
  rule allow-https     "0.0.0.0/0"   '["443"]'
fi

# ------------------------------------------------------------- data volume --
VOL_ID="$(api GET "/v1/compute/volumes?project_id=$PROJECT" | jq -r --arg n "$DB_VOL_NAME" \
  '[.items[]? | select(.name==$n)][0].id // empty')"
if [ -z "$VOL_ID" ]; then
  VOL_JSON="$(jq -nc --arg n "$DB_VOL_NAME" --arg p "$PROJECT" --arg r "$REGION" \
    --argjson s "$DB_VOL_GB" '{name:$n,project_id:$p,region:$r,size:$s,type:"abs",tags:["production","cropfresh","pgdata"]}')"
  post "/v1/compute/volumes" "$VOL_JSON" "create volume $DB_VOL_NAME" >/dev/null
  VOL_ID="$(api GET "/v1/compute/volumes?project_id=$PROJECT" | jq -r --arg n "$DB_VOL_NAME" \
    '[.items[]? | select(.name==$n)][0].id // empty')"
  [ -n "$VOL_ID" ] || fail "volume $DB_VOL_NAME not found after create"
fi
say "data volume=$VOL_ID (${DB_VOL_GB}GB abs)"

# -------------------------------------------------------------------- VM --
VM_ID="$(api GET "/v1/compute/vms?project_id=$PROJECT" | jq -r --arg n "$VM_NAME" \
  '[.items[]? | select(.name==$n)][0].id // empty')"
if [ -z "$VM_ID" ]; then
  VM_JSON="$(jq -nc --arg n "$VM_NAME" --arg p "$PROJECT" --arg r "$REGION" \
    --arg it "$INSTANCE_TYPE" --arg os "$OS_IMAGE" --arg subnet "$SUBNET_ID" \
    --arg key "$SSH_PUBKEY" --argjson boot "$BOOT_GB" --argjson dbsize "$DB_VOL_GB" \
    '{name:$n,project_id:$p,region:$r,instance_type:$it,os_image_name:$os,
      subnet_id:$subnet,public_ip_enabled:true,
      ssh_key:{public_key:$key},
      boot_volume:{size:$boot,type:"abs"},
      data_volume:[{name:"fpi-pgdata",size:$dbsize,type:"abs",tags:["production","cropfresh"]}],
      tags:["production","cropfresh","fpi"]}')"
  post "/v1/compute/vms" "$VM_JSON" "create vm $VM_NAME" >/dev/null
  VM_ID="$(api GET "/v1/compute/vms?project_id=$PROJECT" | jq -r --arg n "$VM_NAME" \
    '[.items[]? | select(.name==$n)][0].id // empty')"
  [ -n "$VM_ID" ] || fail "VM $VM_NAME not found after create"
fi

if [ "$MODE" = plan ]; then
  say "PLAN complete — nothing was created"
  exit 0
fi

VM_JSON_OUT="$(api GET "/v1/compute/vms/$VM_ID")"
echo "$VM_JSON_OUT" | jq '{id,name,status,public_ip,private_ip,instance_type,data_volume_ids}'
say "VM ready. Next:"
echo "   ssh ubuntu@$(echo "$VM_JSON_OUT" | jq -r '.public_ip')"
echo "   sudo bash deploy/nirvana/pg18-abs.sh   # format+mount ABS, install PG18"
echo "Then run deploy/nirvana/restore-fpi.sh and deploy/nirvana/up.sh"
