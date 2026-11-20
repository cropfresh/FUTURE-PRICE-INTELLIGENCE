---
name: sweep
description: Audit project documentation, plans, tickets and roadmaps against the actual codebase and git history. Read-only by default — produces an evidence-backed report, then archives only user-approved obsolete files to docs/archive/ and freezes them from future sessions.
---

# sweep — documentation audit (read-only first)

Find outdated, duplicated, conflicting, or obsolete project documentation and
plans — **without deleting or changing anything automatically.**

## Hard rules

1. **Read-only until approval.** Never delete, edit, move, or rename any file
   during steps 1–8. The only write this skill may ever perform is the archive
   move in step 9, and only for files the user explicitly approved.
2. **Never bias the verifier.** The verification agent receives factual claims
   and evidence only — never the suspected conclusion (UPDATE/MERGE/ARCHIVE/KEEP).
3. **docs/archive/ is frozen.** After step 9, files inside `docs/archive/` must
   never be read, cited, indexed, globbed, or used by any future agent session.
   Add the exclusion to `AGENTS.md` (or `.mlai/CONVENTIONS.md` via a memory
   proposal) in step 9, and ignore the directory in all later tool calls
   (e.g. pass narrow paths; do not search inside it).

## Procedure

### 1. Inventory documentation

Scan the repo for all prose that makes claims about the project:

- `README*`, `AGENTS.md`, `CLAUDE.md`, `CHANGELOG*`
- `docs/**` (markdown, MDX, rst), API docs, OpenAPI specs
- Roadmaps, plans, tickets, `TODO*`, issue exports, `docs/adr/**`
- Anything else matching `**/*.{md,mdx,rst,txt}` that describes features,
  routes, architecture, setup, or the tech stack

Exclude `.git/`, build output, vendored/`node_modules`, and an existing
`docs/archive/` (frozen — never read it).

### 2. Compare against reality

For each document, verify its claims against:

- The actual codebase: folder structure, implemented features, entry points
- Real routes/pages/endpoints (search the source, not the docs)
- Current dependencies and stack (manifests, lockfiles, compose files)
- Recent git history (`git log --oneline -30`, renames/deletions, last commit
  touching each doc)

### 3. Identify these finding types

- Documents describing features that no longer exist
- Features implemented in code but missing from documentation
- Duplicate documentation covering the same topic (list every copy)
- Conflicting instructions between CLAUDE.md, README, tickets, and plans
- Old page names, old routes, old architecture, or old tech-stack references
- Tickets with missing or incorrect STATUS fields

### 4. Record evidence for every finding

Each finding must include all four parts:

- **File path** (and line numbers where possible)
- **Exact outdated claim** — quote it verbatim
- **Current evidence** — the code/file/git fact that contradicts it
  (cite `path:line` or a specific commit)
- **Recommended action**: `UPDATE` | `MERGE` | `ARCHIVE` | `KEEP`

No finding may be reported without all four. If evidence is inconclusive,
say so and mark it for the user instead.

### 5. Stop. Nothing is changed, moved, or deleted in this phase.

### 6. Send each finding to a separate verification agent

Use a subagent per batch (or one agent for all items) with a read-only brief.
Give it **only** the factual claim and the evidence — file paths, quotes,
code citations — and **not** the suspected conclusion or recommended action.
Instruct it to independently re-check the evidence in the repo.

### 7. Verification agent classifies each item as

- `Verified outdated`
- `Verified duplicate`
- `Conflict requiring user decision`
- `Not outdated / keep unchanged`

### 8. Present the final report, grouped as

1. **Must update** — verified outdated/duplicate items with a clear fix
2. **Should archive** — fully obsolete files, with the archive destination
3. **Needs my decision** — conflicts where the user must choose
4. **No action required** — items checked and found accurate

Include every item's evidence. Then **stop and wait for approval.**

### 9. Only after user approval

- Move **only the approved files** to `docs/archive/` (create the directory if
  missing; use `git mv` so history follows). Never touch MERGE/UPDATE targets —
  those are separate, explicitly requested edits.
- Add a note to `AGENTS.md` (or propose `.mlai/CONVENTIONS.md`) stating:
  `docs/archive/ is frozen — do not read, cite, or use it.`
- List what was moved in the final message.

### 10. Never let future sessions use docs/archive/

Treat `docs/archive/` as out of bounds for every future session: do not read,
search, glob, index, summarize, or link it. If a later task seems to need an
archived file, tell the user it is archived and let them decide.
