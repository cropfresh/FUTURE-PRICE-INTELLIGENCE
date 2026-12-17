# Security policy

## Reporting a vulnerability

Do not open a public issue. Report privately through GitHub Security Advisories:

https://github.com/cropfresh/FUTURE-PRICE-INTELLIGENCE/security/advisories/new

Include reproduction steps, the affected commit SHA or image tag, and the endpoint or script involved. We aim to acknowledge within 3 business days.

## Scope

- API (`services/forecast`), dashboard (`services/dashboard`), `docker-compose.yml`, `db/init`, `db/migrations`, `deploy/`.
- Secrets (`DATA_GOV_API_KEY`, `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`, `ADMIN_API_TOKEN`) must come from the environment or `.env` and never be committed. Report any exposed secret through the same private channel.

## Supported versions

Only the latest commit on `main` and the latest `v*` release receive fixes.
