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
- Live checks (read-only, 2026-12-10, from ragx-dev):
  - the jump reaches `:22` on .10/.11/.40/.43, and `fxadmin` key login works on XPress-SW-A and SW-B;
  - a multiplexed master to the jump is reused by ProxyJump;
  - `debian@o2-host` is refused (publickey), and caldera-c2 is not in `known_hosts`;
  - all four web ports serve `/axr-auth/login`;
  - the `ops` client cert passes the proxy (axquery then wants its own key).
- **dev45 audit, then destroyed `dc-baseline-ad-76da5655`** (user's go, 2026-12-10). It was the
  stopped `te-186106` (14 VMs) plus `tfc-e0e39a` (4). Four of its pre-D1 routers (agg-1/2,
  core-1/2) still had a NIC on `vmbr0`, so starting them would have put a twin on corp.
  `te destroy` cascaded tfc → tap → te: 36 resources removed, 0 left. The only warnings were
  persona stops on VMs that were already off. Log: `~/.axrange/dc-baseline-ad-destroy.log`.
- **Then destroyed `d1verify-92893307`** (`te-07f5f5` + tap; user: "destroy any running twins").
  16 resources removed, 0 left; its C2 leg on caldera-c2 went with it. Log:
  `~/.axrange/d1verify-destroy.log`.

- **New twin `catalog/twins/corp-hq-trex`** (untracked, like the other operator twins): a clone of
  `corp-hq-combined` with a TRex ASTF layer. It has 576 emulated hosts, 6 lines and 4 generators (2 vCPU,
  2253 MiB each), using three twin-local mixes: `trex-corp-dc-client` (DNS/LDAP/NTP for corp.axr.lab),
  `trex-corp-web-out` and `trex-corp-intranet`, plus the built-in `sql-oltp`, `api-east-west` and
  `infra-telemetry`. `tfc/default.yaml` combines the cast's real personas with the TRex layer;
  `tfc/trex-only.yaml` has generators only and installs nothing on twin VMs. Both pass `tfc validate`.
  The te plan builds (500 ops) after an explicit `c3850`↔`hq-mx` link that fixes an NSW-040 the
  original also has. Not deployed yet.

## Current state

- **Containment** (`docs/design/twin-egress-containment.md`): D3 (lab-mgmt + lab-proxy) live
  since 12-03; D1+D6 (sink uplink, VyOS host-only mgmt vnet) built 12-09; D5 (caldera-c2
  box, per-twin C2 leg, agent filter `:8889`, Caldera locked down) live 12-09. **For
  sign-off:** D4, D7–D12. D9 (baked images) is a hard dependency: twins can't install
  packages under sink mode.
- **dev45, checked 2026-12-10 after both destroys: no twins.**
  - No `te-`/`tfc-`/`exr-` VMs, and no deploy in `state.db` is anything but `destroyed`.
  - SDN holds only the o2 capture net (`o2zbe2d1`/`o2v7dc98`), and there are no OVS bridges.
  - caldera-c2 has only its lab leg (`net0` on `axlab0`).
  - Standing lab running: XPress-SW-A/B, o2-host, caldera-c2, lab-proxy, ragx-dev. Load
    average is ~20, mostly the XPress nodes.
  - Destroyed 12-10: `dc-baseline-ad-76da5655` (+ tap + tfc) and `d1verify-92893307` (+ tap).
    Redeploy fresh when needed.
  - All `new-corp*` deploys destroyed: `new-corp-v3-5ca31f59` on 11-30, `new-corp-v3-0393c93e` (v3f) on 12-02.
- **Console:** `axrange serve` on `0.0.0.0:8080` (API + `ui/dist`) restarted 2026-12-10 05:50 UTC
  from `~/work/axtwin`, pid 403636. It had been down since the 2026-12-03 reboot. Auth mode is
  `none` (as before, still undecided). The log is `~/.axrange/serve-8080.log`; the recipe is in
  memory. Nothing restarts it after a reboot.
- **Tests:** not run this session. The counts in the archive predate 74 commits, so they are
  **unverified**.
- **Untracked (the user's, leave):** `catalog/twins/*` (22 folders + 2 canvas-test files),
  `l3-switch-canvas-prompt.md`, and `ui/dist.bak-*`/`dist.old`/`dist.prev` (`ui/.gitignore` covers
  only `dist/`).

## Work in progress / uncommitted

None. No half-edited code.

## Next steps (ordered)

1. **dev45 is empty of twins.** Deploy a fresh throwaway twin for EX-01: `d1verify` again,
   with an adversary agent, so it gets a C2 leg. dev45 fits one large twin.
2. **Run EX-01** (`cyber-exercises/ex-01-browser-exfil-detection.md`, design §13/S7) against a
   throwaway twin (a `d1verify` redeploy), never `te-186106` or corp. Take a baseline
   capture first.
3. **D5 leftovers** (design §8.5, "Not done"):
   - `firewall=1` on the C2 NIC (D7/S4);
   - `exr` should read `attach-c2-leg`'s output instead of an explicit `server:`;
   - `install-agent` has no teardown.
4. **Sign-off round:** D4, D7–D12 (design §8.2). D9 first, because the catalog fails
   `provision-app` without it.
5. **Parked corp round trip:**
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
