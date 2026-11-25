# Session State — the cross-session handoff

<!-- REPLACED at every handoff, never appended (`/handoff`); checked against the repo at every
start (`/catchup`). Keep it under 8 KB and about NOW. A stale handoff is worse than none,
because it will be believed. Earlier handoffs: docs/handoffs/<YYYY-MM>.md. -->

**Last updated:** 2026-11-25 (per-node agent controls; standing O2 VM; Caldera 5.3.0) ·
**Branch:** `wip/canvas-issues` (main target `wip/api-discovery-runs`). Rule: commit each piece
as it lands, staged by path; never `git add -A`; push only when asked.

## What this session did

- **Standing O2 VM:** `o2-host` (dev45 vmid 121, DHCP 10.80.72.157), docker compose under
  systemd `axr-o2.service`, running Caldera **5.3.0** (:8888) and Prometheus (:9090). Host
  firewall is nft table `inet axr_host` (`axr-host-fw.service`), allowing 22/8888/9090/7010-tcp/7011-udp.
  Caldera bumped 5.0.0 -> 5.3.0 (the GAP-016 yarl pin dropped); COMMITTED (`0a4a9a8`).
  `~/.axrange/targets.yaml` points caldera/prometheus at the VM (caldera probe is `/`, not
  `/api/v2/health`).
- **Per-node agent controls** (three checkboxes in the canvas host panel). Engine defaults
  UNCHANGED: every `kind: host` TE node gets Wazuh + node-exporter; Sandcat is off.
  New IR node field `default_agents_on: ["adversary"]` = per-node opt-in to a Sandcat agent
  installed at twin-deploy time; symmetric to `default_agents_off` (defense|exporter), now
  also author-able per node in twin-config (`expand.py` passes either only when non-empty,
  so `ir_hash`/`plan_id` of existing configs are unchanged). The opt-in is DECOUPLED from
  `scenario.default_agents` (user decision): a ticked Sandcat installs even with
  `default_agents: false`. Caldera server is resolved at EXEC time from the adapter's
  `o2_endpoints["caldera"]` (`O2_CALDERA_URL`), not baked into the IR. Validator REF-290 /
  REF-300 added (REF 27->29, total 141->143). UI: `edit/te.ts`, `edit/document.ts`
  (`setNodeAgent`), `SidePanel.tsx` (testids `agent-exporter`/`agent-defense`/`agent-sandcat`).
- `config/adapter.conf` (gitignored host config) now sets `O2_CALDERA_URL=http://10.80.72.157:8888`
  and `O2_PROMETHEUS_URL=http://10.80.72.157:9090`.
- Docs: IR_SCHEMA §3.2, OP_CATALOG OP-OVL-070, VALIDATOR §5 (lead + REF rows), CONVENTIONS §4 (two rules).

## Verified, and how

Engine 4736 passed / 6 known pre-existing failures / 20 skipped; UI 1247/1247. Reviewed.
Not exercised live (no twin redeployed with a ticked Sandcat yet).

## Work in progress / uncommitted

The Caldera 5.3.0 `o2/` change is committed. The engine + UI feature diff (and the docs above)
is NOT committed; `config/adapter.conf` is gitignored. Awaiting the user. Many untracked
`catalog/twins/*` and `l3-switch-canvas-prompt.md` belong to the user; leave them.

## Next steps (ordered)

1. Redeploy any already-deployed twin to pick up a newly ticked agent (install is deploy-time).
2. Restart the live :8080 serve so it reads the new `O2_CALDERA_URL` (recipe: memory
   `serve-8080-restart`, `~/.axrange/serve-8080-canvas.sh`; do not `pgrep -f` the serve).
3. Commit the feature when the user says so.

## Gotchas

- `resolve_o2_endpoints()` returns a "(not configured ...)" sentinel, never empty: check for
  `http(s)://` before using it (CONVENTIONS §4).
- A per-node opt-in must not be gated by the scenario-level defaults flag (CONVENTIONS §4).
- No `docs/LESSONS.md`/CHANGELOG/doc-stats by repo policy (`docs/README.md`); git is the changelog.

## Environment

One venv at `.venv/`, node 22 for `ui/`, live state in `~/.axrange/`. Images root
`~/axr-product/deploy-dev45`. dev45 API 10.80.76.108:8006. Build `ui/` to `dist.new` and swap;
engine changes need the serve restart.
