# Session State — the cross-session handoff

<!-- REPLACED at every handoff, never appended (`/handoff`); checked against the repo at every
start (`/catchup`). Keep it under 8 KB and about NOW. A stale handoff is worse than none,
because it will be believed. Earlier handoffs: docs/handoffs/<YYYY-MM>.md. -->

**Last updated:** 2026-12-15 · **Branch:** `wip/design-platforms-canvas` (local commits **not
pushed**; rule: commit locally, push only when asked). `master`/`origin/master` at `3e4848c`.
Previous handoff (2026-12-10..15, full detail on D12/D2/D4/D8/D11 sign-offs, dev45 lab state,
gotchas, addresses): `docs/handoffs/2026-12.md` — still true unless noted below.

## What this session did

- Commits (local, unpushed): `b250592` (D12 Phase 2 deferral docs), `0b8c207` (D13 stale-status
  fix), `a7aa679` + `95e7050` (D13 Part D: `te window provision --from-twin`, serve scripts over
  QGA), `21ae72f` (Part D docs), **`ff24730`** (multi-router window) + **`3a8fa3f`** (its review
  fixes).
- **First live `te window provision --from-twin` on `corp-hq-trex` FAILED**; debugging found a
  D13 design gap (design §8.6 "Part D — multi-edge window"):
  - Symptom: `apt install chrony` "no installation candidate" on vmid 752849 (14 earlier hosts OK).
  - Root cause (verified live): the window legged + SNATed ONE edge router, assuming a single
    funnel edge. D1 routers are parallel (`uplink: sink` each), so hosts behind another router
    (752849, gw 10.78.64.10; legged router was 10.78.48.10) could not reach the mirror
    (10.255.244.10). Good host -> mirror HTTP 200; 752849 -> timeout.
  - Masking bug: `apt-get update` exits 0 on fetch timeout, so the pin printed `AXR_WIN_SRC_OK`
    falsely. Mirror VM 105 itself is healthy (not a mirror problem).
  - Safety held: window always closed, twin stayed `ever_armed=False`, recontained after each run.
- **Fix, code-complete, reviewed twice (no must-fix), gate green at `3a8fa3f`** (5216 passed,
  7 pre-existing failures): leg + scoped SNAT + expiry on EVERY contained gateway router fronting
  provisioned hosts; XOR marker spans all; open all-or-nothing, close best-effort-complete; host
  with no contained gateway router fails loud; open marker persists leg identity so close is
  self-contained from recorded state; unreadable inventory with >1 `configure-router` row refuses
  (503); the per-host pin now curl-proves `dists/<suite>/InRelease` and fails on apt fetch errors.
  Files: `engine/src/axrange/o2control/window.py`, `.../adapter_proxmox/window.py`,
  `.../cli/main.py`; tests `engine/tests/test_window_multi_router.py` (19).
- **Live-verified on `corp-hq-trex` 2026-12-15.** `te window provision --from-twin
  te.with-installs.yaml.bak` legged every gateway router and provisioned all 29 Linux hosts
  (packages + serve scripts, incl. the previously-failing chrony host 752849 and the full web
  tier); every leg closed, twin recontained (`window=closed`, `ever_armed=False`); nginx/chrony/
  bind9 confirmed active, mirror pins removed.

## Next steps (ordered)

1. **DONE 2026-12-15 — real-app + TRex mix is live on `corp-hq-trex`.** `tfc deploy
   tfc/default.yaml` completed (deploy `tfc-corp-hq-trex-f513b88d-55e425d2`): 20 personas assigned,
   4 TRex astf generators running and emitting (~30 pps app-flow on their data ports), containment
   intact (`window=closed`, `ever_armed=False`). The original goal (real-app servers + TRex traffic
   on a contained twin) is met. **Capture path verified 2026-12-15:** ~1k pps of GRE-mirrored twin
   flows leave dev45 for the sensor on tunnel `tapg_b7f947` (key 0xb7f9473c) carrying the real app
   mix (MySQL :3306 app-db, SNMP :161 infra-logs), delivered INTO XPress-SW-A (VM 104, tap104i1 tx
   +2550/4s, rx 0 = receive-only sink). The O2 sensor sees the flows end to end.
2. **Runbook caveat:** close any open window BEFORE upgrading the engine across `ff24730`->`3a8fa3f`
   (design §8.6 "Operational note").
3. EX-01 (`cyber-exercises/ex-01-browser-exfil-detection.md`) on a throwaway twin; D5 leftovers;
   sign-offs D7/D10; D12 Phase 2 deferred; parked corp round-trip P1 traffic fixes — all as in
   `docs/handoffs/2026-12.md`.

## State / gotchas

- dev45 `corp-hq-trex` live (te `corp-hq-trex-f513b88d`, trex-only tfc + tap); its te.yaml is
  stripped of Linux `pkg`/`serve-*.sh` (full: `te.with-installs.yaml.bak`).
- Untracked (the user's, leave): `catalog/twins/*`, `l3-switch-canvas-prompt.md`, `ui/dist.*`.
- 7 pre-existing test failures: catalog scans over untracked local twins + `test_platform_layering`.
- Console `axrange serve` :8080; lab access only via lab-proxy 10.80.72.15; never a lab NIC on
  `vmbr0` — all as in `docs/handoffs/2026-12.md` and memory.
