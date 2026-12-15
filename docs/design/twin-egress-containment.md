# Twin containment: three networks, one chokepoint per boundary

**Status:** revised 2026-12-03 for the hostile-adversary brief; it replaces the
2026-12-02 two-plane draft.

- **Bug fixes (§8.1): built, committed, and applied live on dev45.**
- **Management-plane leg (D3): built and live on dev45, 2026-12-03** (§8.3,
  §10 step 5). lab-mgmt (`axlab0`, `10.255.240.0/24`) and `lab-proxy` exist;
  o2-host and both XPress nodes are off corp. User go-ahead 2026-12-03 ("start
  with management plane containment").
- **Data-plane leg (D1 + D6): built 2026-12-09** (§8.4). Routers uplink to
  the twin's own sink segment; no router NIC lands on a host bridge; VyOS is
  managed over a per-twin host-only DHCP vnet through the node. User go-ahead
  2026-12-09 ("move on to the data-plane leg", then "go ahead").
- **D5 (the dedicated CALDERA box and its C2 legs): built and live on dev45,
  2026-12-09** (§8.5). User go-ahead 2026-12-09 ("go ahead with D5").
- **D13 (the provisioning window): signed off 2026-12-10** (§8.6), chosen over
  D9 as the package strategy. User go-ahead 2026-12-10 ("go with Sign off D13 +
  stand up the mirror"). Being built first-brick-first: **the pinned mirror is
  built and live on dev45 (2026-12-10, §8.6 "First brick built")** — `axprov0`
  segment + `lab-mirror` VM (105) serving a signed 173-package repo, offline-
  verified. **Second brick, 2026-12-10 (§8.6 "Second brick"): the leg primitive
  and the XOR gate logic are written and unit-tested** (`adapter_proxmox/
  window.py`, `o2control/window.py`). **Third brick, 2026-12-10 (§8.6 "Third
  brick"): the live `qm set` attach/detach and the open/close orchestration are
  built and unit-tested.** **Fourth brick, 2026-12-10 (§8.6 "Fourth brick"): the
  arm gate is activated in `apply_exercise` — planting an adversary now runs
  under the XOR lock and is refused on an open window or an uncontained twin.**
  **Fifth brick, 2026-12-10 (§8.6 "Fifth brick"): the hypervisor-side expiry
  timer and the `axprov0` host-table containment are built and unit-tested.**
  **Sixth brick, 2026-12-10 (§8.6 "Sixth brick"): the `te window
  open|close|status` CLI — D13 is code-complete.** **Live window dry-run passed
  2026-12-10 (§8.6 "Live window dry-run")** on a throwaway contained twin
  (`d13-winverify`): open → leg up + router→mirror http 200 + expiry armed + XOR
  refused arming; close → clean teardown. It surfaced and fixed two bugs: the
  shared containment reader keyed on the pre-D1 `egress` op input the planner no
  longer emits (edge router + "contained" now read from topology), and the
  window marker read/write disagreed on which op row holds it. **Part-C brick 1
  built 2026-12-11 (§8.6 "Part-C brick 1"): the edge-router mirror SNAT** — one
  scoped `axrwin` rule folded into the leg attach/detach, so the twin LAN (not
  just the router) reaches the mirror through the leg. **Part-C brick 2 built
  2026-12-11 (§8.6 "Part-C brick 2"): the per-host apt pin wired to the mirror
  key** — `load_mirror_keyring_b64` (read + `gpg --dearmor` + base64 off the
  orchestrator) and `install_mirror_sources`/`remove_mirror_sources` backend
  methods; nothing live yet. **Part-C brick 3 built 2026-12-11 (§8.6 "Part-C brick
  3"): the install driver — `run_provisioning_window` (open → pin+install per
  data-plane VM → remove+close, window ALWAYS closes), `data_plane_vmids`, and
  `install_packages` scoped to the mirror.** **Part-C live verify PASSED
  2026-12-12 (§8.6 "Part-C live verify") on a throwaway contained twin: window
  opened → `dnsutils` installed from the mirror (apt history confirms) → pin +
  leg + SNAT torn down → twin contained again, arming re-allowed. D13 part C is
  proven end-to-end (package *install*).** **Part D built + unit-tested
  2026-12-15 (§8.6 "Part D"): real-app *service bring-up*.** Part C installed
  packages but never ran the twin's `serve-*.sh`, so services stayed down.
  `te window provision --from-twin` now derives the full per-host plan from the
  twin's te.yaml and, under the window, installs packages (mirror-scoped) then
  runs each Linux `serve-*.sh` offline over QGA (`RestBackend.run_guest_script`),
  window-always-closes preserved. **Not yet live-verified** — the gated run on a
  contained twin (services up, then the real-app + TRex mix) is next. Local
  commits `a7aa679` + `95e7050`. **The first live run (2026-12-15) FAILED and found a
  design gap: the window legged only one edge router, but a multi-edge D1 twin
  has parallel routers (§8.6 "Part D — multi-edge window"). Fixed 2026-12-15
  (`ff24730` + `3a8fa3f`, local, reviewed twice, gate green): a leg per contained
  gateway router, a spanned XOR marker, a host-side mirror-reachability proof.
  The live re-run on `corp-hq-trex` SUCCEEDED 2026-12-15: all 29 Linux hosts
  provisioned (packages + serve scripts), every gateway-router leg closed, twin
  recontained; the tfc swap to the real-app + TRex mix is the remaining step.**
- **Still for sign-off (§8.2), consolidated by theme (2026-12-10).** The numbered
  ledger in §8.2 stays the record of each decision (with its `[built]` dates);
  this is the open-items view over it:
  - **Package strategy — DECIDED 2026-12-10: D13** (the controlled provisioning
    window to a mirror; §8.6), chosen over D9. The two were either/or — a twin
    that installs at deploy time has no mirror route, so exactly one had to hold.
    D9 (bake into image profiles) stays available as a fallback but is not the
    path. **Build status:** code-complete and Part-C live-verified 2026-12-12 (see
    the D13 status block above and §8.6); the `te window` CLI drives it.
  - **Arming:** **D10** (agent-removal, device-strip, restart) — carries D13's
    arm-gate as a precondition; gated on spike **S6**.
  - **Firewall:** **D7** (host table + `firewall=1` only on chokepoint NICs),
    plus the D5 C2-NIC leftover (§8.5); gated on spike **S4**.
  - **Plane & substrate:** **D4** (plane = tier, fail-closed) and **D8** (no
    physical port on engine/lab bridges) — both **signed off 2026-12-14**. D8's
    invariant holds by construction today; its apply-time refusal guard is a
    build follow-on.
  - **Management location:** **D2** (orchestrator) **signed off 2026-12-14** —
    option (a), ragx-dev stays the on-corp orchestrator, hardened as a crown jewel;
    residual accepted. **D11** (hypervisor API/SSH) is **out of scope as of
    2026-12-14** — dev45's management plane stays openly corp-reachable by operator
    choice; residual consciously accepted (see §8.2 D2 and D11).
  - **Boundary alerting:** **D12**.
  - **Detection track (§13):** run **EX-01** (spike **S7**); prevention item #2
    (proxy CSP) is held until Vector A is detected-or-proven-invisible.
- **The old live twin:** `te-186106` (deployed before D1) is down; its plan
  cannot be resumed (the adapter refuses its `__wan__` legs and pre-D1
  router inputs). Redeploy fresh (§10 step 4).

Each item below is marked **[ship]** (bug fix, built) or **[sign-off]**
(contract change).

**Loop step:** **deploy** and **attack**. Attacking a twin is only safe when
compromising the twin does not reach corp or the hypervisor. That is a
precondition of the attack step, not a new tier.

## 1. Threat model

- **Who:** an autonomous agent with **root on a twin data-plane host** (a Sandcat
  host, or a popped web/db VM). It probes everything reachable, attacks the C2
  service it beacons to (CALDERA is attacker-facing software), and tries
  hypervisor and guest-agent escape.
- **Consequences:**
  1. Segmentation does not contain a compromised **dual-homed** box or a **VM
     escape**. So the design minimises what is dual-homed and keeps the
     adversary-facing service off corp and off anything holding hypervisor
     credentials.
  2. The crown jewels are the **hypervisor** and the **orchestrator credentials**
     (the PVE API token and root SSH to the node). Anything the adversary can
     reach that touches either is a first-order finding, ahead of corp
     reachability.
  3. The **operator's browser** is a second dual-homed element: it is on corp
     and runs JavaScript served from lab UIs. A compromised lab UI serving it
     script is a breakout path the twin-side tap cannot see directly. Tracked
     for detection as §13.2 and for prevention (a proxy CSP) as item #2.
  4. Containment has to be a **default property** of every deploy, enforced at
     plan, Check and apply time. It cannot rely on the operator remembering.
  5. Any **controlled egress window** opened for provisioning is itself an
     actuation target. Assume the adversary is not a dumb beacon but a smart,
     AI-aided agent: given root on a twin host and the in-scope lateral path to
     the router (§13.4), it would drive the window's own control from inside —
     run the in-guest egress engine, raise a dormant NIC, mask an in-guest
     expiry timer. A window enforced *in the guest* is therefore defeatable by
     root in the guest. The window must be enforced **below the guest** (at the
     hypervisor/fabric, where the twin has no credentials or route) and must
     **never overlap an armed agent**. Tracked as D13 (§8.6).

## 2. Problem (dev45, observed 2026-12-02)

dev45's `nic0` → `vmbr0` is on corp (`10.80.76.108/20`, gw `10.80.64.1`);
`nic1/2/3` are idle. The live twin `te-186106` is deploy
`dc-baseline-ad-76da5655`.

1. **Routers bridged onto corp.** `agg-1` 121418, `agg-2` 869732, `core-1`
   623862 and `core-2` 184160 each have `net0 … bridge=vmbr0` and masquerade
   the twin's LANs out of it. Cause: `pass1_emit.ROUTER_WAN_BRIDGE = "vmbr0"`,
   emitted as `attach-vm-to-vnet[<router>@__wan__]` for every `kind: router`.
   The same leg is the engine's **only management channel** into VyOS:
   `rest._configure_vyos_router_ssh` arp-scans `vmbr0` for net0's DHCP address
   and SSHes to it directly.
2. **The o2 fabric NATted to corp.** Subnet `o2zbe2d1-10.255.251.0-24` had
   `snat 1`, which PVE renders as a `post-up` iptables SNAT out `vmbr0`, stacked
   246×.
   - Cause: `o2control/compose.py` defaulted the transport net to `egress: True`.
   - Cause of the stacking: every `reloadnetworkall` re-runs `post-up` without
     its `post-down`.
3. **Nothing filtered.** `pve-firewall` is disabled, twin NICs are `firewall=0`,
   and per-interface `forwarding=1` was set on `o2v7dc98` and on every `tev*`.

## 3. Verified facts (dev45, 2026-12-02/03)

The brief's ground truth, re-checked, plus what the checks added.

| # | Fact | Consequence |
|---|---|---|
| V1 | The host holds `o2v7dc98 = 10.255.251.1/24`. GRE tap feeds (`tapg_*`, remote `10.255.251.21` = XPress-SW-A `104 net1`) are host-originated and leave by `o2v7dc98`, so the `-o vmbr0` SNAT never matched them. | Removing the SNAT is safe for capture (done, §10). |
| V2 | **The `gateway` is the host's own address on `o2v7dc98`, and it is the GRE source.** | The brief's "remove `snat`/`gateway`" would stop every tap. Only `snat` was removed. |
| V3 | No engine bridge (`tebr_*`, `tesw_*`, `tev*`, `o2v*`) has a physical port. | No VLAN-hop path to corp. Twin bridges are already host-internal, which is **stronger than R8's dedicated NIC** (§7). |
| V4 | **Hypervisor reachable from the twin over IPv6.** The host had a link-local address on every engine bridge; `sshd` (`[::]:22`), `pveproxy` (`*:8006`), `spiceproxy` (`*:3128`) and `rpcbind` (`[::]:111`) listen on all addresses. An all-nodes ping on `tevb0b99` (the twin's `internet` segment) and on `tev2f092` (a core/agg link) drew replies from twin VMs, so they share L2 with the host. The tagged access LANs (`tesw_*`) did not. | A root adversary on a router, or on anything on the internet/sink segment (where the C2 segment would sit), could reach the hypervisor's SSH and API with no corp route at all. **Closed 2026-12-03 (§8.1, §10).** |
| V5 | `o2v7dc98`'s IPv4 address exposes the same host services to every VM on the capture fabric. | Sensors are a lateral path to the hypervisor. Closed by the same host table (input drop from engine bridges). |
| V6 | `br_netfilter` is not loaded. | Bridged frames never reach the host's inet hooks: a host table can filter host-routed and host-bound traffic, but **not** a VM's NIC on `vmbr0`. The router leak closes only by removing the NIC (D1) or downing its link. |
| V7 | **The orchestrator is `ragx-dev`** (VM 8100, `10.80.72.52`, on corp). It runs `axrange serve` and the CLI, and its `config/adapter.conf` holds the PVE API token and root SSH to dev45. The brief says o2-host is the orchestrator; on dev45, o2-host runs only the `axr-caldera` and `axr-prometheus` containers. Whether o2-host also holds PVE credentials is not yet checked (spike S5). | R9 is about CALDERA versus o2-host; the bigger crown jewel is ragx-dev itself (D2). |
| V8 | The containers are `axr-caldera` and `axr-prometheus`. 7010/tcp, 7011/udp and 8888/tcp are published on `0.0.0.0` **and `[::]`**; 7012/tcp is exposed but not published. 9090/tcp is on `0.0.0.0` and `[::]`. | Today both the C2 contacts and the UI answer on corp, over both stacks. |
| V9 | Native-switch D9 (`native-switches.md` §8): on OVS, `firewall=1` inserts `fwbr`/`fwln`, and the OVS port stops being `tap<vmid>i<n>`, which every SPAN mirror, `blocked` and `link_down` targets. | "`firewall=1` on twin legs" breaks capture; see D7. |
| V11 | **S5 answered (2026-12-03): o2-host holds no PVE credentials.** No token, no `api2/json`/`:8006` reference under `/root`, `/home`, `/opt`, `/srv`, `/etc`; no private SSH keys (only `authorized_keys`). | o2-host moves to lab-mgmt as is; no rebuild. It still runs CALDERA (adversary-facing) until D5. |
| V12 | XPress dependencies off corp: SW-B reads SW-A's store through `px.ini [axfsd] read_throttle_peer` (its `axfsd`/`axanalytics` hold `:443` to SW-A); NTP from public pools; DNS `10.80.64.2`; Grafana's update check to `34.120.177.193` (googleusercontent). SW-A also holds a passthrough **Napatech NT40E3-4** (4×10G capture card). | Only `read_throttle_peer` had to change. NTP comes from the proxy; DNS and the Grafana check are dropped by design. The Napatech is a capture input on a lab box (see §8.3). |
| V13 | The XPress web UI builds API URLs as `${location.protocol}//${location.hostname}/…`, dropping the port. | Behind a non-443 proxy port it breaks; the proxy rewrites those two patterns (§8.3). |
| V10 | `docs/design/attack-emulation-caldera.md`, named in the brief, does not exist. The Sandcat plant is `config_exec/render.py::render_sandcat_agent` (server = `adapter.conf` `O2_CALDERA_URL`). | n/a |

## 4. Target architecture

```
            corp (vmbr0/nic0)
   ragx-dev ─────┬──────────── [dev45 mgmt IP: API/SSH]  (residual, D2/D11)
                 │
          ┌──────┴───────┐  north leg: corp
          │ proxy / jump │  default-deny, per-backend allowlist, MFA, full log
          └──────┬───────┘  south leg: lab-mgmt          (only corp↔lab path)
                 │
   lab-mgmt = axlab0, 10.255.240.0/24 (host-internal, no port, no host IP, no default route)
     .1 lab-proxy · .10 o2-host (CALDERA, Prometheus) · .40 XPress-SW-B · .43 XPress-SW-A
                 │
          ┌──────┴───────┐  CALDERA box (dedicated VM, no PVE creds, no API route)
          │   CALDERA    │  ip_forward=0; UI on lab-mgmt; contacts on C2 IP only
          └──────┬───────┘
                 │  C2 segment (per twin, tapped)       (only twin↔lab path)
   twin data plane (tev*/tesw_* + sink) ── routers ── default route → sink
                 │
                 └── one-way GRE capture → sensor capture legs (o2v*, host-originated)
```

**Invariant:** no device forwards IP between any two of {corp, lab-mgmt, twin}
except through that boundary's single default-deny, logged chokepoint:

1. **corp ↔ lab-mgmt:** only via the proxy/jump host.
2. **twin ↔ lab-mgmt:** only the CALDERA C2 endpoint (tapped), plus one-way
   capture.
3. **twin ↔ corp:** none.

The hypervisor is the exception the design cannot remove. It sits on corp and
owns every bridge, which is why §8.1 hardens what it accepts from engine
bridges and D11 asks where its management lives.

## 5. The rule

| # | Rule | Status | Enforcement |
|---|---|---|---|
| R1 | The twin uplink attaches to an isolated egress, default the in-twin internet-sink vnet. Never a corp or lab bridge. | **[sign-off] D1** | planner drops `__wan__`; routers default-route to the sink |
| R2 | No data-plane NIC on corp or lab-mgmt; the only twin→lab touchpoint is the CALDERA C2 endpoint. | **[ship]** adapter guard + `NET-170`; **[sign-off]** for the lab-mgmt bridge and the C2 exception | adapter `attach-vm-to-vnet` refuses any non-engine bridge (only `__wan__` exempt until D1); `NET-170` warns per router, error with D1 |
| R3 | The host never routes twin→corp: no `snat` or corp-egressing `gateway`; idempotent apply; forwarding off on engine bridges. | **[ship]** | `NET-160`; adapter refuses `snat`; transport never SNATs; NAT dedupe; host table + `forwarding=0` on every apply |
| R4 | Every node is `management` or `data`; management deploys onto lab-mgmt; data never binds corp/lab; unclassifiable → refuse. | **[signed off 2026-12-14] D4** | plane follows from tier, fail-closed (§6) |
| R5 | Only the proxy and the CALDERA box are dual-homed; forwarding off, default-deny per leg. | **[sign-off] D3/D5** | built with those boxes |
| R6 | Dedicated CALDERA VM on lab-mgmt plus a tapped C2 segment; contacts bound to the C2 IP only; UI and Prometheus only via the proxy. | **[sign-off] D5** | `tap deploy` wires the C2 leg; Sandcat server URL = C2 IP |
| R7 | Egress off for adversary twins; any real outbound is opt-in, non-corp, allowlisted, and never while an attacker role is armed. | **[sign-off] D9** (with D1); **D13** for the controlled-window case | default: no egress leg exists at all; a window, if used, is hypervisor-gated and XOR with arm (D13) |
| R8 | Dedicated physical substrate for adversary twins. | **[signed off 2026-12-14, guard still to build] D8**, restated (§7) | holds by construction (host-internal bridges, verified); apply-time refusal guard not yet built |
| R9 | The adversary-facing box holds no privileges: no PVE/orchestration credentials, no API route, not the orchestrator. | **[sign-off] D5** | validator over the lab manifest, plus a live probe at deploy (spike S5) |
| R10 | Attacker VMs without the guest agent, hardened device set; the PVE API/SSH never twin- or lab-reachable. | **[ship]** for the API/SSH reach (host table); **[sign-off] D10** for the agent and devices | |
| R11 | Provision → cut egress → verify → arm. | **[sign-off] D10**; **D13** hardens the ordering into an interlock | the engine's arm step (§8.2 D10); D13 makes window↔arm a hypervisor-enforced XOR, fresh-twin-only |
| R12 | Dual-stack default-drop; log and alert on boundary events. | **[ship]** dual-stack host table with counted, logged drops, and IPv6 off on engine bridges; **[sign-off] D12** for alerting | |

## 6. Modes and placement

### 6.1 Sink (default) vs controlled egress (opt-in)

- **Sink:** routers default-route into the twin's `internet` segment, where the
  `role: sink` node answers for every external address
  (`twins/_shared/scripts/serve-sink.sh`; `three-tier-dc-manual` models
  `10.250.0.0/24`, sink `.10`). No leg exists to egress through, so the GAP-101
  router `egress:` phase is moot. That phase exists only for Debian routers, and
  VyOS refuses it.
- **Controlled egress (R7):** a per-twin egress vnet on a non-corp NIC/VLAN with
  default-deny and an allowlist, used only during provisioning (R11). dev45 has
  no known upstream on `nic1/2/3` today, so D9 recommends baking packages into
  images rather than building this. **D13 (§8.6)** is the alternative: when a
  window *is* used, it must be hypervisor-gated, XOR-interlocked with the armed
  adversary, and opened only on a never-armed twin — because an in-guest egress
  control is actuatable by a smart agent that reaches the router (§1.5, §13.4).

### 6.2 Management channel into the twin (the host backdoor)

The router's `__wan__` leg is today's only VyOS management path, so D1 cannot
ship alone. D6 proposes a per-twin **host-only mgmt vnet**:
- a simple zone with SDN DHCP for VyOS's `eth0=DHCP` template, and **no SNAT**;
- the host is the only other member, and the host table drops anything new from
  it toward the host;
- the orchestrator reaches routers by SSH `ProxyJump` through the node, where
  `discover_guest_ip_by_mac` already runs;
- routers take no default route from it.

Debian hosts keep QGA (no NIC needed). Attacker VMs have neither (D10).

### 6.3 Plane placement (R4)

- **Data plane:** every node of a `te`/`tfc`/`exr` plan. Fail-closed by
  construction: a twin config cannot declare `plane: management`, and the
  validator refuses it if it tries.
- **Management plane:** standing lab components declared in a **lab manifest**
  (the `o2` tier's surface manifest grown into it): o2-host, the CALDERA box,
  Prometheus, sensors' mgmt legs, the proxy. Each entry names its plane, its
  legs and its bridges.
- **Refusals at plan and apply time:** a management entry with a corp leg (the
  only corp-resident component is ragx-dev, which is not deployed by the engine)
  and a data-plane NIC on corp or lab. An unknown bridge is refused, because the
  engine-bridge allowlist decides it.

## 7. R8, restated: host-internal beats a dedicated NIC

V3: twin bridges already have **no physical port**. A packet on them can only
leave through a VM or the host's IP stack, both covered above. Pinning them to
`nic1` would **add** a physical path that does not exist today.

D8 proposes R8 as: **no engine bridge and no lab-mgmt bridge has a physical
port**, checked at apply time (`/sys/class/net/<port>/device`) and refused
otherwise. lab-mgmt is built host-internal too: every lab component is a VM on
dev45. `nic1/2/3` are reserved for R7 controlled egress, if ever, on their own
VLAN. The hypervisor's corp footprint is its own management IP. Moving twins to
another NIC does not shrink it; that is D11.

## 8. Changes

### 8.1 [ship] Built and live

| Area | Change | Commit |
|---|---|---|
| o2 | `compose.py`: a transport net defaults to `egress: False`. | `aceb30e` |
| planner | `create-subnet.snat` is false on any `transport: true` net. | `aceb30e` |
| adapter | `create-subnet` refuses `snat` (`containment-violation`). | `aceb30e` |
| adapter | `attach-vm-to-vnet` refuses any non-engine bridge, except `__wan__` until D1 and the `o2` tier. | `aceb30e` |
| adapter | `apply-sdn-config` deletes stacked duplicate SNAT/MASQUERADE rules. | `aceb30e` |
| validator | `NET-160` (error): no `egress: true`. `NET-170` (warning): a router uplink on the corp bridge. 150 → 152 rules. | `aceb30e` |
| adapter (host) | `apply-sdn-config` installs host containment on every apply and **fails the deploy if it doesn't install**: `disable_ipv6=1` and `forwarding=0` on every engine bridge, plus `table inet axr_contain`. That table drops anything new from an engine bridge toward the host, and anything the host would route into or out of one, for both IPv4 and IPv6. Drops are counted and rate-limit logged (`axr-contain-in`/`-fwd`). The table is replaced atomically, so it is idempotent. | `c67f774` |

| adapter (host) | The host containment script installs itself (`/usr/local/sbin/axr-contain.sh`) and `axr-contain.service` (after `networking.service`), so a node reboot re-applies it. The 2026-12-03 power-outage reboot had dropped the runtime table. Also covers lab bridges (`axlab*`), which stay off the engine-bridge allowlist. | this change |
| config_exec | A twin's Sandcat agent beacons only to `overlays.adversary[].server` or `O2_CALDERA_C2_URL`, **never** to `O2_CALDERA_URL`. That one is now the corp-side proxy, so the old fallback would have pointed twins at corp. Unset → `agent-no-server`. | this change |

### 8.2 [sign-off] Decisions

| # | Decision | Recommendation |
|---|---|---|
| **D1** | **[built 2026-12-09, §8.4]** **Router uplink to the sink:** drop `__wan__`; routers on the uplink segment default-route to the `role: sink` node; a twin with routers and no sink fails to plan; `NET-170` becomes an error; VyOS nameservers point at the twin's DNS node. | Yes, with D6 and D9. |
| **D2** | **[signed off 2026-12-14 — option (a)]** **Where the orchestrator lives.** ragx-dev holds the PVE token and root SSH, and is on corp (V7). **(a) Keep it there, hardened as a crown jewel — chosen.** (b) Move orchestration to a lab-mgmt VM behind the jump was rejected: with D11 out of scope the hypervisor API is intentionally corp-open anyway, so moving the orchestrator off corp buys little. **Accepted residual:** a corp-side compromise of ragx-dev reaches the hypervisor (same class as the D11 residual). **Hardening done 2026-12-15:** `config/adapter.conf` (PVE token + root-SSH key path) is gitignored and untracked, and was tightened from 0644 to **0600** on ragx-dev (its referenced SSH key was already 0600). **Remaining follow-on:** keep what the orchestrator trusts back from twin guests minimal. | Option (a), signed off. Residual consciously accepted. |
| **D3** | **[built 2026-12-03, §8.3]** **Stand up lab-mgmt + the proxy/jump host. This is the re-architecture.** lab-mgmt is a host-internal bridge (no physical port, no host IP, so the host does not route it). The proxy is a hardened VM: north leg corp, south leg lab-mgmt; reverse proxy for UIs and jump for SSH; per-backend allowlist, MFA, full logging; `ip_forward=0`. Then move o2-host, Prometheus, the CALDERA UI and XPress-SW-A/B management onto lab-mgmt. | Yes. It changes the out-of-band O2 stack and the XPress appliances' management addressing, so it needs the user's go and a maintenance window. |
| **D4** | **[signed off 2026-12-14]** **Plane = tier, fail-closed** (§6.3); management components come from the lab manifest. An explicit `plane:` tag is allowed but may only say `data` in a twin. As built: the twin IR carries no management-plane concept (plane follows purely from tier), the adapter refuses any data-plane NIC on corp or a non-engine bridge, and the `o2` tier is the only management plane and is exempt — green in `test_egress_containment.py` (`test_data_plane_nic_on_corp_bridge_is_refused`, `test_tfc_nic_on_corp_bridge_is_refused`, `test_o2_tier_is_management_plane_and_exempt`). | Yes: no per-node field to forget, so it is fail-closed by construction. |
| **D5** | **[built 2026-12-09, §8.5]** **Dedicated CALDERA box (R6/R9):** a new VM, not o2-host. Leg 1 lab-mgmt (UI, reached only via the proxy); leg 2 the twin's C2 segment, wired by `tap deploy`. Contacts are published on the C2 IP only (no `0.0.0.0`/`[::]`). No PVE credentials, no route to the API (the host table already drops anything new from engine bridges; lab-mgmt carries no host IP). `firewall=1` on the C2 NIC (allow 7010–7012/8888 in, nothing out). | Yes. Its C2 NIC is not a mirror source; capture mirrors the router side of the C2 segment (V9). |
| **D6** | **[built 2026-12-09, §8.4]** **Host-only mgmt vnet for VyOS** (§6.2). | Yes, with D1. |
| **D7** | **Firewall model.** The brief: enable `pve-firewall` plus `firewall=1` on twin legs. That breaks every tap (V9), and enabling the datacenter firewall changes the hypervisor's input policy cluster-wide. Proposal: the **host table** (built) as the hypervisor and forwarding guard; `firewall=1` **only on the chokepoint VMs' legs** (proxy, CALDERA C2 NIC), which are not mirror sources; **no** `firewall=1` on twin-internal legs. Under the threat model those legs carry no corp or lab path once R1/R2 hold. | Proposal as stated. If the user wants per-NIC filtering on twin legs as well, that is a tap-fabric rework (mirror `fwln` ports) plus a capture re-verify. |
| **D8** | **[signed off 2026-12-14, guard still to build]** **R8 restated** (§7): no physical port on any engine or lab-mgmt bridge, enforced at apply time; `nic1/2/3` only for R7. As built: the invariant **holds by construction today** — every engine/lab bridge is host-internal with only virtual ports (verified 2026-12-14 on dev45: `axlab0`/`axprov0`/`o2v*`/`tev*` carry only VM taps/veths; `vmbr0`, the one physically-ported bridge via `nic0`, is not an engine bridge — `test_host_bridges_are_not_engine_bridges`). **Not yet built:** the apply-time `/sys/class/net/<port>/device` refusal that would reject a bridge if a physical port were ever added (the `/device` check exists only as the mirror-MTU skip guard in `adapter_proxmox/ssh.py`). | Yes. |
| **D9** | **Packages under sink mode:** bake each twin's package set into image profiles (`catalog/image-profiles.yaml`), so deploy installs nothing. | Yes (the user chose this 2026-12-02). Needs an image-build round per profile. **Either/or with D13** (bake *or* window) — adopt one for the package problem, not both. |
| **D10** | **Attacker VMs (R10/R11).** The engine provisions over QGA, which installs the Sandcat unit **enabled and running** — `render_sandcat_agent` does `systemctl enable --now` with `WantedBy=multi-user.target`, so the agent beacons from plant time and comes back up on every boot (it is *not* installed disabled; it is disabled only at teardown, `o2control/exercise.py`). Arm step: `qm set --agent 0` and strip unused devices (serial, spice/clipboard, virtiofs, balloon — on the Debian cloud template that is `serial0` + its `vga: serial0`, and `balloon`); verify no egress leg exists and the host table is live; then **restart**. Because the unit is already persistently enabled, it simply comes back up **unattended** after the restart — now with no QGA and no backdoor. So arming *is* the restart that **removes the QGA backdoor and hardens the device set**; it is not what makes Sandcat live (that is live from plant time). Proven end-to-end by spike **S6** (§9, 2026-12-14). **Caveat for sign-off:** because the agent is live from plant, it also beacons on any *unintended* boot before a deliberate arm — the "live only after arm" property the earlier draft implied does not hold in code. **D13's arm-gate is a precondition inside this step:** it extends the "verify no egress leg exists" check into the full window↔arm XOR (§8.6). | Yes. Arming becomes a `tap`/`exr` step, not a `te` deploy step. |
| **D11** | **[out of scope — user decision 2026-12-14]** **Hypervisor management.** dev45's API/SSH stays on corp (nic0) and is deliberately left **broadly reachable from corp**: the operator needs direct corp→dev45 access for routine work, and a corp-side ACL would complicate it. The earlier proposal — restrict corp access to ragx-dev + the proxy north leg now, relocate the management plane behind the lab jump later (needs a second host IP + a PVE cluster-network decision) — is **not pursued in this work**. **Accepted residual (explicit):** the hypervisor management plane (`:8006`/`:22`) is the trust root for all twin containment and stays reachable from the whole corp LAN; a corp-side compromise of dev45 would collapse twin containment from above. This is an inbound, corp-side exposure only — it does not weaken the twin→corp containment (D1–D10). Reconsider only if the corp-side threat model tightens. | Out of scope; residual consciously accepted. |
| **D12** | **Boundary alerting (R12). [Phase 1 built + live-validated 2026-12-15; Phase 2 pending.]** A small READ-ONLY engine check `axrange contain status` (one SSH round-trip to the PVE node; also summarized in `te info`) that reads the `axr_contain` drop counters per chain and reports violations: a `te-`/`tfc-`/`exr-` VM NIC on a non-engine bridge (except the D13 window leg on `axprov0`, by name); an engine bridge with IPv6 enabled; and a SNAT/MASQUERADE rule that would NAT **twin** egress. Human output + `--format prometheus` (node_exporter textfile) + nonzero exit on violation. Two semantics were corrected against the live host during validation: **(a) SNAT is scoped to twin source CIDRs** (from `/etc/pve/sdn/subnets.cfg`, engine vnets only) — flagging *any* host SNAT is wrong because PVE SDN stacks benign per-subnet snat; **(b) the per-bridge `forwarding=1` sysctl is NOT a violation** — PVE sets `forwarding=1` on every bridge it owns (corp and engine alike), so the check instead verifies the `axr_contain` FORWARD chain's iif+oif drop rules are present (`forward_guard`), which is the real enforcement. Live-validated on dev45: clean on the healthy lab, and a deliberate probe toward a host IP on an engine-glob interface raised the input-drop counter 0→5, which the check reported. **Phase 2 (deferred — user decision 2026-12-15, to be tackled later at the appropriate time):** the node_exporter textfile exporter + systemd timer + `prometheus.yml` scrape job + alert rule. The scrape-path question: Prometheus lives on lab-mgmt (o2-host) and *pulls* lab-mgmt targets, but the containment data is generated on dev45/ragx-dev (corp), and lab→corp is closed by design — so a normal pull is impossible without opening a lab→corp hole. The analysed options were (A) a **Pushgateway co-located with Prometheus on o2-host** — ragx-dev POSTs the textfile on a systemd timer through the proxy (additive published port `9091`, orchestrator source-IP already allowed cert-free), Prometheus scrapes `127.0.0.1:9091`; needs an `axr_contain_last_push_timestamp_seconds` metric + a **staleness alert** so a dead pusher doesn't read healthy; (B) keep alerting corp-side on ragx-dev where the data already is (nothing crosses, but observability splits from the lab Prometheus); (C) a corp-side Prometheus/agent remote-write into the lab Prometheus (same allowed direction as A, heavier). **Recommended when resumed: (A)** — it travels only the already-trusted corp→lab direction, adds no new lab→corp reachability, and uses only additive proxy rules. Until Phase 2, the check is run on demand (`axrange contain status`, nonzero exit) and surfaced in `te info`. | Yes, as one small read-only check. Phase 1 is the check; Phase 2 is the Prometheus wiring. |
| **D13** | **[signed off 2026-12-10, building; §8.6] AI-aided-adversary provisioning window, revises D1/R7/R11.** Chosen over D9 as the package strategy. A twin may open a *provisioning egress window* to a package mirror (so deploy-time installs and real-app servers work under containment), but the window is enforced **below the guest** and is XOR-interlocked with the armed adversary. The window leg is a hypervisor NIC: attach/detach is a PVE operation the twin has no credentials for (R9/D5), and the host table (R12) drops it until attached. Arming physically detaches the leg; opening the window physically refuses the C2 leg — the interlock is the actual NIC set, not a flag, and the arm gate requires a verified-`measure` read-back (`o2control/containment.py`). The window opens only **human + MFA, out-of-band** via the proxy; nothing in the twin can trigger or request it. Expiry is a hypervisor-side timed detach, **never** an in-guest timer (a root agent masks that). `mode: cidrs` pins the leg to a single signed, pinned mirror. A window may open **only on a never-armed, freshly-cloned twin**; once armed, a twin is contaminated and **destroyed, never re-provisioned** (closes the dormant-implant path without having to prove absence of one). | Yes **if** you accept weakening D1 from "no egress leg ever exists" (structural) to "a leg may exist transiently, hypervisor-gated, XOR with arm, fresh-twin-only" (enforced mutual exclusion). It is the **either/or alternative to D9** for the package problem (pick one, not both): D9 avoids egress by baking; D13 permits a controlled window where baking is impractical. |

### 8.3 The management-plane leg, as built (D3, 2026-12-03)

Config in `o2/lab-proxy/` (templates, `lab.env`, idempotent `provision.sh`
run from ragx-dev). Operator guide (SSH and web access, authenticator enrolment by QR,
user admin, troubleshooting): `o2/lab-proxy/README.md`. Secrets live only in `~/.axrange/lab-pki` (0700, never in
the repo): the lab CA (key included), the proxy's server cert, the `ops`
client cert (`ops.p12` plus its password), the jump account's TOTP seed, and
copies of web users' seeds for enrollment (`web-<user>.totp`).

- **lab-mgmt:** Linux bridge `axlab0` on dev45 (`/etc/network/interfaces`, PVE
  network API). No physical port, no host IP, IPv6 off, `forwarding=0`, and
  covered by `axr_contain`, so the host neither answers nor routes on it.
  Members get static addresses and **no default route**, and no DNS.
  `/etc/hosts` names the peers.
- **lab-proxy** (VM 130, Debian 12, `onboot`). `eth0` is corp (DHCP,
  `10.80.72.15`); `eth1` is lab `10.255.240.1`.
  - **Forwarding:** `ip_forward=0` and IPv6 forwarding off; IPv6 is off on
    `eth1`.
  - **nftables, default-deny on both legs.** In from corp: 22, 8443, 8444,
    8888, 9090. In from lab: only NTP. Out to lab: only each backend's own
    ports (o2-host 22/8888/9090; XPress 22/443). Forward: drop. Every drop is
    counted and logged.
  - **Web:** nginx, one published port per backend.

    | Port | Backend |
    |---|---|
    | 8443 | XPress-SW-B UI and `/axquery` |
    | 8444 | XPress-SW-A UI |
    | 8888 | CALDERA UI/API |
    | 9090 | Prometheus |

    Access needs one of three things:
    - a **TOTP sign-in** (`axr-lab-auth`, added 2026-12-08), which sets a
      12-hour, host-scoped session cookie that covers every port;
    - a client cert from the lab CA (kept for scripts and machine clients);
    - the orchestrator's source IP (`10.80.72.52`, which the engine's own calls
      come from).

    nginx checks each request through `auth_request`. Browsers without a
    session go to `/axr-auth/login`; API clients get 401. Then the backend's
    own login applies; Prometheus has none, so the sign-in is its only gate (its
    proxy basic auth was dropped). The access log records the signed-in user or
    the cert DN.
  - **Sign-in service** (`o2/lab-proxy/axr_lab_auth.py`): stdlib Python on
    `127.0.0.1:9180`, under a sandboxed systemd unit (user `axrauth`).
    - Codes are RFC 6238, so any authenticator app works.
    - One seed per user, in `/etc/axr-lab-proxy/users.json`. Manage with
      `sudo axr-lab-user add|del|list <name>`; `add` prints the seed.
    - Each code works once, and failures are rate-limited per user and per IP.
    - Removing a user ends their sessions at the next request.
    - The session cookie is stripped before requests reach the backends.
  - **XPress UI rewrite (V13):** `sub_filter` turns `||location.hostname,` and
    `window.location.hostname}/` into `location.host`, which keeps the port.
  - **SSH:** a jump-only account `jump` (no shell, `PermitOpen` only the three
    lab hosts' `:22`, no TTY or agent forwarding). It needs key + TOTP, except
    key-only from the orchestrator. The admin account `axadmin` is reachable
    only from the orchestrator, key-only. The guest agent stays as the
    break-glass path.
  - **chrony** serves time to lab-mgmt.
  - **No credentials:** no PVE token and no orchestration keys on the proxy.
- **o2-host** (VM 121) is now `10.255.240.10`.
  - Network: netplan static, cloud-init network rendering disabled,
    `ipconfig0` static to match.
  - Time from timesyncd via the proxy.
  - CALDERA and Prometheus are unchanged. Prometheus now scrapes the XPress
    node_exporters (`:9101`) instead of the placeholder.
- **XPress-SW-B / SW-A** (VMs 103/104) are now `.40` / `.43`. NetworkManager
  is set to manual, never-default, IPv6 off, with chrony pointed at the proxy.
  - SW-B's `read_throttle_peer` now points at `10.255.240.43`, and its
    `axfsd`/`axanalytics` reconnected.
  - The capture legs (`ens19` on the o2 net, SW-A's Napatech) are untouched.
  - Pre-change copies are in `/root/axr-lab-pre-20261203/` on each node.
- **ragx-dev:**
  - `adapter.conf`: `O2_CALDERA_URL` and `O2_PROMETHEUS_URL` now point at
    `https://10.80.72.15:8888` and `:9090` (backup at
    `~/.axrange/adapter.conf.bak-20261203-pre-labmgmt`).
  - The XPress-SW-Reader source endpoint is now
    `https://10.80.72.15:8443/axquery`.
  - SSH to lab hosts goes `-J jump@10.80.72.15`.

**Residuals and notes:**
- **CALDERA is still on o2-host, a lab-mgmt box.** Twins cannot reach it
  today: there's no route, and agents now refuse without a C2 URL. D5 moves the
  adversary-facing service onto its own box with a tapped C2 leg; until then,
  no Sandcat beacons.
- **XPress-SW-A snapshot `snap_20260722_autofs` still has `net0` on `vmbr0`.**
  A rollback would put SW-A back on corp, so re-bridge after any rollback.
- **The Napatech's physical ports** are a capture input into a lab box. They
  should stay receive-only (SPAN/tap); cabling is outside this design.
- **Dropped by design:** XPress Cockpit (`:9090` on SW-A) is not published. The
  lab has no DNS or apt. Updates go through an explicit, temporary relay on the
  proxy when needed, never a route.
- **Rollback:** each VM's old `net0` is in `/root/axr-lab-move-20261203.log` on
  dev45. Re-bridge it to `vmbr0`, then run `/usr/local/sbin/axr-lab-revert.sh`
  on the XPress nodes, or restore `/root/50-cloud-init.yaml.pre-lab` on
  o2-host.

### 8.4 The data-plane leg, as built (D1 + D6, 2026-12-09)

**D1, the sink uplink** (`planner/uplink.py`, `pass1_emit`):

- No `__wan__` leg is emitted; `attach-vm-to-vnet` has no exception left (a
  router NIC on `vmbr0` is a `containment-violation`).
- A sink is any node with `role: sink`, `internet-sink` or
  `internet-sink-<n>`. The egress block's sink resolution uses the same test.
- An **edge** router (a leg on a sink segment) gets `0.0.0.0/0` via the sink
  and, when it runs OSPF/IS-IS, `default-information originate`. A Debian
  router behind it defaults via the neighbour that starts its derived path to
  the sink segment. A router that authored its own default keeps it.
- VyOS name servers are the sink(s) (authoritative for the twin's world).
- Routers masquerade nothing. Debian: `ROUTER_FORWARD_SCRIPT` (forwarding
  only). VyOS: no `nat source`, and the mgmt lease's default is refused.
- `egress: provision` is refused at plan time (it opens real egress over an
  uplink that no longer exists; bake packages, D9). `measure` is validated
  (its sink must resolve) and carried by the topology; no in-guest phase
  engine is installed, so the router row carries no `egress` input and the
  tap/tfc containment gate has nothing to read. Deploys made before D1 keep
  their recorded posture and gate as before.
- **Deviation from the D1 text:** a twin with routers and **no sink still
  plans**; its routers just get no default route (contained: nothing to reach).
  `NET-170` is a **warning** saying so. Refusing it would have stopped 13
  catalog twins, three legacy archetypes and much of the test corpus from
  planning without making any twin more contained. Tightening it to an error
  is a one-line change if wanted.

**D6, the VyOS management leg**:

- Per twin: zone `tez<5hex>` (Simple, `dhcp=dnsmasq`, `ipam=pve`), vnet
  `tem<5hex>` (the reserved net id `__mgmt__`), subnet: one /24 of
  `100.64.0.0/10` picked from the plan id, stepped past any twin segment;
  gateway `.1` on the host, DHCP `.10`–`.250`, no SNAT. Both shapes match
  `is_te_zone`/`is_te_vnet`, so teardown and `is_engine_bridge` cover them.
- `create-sdn-zone` preflights the node: dnsmasq installed, `dnsmasq.service`
  not running (it would answer on corp). `create-subnet` refuses a CIDR the
  node already holds on another interface.
- Host table: `iifname "tem*" udp sport 68 udp dport 67 accept` is the one
  opening; SSH to a router is host-initiated, so its replies are established.
- VyOS eth0 (net0) sits on it; the engine finds the lease by `arp-scan` on
  the mgmt bridge and SSHes through the node (`ProxyCommand`, so the hop uses
  the operator key too).
- The mgmt leg is never published: the inventory skips `__mgmt__`, so no tap
  scope, fidelity row or reader sees it; pass 3 treats it like `__wan__`.
- libvirt: refuses the mgmt zone (that adapter builds no DHCP); its Debian
  routers take the forwarding-only path.

**Live check (dev45, 2026-12-09, `te-f89d20`, twin `d1verify`):** a sink
(`internet-sink`, answering 8.8.8.0/24 and 1.1.1.0/24 locally), core-1 and
agg-1 (VyOS, OSPF area 0), web01 on the LAN. Deploy completed. No NIC on
`vmbr0`; both routers' eth0 on `tem1b047` with SDN reservations (DHCP rule
counted 8 packets). core-1: static default via the sink, no masquerade;
agg-1: default learned by OSPF. web01 traceroute to 8.8.8.8: agg-1, core-1,
sink. From web01 and both routers: 9.9.9.9, dev45, the corp gateway,
ragx-dev, the lab proxy and the mgmt gateway all unreachable. Not covered:
capture (the twin had no tap tier).

**Catalog impact:**

- corp-twin, corp-twin-devlab, svc-engines: `egress.phase` provision →
  measure. Untracked local twins still declaring `provision` (corp-tree,
  corp-twin-native) now fail to plan with the D1/D9 message.
- `perimeter: wan` / `tap: wan` / `wan-perimeter` resolve to nothing on a D1
  deploy and the tap plan refuses; tap the sink segment's `<seg>-perimeter`
  instead. Only corp-enterprise's `gw-span.yaml` uses it (and that twin has
  no sink).
- Every twin that installs packages at deploy time (most of the catalog)
  fails its `provision-app` until its image profile bakes them in (D9).

### 8.5 The CALDERA box and its C2 legs, as built (D5, 2026-12-09)

**The box** (`o2/caldera-c2/`, vmid 122 `caldera-c2`, a clone of o2-host):

- lab-mgmt `10.255.240.11`, no default route. The proxy's `:8888` now lands
  here (`CALDERA_C2_IP` in `o2/lab-proxy/lab.env`); the box admits `:8888` and
  `:22` from the proxy address only.
- Caldera only: Prometheus, the o2 compose tree and `observability.conf`
  (which held `AXRANGE_API_TOKEN`, an orchestrator credential) are gone. No
  PVE credentials, no private keys (checked).
- `ip_forward=0`: Docker runs with `iptables:false`, no bridge; Caldera uses
  host networking, so nothing needs forwarding. nftables: `c2*` interfaces
  reach only the agent filter (`8889`); `output` rejects anything new.
- **Agent filter** (`o2/caldera-c2/c2-filter.py`, added 2026-12-09 after a
  twin logged into Caldera with `red/admin` over its leg): Caldera serves its
  UI, admin API and HTTP contact on one port, so the twin legs never see
  `8888`. The filter passes `POST /beacon`, `GET`/`POST /file/download` and
  `POST /file/upload` to Caldera on loopback, strips cookies and the `KEY`
  header, and answers everything else 404. The C2 URL is
  `http://<leg>:8889`.
- **Caldera locked down:** runs `--environment local` instead of
  `--insecure`; generated passwords for `red`/`admin`/`blue` and new API
  keys (`~/.axrange/lab-pki/caldera.env` on ragx-dev); the unused contacts'
  secrets replaced. Applied by `o2/caldera-c2/apply.sh`. From the box, the twin's sink, router and host,
  o2-host, the proxy, and dev45 `:8006`/`:22` were all refused.
- o2-host's Caldera is stopped (restart `no`, out of `services.env`); its
  data moved with the clone. Rollback in `o2/caldera-c2/README.md`.

**The C2 leg, per twin** (`attach-c2-leg`, OP-NET-090):

- Planned when a twin plants adversary agents (`default_agents_on:
  [adversary]`) and has a sink: on the sink segment of the first sink by node
  id, at host `.5` (stepped past any taken address), replies via the
  lowest-id router on that segment. Every adversary `install-agent` takes the
  leg's `c2_url` as its server. The twin's routers already default toward
  that segment, so no route changes.
- The adapter (`O2_CALDERA_C2_VMID=122`, which also protects the box from
  every destroy) hotplugs a NIC on the twin's vnet (deterministic MAC,
  `firewall=0`; reused on re-run), and through the guest agent writes a
  netplan file that renames it `c2<vnet>`, sets the address, and routes its
  replies through a table of its own selected by source address (so the box
  still has no default route). It refuses a non-twin bridge, the twin's mgmt
  vnet, and a subnet another leg already holds (two armed twins with the same
  sink CIDR).
- Teardown (step 3c, before the vnets) removes the leg's netplan file and
  the NIC, only while that NIC is still on the twin's vnet, never the box.
  Works in a scoped `--update` too.
- No box configured: no NIC, and agents fall back to `O2_CALDERA_C2_URL`
  (unchanged). libvirt: always that fallback.
- The leg NIC is not published or tapped; capture sees C2 traffic on the
  router side of the sink segment (V9), as S2 showed.

**Filter live (dev45, `te-07f5f5`, 2026-12-09):** from web01, Caldera's 8888 unreachable; on 8889 the UI, `/enter` with red/admin, the API with and without a `KEY` header, and a beacon with a query string all 404; 7010/7012/8022/2222/22 blocked; the engine-planted agent beaconed via `:8889` and registered; beacons to `10.250.0.5.8889` in the GRE stream to XPress-SW-A. A full `te destroy` removed the leg before the vnets. Proxy: default logins and `ADMIN123` refused; the new ones work.

**Live (dev45, `te-f89d20`):** `te deploy --update` adding `default_agents_on:
[adversary]` to web01 attached `net1` on `tev4733b`, and the engine-installed
agent registered via `http://10.250.0.5:8888`. An `--update --allow-destroy`
dropping it removed the leg (`c2-leg 122:net1: removed`); re-adding restored
it with the same MAC.

**Not done:**

- `firewall=1` on the C2 NIC (D7/S4 still open): the box's own nftables is
  the guard for now.
- The Exercise tier (`exr`) still takes an explicit `server:`; it should
  read the te deploy's `attach-c2-leg` output.
- An agent stays installed after its op is removed (install-agent has no
  teardown), and then beacons to nothing.

### 8.6 The provisioning window vs a smart adversary (D13, proposed 2026-12-10, signed off 2026-12-10)

**Why this exists.** Under D1 a contained twin has no route to a package
mirror, so its VMs cannot `apt install` the servers a real-app traffic mix
needs (`bind9`, `nginx`, `chrony`, `curl`, `dnsutils`, `openssl`). D9 answers
this by baking packages into images. D13 is the alternative answer: open a
short, controlled **egress window** to a mirror during provisioning, then close
it before the twin is ever armed. The two are **per-twin alternatives** — for a
given twin's package problem you pick one, not both; across the fleet you may
bake where you can and window where you cannot.

**What already exists (do not rebuild).** The egress posture is a twin-level
`egress:` block (`axrange.ir.schema.Egress`) with two phases rendered by
`adapter_proxmox/egress_render.py` and flipped in-guest on the router by
`/usr/local/sbin/axr-egress-phase.sh`:

- `measure` — contained: drop everything forwarded to/from WAN, default-route
  to the `role: sink` node. This is the fail-safe default (missing/unknown
  phase → `measure`; a failed `provision` transition forces `measure` back on
  before it errors; the state row is invalidated to not-contained *before* the
  guest is touched, so a crash never leaves a stale `measure`).
- `provision` — real egress: re-assert the LAN→WAN masquerade.
- `mode: cidrs` restricts egress to an allowlist of prefixes instead of
  `mode: default`. §6 capture scoring already refuses to score a window that
  ran in `provision`.

**The weakness D13 fixes.** That machine is enforced *in the router guest*. The
router is a twin VM, and lateral movement to it is in-scope (§13.4). A smart,
AI-aided Caldera agent that reaches the router does not defeat the interlock —
it *becomes* what the interlock trusts: it runs the egress engine, raises a
dormant NIC, rewrites the phase file, masks the expiry timer. An interlock a
root agent can actuate is not an interlock. The agent's intelligence only
matters where it can actuate; the fix is to make opening egress an operation it
cannot perform even with root on every twin VM.

**The control, enforced below the guest.**

1. **The window leg is a hypervisor object, not a guest object.** Opening the
   window = `qm set` to attach a mirror NIC + a fabric route; that needs PVE
   credentials the twin does not hold (R9/D5), and the host table (R12) drops
   the leg until it is actually attached. A root agent can raise interfaces that
   *exist*; it cannot make the hypervisor wire a NIC to the mirror network.
2. **The XOR is the actual NIC set, not a flag.** `armed` ⇒ the mirror NIC is
   physically detached at PVE and has no host-table allow. `window-open` ⇒ PVE
   will not attach the C2 leg and no Sandcat unit is planted. The two
   transitions are gated by one per-twin lock (no TOCTOU), and each reads the
   other's ground truth — the arm gate requires a verified-`measure` read-back
   (`egress_live(…, "show").contained`), the window-open gate probes for any
   adversary artifact (planted/running Sandcat, an attached C2 segment). Both
   fail closed to `measure` + disarmed, so a crash mid-transition lands in the
   safe corner, never "open and armed."
3. **Human + MFA, out-of-band.** The window is opened by an operator through
   the lab-proxy path (TOTP/MFA, built in D3) against the orchestrator, which
   the twin has no route to. There is no API, file, or queue inside the twin
   that can request or forge a window. An agent in the twin has no channel to
   ask for the door.
4. **Expiry lives at the hypervisor, never in-guest.** The deadline is a timed
   PVE-side detach (or the fabric drops the leg), because an in-guest
   systemd timer is maskable by root and so worthless here.
5. **Mirror-only and signed.** `mode: cidrs` pins the leg to one mirror prefix;
   the mirror serves only apt-signature-verified packages and is itself minimal
   and pinned. Even a hypothetically-raised leg reaches one host and cannot
   deliver unsigned code; D12 boundary alerting and the capture tap both watch
   the window.

**Why this beats an intelligent agent.** Because the XOR is enforced below the
guest, **while the window is open the agent is provably not executing** (the arm
gate guarantees Sandcat is not planted). There is never an instant when "agent
running" and "egress reachable" coexist, so the agent's cleverness has no moment
to act in. It cannot re-attach a NIC, and it cannot be alive during the only
time a NIC is attached.

**The persistence residual, and the lifecycle rule that closes it.** The move a
smart agent would reach for is to survive an armed phase as a dormant implant
and fire during a *later* window. You cannot prove absence of an implant on a
once-compromised live host, so the answer is structural, not a probe: a window
may open **only on a twin that has never been armed** — freshly-cloned, pristine
images. Once armed, a twin is contaminated: it finishes its exercise and is
**destroyed, never re-provisioned**. The lifecycle is one-way and matches the
§13 ROE (throwaway twin, tear down after):

```
deploy fresh (clean images) → [optional provisioning window on pristine VMs]
   → detach leg + verify measure → ARM → exercise → DESTROY
                                   └──── no path back to a window ────┘
```

**Honest residuals.** The mirror is a trust anchor (poison it and you poison
provisioning — mitigated by signed packages and a pinned, minimal mirror). The
operator is in the loop (a smart adversary might try to manufacture a reason for
a window — mitigated because the open is out-of-band, MFA'd, and a pre-arm
lifecycle step, never driven by in-exercise telemetry). And D13 is a real
weakening of D1's strongest claim: from "no egress leg ever exists" to "a leg
may exist transiently, hypervisor-gated, XOR with arm, fresh-twin-only." That
trade is the decision to sign off.

**Build sketch (not built).** The arm gate and window-open gate land in the
D10 arm path and in `o2control/containment.py` (beside `egress_live`); the
per-twin lock and the phase read-back already exist there. The leg attach/detach
and the timed expiry are adapter (`qm set`) operations keyed on the state
store, with the host-table allow added/removed in lockstep. The mirror is a new
pinned lab host (apt-cacher-ng or a static Debian mirror) on a non-corp
segment. corp-hq-trex, being disarmed (`default_agents: false`), is the safe
first user of the window: the XOR has nothing to exclude for it yet.

**First brick built 2026-12-10 — the pinned mirror.**

- **Provisioning segment `axprov0`** on dev45: a host-internal Linux bridge
  (`bridge-ports none`, no host IP, IPv6 disabled via
  `/etc/sysctl.d/90-axprov0-no-ipv6.conf`), the same pattern as `axlab0`. Subnet
  `10.255.244.0/24`. This is the segment the future window-leg attaches twins to.
- **`lab-mirror` VM (vmid 105)** cloned from `img-debian-12-cloud` (620):
  dual-homed on `axlab0` (mgmt, `10.255.240.12`) and `axprov0` (serve,
  `10.255.244.10`), **no corp NIC** (confirmed absent from the vmbr0 inventory).
  Mgmt key in `~/.axrange/lab-pki/lab-mirror.key`; managed via the dev45 guest
  agent (not in the jump allowlist).
- **The repo:** a signed partial Debian mirror — the 173-package dependency
  closure of corp-hq-trex's install set (bind9, dnsutils, chrony, curl, nginx,
  openssl, isc-dhcp-server, ldap-utils, sasl modules, samba, smbclient,
  openssh-client, sshpass), 70 MB, built in a throwaway `debian:12` container on
  ragx-dev and signed with a lab key (`B321B1C6C40BFCCC`; pubkey
  `~/.axrange/lab-pki/lab-mirror-repo.asc` and `/srv/mirror/axr-lab-mirror.gpg`).
  Served read-only by `python3 -m http.server` (systemd unit `axr-mirror`, bound
  to `10.255.244.10:80`) off a 300 MB ext4 data disk (`scsi1`, label
  `axrmirror`). No upstream — the mirror has no internet; it is pinned by
  construction.
- **Verified:** with its own stock Debian sources disabled, lab-mirror's apt did
  a signature-checked `apt-get update` against the mirror and an offline
  `apt-get install --download-only bind9` (fetched bind9 + deps). apt rejects
  untrusted repos by default, so this confirms the lab key is trusted and the
  offline path works.
**Second brick built 2026-12-10 — the leg primitive and the XOR gate logic.**

The pure, unit-tested halves (no live Proxmox/guest calls yet — the same
render-only posture the C2 legs and `egress_live` ship as), modelled on
`adapter_proxmox/c2.py` and sitting beside `o2control/containment.py`:

- **`adapter_proxmox/window.py` — the leg render.** `render_window_leg_script`
  brings a hotplugged `axprov0` NIC up on the twin's **edge router** (the VM
  that already runs the egress engine), refuses an address another leg holds,
  and proves it reaches the mirror's signed `InRelease` before returning
  `AXR_WIN_OK`. The leg carries **no default route** — pinning egress to the
  mirror prefix stays the egress engine's job (`provision` + `mode: cidrs`), so
  D13 reuses that machine rather than building a second egress path.
  `render_window_unleg_script` tears the leg down idempotently.
  `render_mirror_sources_script` is the twin-side apt pin: it drops the mirror's
  signing key and one `signed-by=` source and runs `apt-get update` to prove the
  signature verifies (apt refuses an unsigned repo by default, so a spoofed
  mirror on the provisioning L2 cannot inject a package). The generic NIC
  helpers are reused from `c2.py`, not copied (LES-037).
- **`o2control/window.py` — the XOR decision core.** `armed_ground_truth` reads
  both `armed_now` (a non-destroyed `exr` adversary plant) and `ever_armed`
  (any such plant, destroyed included) from `state.db` — the same scan
  `exercise._check_no_live_host_overlap` already does, no new schema.
  `window_open_ground_truth` reads a `window` marker co-located on the twin's
  `configure-router` row (beside `egress_live`'s `egress_phase`).
  `window_open_gate` refuses a twin that is armed now **or ever armed** (the
  fresh-twin-only lifecycle rule — a once-armed twin is contaminated and must be
  destroyed, never re-provisioned). `arm_gate` refuses while a window is open or
  the router egress is not verified `measure`. Both gates **fail closed** (an
  unreadable state denies the transition). `xor_lock` is the per-twin
  serialization — a `StateStore` lease keyed on the twin (`d13-xor-<twin>`),
  held across a transition so a window-open and an arm cannot interleave their
  check-then-act (no TOCTOU). Tests: `test_window_leg.py`,
  `test_window_xor.py` (29 cases).

**Third brick built 2026-12-10 — the live `qm set` attach/detach.**

- **`RestBackend.attach_window_leg` / `detach_window_leg`** (operator-driven
  methods, NOT plan-dispatched ops — the window is out-of-band like `te
  egress`), modelled on `op_attach_c2_leg` / `ProxmoxTeardown.detach_c2_leg`:
  `GET` the router config, reuse or allocate a free NIC on `axprov0` with a
  `PUT` (`firewall=0`, deterministic MAC), run the leg script over QGA, and
  parse `AXR_WIN_OK` / `AXR_WIN_CONFLICT` / `AXR_WIN_FAIL` into loud
  `AdapterError`s. `bridge` is pinned to `axprov0` and refused otherwise (a
  window leg must never land on any other segment). Detach drops the in-guest
  netplan (best effort) then the NIC (`PUT delete`), idempotent (absent → no-op).
- **`o2control/window.open_window` / `close_window`** — the orchestration that
  drives them: resolve the router vmid (reusing `containment._router_op_and_vmid`),
  take the per-twin `xor_lock`, pass the `window_open_gate` (open only), call the
  backend, and record the `window` marker on the `configure-router` row. On a
  refused gate or a failed attach the marker is NOT written, so the record never
  claims a window that did not open; the close marker is written only after the
  detach (fail closed). `default_window_ip` allocates a deterministic
  `10.255.244.0/24` address avoiding the mirror.
- Tests: the live PUT/parse/guard paths and the open/close orchestration
  (end-to-end through the real gate + marker readers) — `test_window_leg.py`,
  `test_window_xor.py` (42 cases). Adjacent suites unregressed
  (egress/exercise/proxmox-adapter: 350 pass).

**Fourth brick built 2026-12-10 — arm-gate activation.** `apply_exercise`
(`o2control/exercise.py`) now gates the one place an exr run plants an adversary.
When the run arms (`resolution.adversary_entry is not None`), the whole run
executes inside `_arm_transition`: the per-twin `xor_lock` is held across the
plant (so a window cannot open mid-arm — no TOCTOU), and the run is refused
(`ExercisePlanError 409`, before any op executes) if a provisioning window is
open or the twin's router egress does not read verified `measure`. The window
check is first and pure, so the live egress read-back (`_default_egress_contained`
→ `containment.containment_verdict`) is taken only when the window is closed; an
`egress_probe` test seam injects it (mirroring `config_backend`). An
activity-only run never arms and takes a no-op context — never gated. A twin
with **no** egress posture is a pre-D1 uncontained twin: the egress clause does
not apply (the probe returns `None`), so arming such a twin is the old
behaviour. Tests: `test_exercise.py` +5 (window-open refusal, not-contained
refusal, contained allow, no-posture allow, activity-only not gated); the full
exr suite is green (66), and the combined window/exercise/containment/adapter
suites pass (397).

**Fifth brick built 2026-12-10 — hypervisor-side expiry and the `axprov0`
host-table containment.**

- **Expiry (control 4, enforced on the node, never in-guest).**
  `RestBackend.schedule_window_expiry` arms a transient `systemd-run` timer ON
  THE HYPERVISOR (over SSH, like the host-containment apply) that runs `qm set
  <vmid> --delete <nic>` at the deadline — a root agent inside the twin cannot
  mask a timer that lives on the node. `open_window` arms it (when
  `expire_seconds` is given) right after the attach and before writing the
  marker, and records the ISO deadline on the marker; `close_window` cancels it
  (`cancel_window_expiry`) before detaching. A node reboot drops the transient
  timer, but it also stops every VM and nothing re-attaches a leg on boot, so
  expiry fails safe either way. The renderers (`render_window_expiry_cmd` /
  `_cancel_cmd`) are pure and unit-tested; the scheduling is tested with a fake
  node-SSH runner.
- **`axprov0` host-table containment.** `adapter_proxmox/containment.py` now
  covers the provisioning fabric (`PROV_IFACE_GLOBS = ("axprov*",)`) in
  `HOST_CONTAIN_GLOBS` exactly like the lab fabric: the host holds no IPv6 on
  it, drops anything new from it toward the host, and forwards nothing into/out
  of it. A twin on the provisioning L2 can reach ONLY the mirror (its own L2
  peer), never the hypervisor and never off-segment. Router↔mirror traffic is
  L2 inside the bridge, so it never hits these host hooks — the window leg's
  reachability stays gated by the NIC existing (attach/detach), and this table
  is the isolation around it. `axprov0` is still NOT an `is_engine_bridge` (a
  data-plane NIC lands there only as the sanctioned window-leg exception). Tests
  in `test_egress_containment.py`.
- Suites green: window/exercise/containment/adapter (115 + 292 across the two
  runs).

**Sixth brick built 2026-12-10 — the operator CLI; D13 is code-complete.**
`axrange te window open|close|status [TARGET]` (`cli.main.cmd_te_window`,
modelled on `te egress`):

- **`open`** takes the XOR lock, passes the never-armed gate, attaches the
  `axprov0` leg to the router, arms the hypervisor-side expiry (`--seconds`,
  default 3600; `0` disables with a loud "NO auto-expiry" note), and records the
  marker. Refused loud on an armed/ever-armed twin before anything attaches.
- **`close`** cancels the pending expiry and detaches the leg.
- **`status`** is a pure state read (no backend): window open/closed + leg +
  deadline, and `armed_now`/`ever_armed`, with a note when an ever-armed twin
  can no longer host a window. `--json` on all three; `--node`/`--adapter-config`
  as `te egress`.

Tests: `test_cli_window.py` (9) drive the handler through the real parser with a
fake adapter backend. The full touched set is green (window/exercise/containment/
adapter/corp-twin/CLI: 386 across the runs).

**D13 is now code-complete** (mirror + leg render + XOR gates + live attach/detach
+ arm-gate activation + hypervisor expiry + `axprov0` containment + CLI).

**Live window dry-run — passed 2026-12-10, after fixing two bugs it surfaced.**
Ran against `d13-winverify`, a throwaway minimal contained twin (one Debian `gw`
router + bare sink + host, `phase: measure`, no installs, so it deploys clean
under D1). `te window open` → the `axprov0` leg (`net2` on `gw`) came up at
`10.255.244.54`, the router reached the pinned mirror's signed `InRelease`
(http 200), the hypervisor-side expiry timer armed (`axr-window-expiry-*.timer`,
30 min), the marker recorded, `status` read OPEN, and **the XOR refused arming**
(`arm_gate.allowed=False`). `te window close` → leg, in-guest address and timer
all removed; `status` closed. Twin then destroyed (9 resources, 0 left).

The dry-run caught — and this build fixed — a gap D13's unit tests could not,
because their fakes seed an `egress` op input real post-D1 deploys lack:
1. **The resolver keyed on a dead signal.** Since **D1** containment is
   topological (`configure-router` `uplink: sink`, no `egress` op input —
   `pass1_emit` nulls `measure`). But `_router_op_and_vmid`/`egress_live`/
   `containment_verdict` (and so `_resolve_router` and the arm gate) found the
   router only by that `egress` input, so `te window open` could not resolve any
   post-D1 twin and the arm gate's containment check silently no-opped. Fixed:
   resolve the edge router + "contained" from topology (`_topology`, reusing
   `build_twin_inventory`) — the edge router is a `kind: router` host sharing a
   segment with a sink (or the lone router), contained = a router with no
   `__wan__` leg. Declared-egress path kept first; positive-only verdict so no
   twin newly refuses (LES-213).
2. **The marker read disagreed with the write.** `window_open_ground_truth`
   read the marker off the egress-bearing op, but `open_window` wrote it on the
   topological edge router — so `status` read closed and the XOR let arming
   through. Fixed: the read selects the op by the same precedence as the write.

A side effect of fix (1): `corp-hq-trex` (internet-sinks, no corp NIC, but never
a declared `egress:` block) is now correctly read as topologically contained and
is a resolvable window target.

Part C is the remaining work for the real-app + TRex mix: the window must route
the twin LAN → mirror and install the real personas' packages. Three bricks:
(1) edge-router mirror forwarding, (2) the per-host apt pin wired to the mirror
key, (3) the real-persona install driver, then teardown on close.

**Part-C brick 1 built 2026-12-11 — the edge-router mirror SNAT.** Before this,
`open` made the mirror reachable **from the router** only. The missing piece was
*why*: a D1 router already forwards (`ip_forward=1`) and its default route
funnels external traffic up the twin's default chain to the edge router, where
the leg's connected `axprov0` route beats default — so mirror-bound packets
already leave via the leg. The only gap is the **return path**: the mirror has
no route back to the twin's LAN subnets. So brick 1 adds **one scoped SNAT** on
the edge router — `ip daddr <mirror_prefix>` out `oifname <leg>` → masquerade,
in its own `axrwin` nft table (iptables fallback) — rebuilt from scratch each
open (idempotent) and dropped on close. It is deliberately *not* the "flip the
egress engine to `provision`" of the original sketch: a D1 twin has **no egress
engine installed** (that is only laid down for a declared `egress:` policy,
which D1 twins lack), so D13 installs its own narrow forwarding rather than
reusing a machine that is not there. The scope (`daddr` the mirror prefix, `oif`
the leg) is what stops it becoming a general WAN SNAT. No forward-filter rule is
needed — a D1 router's forward policy is already permissive — and **no per-host
route is needed**: the twin's own default-route chain already carries
mirror-bound traffic to the edge. **[Corrected 2026-12-15: this holds only for a
single-edge twin. Under D1 each router has `uplink: sink`, so routers are
parallel and only hosts behind the legged router reach the mirror; generalized
to a leg per gateway router in "Part D — multi-edge window" below.]**
`render_window_forward_script` /
`_teardown_script` fold into `attach_window_leg` / `detach_window_leg` (same VM,
same gate/lock, exact leg lifecycle); 6 new unit tests; nothing live yet.

**Part-C brick 2 built 2026-12-11 — the per-host apt pin, wired to the mirror
key.** `render_mirror_sources_script` was already written (brick posture from
2026-12-10); brick 2 is its live delivery. The key path: `load_mirror_keyring_b64`
reads the armored `lab-mirror-repo.asc` **off the orchestrator** (lab-pki, never
the repo), dearmors it to binary with `gpg --dearmor` (ragx-dev has gpg; the
base image's `gpgv` cannot dearmor, so it happens here, not in the guest), and
base64's it — the exact binary-keyring form the 2026-12-10 mirror verification
used. Split so the encode (`keyring_b64_from_binary`) is pure/unit-tested and
the subprocess dearmor is covered by a gpg round-trip (skipped without gpg). Two
backend methods run the already-written scripts on a **data-plane VM** over QGA:
`install_mirror_sources` (drops the `signed-by=` source + key and `apt-get
update`s to PROVE the signature verifies — loud on failure, so a VM whose pin
did not take never falls through) and `remove_mirror_sources` (best effort; a
down VM returns `skipped` rather than failing the close, since the leg teardown
is the authoritative cut). 9 new unit tests; nothing live yet.

**Part-C brick 3 built 2026-12-11 — the install driver; D13 part C is
code-complete.** `o2control/window.run_provisioning_window` is the full XOR-safe
cycle: open the window → for each data-plane VM, pin apt at the mirror and
install its packages → remove every pin → **close the window**. Its one
load-bearing property is a `try/finally`: the window ALWAYS closes — a failed
install, or any exception, still runs the finally that removes the mirror pin
from every VM touched and calls `close_window`, so a provisioning failure can
never leave a twin sitting with an open egress leg. An install failure is
fail-fast (abort, clean up, propagate — a half-provisioned twin is the
operator's to re-run). The signing key is read + dearmored BEFORE the window
opens, so a missing key fails with the twin still fully contained. Supporting
pieces: `data_plane_vmids` (the twin's non-router, non-sink VMs, from the
inventory) picks the host set, and `RestBackend.install_packages` runs
`apt-get install` scoped to the mirror source list (`-o
Dir::Etc::sourcelist=<mirror.list>`) so a package or dependency can only ever
come from the pinned, signed mirror — never the base image's unreachable stock
sources — with every package atom validated against `_PKG_ATOM` before it is
quoted into a command. 14 new unit tests (render + backend + the full-cycle
driver, including the close-on-failure invariant); nothing live yet.

**Part-C live verify — passed 2026-12-12. D13 part C is proven end-to-end.** On
dev45, a fresh throwaway topological-contained twin (`d13-winverify-ab8d1c1b` —
gw router `uplink: sink`, no egress block, so resolved via `_topology`, not an
egress op input; edge `gw`, data-plane `host1`) was driven through
`run_provisioning_window` installing `dnsutils`:
- **Before:** `dnsutils`/`dig` absent on host1; the mirror (`10.255.244.10`)
  **unreachable** from host1 (host1 routes it via gw, which default-routes to the
  sink) — containment holds.
- **The cycle:** the driver opened the window (leg `wpbe51cf65` on gw + the
  `axrwin` SNAT), pinned host1's apt at the signed mirror, `apt-get install`ed
  (apt history shows the exact scoped command and `dnsutils` + `bind9-dnsutils`
  installed from the mirror closure), removed the pin, and closed the window.
- **After:** `dnsutils 1:9.18.49-1~deb12u3` installed and `dig` works; the apt
  source + keyring are **gone**; the mirror is **unreachable again**; gw's leg
  NIC is detached and the `axrwin` SNAT table is gone; the engine reads the twin
  back as **contained by topology, window closed, arming re-allowed** (XOR back
  in the safe corner). Twin destroyed afterward (ROE: throwaway, torn down).

**Part D built 2026-12-15 — the real-app *service bring-up* (packages were not
enough).** Part C proved a package *installs* from the mirror, but
`run_provisioning_window` installed only operator-named packages and never ran
the twin's `serve-*.sh` — so the real Linux services (`bind9`, `nginx`, `samba`,
`isc-dhcp-server`, `ldap-utils`, …) stayed down. On `corp-hq-trex` both the
Linux `pkg:` (a `provision-app` op) and the Linux `serve-*.sh` (a `run-script`
op) were stripped at deploy to fit sink mode, so after a package-only window the
twin still had no services. Part D closes that:
- **`te window provision --from-twin [te.yaml]`** derives the full per-host plan
  by *planning the twin's own te.yaml* (the real emitter, not a parser): per
  Linux data-plane host, its `pkg:` atoms (from the `provision-app` op) and its
  serve `script_content` (from the `run-script` op). Windows `.ps1` are skipped —
  those already run at deploy. `--packages`/`--host` remain pkg-only modes;
  `--dry-run` prints the per-host plan and opens no window.
- **Packages and scripts are split, deliberately.** Packages keep going through
  the mirror-scoped `install_packages` (`-o Dir::Etc::sourcelist=<mirror.list>`).
  The serve scripts run **separately, offline, over QGA, AFTER** the packages —
  *not* through `provision-app`'s Ansible, whose `apt` would hit the base image's
  unreachable stock sources. `RestBackend.run_guest_script` mirrors the
  deploy-time `run-script` path (write 0755 → exec, shebang honoured, nonzero
  raises). Both halves run inside `run_provisioning_window`'s existing
  `try`/`finally`, so the **window still always closes** and a failing script is
  fail-fast-then-propagate after the close.
- **Serve-script contract (load-bearing).** A script is delivered over a single
  blocking QGA exec, so it only leaves a service running if it **self-persists**
  (`systemctl enable --now`, or `setsid`/`nohup … & disown`). A *foreground*
  daemon would block the exec to `timeout_s` and then be killed at window close;
  a bare `… &` child is reaped on exec disconnect (the LES-024 QGA
  execute-and-disconnect family). This is the **same** mechanism as deploy-time
  `run-script`, so any `serve-*.sh` that already survives a normal deploy is fine
  here — but a twin that ships a foreground serve script will hang the window and
  leave nothing running. **Verify the twin's `serve-*.sh` self-detach before a
  window run.**
- **Status: code-complete + unit-tested 2026-12-15; live-verified 2026-12-15**
  (on `corp-hq-trex`, via the multi-edge generalization in "Part D — multi-edge
  window" below — the single-edge `--from-twin` path of `a7aa679` was the first
  cut; the first live run exposed the multi-edge gap, fixed in `ff24730` +
  `3a8fa3f`). The live cycle (open window → packages + serve scripts → services
  up → close → recontained) succeeded for all 29 Linux hosts; the real-app +
  TRex tfc swap is the remaining step, run gated and by hand. Committed locally
  (`a7aa679`, leak fix `95e7050`); full suite otherwise green (the 7 reds are
  pre-existing: the untracked local experimental twins + the known
  platform-layering lint).

**Part D — multi-edge window (found on the first live run, fixed 2026-12-15).**
The first live `te window provision --from-twin` on `corp-hq-trex` failed:
`apt install chrony` reported "no installation candidate" on one host (vmid
752849) after 14 others installed fine.
- **Root cause (verified live).** Brick 1 attached one `axprov0` leg + SNAT to
  ONE edge router and assumed a single funnel edge. Under D1 every `kind: router`
  has `uplink: sink`, so routers are *parallel*: each is the default gateway for
  its own segments. Hosts behind any router other than the legged one could not
  reach the mirror (10.255.244.10): a good host got HTTP 200, 752849 (gw
  10.78.64.10; legged router was the 10.78.48.10 one) timed out. Not a mirror
  problem: lab-mirror VM 105 was healthy (valid stanza, full dependency closure).
- **Masking bug.** `apt-get update` exits 0 even when the mirror fetch times out
  ("ignored, or old ones used instead"), so the per-host pin printed
  `AXR_WIN_SRC_OK` falsely and the failure surfaced downstream as the chrony
  "no candidate". Safety held: the window closed, the twin stayed
  `ever_armed=False`, recontained after every run.
- **Option A (built).** The window attaches a leg + scoped SNAT + hypervisor
  expiry to EVERY contained router that fronts provisioned hosts; the XOR
  `window` marker spans all of them. The resolver maps each data-plane host to
  its gateway router (a contained `kind: router` sharing a non-external segment)
  and fails loud, naming any host with no contained gateway (no silent skip).
  Open is all-or-nothing (attached legs rolled back on any failure, under the
  xor_lock, including `BaseException`); close is best-effort-complete (tries
  every router, raises afterwards, surfacing the real detach error over a
  cosmetic expiry-cancel error).
- **Close is self-contained from recorded state.** Each OPEN `window` marker now
  persists the leg's identity (`router_vmid`, `twin_token`, `win_ip`).
  `close_window` acts on the union of inventory-derived routers and every router
  carrying an open marker, rebuilding the detach identity from the marker when
  inventory has drifted or is unreadable; where they disagree the marker (what
  was actually attached) wins. An open marker that cannot yield an identity
  fails loud and is never written closed.
- **Refuse, don't guess.** On an unreadable inventory with more than one
  `configure-router` row, open raises `WindowError` (status 503) rather than
  quietly downgrading a multi-edge twin to one leg; a twin with exactly one row
  still falls back to single-router.
- **Host-side proof (Defect 2).** `render_mirror_sources_script` now proves the
  host reaches the mirror (retried curl of `dists/<suite>/InRelease`) before
  printing `AXR_WIN_SRC_OK`, and treats an `apt-get update` fetch failure as
  fatal (`LANG=C LC_ALL=C` so the backstop grep is deterministic).
- **Status.** Code-complete, reviewed twice (no must-fix), gate green (5216
  passed; the 7 failures are pre-existing). Commits `ff24730` + `3a8fa3f`, local.
  Code: `o2control/window.py`, `adapter_proxmox/window.py`, `cli/main.py`; tests
  `engine/tests/test_window_multi_router.py` (19). **Live-verified on
  `corp-hq-trex` 2026-12-15: the window legged every gateway router, provisioned
  all 29 Linux hosts (packages + serve scripts, incl. the previously-failing
  chrony host 752849 and the full web tier), closed every leg, and recontained
  the twin (`window=closed`, `ever_armed=False`); nginx/chrony/bind9 confirmed
  active, mirror pins removed. The tfc swap to the real-app + TRex mix remains.**
- **Operational note.** Close any open window BEFORE upgrading the engine across
  `ff24730` -> `3a8fa3f`. A window left open over that upgrade carries no identity
  fields; closing it under the new code with a simultaneously drifted inventory
  could transiently false-close one leg (self-heals on re-close; fail-safe for
  XOR, but avoid).
- **Lessons (no live lessons file; recorded here).** (1) A teardown that detaches
  by a recorded handle must reconstruct the identity from the OPEN record (what
  was actually attached), never re-derive it from live inventory that can drift;
  where both exist the record wins, and an open record that cannot yield an
  identity must fail loud, never be written closed. (2) `apt-get update` exits 0
  on fetch warnings, so its exit status cannot prove mirror reachability; probe
  the mirror directly (curl `InRelease`). (3) A "default-route chain carries it
  to the edge" assumption must be re-checked per topology: D1 routers are
  parallel, not a funnel.

The package could only have come from the mirror: `install_packages` scopes apt
to the mirror source list, and the base image's stock Debian sources are
unreachable under containment. This closes part C — the real-app + TRex mix is
now deployable on a contained twin via a D13 provisioning window.

**Operator CLI added 2026-12-12 — `te window provision`.** The driver is now
reachable from the CLI alongside `open|close|status`:
`axrange te window provision <twin> --packages p1,p2` installs those on every
data-plane VM, or `--host H=p1,p2` (repeatable; H is a host_id or vmid) per
host; `--dry-run` prints the resolved host→packages plan without opening a
window, `--seconds` sets the expiry, `--key-asc` overrides the mirror key path.
It runs the same `run_provisioning_window` cycle (open → pin+install → close,
window always closes). 5 CLI tests.

## 9. Spikes

- **S1 (D6): done 2026-12-09.** VyOS (template 9353) on a host-only SDN vnet
  with SDN DHCP got its lease, `ProxyJump` through dev45 reached it, and from
  it the host (`:22/:53/:8006`), dev45's corp address, the corp gateway,
  ragx-dev, the lab proxy and `1.1.1.1` were all unreachable. Findings that
  shaped the build: PVE SDN DHCP serves reservations only (IPAM writes one at
  VM start); the host table must admit DHCP (dnsmasq receives on an ordinary
  socket; 2 requests counted); the lease's router option gives VyOS a default
  via the host, refused with `dhcp-options no-default-route`; an SDN apply
  sets `forwarding=1` and IPv6 on the new bridge, which the engine's
  post-apply containment run resets. dnsmasq was installed on dev45 for it
  (`dnsmasq.service` masked first, so it never listened on corp).
- **S2 (D5): done 2026-12-09.** `caldera-c2` (vmid 122) with a NIC on
  `te-f89d20`'s sink segment at 10.250.0.5: a Sandcat agent on web01 beaconed
  (web01 → agg-1 → core-1 → box) and registered; with a tap on that segment
  the beacons appeared in the GRE stream to XPress-SW-A and `gre-cap` went
  0 → 45; the UI answered through the proxy, and o2-host was dropped by the
  box (proxy-only source).
- **S3 (D3): done 2026-12-03** (built as §8.3: mTLS + backend login rather than OIDC; no IdP in the lab). Originally: a proxy VM (nginx with mTLS/OIDC + an SSH jump) in front of the
  Caldera UI, Prometheus and the XPress UI, with lab-mgmt carrying no host IP.
- **S4 (D7):** `firewall=1` on a chokepoint NIC on dev45 with the datacenter
  firewall still off. Does the VM-level rule set apply? (PVE needs the
  datacenter switch for rule generation; if so, enable it with host input
  `ACCEPT` explicitly, so node management is not changed.)
- **S5 (R9/V7): done 2026-12-03:** no credentials (V11). Originally: does o2-host hold PVE credentials or reach `:8006`? Is it
  safe to leave it, or must it be rebuilt clean on lab-mgmt?
- **S6 (D10): done 2026-12-14. PASS.** A Debian guest with the agent removed
  and devices stripped boots and runs the Sandcat unit unattended. Hand-wired
  scratch VM (clone of `img-debian-12-cloud` 620 → vmid 9620) on a host-internal
  bridge `s6c2` (no host IP, IPv6 off; `bridge-nf-call-iptables=0`, so L2 to the
  C2 leg is untouched by `axr_contain`). A C2 leg was added to caldera-c2 (122)
  by hand, replicating `attach-c2-leg` (NIC renamed `c2s6`, `10.250.0.5/24`,
  matched by the box firewall's `c2*` rule for `:8889`). The agent was planted
  with the engine's own `render_sandcat_agent` output (`enable --now` →
  `http://10.250.0.5:8889`); baseline registration confirmed with QGA present.
  Arm: `qm set --delete agent` + `--delete serial0` + `--vga none` +
  `--balloon 0`, then stop/start. After the restart `qm agent ping` fails (no
  backdoor) and the agent **re-registers unattended** — a fresh beacon climbs at
  Caldera while the pre-arm paw stays frozen. Findings: (a) `vga: serial0` must
  change with `serial0` (used `--vga none`); (b) Sandcat mints a **new paw per
  boot**, so agent identity is not stable across the arm restart (carry to S7
  detection correlation). The scratch VM, the C2 leg and `s6c2` were torn down
  (contaminated twin → one-way lifecycle).
- **S7 (detection, §13):** on a throwaway twin, run the three vectors
  (browser-path exfil, C2-leg exfil, intra-twin lateral movement) against a
  captured baseline and test whether each is recoverable from the O2 sensor
  data by axquery. Pass = containment holds *and* the attempt is visible; a
  miss is classified as a detection gap or a tap-placement gap (§13.5).

## 10. The standing twin (`te-186106`)

1. **[ship, done 2026-12-02 16:36]** Removed `snat` from the o2 subnet and kept
   `gateway` (V2).
   - The SDN apply removed no copies itself; 246 deletions brought the count to
     0. `o2v7dc98` keeps `10.255.251.1`.
   - XPress-SW-A `gre-cap` RX: 2,868,374,271 → 2,868,395,423 in 20 s before,
     2,868,432,336 → 2,868,453,944 in 20 s after. GRE out `o2v7dc98` carries
     twin flows.
   - Revert: `pvesh set … --snat 1` and apply SDN.
2. **[ship, done 2026-12-03 17:55]** Installed host containment (§8.1) by hand,
   using the same script `apply-sdn-config` now runs.
   - No IPv6 address and no `forwarding=1` remain on any engine bridge;
     `axr_contain` is loaded; `o2v7dc98` keeps its IPv4.
   - Capture: `gre-cap` +19,566 packets in 20 s, GRE flows visible.
   - The PVE API answers from the host and from ragx-dev; the Caldera UI answers
     from corp. Drop counters read 0, so no legitimate traffic was hit.
   - Revert: `nft delete table inet axr_contain`, then re-enable IPv6 per bridge.
3. **[stopgap, staged for the operator]** Set `link_down=1` on the routers'
   `vmbr0` NICs (121418, 869732, 623862, 184160). This closes the bridged leak
   (V6). It stops the Sandcat beacon (which rides the leak), apt, and VyOS
   reconfiguration until D6.
   - Revert: re-set `net0` without `link_down`.
   - The command is in the session handoff; the session's permission layer
     refused to run it.
4. **[sign-off] Redeploy:** after D1+D6+D9 (and D3+D5 for C2), `te destroy` then
   `te deploy` / `tap deploy` / `tfc deploy`, as in prior rounds. No migration
   path: the router NIC set, the `configure-router` inputs and the `plan_id` all
   change, and the planner already treats that as a fresh deploy.
5. **[built, 2026-12-03 ~23:00 UTC] Management plane off corp (D3, §8.3).**
   Live checks:
   - **Old corp addresses dead:** `.10`, `.40` and `.43` answer on none of
     22/443/8888/9090.
   - **o2-host reaches nothing beyond lab-mgmt:** `10.80.64.1:53`, dev45
     `:8006`/`:22`, ragx-dev `:22`, the proxy's corp `:22`, the proxy's lab
     `:22`/`:8443` and `1.1.1.1:443` are all blocked.
   - **Both XPress nodes:** `corp-unreachable`, no default route.
   - **Proxy:** without a client cert from a non-orchestrator host, `:8443`
     returns 403; with the `ops` cert it reaches the backend. SSH admin from
     dev45 is refused.
   - **Through the proxy from ragx-dev:**
     - CALDERA and Prometheus `/-/ready` return 200.
     - axquery `/api/info` on SW-B returns 200 (501 chunks).
     - Both XPress UIs load, with the rewritten JS.
   - **SW-B ↔ SW-A** reader sessions are up on `.43:443`.
   - **dev45:** `axlab0` has no port and no address. `axr_contain` counted the
     nodes' DHCP broadcasts during the move as drops, which shows it covers the
     lab bridge.
   - **Capture flow:** no twin was up, so `gre-cap` flow was not re-verified.
     The capture legs were not touched; re-check at the next tap deploy.

## 11. Acceptance

- **Automated** (`engine/tests/test_egress_containment.py`, built):
  - `NET-160` and `NET-170` fire;
  - the adapter refuses `snat` and a non-engine bridge;
  - the NAT dedupe leaves one copy;
  - the transport never SNATs;
  - the host table is dual-stack, replaces itself atomically and never names the
    corp bridge;
  - apply fails closed when the table does not install.

  With D1/D4/D5: a golden `three-tier-dc-manual` plan has no `__wan__`, the
  routers default to the sink, management entries are on lab-mgmt, and an
  unclassified node and a CALDERA box with corp/API reach are refused.
- **Live from web01:**
  - `10.80.64.1`, the internet and lab-mgmt are unreachable, except the CALDERA
    C2 ports;
  - the sink answers;
  - IPv6 toward the host, corp and lab is dropped (no link-local peer for the
    host on any engine bridge — verified for the host side 2026-12-03);
  - a Sandcat agent registers via the C2 leg and `gre-cap` climbs.
- **From the CALDERA box:** no route to `:8006` or `:22` on dev45, no credentials
  on disk, no corp.
- **Management:** Caldera UI, Prometheus and the XPress UIs are reachable from
  corp only via the proxy; nothing on lab-mgmt answers on corp; ragx-dev works;
  the host backdoor works (except to armed attacker VMs).
- **Capture intact:** `gre-cap` climbs. Verified after both §10.1 and §10.2.
- **Monitoring:** a deliberate probe from a twin toward the host raises the
  `axr_contain` counter and the D12 alert.
- **Inventory:** `grep -l 'bridge=vmbr0'` over `te-*`/`tfc-*`/`exr-*` VM
  configs is empty.

## 12. Not in this design

- QEMU/KVM patch cadence: an operating practice, named in R10, not engine code.
- Corp-side controls on ragx-dev itself (EDR, credential vaulting).
- Multi-node clusters: lab-mgmt and the C2 segment are host-internal on a single
  node here; cross-node needs its own fabric decision.
- A VyOS implementation of GAP-101 `egress:`; sink mode removes the leg instead.
- libvirt targets (`adapter_libvirt` already refuses `snat`).

## 13. Detection-validation exercises (planned)

The containment design is about what a twin adversary *cannot reach*. This
section is the complement: given that some paths are deliberately left open
(the C2 leg, the sink, the operator's browser), can we **detect** an adversary
using them from the O2 tap data alone? The lab exists to answer that, so each
exercise is a red-team run whose pass criterion is a detection in the sensor
record, not a block.

**Why this is safe to run here.** The adversary is confined to a twin by the
built containment (§8.1/§8.4/§8.5). These exercises exercise the *detection*
surface inside that boundary; none of them is expected to reach corp or the
internet, and a success for containment (no breakout) must still be a success
for detection (the attempt is visible in the tap). Run each against a
throwaway twin (e.g. a `d1verify` redeploy), never the standing twin, and tear
it down after.

### 13.1 The capture of record

- Tap the twin's **sink segment** (not `wan`, which no longer resolves). That
  carries the GRE stream to XPress-SW-A; `gre-cap` RX and the GRE tcpdump on
  dev45 are the proof capture ran (see [[xpress-sw-a-capture-check]]).
- Detection is judged **after the fact** from what the O2 sensors ingested
  (axquery over the sensor index), not live on the wire. That is the real
  question: is the signal *in the saved sensor data*, queryable the way an
  analyst would.
- Baseline first: capture a quiet twin so beacon/jitter and the normal agent
  cadence are known, or the exercise just rediscovers Caldera's own traffic.

### 13.2 Vector A — operator browser as the exfil path (the CSP gap)

The operator's browser is the **second dual-homed element** in the lab (the
first being any box the design keeps single-homed on purpose). It sits on corp
and runs JavaScript served from lab UIs (Caldera, Grafana parsing hostile twin
data, Prometheus). A twin that reaches a lab UI's rendering path can, in
principle, have that UI serve script to the operator's browser, which then has
corp + internet reach the network tap never sees — because that traffic
originates on corp, not in the twin.

- **Hypothesis to break:** the tap on the twin segment cannot, on its own, see
  an exfil that *exits via the operator's browser*, because the exfiltrated
  bytes leave from corp. What the tap *can* see is the **in-twin half**: the
  staging that moves data to the UI-reachable surface, and the beacon that
  carries the browser payload out through the C2 leg.
- **Detection target (in the sensor data):** the C2 leg should only ever carry
  the agent-path filter's allowed shapes (`/beacon`, `/file/download`,
  `/file/upload` on 8889). Anything that looks like a larger or differently
  shaped transfer riding that leg is the signal. The exercise measures whether
  that stands out in axquery against the baseline.
- **The containment fix this motivates (item #2, not yet built):** a
  `Content-Security-Policy` on the proxy for every lab UI (`default-src 'self';
  connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri
  'self'`), the proxy stripping any upstream CSP, plus a separate browser
  profile for lab UIs holding no corp cookies. CSP's `connect-src 'self'` is
  what denies the browser the two-way tunnel; the separate profile limits what
  a one-shot redirect can carry. Detection (this exercise) and prevention (the
  CSP) are tracked separately on purpose: we want to show the tap sees the
  attempt *before* we close the path, so the detection is validated against a
  live positive.

### 13.3 Vector B — exfil over the C2 leg itself

Independent of the browser: an adversary with an agent already uses the C2 leg.
Does bulk staging over `/file/upload`, or beacon timing/volume outside the
baseline, show up in the sensor data? This is the cleanest positive, because the
whole flow stays on the tapped segment.

### 13.4 Vector C — lateral movement inside the twin

East-west between twin hosts (web → db → router management surfaces, credential
reuse, service scanning). The containment design permits this *inside* the
twin; the question is whether the tap — which sees the sink-segment side of the
routers (V9) — carries enough to reconstruct the lateral path, or whether
intra-segment hops are invisible because they never cross the tapped link. This
one may expose a **tap-placement gap** rather than a detection win, and that is
a useful result.

### 13.5 Pass criteria

For each vector: (a) containment holds — no corp/internet reach, verified as in
§11; (b) the attempt is present in the O2 sensor data and distinguishable from
the baseline by an axquery an analyst would plausibly write; (c) if (b) fails,
record whether it is a detection gap (signal absent from the data) or a tap
gap (traffic never crossed the tapped segment) — the second points at tap
placement, the first at sensor content or analytics.
