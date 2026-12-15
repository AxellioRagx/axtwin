# Session State — the cross-session handoff

<!-- REPLACED at every handoff, never appended (`/handoff`); checked against the repo at every
start (`/catchup`). Keep it under 8 KB and about NOW. A stale handoff is worse than none,
because it will be believed. Earlier handoffs: docs/handoffs/<YYYY-MM>.md. -->

**Last updated:** 2026-12-10 · **Branch:** `wip/design-platforms-canvas`, **pushed** to origin
(2026-12-10, at the user's request) with containment D1/D3/D5/D6, lab-proxy, Caldera
lockdown, EX-01 and the lab-proxy guide. `master` and `origin/master` stay at `3e4848c` (the
trafficgen T14–T17a gate): the branch is not merged. Rule: commit locally, push only when asked. Previous handoff (2026-11-29, corp
round trip): `docs/handoffs/2026-11.md`. Nothing between 11-30 and 12-09 was handed off.
That work is in git: trafficgen T14–T17a, `dc-baseline-ad`, and twin egress containment.

## What this session did

- `/catchup`: the 11-29 handoff was stale (deploys, console, push state). Reconciled and archived.
- Wrote **`o2/lab-proxy/README.md`**, the containment operator guide. It covers the three
  networks, the published endpoints, SSH through the jump (with a `ControlMaster` config),
  web sign-in, phone authenticator enrolment by QR (`qrencode` + `otpauth://` URI, on ragx-dev)
  or by manual key, user/operator admin, seed rotation, and troubleshooting. It is linked
  from design §8.3 and `docs/OPERATIONS.md` §2.
- Live checks of the guide's SSH/web steps from ragx-dev (2026-12-10): all passed, except no SSH
  login on o2-host/caldera-c2 (use the guest agent).
- **dev45 audit, then destroyed `dc-baseline-ad-76da5655`** (user's go, 2026-12-10). It was the
  stopped `te-186106` (14 VMs) plus `tfc-e0e39a` (4). Four of its pre-D1 routers (agg-1/2,
  core-1/2) still had a NIC on `vmbr0`, so starting them would have put a twin on corp.
  `te destroy` cascaded tfc → tap → te: 36 resources removed, 0 left. The only warnings were
  persona stops on VMs that were already off. Log: `~/.axrange/dc-baseline-ad-destroy.log`.
- **Then destroyed `d1verify-92893307`** (`te-07f5f5` + tap; user: "destroy any running twins").
  16 resources removed, 0 left; its C2 leg on caldera-c2 went with it. Log:
  `~/.axrange/d1verify-destroy.log`.

- **New twin `catalog/twins/corp-hq-trex`** (untracked): `corp-hq-combined` + a TRex layer, 576
  emulated hosts, 6 lines, 4 generators, twin-local mixes `trex-corp-dc-client`/`-web-out`/`-intranet`
  (+ `sql-oltp`, `api-east-west`, `infra-telemetry`). `tfc/default.yaml` = real personas + TRex;
  `tfc/trex-only.yaml` = generators only. An explicit `c3850`↔`hq-mx` link fixes the original's NSW-040.

## Current state

- **Containment** (`docs/design/twin-egress-containment.md`): D3 (lab-mgmt + lab-proxy) live
  since 12-03; D1+D6 (sink uplink, VyOS host-only mgmt vnet) built 12-09; D5 (caldera-c2
  box, per-twin C2 leg, agent filter `:8889`, Caldera locked down) live 12-09.
  **D13 (provisioning window): signed off 12-10** (§8.6), chosen over D9 as the package
  strategy for getting app packages/real-app servers onto contained twins — a hypervisor-
  enforced, XOR-interlocked window to a pinned mirror, fresh-twin-only (hardened against a
  smart AI-aided adversary). **First brick built 12-10:** the pinned mirror — `axprov0`
  host-internal segment (10.255.244.0/24) + `lab-mirror` VM 105 (dual-homed axlab0 mgmt .12 /
  axprov0 serve .244.10, no corp NIC) serving a signed 173-pkg partial Debian repo via
  python3 http.server; offline signature-checked install verified. **D13 window is now
  code-complete and Part-C live-verified 2026-12-12** — all six bricks + Part-C bricks 1–3
  (window-leg `qm set`, window↔arm XOR gates + arm-gate in the D10 path, per-twin lock,
  hypervisor-side expiry, edge-router mirror SNAT, per-host apt pin, and `run_provisioning_window`)
  are built, committed in-branch, and pass 220 tests; the live verify installed `dnsutils` from
  the mirror then recontained the twin. `te window open|close|status|provision` is the CLI.
  **Sign-off:** D4 & D8 signed off 2026-12-14; **D11 out of
  scope 2026-12-14** (dev45 mgmt stays corp-reachable by operator choice; residual accepted). **D2 signed off 2026-12-14** (option a, ragx-dev on-corp orchestrator). **D12 Phase 1 built + live-validated 2026-12-15** (`axrange contain status`; Phase 2 Prometheus wiring deferred by user decision 2026-12-15 — tackle later). Still open for sign-off: D7, D10.
- **dev45: `corp-hq-trex` is live** (deployed 2026-12-10, from 06:07 UTC):
  - te `corp-hq-trex-f513b88d` completed in 33 min.
  - tfc `tfc-corp-hq-trex-f513b88d-55e425d2` (trex-only: 4 generators, 6 lines).
  - tap `tap-corp-hq-trex-f513b88d-87c30633` (9 segments → XPress-SW-A, via `POST /api/taps`: the
    CLI `tap deploy` can't see lab sensors). Runner and logs: `~/.axrange/corp-hq-trex/`.
  - Capture verified 06:48 UTC: gre-cap went 130,039 → 328,548 packets, ~1,360 pkt/s, ~290 KB/s.
    All 9 app ports are in the GRE stream (53, 389, 123, 80, 443, 3306, 8080, 514, 161). SW-A disk
    is 14% used.
  - Schedules are in UTC: workstation lines are full from 07:00 to 19:00 UTC, and app-db peaks at 14:00.
  - The twin's `te.yaml` has every `pkg` install and Linux `serve-*.sh` stripped (76 actions) so it
    deploys under sink mode. Real VMs run no services. The full file is `te.with-installs.yaml.bak`.
  - Standing lab: XPress-SW-A/B, o2-host, caldera-c2, lab-proxy, ragx-dev.
  - Destroyed 12-10: `dc-baseline-ad-76da5655` (+ tap + tfc) and `d1verify-92893307` (+ tap).
  - All `new-corp*` deploys destroyed: `new-corp-v3-5ca31f59` on 11-30, `new-corp-v3-0393c93e` (v3f) on 12-02.
- **Console:** `axrange serve` on `0.0.0.0:8080` (API + `ui/dist`) restarted 2026-12-10 05:50 UTC
  from `~/work/axtwin`, pid 403636. It had been down since the 2026-12-03 reboot. Auth mode is
  `none` (as before, still undecided). The log is `~/.axrange/serve-8080.log`; the recipe is in
  memory. Nothing restarts it after a reboot.
- **Tests:** full engine suite run 2026-12-15 — 5196 passed, 21 skipped, 7 pre-existing failures
  (see "Work in progress"). The D13 window/from-twin suites are green (100 passed).
- **Untracked (the user's, leave):** `catalog/twins/*` (22 folders + 2 canvas-test files),
  `l3-switch-canvas-prompt.md`, and `ui/dist.bak-*`/`dist.old`/`dist.prev` (`ui/.gitignore` covers
  only `dist/`).

## Work in progress / uncommitted

- **Nothing half-edited.** This session's work is committed locally (not pushed): D12 Phase 2
  deferral docs (`b250592`), D13 stale-status correction (`0b8c207`), D13 Part D code+tests
  (`a7aa679`) + its review-fix (`95e7050`). D12 Phase 1 (`contain_status.py` etc.) was committed
  in a prior session (`41df69b`).
- **Full suite 2026-12-15:** 5196 passed, 21 skipped, **7 pre-existing failures** (NOT from this
  session's change — it touches only window/rest/cli): catalog-scan tests on the untracked local
  experimental twins (`new-corp-v2`, bundle-layout, shipped-config-parse, templates, tfc-persona-os)
  + the known `test_platform_layering` adapter-import lint (already red from D12/D13 imports).

## Next steps (ordered)

1. **D13 provisioning window: DONE (code-complete + Part-C live-verified 2026-12-12).** Nothing
   left to build on the window itself — all bricks are in-branch and green (220 tests). Earlier
   "still to build" lists (prior SESSION_STATE, design bullet §8.2 lines ~61–62) were stale and
   have been corrected. The window CLI is `te window open|close|status|provision`.
2. **The real-app + TRex mix on `corp-hq-trex` — the original goal (this is the live front).**
   D13 Part D built + unit-tested 2026-12-15 (design §8.6 "Part D", local commits `a7aa679` +
   `95e7050`; not pushed): `te window provision --from-twin [te.yaml]` now installs each Linux
   data-plane host's packages (mirror-scoped) AND runs its `serve-*.sh` offline over QGA under
   the window (`RestBackend.run_guest_script`), window-always-closes preserved. **Code-complete
   but NOT yet live-verified.** Remaining, gated/by-hand on dev45:
   - **BEFORE the live run, confirm `corp-hq-trex`'s `serve-*.sh` self-persist** (systemd
     `enable --now` / `setsid` / `nohup & disown`). A foreground serve script would block the
     window to `timeout_s` then be killed at close — the LES-024 QGA execute-and-disconnect
     family. Scripts that survive a normal deploy are fine; verify in `catalog/twins/corp-hq-trex/scripts/`.
   - The live set on `corp-hq-trex` is stripped (te.yaml; full is `te.with-installs.yaml.bak`).
     Decide whether to restore the full te.yaml first or run `--from-twin te.with-installs.yaml.bak`.
   - Then: `te window provision --from-twin --dry-run` → review per-host plan → run for real →
     verify services up → switch tfc to `tfc/default.yaml` (real personas + TRex) → verify
     capture/traffic. Dry-run and confirm each live step.
3. **Run EX-01** (`cyber-exercises/ex-01-browser-exfil-detection.md`, design §13/S7) against a
   throwaway twin, never `te-186106` or corp. Needs arming (D10 ← spike S6, **done 2026-12-14, PASS** —
   see design §9; arm = `qm set --delete agent/--delete serial0/--vga none/--balloon 0` + stop/start,
   agent re-registers unattended with no QGA). Baseline first. Note for S7: Sandcat mints a new paw per boot.
4. **D5 leftovers** (design §8.5, "Not done"): `firewall=1` on the C2 NIC (D7/S4); `exr`
   should read `attach-c2-leg`'s output instead of an explicit `server:`; `install-agent`
   has no teardown.
5. **Sign-off round:** D7, D10 still open (design §8.2); D7←spike S4, D10←spike S6 (**S6 done, PASS**).
   **D12 Phase 1 built + live-validated 2026-12-15:** `axrange contain status` (read-only, one SSH
   round-trip; also summarized in `te info`) reads the `axr_contain` drop counters and flags violations
   (non-engine-bridge twin NIC except the `axprov0` window leg; engine-bridge IPv6; **twin-source-scoped**
   SNAT; and a missing/incomplete `axr_contain` FORWARD guard — the per-bridge `forwarding=1` sysctl is
   NOT flagged, it's PVE's steady state). `--format prometheus` + nonzero exit on violation. Validated on
   dev45: clean on the healthy lab; a deliberate veth/netns probe to a host IP on an engine-glob interface
   raised the input-drop counter 0→5 and the check reported it. **Phase 2 deferred by user decision
   2026-12-15 — tackle later.** (Prometheus is lab-side and pulls; containment data is corp-side and
   lab→corp is closed. Recommended path when resumed: Pushgateway on o2-host + a staleness alert — ragx-dev
   pushes through the proxy on the already-allowed corp→lab direction. Full analysis in design §8.2 D12.)
   **D2 signed off 2026-12-14** — option (a): ragx-dev stays the on-corp orchestrator, hardened as a crown jewel.
   Residual accepted (corp-side compromise of ragx-dev reaches the hypervisor). `config/adapter.conf` tightened
   0644→0600 on ragx-dev 2026-12-15 (its SSH key was already 0600).
   **D4 signed off 2026-12-14** (plane = tier, fail-closed; enforcement green in `test_egress_containment.py`).
   **D8 signed off 2026-12-14** (no physical port on engine/lab bridges; holds by construction — verified on dev45 —
   but the apply-time `/sys/class/net/<port>/device` refusal guard is **still to build**).
   **D11 out of scope 2026-12-14** (user decision): dev45's API/SSH stays broadly corp-reachable for operator access;
   no corp-side ACL, no relocation. Accepted residual — the hypervisor mgmt plane (trust root) is reachable from the
   whole corp LAN. Revisit only if the corp-side threat model tightens.
6. **Parked corp round trip:**
   - v3f results (`~/.axrange/newcorp-rt/v3f-h1|v3f-h4/compare.txt`, 11-30) are unread and unrecorded;
   - the P1 traffic fixes are still open: Windows `command` personas, a PowerShell serve
     recipe, and exempting Kerberos/LDAP/RPC to the DC from `below_persona_floor`
     (`discovery/src/aximprint/synth/personas.py`).

## Gotchas

- **Lab access:** only via lab-proxy `10.80.72.15` (`o2/lab-proxy/README.md`).
  - Web needs the TOTP sign-in (12 h, every port), the `ops` cert, or ragx-dev's IP.
  - SSH: `-J jump@10.80.72.15`, key-only from ragx-dev, key + code elsewhere. The jump seed is
    **shared**; rotating it re-enrols everyone.
  - o2-host/caldera-c2: no verified SSH login, so use the guest agent (`qm guest exec 121|122`).
- **Never put a lab VM NIC on `vmbr0`.** SW-A's snapshot `snap_20260722_autofs` still has it,
  so re-bridge after any rollback.
- **Lab hosts have no default route, DNS or apt.** Twins reach only caldera-c2 `:8889`, never `:8888`.
- **Caldera credentials are generated** (`~/.axrange/lab-pki/caldera.env`): no `red/admin`. Re-apply
  the box with `o2/caldera-c2/apply.sh`.
- **After D1,** untracked twins declaring `egress: provision` (corp-tree, corp-twin-native) fail to
  plan. `perimeter: wan` resolves to nothing: tap `<sink-seg>-perimeter` instead.
- **corp-apcn-reader retention is hours.** Check the `/api/info` span first. Always ingest
  XPress-SW-A step 3 with `--scope <twin /16>` (11 rewritten replicas in its index).
- Carried, undecided:
  - sink addressing for recasts (public stand-ins vs private + label);
  - the "10.78" canvas site label on relocated twins;
  - dropping the lab GRE (10.80.72.52 → 10.255.251.x) from the corp source;
  - serve auth mode `none` on 0.0.0.0.

## Environment

- One venv `.venv/` (engine + discovery editable); node 22 for `ui/` (`npm ci`, not install).
- Live state is in `~/.axrange/`: `targets.yaml`, `state.db`, deploy logs, `newcorp-rt/`.
- Lab secrets are only in `~/.axrange/lab-pki/` (0700).
- Addresses:
  - dev45 API `10.80.76.108:8006`;
  - lab-proxy VM 130 (corp `.15` / lab `10.255.240.1`);
  - o2-host 121 `.10`, caldera-c2 122 `.11`, XPress-SW-B 103 `.40`, XPress-SW-A 104 `.43`;
  - orchestrator ragx-dev `10.80.72.52`.
