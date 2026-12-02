# Twin egress containment: two planes, one rule

**Status:** design written 2026-12-02 from the live findings on dev45.
**Bug fixes (§7.1) are built and ship now.** They close the host-routed leak
(the o2 SNAT), make the SDN apply idempotent, refuse new corp-bound NAT, and
make the router-on-corp leak visible on every validate. **The contract changes
(§7.2: D1–D7) wait for the user's sign-off.** They move every router's uplink
off the corp bridge, give the routers a new management channel, put a C2 leg on
o2-host, and pick a firewall model. Until D1 is signed off and built, a twin
with routers still egresses to corp through the routers' WAN legs.
§9 describes the live stopgap for the standing twin.

**Loop step:** **deploy**, and the **attack** step. A twin whose "internet" is
the real corporate LAN is unsafe to attack: the Caldera adversary's foothold
sits one masquerade away from corp. Containment is a precondition for running
the attack step at all. It is not a new tier.

**Reverses, once signed off:** `planner/pass1_emit.py`'s `ROUTER_WAN_BRIDGE =
"vmbr0"` (router slice Phase 2: "WAN NIC: DHCP off the uplink bridge — gives
the router its default route + internet"), and the router slice Phase 1 opt-in
SNAT subnet (`egress: true` on a segment), which §7.1 already refuses.

## 1. The problem (observed live on dev45, 2026-12-02)

dev45 is the Proxmox host. Its `nic0` → `vmbr0` is on the corp LAN
(`10.80.76.108/20`, gw `10.80.64.1`); `nic1/2/3` are idle. The standing twin
is `te-186106` = deploy `dc-baseline-ad-76da5655` (zone `te186106`).

1. **Every twin router is bridged onto corp.** `agg-1` (121418), `agg-2`
   (869732), `core-1` (623862) and `core-2` (184160) each have `net0 …
   bridge=vmbr0`, next to their `tev*`/`tesw_*` twin legs (`firewall=0`).
   The access VMs are isolated (for example `web01` 274652, `10.200.0.11/24`
   gw `10.200.0.1` on `tesw_bc20abfa` tag 70), but their default gateway is a
   router. The router masquerades LAN→`eth0`, so the whole twin egresses to
   corp, and through corp to the internet. The twin's "internet" is the real
   network.
   - Cause in code: `ROUTER_WAN_BRIDGE = "vmbr0"`, emitted for every `kind:
     router` as `attach-vm-to-vnet[<router>@__wan__]` and as
     `configure-router.wan_bridge`.
   - The same leg is also the engine's **only management channel** to a VyOS
     router. `rest._configure_vyos_router_ssh` reads net0's MAC, arp-scans
     `vmbr0` for its DHCP lease, and SSHes from the orchestrator straight to
     that corp address. The uplink and the management channel are one wire,
     which is why the uplink cannot simply be deleted (§5.2).
2. **The o2 fabric NATs to corp.** Subnet `o2zbe2d1-10.255.251.0-24` on vnet
   `o2v7dc98` has `gateway 10.255.251.1` and `snat 1`, so PVE writes
   `post-up iptables -t nat -A POSTROUTING -s 10.255.251.0/24 -o vmbr0 -j SNAT
   --to-source 10.80.76.108`. That rule was stacked **246×**.
   - Cause in code: `o2control/compose.py` defaulted a surface manifest's
     `transport:` network to `egress: True`, which `pass1_emit` turns into
     `create-subnet{snat: true}`.
   - Cause of the stacking: PVE's SDN renders SNAT as `post-up`/`post-down` hook
     lines. Every `reloadnetworkall` re-runs `post-up` without a matching
     `post-down`, so each SDN apply (one per te/tfc deploy) adds a copy.
3. **Nothing filters.** `pve-firewall` is `disabled/running`. Twin NICs are
   `firewall=0` (deliberately, see §6). Per-interface `forwarding=1` on
   `vmbr0` and `o2v7dc98` overrides the global `all=0`.
4. **The twin vnets themselves are clean.** `tev*`, `tesw_*` and `tebr_186106`
   carry no host subnet, gateway or SNAT; the host does not route them. The
   leaks are the routers' `vmbr0` legs (L2, bridged) and the o2 SNAT
   (L3, host-routed).

## 2. Verified facts (dev45, 2026-12-02)

- **The host holds the o2 gateway.** `o2v7dc98 = 10.255.251.1/24`, and
  `ip route get 10.255.251.10` → `dev o2v7dc98 src 10.255.251.1`.
- **The tap pipeline does not depend on the SNAT.** Tap feeds are OVS
  `gretap` ports (`tapg_*`, master `ovs-system`) with remote `10.255.251.21`
  (XPress-SW-A's capture NIC, vmid 104 `net1` on `o2v7dc98`). GRE outer
  packets are host-originated and leave by `o2v7dc98`, never `vmbr0`, so
  `-s 10.255.251.0/24 -o vmbr0` cannot match them. Removing the SNAT is safe
  for capture.
- **The gateway is NOT safe to remove.** The host's address on `o2v7dc98` *is*
  the gateway IP, and it is the GRE source path to the sensors. Dropping
  `gateway` from the subnet removes `10.255.251.1` from the host and breaks
  every tap. The brief's "remove the subnet `snat`/`gateway`" becomes "remove
  `snat`, keep `gateway`" (§9). A gateway address with no SNAT and no
  corp-bound forwarding egresses nowhere.
- **Twin switches are OVS bridges on the host:** `tebr_186106` and
  `tesw_1fa22043 / 8165d953 / 95c90382 / bc20abfa` (tags 70/80/90/100).
- **CALDERA and Prometheus are containers in o2-host (VM 121), single-homed on
  corp** (`eth0 = 10.80.72.157/20`). `naxr-caldera` publishes 8888/tcp (UI and
  HTTP beacon), 7010/tcp, 7011/udp and 7012/tcp (sandcat contacts), all on
  `0.0.0.0`. `naxr-prometheus` publishes 9090/tcp. `adapter.conf`
  `O2_CALDERA_URL=http://10.80.72.157:8888` is the URL every Sandcat plant
  beacons to (`config_exec/render.py::render_sandcat_agent`). Today's beacon
  path is: twin host → router → masquerade out `vmbr0` → corp → o2-host. The
  beacon depends on the leak. `qm agent 121 ping` is OK, so the engine can
  drive o2-host.
- **Other things that depend on the leak today:**
  - every `install: [{pkg: …}]` apt install during `te deploy`. The router is
    the twin's only path to a package mirror; `dc-baseline-ad` installs nginx,
    mariadb, samba, bind9 and AD packages.
  - the `nameservers: [8.8.8.8, 1.1.1.1]` that `configure-router` gives VyOS.
  - any tfc line whose server side is an address outside the twin, which
    leaves through the real internet today.

## 3. The two-plane model

| Plane | Who | Corp NIC? | Twin NIC? |
|---|---|---|---|
| **Management / observation** | ragx-dev (orchestrator), o2-host (Caldera UI, Prometheus), XPress-SW-A/B mgmt/UI, any future sensor's mgmt/UI, the Proxmox host | **yes**, its own | only a *capture* leg (sensors), a *C2* leg (o2-host, D3) or the host backdoor (D2) |
| **Data** | every node of a `te` twin (emulated hosts, routers, switches, the sink), `tfc` generators, `exr` attacker/agent hosts | **never** | yes |

The plane follows from the tier, so no new tag is needed (D5). Everything
a `te`/`tfc`/`exr` plan creates is data plane. Management-plane components
are not twin nodes: they are standing VMs (o2-host, XPress) or the host itself.

## 4. The rule

**Invariant.** No device may forward IP between a corp-facing leg and a
twin-facing leg, except through one controlled, default-deny, tapped
chokepoint. Isolation is per plane, not per host.

| # | Rule | Where enforced |
|---|---|---|
| R1 | A twin's uplink/edge leg attaches to an isolated egress: by default an in-twin **internet-sink** vnet (simple zone, no gateway/SNAT, no corp path). Never `vmbr0` or any corp bridge. | planner (D1) |
| R2 | No data-plane VM NIC on a corp-facing bridge. | validator `NET-170` (warning now, error with D1); adapter `attach-vm-to-vnet` refuses any non-engine bridge except the pending `__wan__` leg (§7.1) |
| R3 | The host never routes twin→corp. No SDN subnet on a twin or o2 fabric sets `snat`, and the SDN apply is idempotent. A `gateway` is allowed only as the host's own address on a transport vnet, with no SNAT. | validator `NET-160`; planner (transport never SNATs); adapter `create-subnet` refuses `snat`; apply dedupes stacked NAT rules (§7.1) |
| R4 | Plane classification: only management-plane components bind a corp NIC. | implicit from the tier (D5); `NET-170` / the adapter guard enforce it for every data-plane NIC |
| R5 | Dual-homed boxes (o2-host, sensors, the host) do not forward between their corp and twin/capture/C2 legs, and the twin-facing leg is filtered. | host: forwarding off and an engine-owned nft table (D4); o2-host: D3; sensors: already single-purpose (capture leg is RX-only GRE) |
| R6 | Caldera's C2 contacts (7010/tcp, 7011/udp, 7012/tcp, 8888 beacon) are reachable by agents only on a tapped twin-side interface of o2-host. UI :8888 and Prometheus :9090 stay on corp. | D3 |
| R7 | Real outbound, when a twin needs it, is opt-in and default-off, on a non-corp interface (one of dev45's idle `nic1/2/3` on its own VLAN), default-deny plus an allowlist. Never a route through `vmbr0`. | D6 |
| R8 | (Optional) pin the whole twin and o2 fabric to a dedicated NIC/VLAN with no corp trunk. | D7, not built |

## 5. Modes and the router's two jobs

### 5.1 Sink mode (default) vs controlled egress (opt-in)

- **Sink (default):** the routers' default route points into the twin's
  `internet` segment, where a `role: sink` node answers for every external
  address (`twins/_shared/scripts/serve-sink.sh`). `three-tier-dc-manual`
  already models this (`internet` 10.250.0.0/24, gw 10.250.0.1, sink
  10.250.0.10). The GAP-101 `egress:` `measure` phase is the router-side half
  of it, but it exists only for Debian routers; VyOS refuses an `egress:` block
  (`pass1_emit`, `rest._configure_vyos_router_ssh`). Under sink mode the
  `__wan__` leg disappears instead, which covers VyOS too: no egress phase to
  render, because no leg exists to egress through.
- **Controlled egress (R7, opt-in):** a per-twin egress vnet on a non-corp
  physical NIC/VLAN, behind a default-deny filter with an allowlist (package
  mirrors). Off unless the twin declares it. Nothing exists to build it on
  today: `nic1/2/3` have no known upstream (D6).

### 5.2 Uplink vs management channel

The router's `__wan__` leg does two jobs today: data uplink, and the engine's
SSH path into VyOS. Under D1 they separate:

- **Uplink** → the twin's sink segment (or the R7 egress vnet).
- **Management** → a per-twin **mgmt vnet** that only the host holds an address
  on. This is "the host backdoor" made explicit: a simple zone, a subnet with
  the host as `gateway` and PVE SDN DHCP for VyOS's `eth0=DHCP` template, **no
  SNAT**, no forwarding to `vmbr0`, with the R5 nft table as the belt. The
  orchestrator reaches routers by `ProxyJump` through `OVS_SSH_HOST`. Today
  `run_ssh_guest` connects directly, and `discover_guest_ip_by_mac` already
  runs on the host, scanning a named bridge, so it only needs the mgmt vnet's
  name. The router installs no default route via its mgmt leg, so the leg is
  not an uplink in disguise.

## 6. Firewall model: why not `firewall=1` on twin legs

The brief asks the deploy to enable `pve-firewall` and set `firewall=1` with
default-deny-to-corp on twin legs. That conflicts with the tap fabric and buys
nothing a topology fix does not already give:

- On an OVS bridge, `firewall=1` inserts `fwbr<vmid>i<n>` and a veth pair, so the
  OVS port becomes `fwln<vmid>o<n>` rather than the tap
  (`native-switches.md` §8, D9). Every SPAN mirror, `blocked` and `link_down`
  in the tap fabric targets the tap port. `attach-vm-to-switch-port` writes
  `firewall=0` for exactly this reason.
- Twin vnets have no host L3 and no corp path (§1.4). Once no data-plane NIC
  sits on a corp bridge (R2) and no subnet SNATs (R3), a twin packet has no
  route to corp for a filter to drop.
- Enabling the datacenter firewall changes the **host's** input policy
  cluster-wide (management ports open only from `local_network`), which risks
  the management plane this design must keep.
- A host `inet` filter does not see the router leak: those frames are bridged
  on `vmbr0` at L2, not routed, so they reach netfilter only through
  `br_netfilter`, which is not loaded. The router leak closes only when the NIC
  goes away (D1) or its link is down (§9).

**Recommended (D4):** an engine-owned nftables table on the host
(`table inet axr_contain`), installed and kept by `apply-sdn-config`:
`forward` drop between any engine bridge (`tev*`, `tesw_*`, `tebr_*`, `tfc*`,
`exr*`, `o2v*`) and any corp bridge, in both directions. It also turns off
per-interface forwarding on engine bridges. The table is idempotent (`add table`
plus `flush chain`), touches no NIC and no host input policy, and is torn down by
nothing but an explicit uninstall. `firewall=1` is used only where a
data-plane-facing NIC lands on a **management-plane** VM: o2-host's C2 leg
(D3), which is a VM-level rule set and no SPAN port.

## 7. What changes, tier by tier

### 7.1 Bug fixes: built now (no contract change)

| Area | Change |
|---|---|
| o2 (`o2control/compose.py`) | A surface manifest's `transport:` net no longer defaults to `egress: True`. Transport carries mirrored capture; nothing consumes its egress. |
| planner (`pass1_emit.py`) | `create-subnet.snat` is `false` on a `transport: true` net even if it says `egress: true`. |
| adapter (`rest.py`) | `create-subnet` refuses `snat` (`error_class="containment-violation"`). `attach-vm-to-vnet` refuses a bridge that is not engine-owned (`te`/`tfc`/`exr`/`o2` shapes, `adapter_proxmox/containment.py::is_engine_bridge`), except the router `__wan__` leg until D1 lands. `apply-sdn-config` deletes stacked duplicate `SNAT`/`MASQUERADE` rules from `nat POSTROUTING` after every apply (idempotence). |
| validator | **`NET-160`** (error): a network declares `egress: true`. PVE SNAT egresses through the host's own uplink, which is corp on every cluster we run. **`NET-170`** (warning): a `kind: router` node will get an uplink leg on the corp bridge (`ROUTER_WAN_BRIDGE`). It becomes an error when D1 is built. Both run in `te validate`, Check, `POST /api/validate` and `te plan`. |

What this does not close: the router `__wan__` legs. `NET-170` names the leak on
every validate until D1 removes it.

### 7.2 Contract changes: decisions for sign-off

| # | Decision | Recommendation | Breaks / costs |
|---|---|---|---|
| **D1** | **Router uplink off the corp bridge.** Drop the `__wan__` leg. A router with a leg on a segment named by `twin_config.uplink:` (default: the segment holding the `role: sink` node, else `internet`) takes its default route to the sink. A twin with routers and no sink segment fails to plan. `NET-170` → error. | Yes. | Every twin with routers re-plans: new `plan_id`s, and standing deploys show Mutated. **Packages:** apt during deploy stops working (see D6). The VyOS `nameservers` move to the twin's own DNS node, or to the sink. |
| **D2** | **Router management channel = per-twin mgmt vnet (§5.2).** Host-only subnet with PVE SDN DHCP, no SNAT; orchestrator SSH via `ProxyJump` through the host. | Yes, with D1 (D1 cannot ship without it for VyOS). | New per-twin vnet, new naming shape, teardown entry; spike S1. |
| **D3** | **o2-host C2 leg (R6).** Per twin, `tap deploy` (which already owns the twin↔O2 wiring) hot-adds an o2-host NIC on the twin's sink segment at a fixed address (e.g. `.66`). Caldera's contact ports get published on that IP. The Sandcat server URL for that twin becomes `http://<c2-ip>:8888`. o2-host gets `net.ipv4.ip_forward=0` and a VM firewall (`firewall=1` on that NIC only) that allows 7010–7012 and 8888 in, and nothing out to the twin's other subnets. The sink segment is already tapped (`internet` binding), so beacons are captured. | Yes, but it changes the out-of-band o2-host (CLAUDE.md: "O2 is set up and stood up manually"). That is the scope question. Alternative: a dedicated in-twin C2 redirector (socat on the sink) forwarding to o2-host over the mgmt plane. That re-crosses the planes, so not recommended. | o2-host compose changes from `0.0.0.0:7010` to per-IP binds, one per twin C2 leg. With more than one twin at once, it needs one NIC and one bind per twin. |
| **D4** | **Firewall model = host nft `axr_contain` (§6), not `pve-firewall` + `firewall=1` on twin legs.** | Yes. | Departs from the brief's literal ask; keeps D9 (`native-switches.md` §8). |
| **D5** | **Plane = tier (R4).** Implicit: all `te`/`tfc`/`exr` nodes are data plane. No `plane:` field. | Yes, no schema change. | If the user wants an explicit `plane:` tag, it is a new IR field plus a STR rule. |
| **D6** | **Provisioning under sink mode.** Options: (a) bake packages into the image profiles (`catalog/image-profiles.yaml`), so deploy installs nothing; (b) an apt cache (apt-cacher-ng) on the management plane, reachable through the D2 mgmt leg, which re-crosses the planes for apt only; (c) R7 controlled egress on an idle NIC with an upstream; (d) a temporary `provision` window with the router on corp, then a cut-over. That is today's GAP-101 phase model: contained only after cut-over, and it re-opens corp during every deploy. | (a) for the standing image set, with (c) as the long-term R7. **Needs the user's call: it decides whether `dc-baseline-ad` can redeploy contained at all.** | (a): an image-build round per profile; (c): a physical uplink on `nic1/2/3` that dev45 does not have today. |
| **D7** | **R8 dedicated NIC/VLAN.** | Defer. | Hardware. |

## 8. Spikes

- **S1 (D2):** VyOS template on a host-only SDN vnet with PVE SDN DHCP
  (simple zone + `dhcp dnsmasq`): does eth0 get a lease, and does `ProxyJump`
  through the host reach it? Does `discover_guest_ip_by_mac` find it on the
  mgmt vnet's bridge?
- **S2 (D3):** hot-add a NIC to o2-host (`qm set 121 --net1 …,bridge=<sink
  vnet>`), assign the C2 IP via the guest agent, rebind Caldera's contact ports
  to that IP in its compose, and confirm a Sandcat agent in the twin beacons
  over it while the UI on `10.80.72.157:8888` still answers from corp.
- **S3 (D4):** install `axr_contain` on dev45 and confirm that `tapg_*` GRE to
  `10.255.251.21`, the ragx-dev→host SSH, and XPress mgmt are unaffected.
- **S4 (D6a):** does a baked `debian-12-cloud` profile with the
  `dc-baseline-ad` package set cover every `install:`, so a deploy runs with no
  egress?

## 9. The standing twin (`te-186106`)

Order: close the host-routed leak, then the bridged leak, then redeploy
contained.

1. **Done when this doc landed (reversible, verified safe for taps):** remove
   `snat` from subnet `o2zbe2d1-10.255.251.0-24` and keep `gateway`
   (`pvesh set /cluster/sdn/vnets/o2v7dc98/subnets/o2zbe2d1-10.255.251.0-24
   --delete snat`), apply SDN, then delete the stacked
   `-s 10.255.251.0/24 -o vmbr0 -j SNAT` rules until none remain. Then re-check
   capture on XPress-SW-A (§10).
   - Revert: `pvesh set … --snat 1` and apply SDN.
   - **Applied 2026-12-02 16:36.**
     - The SDN apply removed no stacked copy itself, which confirms the
       `post-down` cause. 246 deletions brought the count to 0, and the
       generated `sdn` file has no SNAT line.
     - `o2v7dc98` keeps `10.255.251.1/24`, and `ip route get 10.255.251.21` is
       unchanged.
     - XPress-SW-A `gre-cap` RX climbed 2,868,374,271 → 2,868,395,423 in 20 s
       before the change and 2,868,432,336 → 2,868,453,944 in 20 s after it.
     - dev45 `tcpdump "proto gre and host 10.255.251.21"` shows
       `10.255.251.1 > 10.255.251.21` out `o2v7dc98` carrying twin flows
       (`10.200.1.4:3306`, syslog to `10.200.2.13:514`).
2. **Proposed stopgap, needs the user's go:** set `link_down=1` on the four
   routers' `vmbr0` NICs (`qm set <vmid> --net0 <same>,link_down=1`). This
   closes the bridged leak right away; revert by dropping `link_down`.
   - Cost: the Sandcat beacon from ops-ws01 to `10.80.72.157` stops (it rides
     the leak), apt stops, and VyOS can no longer be reconfigured over SSH until
     D2.
   - Recommended, because TRex N-S lines and the adversary currently reach corp.
   - Not `pve-firewall`, for the reasons in §6.
3. **Redeploy after D1/D2 (+D3 for C2, +D6 for packages):** `te destroy`
   `dc-baseline-ad-76da5655`, then `te deploy` / `tap deploy` / `tfc deploy` as
   prior rounds did. No in-place migration: moving a router's uplink changes its
   NIC set, its `configure-router` inputs and its `plan_id`, and the planner
   already treats that as a fresh deploy. A migration path would be a second
   code path for one twin.

## 10. Acceptance

- **Automated** (`engine/tests`):
  - `NET-160` refuses a network with `egress: true`; `NET-170` warns for a
    router.
  - the adapter refuses `create-subnet{snat}` and a non-engine bridge on any
    non-`__wan__` leg.
  - the NAT dedupe yields the deletions that leave one copy of each rule, and
    nothing when there are no duplicates.
  - an o2 surface with a `transport:` override emits `snat: false`.
  - With D1: a golden plan for `three-tier-dc-manual` has no `__wan__` op, and
    the core routers' default route points at the sink.
- **Live, from a twin host (web01), after the redeploy:**
  - `ping 10.80.64.1` and `curl https://example.com` fail;
  - the sink answers;
  - a Sandcat agent appears in Caldera via the C2 leg, and the XPress-SW-A
    `gre-cap` RX counter climbs while it beacons.
- **Capture intact after SNAT removal:** `ip -s link show gre-cap` on
  XPress-SW-A (`fxadmin@10.80.72.43`) climbs, and `tcpdump -ni any "proto gre
  and host 10.255.251.21"` on dev45 shows twin inner addresses.
- **Management plane unchanged:** ragx-dev, XPress-SW-A/B UI, Caldera UI
  `10.80.72.157:8888` and Prometheus `:9090` are reachable from corp, and the
  host backdoor works.
- `grep -l 'bridge=vmbr0' /etc/pve/qemu-server/*.conf` lists no `te-*`,
  `tfc-*` or `exr-*` VM.

## 11. Not in this design

- R8 (dedicated NIC/VLAN) beyond naming it.
- A VyOS implementation of the GAP-101 `egress:` phase. Sink mode removes the
  leg instead, so VyOS never needs it.
- Containment of libvirt targets (`adapter_libvirt` already refuses `snat`).
- Changes to the management plane's own corp exposure (Caldera UI auth,
  Prometheus auth).
- Image-build work for D6(a): its own round, once chosen.
