# Cloud deployment — Nirvana Labs (single VM)

**STATUS:** PROPOSED
**LAST UPDATED:** 2026-12-12
**STATUS EVIDENCE:** Docs-only runbook, not yet executed on Nirvana. 2026-12-10: the deployment source is `v2026.12.10` — CI run `48467160798` is green (165 forecast tests, dashboard build, Hadolint); §3.1 and Appendix A use it. The earlier `v2026.12.05` tag (runs `47482073365` and `47485129939`, 160 tests) remains valid for the 2026-12-05 dump. Validated on 2026-11-30 with Docker Compose v5.8.1 (`docker compose ... config -q` → OK; only Caddy 80/443, API `127.0.0.1:8000`, and DB `127.0.0.1:5433` published, scheduler `FPI_LOG_DIR=/srv/logs`), Caddy v2.11.9 (`caddy validate` → Valid configuration), and `bash -n` on all four scripts. `prune-backups.sh` was tested on 53 synthetic dumps across 2026-08→11 → kept 10 (7 newest + weekly/monthly representatives), removed 43; an empty directory is a no-op. A local PG18.7 `pg_dump -Fc -Z gzip:6` → `pg_restore` round-trip was run on a scratch cluster (2 rows restored). 2026-12-05: a fresh 8,630,604-row dump was created (`fpi-live-20261205.dump`, 921 MB, SHA-256 `38e1ea10…`) and restored on PG18.7 in 5m55s with matching counts; the dump is **public-only** (no Phase 1 masters, no `features`/`backtests`, no TimescaleDB extension), so §7.4 was added and verified on the restored copy: `009`/`010`/`011` apply cleanly and `phase1_build.py --all` built 8,238,442 daily aggregates (the later `012_forecast_accuracy.sql` was applied and checked on the live and scratch clusters). The `timescale/timescaledb:2.32.1-pg18` tag was confirmed on Docker Hub; the live server is PostgreSQL 18.7 and the host's default `pg_dump` is 19.0, so the guide explicitly uses `/usr/lib/postgresql/18/bin/pg_dump` and matching restore clients. Nirvana pricing/instance/region/firewall facts and the VPC/firewall/VM API request shapes were checked at `nirvanalabs.io/pricing` and `docs.nirvanalabs.io` on 2026-11-30 / 2026-12-02. 2026-12-05 (step 10): `run_daily.sh` was run manually on the live 8.6M-row cluster (exit 0; +6,643 rows, latest arrival 2026-12-05); the serving-pair selector now ranks distinct arrival days with ≥37-day history (160 pairs, 95 gate-passing) and `012_forecast_accuracy.sql` adds the live MAPE/MAE views — §8.1–§8.4 document the backtest-first order and the accuracy queries. No VM was provisioned and no command was run against a Nirvana account.

## Revision 2026-12-12 — plain PostgreSQL 18 on the ABS volume (current design)

The architecture below changed for the Nirvana deployment. Where this guide and
the block underneath disagree, the block wins.

| Decision | Now | Was |
|---|---|---|
| Database | PostgreSQL 18 on the **host**, plpgsql only, data dir `/mnt/abs/pgdata` | `timescale/timescaledb:2.32.1-pg18` container |
| Postgres bind | loopback + private compose bridge `172.28.0.1` only | published `127.0.0.1:5433` |
| Table of record | `market_intel.mandi_prices`, district-inclusive key | `public.mandi_prices` |
| Compose services | api, scheduler, dashboard, caddy | + db, redis, minio |
| Backup | host `pg_dump` on the ABS mount | containerised |

Files for this design: `deploy/nirvana/provision.sh` (VPC, firewall, ABS volume,
VM via the documented REST API), `pg18-abs.sh` (format/mount, install PG18,
tune, create role/db, write `/opt/cropfresh/.env`), `restore-fpi.sh` (restore +
dedupe + business-key index), `verify-db.sql` (fail-closed checks),
`docker-compose.prod.yml`, `up.sh`.

Verified on 2026-12-12 against a scratch plain-PG18.7 cluster (`initdb`, no
TimescaleDB): a `market_intel` dump restored **28,241,707 rows**, 2020-01-01 →
2026-12-10, extensions `plpgsql` only, zero `ZZTest*` rows, and every
`arrivals_tonnes` value left NULL (28,241,707/28,241,707) rather than backfilled.

**Two findings that change the runbook:**

1. A `market_intel`-only dump is **not restorable**. `market_intel.mandi_prices`
   carries a normalizer trigger calling `public.fpi_canonical_state()`, so the
   dump must be database-wide (`pg_dump -Fc -d market_intel`, both schemas).
   `restore-fpi.sh` does exactly that.
2. The source table has **no uniqueness on the business key** and holds
   **9 duplicate groups**. `restore-fpi.sh` removes the duplicate rows, then
   creates `ux_mandi_prices_business_key` over
   `(state_name, district_name, market_name, arrival_date, commodity_name,
   variety, grade) NULLS NOT DISTINCT`. A probe index on the un-deduplicated
   copy fails on a real duplicate (e.g. Kerala/Kozhikode/Mukkom Market/2026-11-25),
   so the order matters: dedupe first, index second.

**Still not done:** nothing was provisioned. The `nirvana` CLI is not installed
on this machine and no `NIRVANA_LABS_API_KEY` / `NIRVANA_PROJECT_ID` is set, so
`provision.sh` has never been executed against the API. Run `nirvana --help` on
a machine that has the CLI before using the script.

---

This is the end-to-end guide for putting CropFresh FPI on one Nirvana Labs VM:
provision, harden, restore the real database, start the six-service base stack
plus Caddy with automatic HTTPS, back it up, monitor it, and update it safely.
It also gives the honest cost comparison: Nirvana is a high-IOPS cloud, not the
cheapest VPS, and there are much cheaper options if cost is the only criterion.

> **No GPU is needed.** The forecast models (LightGBM, statsmodels,
> scikit-learn) run on CPU inside the API/scheduler image. Nirvana's N1
> instances are CPU-only AMD EPYC; a GPU would add cost with no benefit here.

---

## 0. The short answer

| Decision | Recommendation |
|---|---|
| Provider shape | One VM, not Kubernetes, not a managed DB |
| Nirvana instance | `n1-standard-2` — 2 vCPU, 8 GB RAM |
| Boot volume | 100 GB ABS (Absolute Block Storage, high IOPS) |
| Region | `us-sva-2` (the only Nirvana Cloud region as of 2026-11-30) |
| OS | Ubuntu 24.04 LTS (Nirvana's current Ubuntu image) |
| Public ports | 22 (your IP only), 80, 443 |
| TLS | Caddy + Let's Encrypt, automatic |
| Database | PostgreSQL 18 + TimescaleDB 2.32.1 in compose, restored from a fresh `pg_dump` |
| Approx. cost | **~$66/month** on-demand; **~$54/month** with the annual plan, plus a little egress |
| Cheapest alternative | Hetzner CX33 (4 vCPU/8 GB/80 GB NVMe) ≈ **$10/month**, or OVHcloud VPS-2 ≈ **₹810/month + GST** (Mumbai often sold out) |

**Do not use 4 GB RAM** to save $12/month. The Next.js production build, the
PostgreSQL working set, and the 22:00 IST daily job overlap; 4 GB + swap is an
OOM risk. 8 GB is the practical minimum.

**Latency warning.** `us-sva-2` is San Jose, California. From India that is
roughly 200–300 ms round-trip. The dashboard is server-rendered, so every page
view pays that latency. If the primary users are farmers in Karnataka, test
this before committing: a Mumbai/Bangalore/Singapore VM will feel materially
faster. Nirvana's value is high-IOPS storage, not India latency.

---

## 1. What you are deploying

```
Browser ──HTTPS──► Caddy (80/443)
                     ├── cropfresh.example.com      → dashboard:3000 (Next.js)
                     └── api.cropfresh.example.com  → api:8000 (FastAPI)
                                                          │
                    ┌─────────────────────────────────────┼──────────────┐
                    ▼                                     ▼              ▼
              scheduler (22:00 IST)                  db (PG18)      redis / minio
              run_daily.sh: ingest → forecast →      TimescaleDB    internal only
              retention → data_health
```

Compose services (all `restart: unless-stopped`): `db`, `redis`, `minio` (Silo
drop-in), `api`, `scheduler`, `dashboard`, plus `caddy` from the cloud overlay.

### Sizing evidence from this repo

- Live DB: `public.mandi_prices` ≈ **4.26M rows** (2023-01 → 2026-11-26), plus
  `daily_mandi_price_aggregates` ≈ **4.1M rows**, 85K data-quality rows, 6.5K
  mandis, feature store, backtests.
- The full 2020–2026 archive is **28.2M rows**, but it lives only in the old
  `backups/market_intel_20261125_*.dump`; the live database does **not** contain
  it. Do not restore that stale dump — see §3.4.
- A fresh custom-format dump is expected to be roughly **0.5–1.5 GB**
  compressed. Upload is a one-time ingress transfer; Nirvana does not charge
  for ingress.
- 100 GB disk holds the DB, the 7 daily + 4 weekly + 3 monthly backups,
  Docker images/build cache, OS, and headroom. 80 GB works but is tight once
  build cache and monthly backups accumulate.

### Why one VM is the right shape here

The stack is already a compose file with health checks and restart policies.
Kubernetes (NKS) would add cost and operational surface for no benefit at this
traffic level. Nirvana has no managed PostgreSQL; the compose `db` service is
the database. A single VM is also the cheapest Nirvana shape that runs the
whole stack.

**This is not HA.** One VM means host failure = downtime. With nightly logical
backups, RPO is up to 24 hours and a rebuild + restore is roughly 30–60 minutes.
If that is unacceptable, the next step is a second VM or a managed database,
which roughly doubles the cost. Decide that explicitly before go-live.

---

## 2. Cost and the honest low-cost comparison

### 2.1 Nirvana, recommended shape

Prices from `nirvanalabs.io/pricing` on 2026-11-30. A billing month is 730
hours. Verify at checkout; annual commitments are 20% off compute, block
storage, and network attachments.

| Item | Rate | Monthly |
|---|---|---:|
| `n1-standard-2` (2 vCPU, 8 GB) | $0.064/hr | $46.72 |
| ABS boot volume, 100 GB | $0.00013/GB-hr | $9.49 |
| Public IPv4 | $0.004/hr | $2.92 |
| VPC (required for the subnet) | $5.00/month | $5.00 |
| Egress, ~20 GB/month | $0.02/GB | $0.40 |
| Object Storage, ~20 GB backups | $0.00013/GB-hr | $1.90 |
| **Total on-demand** | | **≈ $66.43** |
| **Total with annual 20% discount** | | **≈ $53.60** |

The annual figure discounts compute, ABS, the public IPv4, and the VPC
($48/year); egress and Object Storage are not discounted.

Notes:

- 160 GB boot volume instead of 100 GB adds **$5.69/month**.
- `n1-highcpu-2` (2 vCPU, **4 GB**) is $35.04 compute, about **$54.75/month**
  total. It is not recommended for this stack.
- `n1-standard-4` (4 vCPU, 16 GB) is $93.44 compute, about **$113.15/month**
  total. It builds faster and gives the daily job more headroom, but it is
  overkill for 4M rows and low traffic.
- Egress is only $0.02/GB; the dashboard is small. 10,000 visits at ~2 MB each
  is ~20 GB, or $0.40.

### 2.2 The same workload elsewhere

Approximate list prices checked 2026-11-29/30. Taxes, IPv4, backups, and
snapshots vary; verify before buying.

| Provider / plan | Spec | Approx. monthly | Region | Trade-off |
|---|---|---:|---|---|
| **Nirvana `n1-standard-2`** | 2 vCPU / 8 GB / 100 GB ABS | **~$66** | San Jose, US | High-IOPS ABS, one vendor, US-only |
| **Hetzner CX33** | 4 vCPU / 8 GB / 80 GB NVMe | **~$10** (€8.99 incl. IPv4) | Germany / Finland (EU) | 6× cheaper; excellent NVMe; cost-optimized line is often sold out; no India region |
| **OVHcloud VPS-2** | 4 vCPU / 8 GB / 75 GB NVMe | **₹810 + GST** (~₹956, ~$11) | Mumbai (often sold out; Singapore/Sydney fallback) | Cheapest India-region option when in stock; check network quality |
| **DigitalOcean Basic** | 2 vCPU / 4 GB / 80 GB | **$24** | Bangalore | Better latency; 4 GB is tight |
| **DigitalOcean Basic** | 4 vCPU / 8 GB / 160 GB | **$48** | Bangalore | Best “low-cost + India latency” balance |
| **AWS Lightsail** | 2 vCPU / 4 GB / 80 GB | **$24** | Mumbai | Simple; 4 GB tight |
| **Contabo VPS** | 4 vCPU / 8 GB / 200 GB | **~$7–10** | EU/US | Cheap but oversold I/O; not ideal for a DB |
| **Oracle Always Free** | 4 ARM / 24 GB | **$0** | Various | Capacity and ToS risk; not for production |

**Recommendation:**

1. **If Nirvana is mandated:** `n1-standard-2`, 100 GB ABS, ~$66/month. The
   high-IOPS volume is genuinely well-suited to PostgreSQL and the daily
   forecast job.
2. **If lowest cost is the goal and EU latency is acceptable:** Hetzner CX33 at
   ~$10/month. This is the best price/performance for this workload. Hetzner's
   cost-optimized CX line is frequently marked “not available” in 2026, so
   confirm you can actually order one; do not substitute a 4 GB plan.
3. **If Indian users and low cost both matter:** OVHcloud VPS-2 in Mumbai
   (₹810/month + 18% GST ≈ ₹956; Mumbai is frequently sold out, so Singapore
   or Sydney may be the only option) or DigitalOcean Bangalore 4 vCPU/8 GB
   ($48). The latter is more expensive but has a mature console/API and a
   Bangalore region.
4. **Do not** choose a 2 GB or 4 GB plan to save a few dollars. The build and
   daily job will swap or OOM.

If you later move to Nirvana, the compose file, Caddyfile, and backup scripts in
this repo are provider-agnostic; only the VM provisioning and DNS change.

---

## 3. Pre-flight (do this before creating the VM)

### 3.1 Commit and push the exact code you will deploy

The tree is committed and CI is green as of 2026-12-05 (runs `47482073365`
and `48467160798`; the deployment tag is `v2026.12.10`). A cloud server must
still deploy a tested tag, never a dirty tree. On the development machine:

```bash
cd "/home/shrikantha/Projects/Ai Model"
git status --short          # must be empty
git fetch --tags
git tag -a v2026.12.10 -m "step 10: daily cron, verified backups, accuracy"   # only if it does not exist
git push origin v2026.12.10
```

If you make further changes, commit and push them, wait for `ci` to pass, then
create a new tag (for example `v2026.12.15`) and use that tag everywhere below.
If you do not want to commit yet, create a source tarball and copy it to the
VM instead of cloning. Do not deploy an unclean tree.

### 3.2 Decide the two hostnames

Pick:

- dashboard: `cropfresh.example.com`
- API: `api.cropfresh.example.com`

Both need DNS `A` records pointing at the VM's public IPv4. If you use
Cloudflare, set both to **DNS only (grey cloud)** for the first certificate
issuance. Proxying before Caddy has a certificate usually breaks HTTP-01; after
Caddy is working you can enable the proxy with SSL mode **Full (strict)**, or
use a Cloudflare Origin Certificate / DNS-01. See §13.

### 3.3 Generate production secrets

On your laptop, not on the VM:

```bash
openssl rand -hex 32   # POSTGRES_PASSWORD
openssl rand -hex 32   # MINIO_ROOT_PASSWORD
openssl rand -hex 32   # ADMIN_API_TOKEN
```

Use the `DATA_GOV_API_KEY` from your data.gov.in account. Keep all four in a
password manager. Never reuse the dev password `cropfresh-dev-only`.

Why hex: `POSTGRES_PASSWORD` is embedded in `DATABASE_URL`; `@`, `:`, `/`, `?`,
and `#` would need URL-encoding. Hex avoids that class of bug.

### 3.4 Take a fresh dump — and do not use the stale one

The live database is PostgreSQL **18** on `127.0.0.1:5433`. On this machine
`pg_lsclusters` currently shows the PG18 cluster as `down`:

```bash
pg_lsclusters
# Ver Cluster Port Status Owner    Data directory
# 18  main    5433 down   postgres /var/lib/postgresql/18/main
```

Start it the way your local stack normally does. If you use the system cluster:

```bash
sudo pg_ctlcluster 18 main start
pg_isready -h 127.0.0.1 -p 5433
```

If you use the repo's `pgdata/` cluster instead, start that with `pg_ctl -D
pgdata -o "-p 5433" start` (adjust to your setup). The important thing is that
`$DATABASE_URL` points at the **live** database, not a stale copy.

Then take a fresh custom-format dump:

```bash
cd "/home/shrikantha/Projects/Ai Model"
set -a; . ./.env; set +a

# Use the PostgreSQL 18 client, not whatever is first on PATH. On this laptop
# the default pg_dump is 19.0; a PG19 custom archive cannot be read by the
# PG18 pg_restore on the VM.
PG18_BIN=/usr/lib/postgresql/18/bin
"$PG18_BIN/pg_dump" --version      # must print 18.x

pg_isready -h 127.0.0.1 -p 5433
psql "$DATABASE_URL" -P pager=off -c \
  "SELECT count(*) AS rows, max(arrival_date) AS latest FROM mandi_prices;"

mkdir -p backups
DUMP="backups/fpi-live-$(date +%Y%m%d-%H%M%S).dump"
"$PG18_BIN/pg_dump" "$DATABASE_URL" \
  --format=custom --compress=gzip:6 --no-owner --no-privileges \
  --file="$DUMP"
ls -lh "$DUMP"
"$PG18_BIN/pg_restore" --list "$DUMP" | head -20
sha256sum "$DUMP" | tee "$DUMP.sha256"
```

If `/usr/lib/postgresql/18/bin/pg_dump` does not exist, install the matching
client (`sudo apt install postgresql-client-18`) or run the dump from a PG18
environment. Keep the dump and restore clients on the same major version:
custom-format archives from a newer `pg_dump` can be rejected by an older
`pg_restore` with `unsupported version ... in file header`.

Record the row count and latest date; you will compare them on the VM.

The dump taken for this deployment on 2026-12-05 is
`backups/fpi-live-20261205.dump`: **8,630,604** rows, latest arrival
**2026-11-25**, 921 MB, SHA-256
`38e1ea10dffbe35ec6e9917006a470728fbc9cd161b5dc52467f799cf23c7651`. It is a
**public-only** dump: the Phase 1/2/3 schemas are applied after the restore in
§7.4, not carried in this file.

> **Do not restore `backups/market_intel_20261125_*.dump`.** It is from the
> retired `market_intel.*` schema layout, predates the 2026-11-26 public-schema
> alignment and the Phase 1/2/3 tables, and does not represent the live DB. It
> is also the only copy of the 28.2M-row archive, which is a separate data-repair
> task (PLAN §12), not this deployment.
>
> **Do not use `services/forecast/scripts/restore.sh` for this migration.** It
> drops only the `public` schema, but the dump contains several schemas. The
> clean restore in §7 drops and recreates the whole database instead.

### 3.5 Confirm the database versions match

The live server is PostgreSQL 18.7. The base compose file still uses
`timescale/timescaledb:latest-pg16`; CI pins `2.32.1-pg16`. **A PG18 dump cannot
be restored into a PG16 server** — and the dump/restore clients should stay on
the same major version for custom archives. The cloud overlay pins:

```
timescale/timescaledb:2.32.1-pg18
```

This is a deliberate deviation from the base compose file, limited to the
cloud overlay. A follow-up should align the base compose and CI to PG18 so
tests exercise the production major version. See “Conflicts” in the final
report.

---

## 4. Provision the Nirvana resources

Nirvana's dashboard: <https://dashboard.nirvanalabs.io>. API:
<https://api.nirvanalabs.io>. Region: `us-sva-2` (San Jose) as of 2026-11-30.

### 4.0 Account, project, API key

1. Sign in at the dashboard (or create an account).
2. Create or select the **project** that will own the VM, VPC, and backup
   bucket.
3. If you want to use the API, CLI, or Terraform, create an API key with edit
   access to the project's compute and network resources. Store it on your
   laptop, never on the VM. The dashboard flow below needs no API key.
4. Review the billing page before creating anything. The VM, VPC, public IPv4,
   and boot volume all bill hourly/monthly from creation.

### 4.1 Project and VPC

A VM cannot be created without a VPC and subnet.

1. Select the project from §4.0.
2. **Networking → VPCs → Create VPC**:
   - Name: `cropfresh-prod-vpc`
   - Subnet name: `cropfresh-prod-subnet`
   - Region: `us-sva-2`
3. Wait for **Ready**. Note the assigned **subnet CIDR** (e.g.
   `10.128.35.128/25`); the firewall rules need it. Nirvana assigns the CIDR;
   do not guess.

VPC cost is $5/month.

API equivalent (the response is an Operation; poll `GET /v1/operations/{id}`,
then `GET /v1/networking/vpcs` to read the subnet ID and CIDR):

```bash
export NIRVANA_LABS_API_KEY="..."
export PROJECT_ID="..."

curl -sS https://api.nirvanalabs.io/v1/networking/vpcs \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $NIRVANA_LABS_API_KEY" \
  -d '{
    "name": "cropfresh-prod-vpc",
    "project_id": "'"$PROJECT_ID"'",
    "region": "us-sva-2",
    "subnet_name": "cropfresh-prod-subnet",
    "tags": ["production", "cropfresh"]
  }'
```

### 4.2 Firewall rules

Firewall rules are scoped to the VPC, are **stateless**, and unmatched traffic
is denied. There is no direction/action field; a rule allows traffic from
`source_address` to `destination_address` on `destination_ports`. Use the
subnet CIDR from §4.1 as the destination.

Create three rules:

| Name | Protocol | Source | Destination | Ports |
|---|---|---|---|---|
| `allow-ssh-admin` | TCP | **your public IP/32** | subnet CIDR | `22` |
| `allow-http` | TCP | `0.0.0.0/0` | subnet CIDR | `80` |
| `allow-https` | TCP | `0.0.0.0/0` | subnet CIDR | `443` |

Do **not** open 5433, 6379, 9000/9001, 8000, or 3100. The compose overlay keeps
those off the public interface; the cloud firewall is the second layer.

If your ISP gives you a dynamic IP, a `/32` SSH rule will lock you out when it
changes. Use a VPN/office range, or temporarily allow a wider range during
setup and narrow it immediately afterward. You can always edit the rule from
the Nirvana dashboard.

> These rules filter **inbound** traffic only; they do not govern outbound
> apt, Docker, or data.gov.in traffic. If outbound access fails, check DNS and
> the VM's network first. There is no `direction` or `action` field: a rule
> always means `source_address` → `destination_address` on the listed ports.

API equivalent:

```bash
export VPC_ID="..."
export ADMIN_IP="$(curl -fsS https://api.ipify.org)/32"
export SUBNET_CIDR="10.x.y.z/25"        # from the VPC, not guessed

rule() {
  curl -sS "https://api.nirvanalabs.io/v1/networking/vpcs/$VPC_ID/firewall_rules" \
    -H 'Content-Type: application/json' \
    -H "Authorization: Bearer $NIRVANA_LABS_API_KEY" \
    -d "{\"name\":\"$1\",\"protocol\":\"tcp\",\"source_address\":\"$2\",\"destination_address\":\"$SUBNET_CIDR\",\"destination_ports\":[\"$3\"],\"tags\":[\"production\"]}"
}

rule allow-ssh-admin "$ADMIN_IP" 22
rule allow-http 0.0.0.0/0 80
rule allow-https 0.0.0.0/0 443
```

### 4.3 Create the VM

**Compute → VMs → Create VM**:

| Field | Value |
|---|---|
| Name | `cropfresh-prod-1` |
| Region | `us-sva-2` |
| OS Image | current **Ubuntu 24.04 LTS** (`ubuntu-noble-*`) |
| SSH Public Key | your `~/.ssh/id_ed25519.pub` (or upload the key) |
| vCPU | `2` |
| Memory | `8` GB |
| Boot Volume Type | `ABS` |
| Boot Volume Size | `100` GB |
| Subnet | `cropfresh-prod-subnet` |
| Enable public IP | **checked** |
| Tags | `production`, `cropfresh`, `fpi` |

Click **Create** and wait for **Ready**. Note the public IPv4.

The equivalent REST request (from Nirvana's field reference) is:

```bash
export NIRVANA_LABS_API_KEY="REPLACE_WITH_YOUR_API_KEY"
export PROJECT_ID="..."
export SUBNET_ID="..."

curl -sS https://api.nirvanalabs.io/v1/compute/vms \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $NIRVANA_LABS_API_KEY" \
  -d '{
    "boot_volume": { "size": 100, "type": "abs" },
    "instance_type": "n1-standard-2",
    "name": "cropfresh-prod-1",
    "os_image_name": "ubuntu-noble-YYYY-MM-DD",
    "project_id": "'"$PROJECT_ID"'",
    "public_ip_enabled": true,
    "region": "us-sva-2",
    "ssh_key": { "public_key": "ssh-ed25519 AAAA... you@example.com" },
    "subnet_id": "'"$SUBNET_ID"'",
    "tags": ["production", "cropfresh", "fpi"]
  }'
```

`os_image_name` embeds a publish date and changes; copy the exact current value
from the dashboard rather than guessing. For a Terraform version, Nirvana
publishes a validated VPC + firewall + VM example at
<https://docs.nirvanalabs.io/sdks/terraform/compute-examples/>; it uses
`n1-standard-2`, a 64 GB boot volume (change to 100), and a `data_volumes`
example.

### 4.4 DNS

Create the two `A` records at your DNS provider:

```
cropfresh.example.com      A   <VM_PUBLIC_IP>   TTL 300
api.cropfresh.example.com  A   <VM_PUBLIC_IP>   TTL 300
```

Verify before starting Caddy:

```bash
dig +short cropfresh.example.com
dig +short api.cropfresh.example.com
```

Both must return the VM IP. If you use Cloudflare, start with the grey cloud
(DNS only), then see §13 for proxying.

---

## 5. First boot and host hardening

SSH in as the image's Ubuntu user (Nirvana's Terraform example uses `ubuntu`):

```bash
ssh ubuntu@<VM_PUBLIC_IP>
```

Optionally verify key-only auth before changing anything:

```bash
sudo sshd -T | grep -E 'passwordauthentication|permitrootlogin'
```

Clone the repo first, then run the bootstrap script. The script installs Docker
Engine + compose plugin, PostgreSQL 18 client, 4 GB swap, fail2ban, cron,
unattended-upgrades, rclone, and sets the timezone to Asia/Kolkata. It does not
touch the cloud firewall.

```bash
# The minimal image may not include git, and bootstrap.sh lives in the repo.
sudo apt-get update && sudo apt-get install -y git

# A read-only GitHub deploy key is better than a PAT in the remote URL.
ssh-keygen -t ed25519 -C "cropfresh-prod" -f ~/.ssh/github_deploy -N ""
cat ~/.ssh/github_deploy.pub
# GitHub → repo → Settings → Deploy keys → Add deploy key (read-only)

sudo install -d -o ubuntu -g ubuntu /opt/cropfresh
GIT_SSH_COMMAND="ssh -i ~/.ssh/github_deploy -o IdentitiesOnly=yes" \
  git clone git@github.com:cropfresh/FUTURE-PRICE-INTELLIGENCE.git /opt/cropfresh
cd /opt/cropfresh
git checkout v2026.12.10

sudo bash deploy/nirvana/bootstrap.sh
```

After it finishes, log out and back in (or `newgrp docker`) so the `docker`
group applies, then verify:

```bash
docker version
docker compose version
free -h
swapon --show
timedatectl
psql --version          # must be 18.x
```

Expected: 8 GB RAM, 4 GB swap, Docker Engine + Compose v2/v5 plugin, IST
timezone, `psql` 18.

### 5.1 Harden SSH

Do this only after confirming key-based login works. Keep the current session
open until a second, key-only login succeeds.

```bash
sudo cp /etc/ssh/sshd_config /etc/ssh/sshd_config.bak
sudo sed -i -E 's/^#?PasswordAuthentication .*/PasswordAuthentication no/' /etc/ssh/sshd_config
sudo sed -i -E 's/^#?KbdInteractiveAuthentication .*/KbdInteractiveAuthentication no/' /etc/ssh/sshd_config
sudo sed -i -E 's/^#?PermitRootLogin .*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
sudo sshd -t
sudo systemctl reload ssh

sudo sshd -T | grep -E 'passwordauthentication|kbdinteractiveauthentication|permitrootlogin'
```

Ubuntu cloud images sometimes put overrides in `/etc/ssh/sshd_config.d/`; the
`sshd -T` output is the effective configuration. If a drop-in still enables
passwords, edit that file too.

### 5.2 Do not use ufw as the primary firewall

Docker publishes ports through its own iptables rules and can bypass `ufw`.
The authoritative boundary here is the Nirvana VPC firewall plus the overlay,
which publishes only Caddy 80/443 plus **localhost-only** API and DB ports.
You can add `ufw` for non-Docker services if you want, but it will not reliably
protect Docker-published ports. Verify with:

```bash
sudo ss -lntp
```

You should see `22`, `80`, `443` public, and `8000`/`5433` bound to
`127.0.0.1` only (`ss` shows `127.0.0.1:8000` and `127.0.0.1:5433`). Nothing
else should be public.

---

## 6. Configure and build

### 6.1 Create the production `.env`

```bash
cd /opt/cropfresh
cp deploy/nirvana/.env.cloud.example .env
chmod 600 .env
nano .env
```

Fill:

- `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`, `ADMIN_API_TOKEN` — the hex
  values from §3.3.
- `DATA_GOV_API_KEY` — your registered data.gov.in key.
- `FPI_DOMAIN`, `API_DOMAIN`, `ACME_EMAIL`.
- `CORS_ORIGINS` — the two `https://` hostnames.
- `FPI_OFFSITE_REMOTE` if you will use Nirvana Object Storage for backups.

Do not put `DATABASE_URL` in `.env` for compose; the api/scheduler get their
internal URL from `docker-compose.yml`, and the host tools construct the
`127.0.0.1:5433` URL in §7.

### 6.2 Validate the compose merge

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml config -q
echo $?
```

`0` means the overlay parsed. This command prints secrets if run without `-q`;
do not paste its full output into a ticket.

Check the exposed ports without printing secrets:

```bash
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  config --format json 2>/dev/null |
python3 -c '
import json,sys
d=json.load(sys.stdin)
for n,s in sorted(d["services"].items()):
    print(n, [(p.get("published"), p.get("host_ip"), p.get("target")) for p in s.get("ports",[])])
'
```

Expected: `caddy` 80/443; `api` (`8000`, `127.0.0.1`, `8000`); `db`
(`5433`, `127.0.0.1`, `5432`); everything else empty.

### 6.3 Build sequentially (2 vCPU / 8 GB)

Building the Python API image and the Next.js image at the same time can exhaust
RAM. Build one at a time, with swap:

```bash
cd /opt/cropfresh
COMPOSE_PARALLEL_LIMIT=1 \
  docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  build api

COMPOSE_PARALLEL_LIMIT=1 \
  docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  build dashboard

# scheduler uses the same ./services/forecast context; this is mostly cache
COMPOSE_PARALLEL_LIMIT=1 \
  docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  build scheduler
```

First build on 2 vCPU typically takes 10–25 minutes. If the kernel OOM-killer
fires, confirm swap is active (§5) and retry; do not add `-j` parallelism.

---

## 7. Restore the live database

### 7.1 Start only the database

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d db
until pg_isready -h 127.0.0.1 -p 5433 -U cropfresh -d market_intel; do sleep 2; done
```

The first start runs `db/init/*.sql` into an empty volume. We are about to
replace that database with the dump, so this is just a bootstrap.

If this VM previously ran the base compose file, its `pgdata` volume was
initialized by PostgreSQL 16 and the PG18 container will refuse to start. This
guide assumes a fresh VM; on a reused VM, move the old volume aside (or run
`docker compose down -v`, which deletes its data) before continuing.

### 7.2 Upload the dump

From the laptop:

```bash
cd "/home/shrikantha/Projects/Ai Model"
DUMP="$(ls -1t backups/fpi-live-*.dump | head -1)"
sha256sum "$DUMP"
ssh ubuntu@<VM_PUBLIC_IP> 'mkdir -p /opt/cropfresh/backups'
rsync -avP --partial "$DUMP" ubuntu@<VM_PUBLIC_IP>:/opt/cropfresh/backups/
```

Ingress is free. If your residential upload is slow, upload the dump to a
Nirvana Object Storage bucket from the laptop and pull it from the VM; transfers
between Nirvana IPs are free. See §9.3 for rclone.

On the VM, verify the checksum before restoring:

```bash
cd /opt/cropfresh
sha256sum backups/fpi-live-*.dump
```

### 7.3 Clean restore

Stop everything that could hold a connection:

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  stop caddy dashboard api scheduler
```

Build the connection URLs from `.env` (the password is hex, so no URL escaping):

```bash
set -a; . ./.env; set +a
export DB_HOST_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/postgres"
export DATABASE_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/market_intel"
export DUMP="$(ls -1t backups/fpi-live-*.dump | head -1)"
```

Drop and recreate the database. This is the step that makes the restore clean;
`WITH (FORCE)` disconnects the health check:

```bash
psql "$DB_HOST_URL" -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS market_intel WITH (FORCE);"
psql "$DB_HOST_URL" -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE market_intel OWNER cropfresh;"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -c "SELECT timescaledb_pre_restore();"

pg_restore --no-owner --no-privileges --exit-on-error \
  --dbname="$DATABASE_URL" "$DUMP"

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -c "SELECT timescaledb_post_restore();"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "ANALYZE;"
```

Notes:

- `timescaledb_pre_restore()` / `post_restore()` are required when the target
  has TimescaleDB. If the source was plain PostgreSQL, they are harmless.
- `--exit-on-error` is intentional: a partial restore is worse than a failed
  one. If it fails, recreate the empty database and retry after fixing the
  cause.
- An 8–9M-row database typically restores in 20–60 minutes on 2 vCPU (the
  2026-12-05 dump took ~6 minutes on a local NVMe). Do not interrupt it.
- **The 2026-12-05 dump is public-only.** It carries `mandi_prices`,
  `mandi_geo`, `model_selection`, `price_forecasts` and the other app tables,
  but **not** the Phase 1 masters (`state_master`, `district_master`,
  `commodity_master`, `mandi_master`, `daily_mandi_price_aggregates`), the
  `features`/`backtests` schemas, or the TimescaleDB extension (the source is
  plain PostgreSQL 18). §7.4 applies the idempotent 009–012 migrations and
  rebuilds Phase 1 before the app is served. Do not apply 008; 010 supersedes
  it. For a later release with a new `db/init/NNN` file, apply only that file.

### 7.4 Apply missing schemas and rebuild Phase 1

The 2026-12-05 dump is public-only (see §7.3), so apply the idempotent
Phase 1/2/3 + accuracy migrations and rebuild the masters and daily aggregates
before serving traffic. Run the build inside the API image, which has the
Python dependencies:

```bash
cd /opt/cropfresh
for f in 009_phase1_data_foundation.sql \
         010_phase2_feature_pipeline.sql \
         011_phase3_baselines.sql \
         012_forecast_accuracy.sql; do
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "db/init/$f"
done

docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  run --rm --no-deps api python scripts/phase1_build.py --all
```

`012` adds the live-accuracy views (`backtests.v_forecast_vs_actual`,
`v_forecast_accuracy`, `v_forecast_accuracy_by_commodity`) and the unique
index that makes `forecast_evaluations` idempotent. It is safe to re-apply.

The build reads ~8.6M raw rows and writes ~8.2M daily aggregates; on 2 vCPU it
takes roughly 10–30 minutes. It is idempotent, so a retry is safe. Expected
output ends with:

```
masters: built state/district/commodity/mandi masters
dq: rebuilt commodity_mandi_data_quality
aggregates: 8238442 daily rows in daily_mandi_price_aggregates
```

The exact aggregate count depends on the dump. Do not skip this step: the crop
view, the market endpoints and the feature build all read
`public.*_master` / `public.daily_mandi_price_aggregates`.

### 7.5 Verify the restore

```bash
psql "$DATABASE_URL" -P pager=off -c \
  "SELECT count(*) AS rows, max(arrival_date) AS latest FROM mandi_prices;"

psql "$DATABASE_URL" -P pager=off -c \
  "SELECT count(*) AS forecasts FROM price_forecasts;"

psql "$DATABASE_URL" -P pager=off -c \
  "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb';"

psql "$DATABASE_URL" -P pager=off -c \
  "SELECT table_schema, table_name FROM information_schema.tables
   WHERE table_schema IN ('public','features','backtests')
   ORDER BY 1,2 LIMIT 40;"

psql "$DATABASE_URL" -P pager=off -c \
  "SELECT (SELECT count(*) FROM state_master) AS states,
          (SELECT count(*) FROM mandi_master) AS mandis,
          (SELECT count(*) FROM daily_mandi_price_aggregates) AS aggregates;"

psql "$DATABASE_URL" -P pager=off -c \
  "SELECT count(*) AS evaluated_forecasts FROM backtests.v_forecast_vs_actual;"
```

Compare `mandi_prices` rows and `max(arrival_date)` with the values recorded on
the laptop in §3.4. They must match. If they do not, stop and re-check whether
you dumped the live DB or a stale copy. `states`, `mandis` and `aggregates` must
be non-zero; `features` and `backtests` must contain tables after §7.4. The
accuracy view is legitimately empty right after a restore — evaluations appear
the day after forecasts target a date (§8.4).

---

## 8. Start the stack and smoke-test

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml ps
```

Wait for `db` healthy, `api` healthy, `scheduler` healthy (heartbeat < 26 h),
and `caddy` running. Then:

```bash
set -a; . ./.env; set +a

curl -fsS "https://${FPI_DOMAIN}/" -o /dev/null -w 'dashboard %{http_code}\n'
curl -fsS "https://${FPI_DOMAIN}/forecast" -o /dev/null -w 'forecast %{http_code}\n'

curl -fsS "https://${API_DOMAIN}/admin/health" |
  jq '{status, db_ok: .db.ok, latest: .db.mandi_prices.latest_arrival_date,
       rows: .db.mandi_prices.rows, alerts: .db.recent_alerts}'

curl -fsS "https://${API_DOMAIN}/api/v1/commodities" |
  jq '.commodities | length'

curl -fsS "https://${API_DOMAIN}/api/v1/prices/current?limit=1" | jq .
```

Caddy obtains certificates on first start. If it cannot, check §13 before
changing anything.

### 8.1 Backtest the serving pairs once

The daily job only forecasts pairs with a passing backtest row in
`model_selection` (that is the honesty gate). A restored dump carries the
source machine's rows, which may cover pairs that are no longer active. Run the
recent backtest once before the first daily run, then repeat it weekly (for
example Monday at 22:00 IST); the scheduler itself only runs the daily job:

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  run --rm --no-deps api python scripts/backtest.py \
  --top 300 --folds 4 --recent-days 14
```

It ranks pairs by distinct arrival days with enough history (≥37 days), so new
mandis with many varieties but little history do not crowd out forecastable
pairs. Expected output is a single dict ending
`'gate_passing': <n>`. A quick smoke test that skips the gate is
`FPI_SERVE_UNGATED=1` on the daily job, but those rows are marked `UNTESTED` and
must not be presented as validated.

### 8.2 Run the daily job once

This verifies ingestion, forecasting, retention, and data health end to end.
Avoid starting it between 21:55 and 22:20 IST, when the scheduler may be running
its own job:

```bash
cd /opt/cropfresh
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  exec scheduler bash scripts/run_daily.sh
```

It can take several minutes (the feed is fetched from offset 0 and is
idempotent). Then inspect the job log — `scheduler_heartbeat` only proves the
scheduler process is alive, and a manual `run_daily.sh` does not update it:

```bash
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  logs --tail=100 scheduler
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  exec scheduler tail -n 40 /srv/logs/fpi_daily.log
```

The log must end with `=== ... done ===` and no `run_daily.sh failed` line.

### 8.3 Populate futures (optional, one-off)

The dashboard futures strip reads `futures_prices`. The daily job does not
ingest NCDEX, so the table stays empty until you call the admin endpoint:

```bash
set -a; . ./.env; set +a
curl -fsS -X POST "https://${API_DOMAIN}/admin/ingest/ncdex?days=1" \
  -H "X-Admin-Token: ${ADMIN_API_TOKEN}" | jq .
```

Futures are exchange-traded contract prices, never mandi/farmer prices or
forecasts. The real-data test
`tests/test_dashboard_contract.py::FuturesContract` needs at least one row; the
crop-view happy-path tests need fresh arrivals from §8.2. Both are expected to
fail on a just-restored database until those two steps run.

### 8.4 Accuracy tracking (forecast vs actual)

Every daily run stores forecasts in `price_forecasts`, then
`engine.evaluate_yesterday()` scores the forecasts whose target date was
yesterday and writes one row per forecast to `forecast_evaluations`. The actual
is the same daily aggregate the model was fitted on (mean modal price, or
arrival-weighted VWAP when `arrivals_tonnes` is present) — not a raw
variety/grade row, which can appear several times per pair/date.

`db/init/012_forecast_accuracy.sql` exposes the comparison in the `backtests`
schema, next to the offline baseline results:

| Object | Grain | Contents |
|---|---|---|
| `backtests.v_forecast_vs_actual` | one row per evaluated forecast | commodity, mandi, target date, model, horizon, forecast, actual, signed error, absolute error, absolute percentage error |
| `backtests.v_forecast_accuracy` | commodity × model × horizon | n, MAE, MAPE, median APE, first/last date |
| `backtests.v_forecast_accuracy_by_commodity` | commodity | n, MAE, MAPE, first/last date |

The offline `backtests.baseline_*` tables remain the walk-forward model-selection
evidence; these views are the live, out-of-sample record.

```sql
-- Per commodity, last 30 days
SELECT commodity, count(*) AS n,
       round(avg(abs_error)::numeric, 2) AS mae,
       round((avg(abs_error / NULLIF(actual_price, 0)) * 100)::numeric, 2)
           AS mape_pct
FROM backtests.v_forecast_vs_actual
WHERE forecast_for_date >= current_date - 30
GROUP BY commodity
ORDER BY mape_pct NULLS LAST, commodity;

-- Side-by-side for one pair
SELECT forecast_for_date, model, horizon_days, forecast_price, actual_price,
       error, abs_pct_error
FROM backtests.v_forecast_vs_actual
WHERE commodity = 'Tomato' AND mandi = '...'
ORDER BY forecast_for_date DESC
LIMIT 30;
```

Print the per-commodity table from the scheduler:

```bash
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  exec scheduler python scripts/accuracy_report.py --days 30
```

`run_daily.sh` appends this report to `/srv/logs/fpi_daily.log` every day. The
first days after deployment show no evaluations by design: a forecast made
today targets tomorrow and is scored only once that date's actual arrives.

---

## 9. Backups

### 9.1 Nightly logical backup

`deploy/nirvana/backup-cron.sh` reuses the tested
`services/forecast/scripts/backup.sh` (gzip integrity + size check, then the
documented **7 daily / 4 weekly / 3 monthly** retention) and runs
`deploy/nirvana/prune-backups.sh` again for the same retention plus the offsite
copy. Both scripts are space-safe and idempotent, so the second prune is
harmless. The backup runs on the host with the PostgreSQL 18 client and the
localhost-only DB port.

Test it manually first:

```bash
cd /opt/cropfresh
./deploy/nirvana/backup-cron.sh
ls -lh backups/
gunzip -t backups/fpi-db-*.sql.gz
./deploy/nirvana/prune-backups.sh backups   # prints kept/removed counts
```

Install the cron entry as `ubuntu` (host timezone is IST after bootstrap):

```bash
crontab -e
```

```cron
0 2 * * * /opt/cropfresh/deploy/nirvana/backup-cron.sh >> /home/ubuntu/fpi-backup.log 2>&1
```

This runs at 02:00 IST, after the previous evening's 22:00 IST forecast job and
before the next one. It is independent of
the scheduler: the scheduler does **not** call `backup.sh` today. The log path
is under `/home/ubuntu` because an `ubuntu` cron job cannot create files in
`/var/log` without extra permissions.

### 9.2 Verify a restore (quarterly)

Do this on a scratch database, never the live one:

```bash
cd /opt/cropfresh
set -a; . ./.env; set +a
export DB_HOST_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/postgres"
export TEST_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/market_intel_restore_test"

psql "$DB_HOST_URL" -c "DROP DATABASE IF EXISTS market_intel_restore_test WITH (FORCE);"
psql "$DB_HOST_URL" -c "CREATE DATABASE market_intel_restore_test OWNER cropfresh;"
psql "$TEST_URL" -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
psql "$TEST_URL" -c "SELECT timescaledb_pre_restore();"
gunzip -c "$(ls -1t backups/fpi-db-*.sql.gz | head -1)" |
  psql "$TEST_URL" -v ON_ERROR_STOP=1 -q
psql "$TEST_URL" -c "SELECT timescaledb_post_restore();"
psql "$TEST_URL" -c "SELECT count(*) FROM mandi_prices;"
psql "$DB_HOST_URL" -c "DROP DATABASE market_intel_restore_test WITH (FORCE);"
```

The plain-SQL backup from `backup.sh` contains `CREATE SCHEMA`/tables, so the
scratch database must be empty (as above). This is also why `restore.sh` only
dropping `public` is not enough for a full multi-schema dump.

### 9.3 Offsite copy (Nirvana Object Storage)

Nirvana Object Storage is S3-compatible, $0.0949/GB-month, path-style, endpoint
`https://s3.sva2.nirvanacloud.io`, signing region `us-east-1`. Transfers between
Nirvana IPs are free; external egress is $0.02/GB.

1. Create a bucket (e.g. `cropfresh-backups`) in `us-sva-2`.
2. Create an access key in the same project/region; save the secret once.
3. On the VM, configure rclone (as `ubuntu`):

```bash
rclone config create nirvana s3 \
  provider=Other \
  access_key_id=<access_key> \
  secret_access_key=<secret> \
  endpoint=https://s3.sva2.nirvanacloud.io \
  region=us-east-1 \
  force_path_style=true

rclone lsd nirvana:
```

4. In `.env`, set:

```bash
FPI_OFFSITE_REMOTE=nirvana:cropfresh-backups/db
```

5. Run `./deploy/nirvana/backup-cron.sh` once and confirm `rclone ls
   nirvana:cropfresh-backups/db`. The wrapper uses `rclone sync` against the
   retained set (at most 14 dumps), so the bucket does not grow forever; it
   skips the sync if the local backup directory somehow has no dumps.

If you prefer a cheaper offsite target, Backblaze B2 or Cloudflare R2 work with
the same `rclone copy` line; only the rclone remote changes. Do not leave the
only copy on the same VM.

---

## 10. Monitoring and alerting

### 10.1 UptimeRobot (free)

Create two HTTP(s) monitors, 5-minute interval:

| Monitor | URL | Alert condition |
|---|---|---|
| Dashboard | `https://cropfresh.example.com/` | non-2xx / timeout |
| API + DB | `https://api.cropfresh.example.com/admin/health` | keyword `"ok": true` (the `db` block; the top-level `status` stays `ok` even when the DB is down) |

`/admin/health` is public by design (aggregates only). Caddy allows that one
path and blocks the other `/admin/*` mutations from the internet.

### 10.2 Healthchecks.io for the backup and disk

Create a check (period 1 day, grace 2 hours). Add to the cron line:

```cron
0 2 * * * /opt/cropfresh/deploy/nirvana/backup-cron.sh >> /home/ubuntu/fpi-backup.log 2>&1 && curl -fsS -m 10 https://hc-ping.com/<uuid> >/dev/null || curl -fsS -m 10 https://hc-ping.com/<uuid>/fail >/dev/null
```

`deploy/nirvana/healthcheck.sh` also checks the dashboard, `/admin/health`,
and disk usage (<85%) and pings Healthchecks.io. Run it every 15 minutes from
cron if you want disk alerts:

```cron
*/15 * * * * FPI_BASE_URL=https://cropfresh.example.com FPI_API_BASE_URL=https://api.cropfresh.example.com HC_URL=https://hc-ping.com/<uuid> /opt/cropfresh/deploy/nirvana/healthcheck.sh >> /home/ubuntu/fpi-health.log 2>&1
```

### 10.3 Nirvana metrics

The VM detail page shows CPU, RAM, storage, and bandwidth. Check it after the
first daily job; if RAM stays near 8 GB or CPU pegs for long periods, move to
`n1-standard-4` (4 vCPU/16 GB) or optimize the job before scaling traffic.

Also watch:

```bash
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml ps
df -h /
docker system df
```

---

## 11. Updates and rollback

### 11.1 Normal release

```bash
cd /opt/cropfresh
git fetch --tags
git checkout v2026.12.15          # the tag you tested

# 1. backup before changing anything
./deploy/nirvana/backup-cron.sh

# 2. build sequentially
COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build

# 3. if the release adds db/init/NNN_*.sql, apply only the new file(s):
set -a; . ./.env; set +a
export DATABASE_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/market_intel"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/init/NNN_new_migration.sql

# 4. roll the app
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml restart caddy

# 5. smoke test (uses FPI_DOMAIN / API_DOMAIN loaded in step 3)
curl -fsS "https://${API_DOMAIN}/admin/health" | jq '.status, .db.ok'
```

`db/init/*.sql` is **not** re-run automatically on an existing volume. This is
the one manual migration step in the release process. Apply files in numeric
order, and only the ones added since the previous tag:

```bash
git diff --name-only <old-tag>..<new-tag> -- db/init
```

### 11.2 Rollback

```bash
cd /opt/cropfresh
git checkout <last-good-tag>
COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml restart caddy
```

If the bad release changed data or schema, restore the pre-release backup with
the plain-SQL flow in §9.2, using the `fpi-db-*.sql.gz` file it names and
`market_intel` in place of the scratch database (not the custom-format
`fpi-live-*.dump` flow in §7.3). Logical restore loses everything written after
that dump; for this app the RPO is the nightly backup, so schedule risky
releases just after 02:00 IST.

### 11.3 Monthly hygiene

```bash
sudo apt-get update && sudo apt-get upgrade -y
COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build --pull
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d
docker image prune -f
docker builder prune -f --filter until=168h
```

Review `docker compose ps`, `df -h`, `/admin/health`, and a fresh restore drill.

---

## 12. Security checklist

- [ ] Nirvana firewall: 22 only from your admin IP/32; 80/443 from the world;
      nothing else. 5433/8000 are loopback-only; 6379/9000/9001/3100 have no
      host listener at all.
- [ ] `ss -lntp` shows 5433 and 8000 bound to `127.0.0.1`, not `0.0.0.0`.
- [ ] `.env` is `600`, owned by the deploy user; not in git.
- [ ] `ADMIN_API_TOKEN` is 32 random bytes (64 hex chars), stored in a password
      manager; rotate it if it ever appears in a log or ticket.
- [ ] Caddy blocks `/admin/*` except `/admin/health`; manual admin calls go
      through an SSH tunnel.
- [ ] HTTPS only; HSTS enabled by Caddy; certificates auto-renew.
- [ ] SSH key-only; no root password login; fail2ban active.
- [ ] `unattended-upgrades` active; Docker images rebuilt monthly.
- [ ] Nirvana API key scoped to the project, expires within a year, stored
      outside the VM; object-storage keys separate and rotated.
- [ ] Backups are offsite, integrity-checked, and restore-tested.
- [ ] Billing reviewed in the Nirvana dashboard after the first day; unused
      VMs/volumes deleted (a forgotten VM is the main cost risk).

### Manual admin call over SSH

```bash
ssh -L 8000:127.0.0.1:8000 ubuntu@<VM_PUBLIC_IP>
# in another terminal, on your laptop:
curl -X POST -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  http://127.0.0.1:8000/admin/forecast/run
```

---

## 13. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `yaml: unknown anchor '!reset'` or ports still published | Docker Compose < 2.24. Upgrade the compose plugin (`docker compose version`). The overlay was validated with v5.8.1. |
| Build killed, `exit 137` | OOM. Confirm 4 GB swap (`swapon --show`), build sequentially with `COMPOSE_PARALLEL_LIMIT=1`, do not build api and dashboard together. 8 GB is the minimum. |
| `Caddy` cannot get a certificate | DNS not pointing at the VM, port 80 blocked, or Cloudflare proxying/redirecting. `dig +short` both names; check `docker compose logs caddy`; set Cloudflare to DNS-only until the cert is issued. |
| `pg_restore: unsupported version (...) in file header` | The dump was written by a newer PostgreSQL client than the target `pg_restore`. Dump with PG18's `pg_dump` (`/usr/lib/postgresql/18/bin/pg_dump`) and restore with PG18. See §3.4. |
| `server version mismatch` / restore fails on PG16 | You are using the base compose db image. Use the cloud overlay (it pins PG18). |
| `database "market_intel" is being accessed by other users` | Stop api/scheduler/dashboard; `DROP DATABASE ... WITH (FORCE)`. |
| Dashboard 502 / API unreachable | `docker compose logs api dashboard`; check `db` health; check `FPI_API_URL=http://api:8000`; restart Caddy after recreating upstream containers. |
| Dashboard 500 after deploy | `docker compose logs dashboard`; rebuild the dashboard image; confirm the build completed without OOM. |
| Scheduler not running / heartbeat stale | `docker compose ps`, `docker compose logs scheduler`; check `FPI_RUN_HOUR_IST`, container timezone, and that `/srv/logs` is writable by the `fpi` user. |
| `permission denied` on Docker | `newgrp docker` or log out/in after `bootstrap.sh`. |
| `psql: could not connect` on host | DB not up or port not bound. `docker compose ps db`, `ss -lntp | grep 5433`; the port is localhost-only by design. |
| Disk full | `docker system df`; prune images/build cache; reduce backup retention; expand the ABS volume in Nirvana and resize the filesystem. |
| API slow from India | Expected on `us-sva-2`. Use Cloudflare for static assets, or move the VM to a Mumbai/Bangalore/Singapore provider. |
| Caddy 403 on `/admin/...` | Intentional. Use the SSH tunnel in §12; `/admin/health` is the only public admin path. |
| MinIO console unreachable | Intentional: the overlay removes 9000/9001. Use `docker compose exec minio ...` or an SSH tunnel if you really need the console. |

---

## 14. Go-live checklist

- [ ] `git status` clean on the VM; the checked-out tag matches the tested commit.
- [ ] `.env` filled, `chmod 600`, secrets are production-only (not dev values).
- [ ] DNS both names resolve to the VM; Caddy has valid certificates.
- [ ] `docker compose ps`: db/api/scheduler healthy, dashboard/caddy running.
- [ ] `/admin/health`: `status: ok`, `db.ok: true`, row count and latest date
      match the source dump.
- [ ] `009`/`010`/`011` applied and `phase1_build.py --all` completed; masters
      and daily aggregates are non-zero.
- [ ] Dashboard `/`, `/forecast`, `/crop-view` load on a phone-sized viewport.
- [ ] API `/api/v1/commodities`, `/prices/current`, `/forecasts`, `/crop-view`
      return honest data (dates present, no invented prices).
- [ ] One manual `run_daily.sh` completes; scheduler heartbeat is fresh.
- [ ] Nightly backup ran; `gunzip -t` passes; offsite copy exists.
- [ ] A scratch restore drill passed.
- [ ] UptimeRobot + Healthchecks.io alerts reach a human.
- [ ] Nirvana billing alert set.
- [ ] README/PLAN status updated from “deploy pending” to “deployed” with the
      date, VM shape, and cost.

---

## Appendix A — full command sequence (copy-paste)

```bash
# ---------- on the laptop ----------
cd "/home/shrikantha/Projects/Ai Model"
git status --short              # must be clean; commit + tag first (see §3.1)
git push origin main
git push origin v2026.12.10
set -a; . ./.env; set +a
PG18_BIN=/usr/lib/postgresql/18/bin
"$PG18_BIN/pg_dump" --version
pg_isready -h 127.0.0.1 -p 5433
DUMP="backups/fpi-live-$(date +%Y%m%d-%H%M%S).dump"
"$PG18_BIN/pg_dump" "$DATABASE_URL" -Fc -Z gzip:6 --no-owner --no-privileges -f "$DUMP"
sha256sum "$DUMP"
ssh ubuntu@<VM_IP> 'mkdir -p /opt/cropfresh/backups'
rsync -avP --partial "$DUMP" ubuntu@<VM_IP>:/opt/cropfresh/backups/

# ---------- on the VM ----------
ssh ubuntu@<VM_PUBLIC_IP>
sudo apt-get update && sudo apt-get install -y git
# deploy key + clone as in §5, then:
cd /opt/cropfresh && git checkout v2026.12.10
sudo bash deploy/nirvana/bootstrap.sh
# log out/in, then:
cd /opt/cropfresh
cp deploy/nirvana/.env.cloud.example .env && chmod 600 .env && nano .env
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml config -q

COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build api
COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build dashboard
COMPOSE_PARALLEL_LIMIT=1 docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml build scheduler

docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d db
until pg_isready -h 127.0.0.1 -p 5433 -U cropfresh -d market_intel; do sleep 2; done

set -a; . ./.env; set +a
export DB_HOST_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/postgres"
export DATABASE_URL="postgres://cropfresh:${POSTGRES_PASSWORD}@127.0.0.1:5433/market_intel"
export DUMP="$(ls -1t backups/fpi-live-*.dump | head -1)"

docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml stop caddy dashboard api scheduler
psql "$DB_HOST_URL" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS market_intel WITH (FORCE);"
psql "$DB_HOST_URL" -v ON_ERROR_STOP=1 -c "CREATE DATABASE market_intel OWNER cropfresh;"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "SELECT timescaledb_pre_restore();"
pg_restore --no-owner --no-privileges --exit-on-error --dbname="$DATABASE_URL" "$DUMP"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "SELECT timescaledb_post_restore();"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "ANALYZE;"

# The 2026-12-05 dump is public-only: apply 009–012 and rebuild Phase 1.
for f in 009_phase1_data_foundation.sql \
         010_phase2_feature_pipeline.sql \
         011_phase3_baselines.sql \
         012_forecast_accuracy.sql; do
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "db/init/$f"
done
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  run --rm --no-deps api python scripts/phase1_build.py --all

docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml up -d
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml ps
curl -fsS "https://${API_DOMAIN}/admin/health" | jq '{status, db_ok: .db.ok}'

# Backtest the serving pairs once, then the first daily run.
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  run --rm --no-deps api python scripts/backtest.py \
  --top 300 --folds 4 --recent-days 14
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  exec scheduler bash scripts/run_daily.sh
curl -fsS -X POST "https://${API_DOMAIN}/admin/ingest/ncdex?days=1" \
  -H "X-Admin-Token: ${ADMIN_API_TOKEN}" | jq .

# Live accuracy: MAPE/MAE per commodity (empty until target dates arrive).
docker compose -f docker-compose.yml -f deploy/nirvana/docker-compose.cloud.yml \
  exec scheduler python scripts/accuracy_report.py --days 30
```

## Appendix B — what each new file is

| Path | Purpose |
|---|---|
| `deploy/nirvana/docker-compose.cloud.yml` | Cloud overlay: PG18 image, internal-only ports, Caddy, log rotation, Postgres tuning |
| `deploy/nirvana/Caddyfile` | TLS + reverse proxy; blocks public `/admin/*` except `/admin/health` |
| `deploy/nirvana/.env.cloud.example` | Production env template (no secrets) |
| `deploy/nirvana/bootstrap.sh` | First-boot: Docker, PG18 client, swap, fail2ban, timezone, rclone |
| `deploy/nirvana/backup-cron.sh` | Host nightly backup using the tested `backup.sh`, retention, optional rclone offsite |
| `deploy/nirvana/prune-backups.sh` | Enforces 7 daily / 4 weekly / 3 monthly retention on `fpi-db-*.sql.gz` |
| `deploy/nirvana/healthcheck.sh` | Dashboard/API/disk check for cron or Healthchecks.io |
