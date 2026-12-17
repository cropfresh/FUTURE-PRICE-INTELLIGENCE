## What

<!-- One paragraph: the problem and the change. -->

## Why

<!-- Story/ticket path (e.g. _bmad-output/.../story-*-plan.md) or issue #. -->

## Checks

- [ ] Tests pass locally: in `services/forecast`, `.venv/bin/python -m pytest -m "not live" -q` (CI subset)
- [ ] Docs consistent per AGENTS.md Rule 15 (README / PLAN.md / docs/market-intelligence / AGENTS.md)
- [ ] Advisory-only pricing untouched (no settlement, commission or payment logic changed)
- [ ] `docker compose config` still validates if compose or env changed
- [ ] Branch protection respected (AGENTS.md §10): PR only, green required checks, no direct push / force-push / `v*` tag push
- [ ] PR title follows conventional commits (`feat:`, `fix:`, `chore:`, `docs:`, `ci:`); merge is squash

## Rollback

<!-- How to undo: revert this commit, or re-deploy the previous image tag `sha-<12>`. -->
