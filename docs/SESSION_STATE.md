# Session State — the cross-session handoff

<!-- REPLACED at every handoff, never appended (`/handoff`); checked against the repo at every
start (`/catchup`). Keep it under 8 KB and about NOW. A stale handoff is worse than none,
because it will be believed. Earlier handoffs: docs/handoffs/<YYYY-MM>.md. -->

**Last updated:** 2026-11-29 · **Branch:** `wip/design-platforms-canvas`, pushed to origin
through `a35ccff` (force-with-lease once, at the user's request, to replace 11 pre-rebase
copies). Tag `imprint-v2-flows-first` (`677b4b5`) pushed. Rule unchanged: commit locally, push
only when asked. Previous handoff (2026-11-20, pace-test): `docs/handoffs/2026-11.md`.

## What this session did

The corp round trip: ingest corp-apcn-reader → cast `new-corp` → deploy on dev45, tap XPress-SW-A
→ recapture via XPress-SW-Reader → recast → compare, iterating on discovery. Topology converged
(router tree, scope, gateways); roles did not (see open items). Then, at the user's direction,
axquery's **dimension tables** (`/api/subnets/discover`, `/api/devices`, `/api/addresses`) were
added — first applied after the flows (`new-corp-v2`, tag `imprint-v2-flows-first`), then
**dimensions first** (site skeleton read before the flows, IR 1.9, `ingest --dimensions`):
`new-corp-v3`; `/api/devices` then closed the router-tree gap (nested VM routers, NAT boxes).
Also: canvas expanded-fold layout fix (`a35ccff`), deployed to the :8080 console.

## Current state

- **dev45:** `new-corp-v3-5ca31f59` deployed, tap `tap-new-corp-v3-5ca31f59-64ba5ff0` (8
  bindings, XPress-SW-A), tfc `tfc-new-corp-v3-5ca31f59-4dd81662` (18 assignments, traffic on
  since ~19:17 UTC). `canvas-test-exp1` untouched (user: leave it). `new-corp` (v1) destroyed.
- **Catalog only (not deployed; dev45 fits ONE such twin):** `new-corp` (v1, 10.76/16),
  `new-corp-v2` (10.77/16), `new-corp-v3b` (10.79/16, has the router fix, ~1.5 h data). The
  deployed `new-corp-v3` (10.78/16) was cast from 6 h BEFORE the router fix.
- **Tests:** discovery 2553 pass / 1 skip; UI 1241 pass (66 files / 1258 on wip/canvas-issues);
  UI typecheck has 3 pre-existing errors in `ui/test/canvas.trafficgen.model.test.ts`
  (present before `a35ccff`). Engine: 4 failures from untracked `catalog/twins/*` folders
  (pre-existing class).
- **Console (:8080, pid 3938331)** serves `~/work/axtwin-canvas` (branch `wip/canvas-issues`).
  That branch got ONLY the fold fix (cherry-pick `0589ab0`, pushed; the push also published two
  local commits already there: `0a4a9a8` Caldera 5.3.0, `77de479` per-node agent controls).
  UI rebuilt to `dist.new` and swapped; previous bundle in `ui/dist.bak-202611291948`.

## Work in progress

- **Step 3 for v3, running in background** (each waits for the reader's index):
  `~/.axrange/newcorp-rt/run-step3-v3.sh v3r-h1 <20:00> <21:00>` and `v3r-h4 <20:00> <00:00>`
  (UTC 2026-11-29/30). Output in `~/.axrange/newcorp-rt/v3r-h1|v3r-h4/` (`compare.txt` = recast vs
  `catalog/twins/new-corp-v3`). Results not read yet. v1 baseline: `~/.axrange/newcorp-rt/r2h4/`.
- No half-edited code. Docs written for the user (claude.ai docs): "axquery Endpoints in Network
  Discovery" and "Twin Traffic Generation: Coverage and Gaps".

## Next steps (ordered)

1. Read `v3r-h1`/`v3r-h4` `compare.txt`; compare against v1 (`r2h4`). Expect roles still short
   (Windows ports unserved, Kerberos floor) — those are the P1 fixes below.
2. When corp-apcn-reader retains ≥6 h again, re-ingest v3 with the router fix
   (`~/.axrange/newcorp-rt/run-v3.sh`, check `/api/info` span first) and redeploy:
   `~/.axrange/newcorp-rt/redeploy-as.sh new-corp-v3-5ca31f59 ~/.axrange/newcorp-rt/v3/cast new-corp-v3`.
3. P1 traffic fixes (report "Twin Traffic Generation"): cast uses every `command` protocol
   (`COMMAND_PROTO_PACKAGES` in `discovery/src/aximprint/synth/personas.py`); Windows cast
   personas on `drive: command` (`engine/.../drivers/command_windows.py` exists); a PowerShell
   serve recipe for Windows nodes (3389/7680/135); exempt Kerberos/LDAP/RPC to the DC from the
   persona floor (`below_persona_floor`).
4. Propagate this session's engine + discovery commits to `wip/canvas-issues` (or merge) so
   console-driven casts/deploys get them — then a user-asked serve restart.

## Open questions / decisions pending

- **Sink addressing:** private `10.200.254.0/24` is always rediscovered as an internal /24
  (step 3 casts move it to 10.201.254.0/24 "ANALYSIS ONLY"). (a) public stand-in addresses vs
  (b) keep private and label it. User not decided.
- **"10.78" site label** on relocated twins: canvas site key = two-octet prefix of the DEPLOYED
  CIDR, so a relocated twin is one site. Proposed (not built): `TreeOptions.siteOf(segment)` from
  `cast.segment_roster[].observed_cidr` in `CanvasPage`.
- Closed-fold chevron (▸) — left off to keep collapsed rendering identical; user's call.
- Drop our own lab GRE (10.80.72.52 → 10.255.251.x) from the corp source? It creates a phantom
  segment (10.76.16 in v1). Changes step 1; not done.
- Carried: merge of `wip/design-platforms-canvas`; 600 s pace clamp over-offering rare emits;
  resolver recursion/forwarding not reproduced; serve auth mode `none` on 0.0.0.0;
  `corp-apcn-reader-20261028` twin folder still invalid.

## Mental model / gotchas

- **corp-apcn-reader retention is HOURS, shrinking** (first_ts 13:56 → 16:56 UTC within 15 min on
  2026-11-29; disk 80%; other people's test axquery instances on the box — don't touch). Always
  check `/api/info` span and report hours actually ingested.
- **XPress-SW-A's index holds 11 address-rewritten replicas** of twin traffic: always ingest step 3
  with `--scope <twin /16>`.
- **Dimension tables are current state**, not history (`firstSeen/lastSeen` = resident chunks).
  `/api/devices` `relation: is` on a router trunk is polluted by routed hosts (merged-copy MAC
  artifact) — use `interfaces[].ip` and self-only interfaces.
- **Two checkouts:** `~/work/axtwin` (this branch, CLI runs) vs `~/work/axtwin-canvas` (console
  serve, `wip/canvas-issues`) — engine/discovery differ (e.g. no apt-daily quiesce `c0c5b72`).
- **Deploy gotchas fixed this session:** host segment shared by two routers needs an explicit
  gateway (`89b277e`); hung boot `apt-daily` held the apt lock (`c0c5b72`); band personas took
  linux OS (`642c403`). `te deploy` without `--fresh` resumes the last deploy.
- Scripts in `~/.axrange/newcorp-rt/`: `run-v3.sh`, `run-step3-v3.sh`, `redeploy-as.sh OLD CAST NAME`,
  `resume.sh`. Tap via `POST /api/taps` (CLI tap can't see lab sensors).
- Carried: build `ui/` to `dist.new` and swap; engine changes need the serve restart (only when
  asked); router legs — declare `gateway:`, leave legs unpinned.

## Environment

One venv `.venv/` (engine + discovery editable), node 22 for `ui/` (`npm ci`, not install). Live
state `~/.axrange/` (targets `targets.yaml`, `state.db`, logs `new-corp-v3-*.log`, round-trip
data `newcorp-rt/`). Corp source key helper `~/.axrange/newcorp-rt/env-corp.sh`; reader
`env-xpr.sh`. dev45 API 10.80.76.108:8006; XPress-SW-A mgmt 10.80.72.43 (`fxadmin`).
