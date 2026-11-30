# The canvas "Add" panel: devices, roles and templates

**Status:** D1–D4 signed off 2026-11-20. All three phases built 2026-11-20:
devices, built-in templates, save as template. Round 2 fixes the same day
(from testing the canvas live): a drop's nodes all land at the drop point,
a card's drops are numbered from 1 (`router-1`), a drop's segment is named
for its first host's role (`file-server-lan`), Save as template takes what
hangs under the selected devices by default, and a `router-ospf` profile
backs "run OSPF on these links". The live acceptance (§10, "eyes") is still
to run. Phases are in §9.

**Loop step:** **customize** (step 3). A user must be able to design a twin
by hand on the canvas, not only through Claude writing catalog files.

**Replaces:** the palette described in `ui/src/features/edit-canvas/SPEC.md`
("Palette & placement", §7.1 drop rules): a searchable list of segments,
routers, images, personas and "From other twins" node groups
(`Palette.tsx`, `paletteItems()` in `CanvasPage.tsx`).

## 1. Problem

The palette lists what the twin-config is *made of*, not what a designer
*thinks in*:

- **Images** (`debian-12-cloud@v1`, `windows-server-2022@v1`) are deployment
  details tied to a platform. On the canvas nothing useful can be done with
  one.
- **Personas** come as one flat list of 41 ids. About 11 of them (`loadgen-*`,
  `xseg-*`) are traffic generators, not "what this server is". Nothing says
  which persona is a server role, which is a workstation profile, or which OS
  it needs.
- **"From other twins"** lists every node group of up to 12 other twins:
  long, unlabelled, and impossible to scan for what you need.

## 2. What already exists to build on

- **Persona data.** Every persona has `os_family` (33 linux, 8 windows),
  `drive` (scripted / real-service / replay), `emits` (protocol, ports, peer
  role, cadence, volume) and `requires` (peer roles). `GET /api/personas`
  serves all of it (`Persona` in `ui/src/api/types.ts`).
- **Copy with renaming.** Subtree duplicate (`edit/subtree.ts`
  `duplicateSubtree`, `copyPositions`) already copies a group with a name
  prefix and fresh CIDRs. It is the engine for dropping templates.
- **Marquee select.** `marqueeSubtree` in `Canvas.tsx` already selects a
  section of a twin.
- **Connect by dragging and free layout** (manual design phase 1, a separate
  change) make the devices this panel drops wireable.

## 3. The panel

A docked panel (the current palette slot), top to bottom:

1. **Search.** One box over devices, roles, templates and tools. "file
   server", "AD", "plc", "office" each go straight to the right card, with
   the role preselected.
2. **Devices** (§4).
3. **Templates** (§5): Built in · My templates · From the team.
4. **Tools:** Internet, Sensor / tap, Attacker (§6).
5. **Recent and favourites:** the last 6 items added and pinned items.
6. **Design health line** at the bottom: hints only, never a Check, e.g.
   "2 roles missing peers · 1 segment with no router".

Every card can be **dragged** onto the canvas or **clicked**. A click drops
it on the selected segment, else at the centre of the view.
**Double-click on empty canvas** opens the same search as a quick-add
popup at the pointer.

**Removed:** Images, the raw persona list, and "From other twins" (its use
case is covered by templates, §5, and by Open → Clone).

## 4. Devices

Six cards, each with an icon and one line of explanation (the L3 switch
added 2026-11-21):

| Card | Writes | Options |
|---|---|---|
| **Router / firewall** | `kind: router` | Type: router or firewall. Placement: edge (internet uplink) or internal. Count N: N separate routers. Legs come from drawing links. |
| **L3 switch** | `kind: router`, `role: l3-switch`, the `l3-switch` image profile (`vyos@2026.06`) | Tier: core or aggregation (seeds the prefix `core` / `agg` only). Count N: N separate nodes. Advanced shows the image. Wired to a switch, it becomes that LAN's gateway (an addressed leg). |
| **Switch** | `kind: switch` | Plain, or managed (VLANs). |
| **Server** | `kind: host` + a server role | OS: Linux or Windows Server. Role (§4.1). |
| **Workstation** | `kind: host` + an endpoint profile | OS: Linux or Windows. Profile: office user, developer, executive, power user, VoIP softphone, IoT, … |
| **OT device** | `kind: host` + an OT role | PLC, HMI, historian, protocol gateway. |

Every card shares the same quick settings:

- **count** (×N, written as `count`);
- **name prefix** (instances named `{prefix}-{n}`);
- **segment** (set automatically when dropped on one).

### 4.1 The drop popover

On drop, a small popover opens at the drop point. It is the same form the
inspector shows, just in context. Esc or a click outside keeps the defaults.

- **OS:** a segmented control.
- **Role / profile:** grouped by category and filtered by the chosen OS.
  Each row shows a label and one plain sentence built from the persona's
  `emits`, e.g. "serves SMB/NFS shares to workstations; bursty in business
  hours".
- **Needs:** when the role's `requires` names peers that aren't on the
  canvas, show "needs workstations" with a one-click **Add 5
  workstations** (a Workstation card pre-set to the required profile,
  dropped on the same segment).
- **Advanced** (collapsed): the resolved image, which can be overridden; the
  address; traffic intensity and schedule (persona knobs).

Role categories:

- Identity & infrastructure: domain controller, DNS/DHCP
- Business apps: file, mail, web, database, backup
- Network services: proxy, VPN, bastion, monitoring
- Endpoints: the workstation profiles
- OT/ICS: PLC, HMI, historian, protocol gateway
- Traffic generators: `loadgen-*`, `xseg-*`. Hidden by default, shown under
  Advanced.

### 4.2 Where the category, label and blurb come from (D1)

Add three optional fields to each persona file:

- `category`: one of the groups above;
- `label`: the human name ("File server");
- `blurb`: one sentence.

A missing `category` falls back to `kind: traffic` when the id starts with
`loadgen-` or `xseg-`, else to "Other".

This follows the plugin rule in Claude.md: the persona library is a
registry, and the UI lists whatever is installed. The metadata lives with
the persona, not in a UI table.

### 4.3 OS to image (D2)

The twin-config needs an `image` on every host and router. The canvas writes
it from a mapping, `catalog/image-profiles.yaml`:

```yaml
profiles:
  linux-server:     { image: debian-12-cloud@v1 }
  linux-client:     { image: ubuntu-desktop-22@v1 }   # example
  windows-server:   { image: windows-server-2022@v1 }
  windows-client:   { image: win11-finance@v4 }       # example
  router:           { image: <the router image the catalog's routers use> }
  router-ospf:      { image: vyos@2026.06 }   # the OSPF-capable router image
  l3-switch:        { image: vyos@2026.06, platforms: { libvirt: <image> } }  # D6: per platform
```

- The profile is chosen from card + OS (Server + Windows → `windows-server`).
- `router` stays the image a dropped router gets. `router-ospf` is the
  image OSPF needs (the planner passes `ospf_area` to the VyOS leg config):
  when the wiring dialog's "run OSPF on these links" is ticked, it lists each
  selected router not on that image ("router-1 runs debian-12-cloud@v1; OSPF
  needs vyos@2026.06 (as datacenter's fabric)") and offers "switch these routers
  to vyos@2026.06", checked by default, in the same undo step. The routers'
  `routing:` blocks and the `fabric:` region with `igp: ospf` are not written;
  the dialog says so in one line.
- Per target platform (D6, 2026-11-21): a profile may add `platforms:
  {<platform>: <image>}` beside its default `image`. `GET
  /api/image-profiles?target=<name>` answers each profile's image for that
  target's platform (absent: the default target; an unknown name is a 404)
  and says which (`target`, `platform`). The canvas asks for the twin's
  `cluster:` (else the target it is deployed on, else the default) and the
  Add panel shows "images for <target> · <platform>" with a picker that
  writes `cluster:` into `twin.yaml` (one undo step; the default removes
  it). The canvas never shows an image unless the user opens Advanced.
- It is served by a new read-only `GET /api/image-profiles`. Unknown
  images (not in the target's image manifest) show a warning on Check, as
  today.

## 5. Templates

A template is a slice of a twin-config, plus relative positions, plus
settings:

- **Slice:** segments, nodes, links, conduits, taps, persona assignments.
- **Positions:** relative to the template's top-left, so it drops where it
  lands.
- **Settings:** values the user fills in at drop time.

```yaml
template:
  id: office-segment
  label: Office segment
  description: A user LAN with workstations and a printer, behind one switch.
  icon: office
  params:
    - { name: workstations, label: Workstations, type: int, default: 20, min: 1, max: 500 }
    - { name: windows_share, label: "Windows %", type: percent, default: 80 }
    - { name: prefix, label: Name prefix, type: name, default: office }
    - { name: subnet, label: Subnet, type: cidr, default: auto }
  ports:                      # open connections the user wires after dropping
    - { name: uplink, device: "{prefix}-sw" }
  fragment:                   # twin-config vocabulary, with {param} substitution
    segments: [...]
    nodes: [...]
    links: [...]
  layout: { "{prefix}-sw": { x: 0, y: 0 }, ... }
```

### 5.1 Built-in set (first cut)

| Template | Contents | Settings |
|---|---|---|
| Office segment | switch, N workstations, printer | workstations, Windows %, prefix, subnet |
| Datacenter rack | ToR switch, web ×N, app ×N, db ×N | tier counts, prefix, subnet |
| DMZ | firewall, web, reverse proxy | prefix, subnet |
| AD domain | domain controller, file server, N workstations | workstations, prefix |
| Branch office | edge router, switch, N users | users, prefix |
| Three-tier web app | web, app, db, each on its own segment, one router | counts |
| OT cell | protocol gateway, PLC ×N, HMI, historian | PLCs, prefix |
| Internet edge | edge router, proxy, internet sink | prefix |

### 5.2 Dropping a template

1. The card shows a small preview of the shape and the device counts.
2. On drop, a settings form opens at the drop point.
3. The fragment is expanded with the settings, then names are prefixed and
   CIDRs allocated through the duplicate-subtree engine (`subnet: auto`: the
   design's first LAN's prefix -- a transit in `10.254.0.0/16` is not a LAN --
   else the template's own; never inside the transit pool, ui `SPEC.md`
   "Allocation ranges").
4. The result lands as **one undo step**, expanded, with its open ports
   highlighted.
5. Each component can then be configured like any other.

### 5.3 Save a selection as a template (D3)

1. On any twin (discovered, cast or authored), marquee-select a section.
2. Right-click → **Save as template…** By default the template takes what
   hangs under the selected devices: the segments the selected routers and
   switches carry and the host groups on them, where no unselected router
   (or switch) also joins that segment. The dialog shows it as a checked
   option, "Include the segments and hosts under the selected devices (N
   segments, M host groups)"; unchecked, it is the bare selection.
3. The dialog asks for name, description and icon, then shows **what becomes
   a setting**:
   - each node group's count → an int setting ("web servers: N");
   - the segments' CIDRs → `subnet: auto`;
   - the common name stem → `prefix`;
   - discovered names (`web-tier-10-74-20-1`) get a suggested clean name
     ("web-tier"), editable.
4. **Stripped:** observed addresses, `source` / `confidence` / `vantage`
   provenance, evidence, and taps bound to sensors outside the selection.
   **Kept:** structure, roles, OS, conduits inside the selection.
5. Links and legs leaving the final set become **ports** (Branch office's
   router + switch saves with its segment and users and no port).
6. Saved through the API to `catalog/templates/<id>/template.yaml`. It
   appears under **My templates** at once.

Storage and API:

- `GET /api/templates` (built-in + catalog), `GET /api/templates/{id}`,
  `POST /api/templates`, `PUT /api/templates/{id}`,
  `DELETE /api/templates/{id}`.
- Same auth (write token) and path-safety rules as twin-configs.
- Built-in templates ship as files in `catalog/templates/` marked
  `builtin: true` (read-only through the API).
- "From the team" is the same catalog read by everyone. No sharing model
  beyond that in this design.
- A template is validated on save: its fragment expanded with default
  settings and wrapped in a minimal twin must pass the twin-config validator.

## 6. Tools

- **Internet:** an internet-sink/uplink a router can be wired to (the
  concept tier-cast's `internet-sink` already uses).
- **Sensor / tap:** drop on a segment or device to add a tap binding there
  (existing `addTap`).
- **Attacker:** a host with the attack framework's agent role, for the
  inject step. Shown only when an attack framework is installed (the
  registry).

## 7. What does not change

- The twin-config schema. Every drop writes today's vocabulary (`kind`,
  `image`, `count`, `nets`, persona assignment).
- Check stays on demand.
- Save rules and drafts stay as built on 2026-11-20.
- Tree layout for cast twins. Authored designs use the free layout (manual
  design phase 1).

## 8. Decisions for sign-off

- **D1:** add `category`, `label`, `blurb` (optional) to persona files and
  serve them in `GET /api/personas`.
- **D2:** new `catalog/image-profiles.yaml` and read-only
  `GET /api/image-profiles`; the canvas resolves images from card + OS.
- **D3:** new `catalog/templates/` and the templates API (§5.3).
- **D4:** remove Images and "From other twins" from the panel; traffic
  generators hidden under Advanced.
- **D5 (decided 2026-11-21 by the user: option (a); built the same day):
  first-hop redundancy on a LAN with two gateways.** Today a rack LAN wired to agg-1 and agg-2 gets two
  addressed router legs (`.1`, `.2`) and the canvas only hints "two gateways
  and no shared VIP — servers will use only one"; nothing fails over. Two ways
  to express a VRRP pair: **(a)** a `vrrp:` block on a segment
  (`vrrp: { vip: 10.200.0.1, members: [agg-1, agg-2], priority: {agg-1: 200} }`),
  validated (every member a router with a leg on the segment, on a VyOS image;
  the VIP inside the segment and pinned by no leg; the hosts' default gateway
  becomes the VIP) and rendered by `configure-router` as VyOS
  `high-availability vrrp group` on each member's leg -- a locked
  `IR_SCHEMA.md` (segment field) and `OP_CATALOG.md` (configure-router input)
  change, plus the planner's first-leg gateway rule reading the VIP; on the
  canvas, the segment panel gets "Shared gateway (VRRP)" (VIP defaulting to
  `.1`, members re-pinned to `.2`, `.3`) and the hint goes. **(b)** corp-twin's
  pattern: the pair are `kind: host` Debian VMs with `role: l3-switch` running
  keepalived through an install script (`catalog/twins/corp-twin/scripts/
  serve-vrrp-l3.sh`, one sync group, VIPs not owned by any leg) -- no contract
  change, which is why corp-twin chose it, but the members stop being routers:
  no VyOS, no planner OSPF on their transits, no FAB-080 fabric, and a script
  per twin. **Recommendation: (a).** The canvas's L3 switch is a VyOS
  `kind: router` precisely so the planner renders its legs and OSPF; (b) would
  make a redundant pair the one place it is not, and the three-tier template
  (Part C) would ship a script. (a) is one schema field and one op input,
  expressible on every VyOS pair the canvas can draw. **Built:** twin-config
  `segments[].vrrp: {vip, members, vrid?, priority?}` (the VIP reserved, the
  segment's gateway; a `gateway:` that differs is refused, TC-VRRP); IR
  `networks[].vrrp` (`IR_SCHEMA.md` §3.4); NET-150 (`VALIDATOR.md`);
  `configure-router`'s optional `vrrp` input (`OP_CATALOG.md`), rendered as
  `high-availability vrrp group axr<vrid>` on both VyOS paths (Proxmox,
  libvirt), refused on a Debian member at plan time; the canvas's segment
  panel "Share one gateway (VRRP)" / VIP / Stop sharing, members kept through
  a router's delete, and Duplicate's "same uplinks" copies the group onto the
  next rack. Not yet live-verified on dev45.
- **D6 (decided 2026-11-21, Authority: user -- option (a); built): per-platform image
  profiles.** Today a profile names one image (`l3-switch: { image:
  vyos@2026.06 }`) whatever the target; a Check now warns when the image has no
  binding for the platform of the twin's target (its `cluster:`, else the
  default target -- the preflight's own `TARGET-IMAGE`, as a warning; A7),
  and the deploy preflight refuses it. Proposal: **(a)** key a profile by
  platform, keeping `image` as the default --
  `l3-switch: { image: vyos@2026.06, platforms: { libvirt: <image> } }` --
  served by `GET /api/image-profiles?target=<name>` resolved for that
  target's platform (absent: the default target), with `platform` in the
  answer; the canvas learns the target from the twin's `cluster:` in
  `twin.yaml` (an untitled design: the default target, shown beside the
  Add panel's health line, changeable there and written as `cluster:` on
  Save). A drop then writes the image for that platform; nothing else
  changes. No twin-config or IR change: a profile stays canvas-side
  vocabulary. **(b)** write a platform-neutral reference in the twin
  (`image: profile:l3-switch`) resolved at plan time per target -- a twin
  that moves between platforms needs no edit, but it is a locked
  `IR_SCHEMA.md` / planner change and every reader of `image:` learns a new
  form. **Recommendation: (a).** It answers the question where it arises
  (the drop), keeps every written image concrete and checkable, and the A7
  warning covers a twin later pointed at another platform. Built as (a):
  `api/image_profiles.py` resolves per platform, the Add panel's images
  line and its target picker (§4.3). The two VyOS profiles name their
  Proxmox image (`vyos@2026.06`, round 3); no libvirt routing image is in
  the catalog.
- **D7 (not needed, 2026-11-21).** The planner gives one NIC per leg
  (`nets[i]` -> `eth{i+1}`, `eth0` the WAN), and A5's links plug the leg's
  own NIC, adding none. A 2-aggregation / 8-rack design needs per
  aggregation VM: 1 WAN + 8 rack LANs + 2 core transits + 1 peer transit =
  12 NICs, against Proxmox's 32 per VM (`net0`..`net31`). A VLAN-aware
  bridge inside VyOS is not proposed.
- **D10 (not needed, round 3, 2026-11-21).** A twin-config already carries
  a top-level `fabric:` and a per-node `routing:` through to the IR
  (`twinconfig/schema.py` passthroughs, `expand.py`), so the canvas writes
  them as OSPF's region and router blocks (`ui/.../SPEC.md` "OSPF writes").
- **D11 (not needed, round 3, 2026-11-21).** Core needs no default route
  originated into OSPF: every VyOS router egresses through its own eth0 WAN
  with masquerade (`configure-router`), and the internet sink's segment is
  advertised by `ospf_area` on core's internet leg.
- **D12 (decided: (a), built; round 6 item 2, 2026-11-30): a link carrying a segment its
  router end has no leg on.** Live, `corp-hq-combined` saved and Checked valid with
  `n9k-tor#eth1 ↔ c3850#P2` (`native: c3850-lan`) after `n9k-tor`'s `c3850-lan`
  leg had gone. The engine has the rule but scopes it to native switches:
  NSW-050 ("carries '<net>', on which '<vm>' has no leg") and NSW-060 run only
  when the switch end resolves `native` (`switchmodel.py`). This twin's
  imageless switches resolved logical, where a link deploys nothing, so no rule
  looked. The canvas's own rules (`validate.ts`) check link ends and segment
  names (CV-040..047), not legs. Proposal: **(a)** a canvas rule **CV-049
  (error)**: "link N: '<router>' carries '<seg>' but has no leg on it", for every
  `up` link whose router (or host) end lacks a leg on any segment in its
  `native` / `vlans`. It stays canvas-side, mirrors NSW-050's leg clause for
  any switch resolution, and leaves the contract alone. **(b)** drop the
  native-only scope from NSW-050's leg clause in the engine (a `VALIDATOR.md`
  change; the API's Check and every write would then refuse it). For a logical
  switch the link deploys nothing, so (b) would refuse twins that deploy fine
  today. **Recommendation: (a).** The rule diff is one new id in `validate.ts`.
  Checks list it like CV-044, with a one-click fix ("give <router> a leg on
  <seg>", or remove the segment from the link). **Decided 2026-11-30 by the
  user: (a); built the same day**: `te.ts` `legGaps`, `validate.ts` CV-049
  (error, `up` links only), the health line's "N router legs missing under a
  link" with **Add the missing legs** (`document.ts` `addMissingLegs`, router
  gaps only, one edit); no catalog twin trips it. The two causes behind the live loss are fixed without it: a click on a
  router's drop line no longer re-homes the leg (`Canvas.tsx`
  `rehomeOnRelease`), and a drop under a router names the leg it gives the router.
  **Correction (2026-11-30, found writing D13):** the "nothing looked"
  reasoning above is wrong. Proxmox always declares `native-switch`
  (`platform/factory.py`), so `c3850` resolved native, not logical. NSW-050 had
  nothing to find because the twin-config expansion **gives a host or router a
  leg on every segment its `up` links carry that it did not declare**
  (`twinconfig/expand.py` `_legs_for`, "link_segments"). Expanding the 05:17
  save gives `n9k-tor` `c3850-lan` at `10.78.97.2`. It would have deployed with
  the leg present, unpinned and on a later NIC. So the te.yaml lost a
  *declared* leg, not a deployed one. CV-049 as an error now refuses a shape
  the engine accepts by design. **Open for the user:** keep CV-049 an error
  (a declared leg is required, and the implied leg becomes an accident), make
  it a **warning** ("the link gives n9k-tor a leg on c3850-lan at deploy;
  declare it" with the same fix), or drop it. Recommendation: warning.
  **Decided 2026-11-30 by the user: warning; done the same day** (CV-049 is a
  warning; the health line's fix is unchanged).
- **D13 [SIGN-OFF] (round 6 item 6, 2026-11-30): one Connect drag, one
  authored link, however many segments it carries.** Live: dragging Connect
  from `hq-mx` to `telstar-switch` (5 shared segments) wrote five links,
  `eth2..eth6 ↔ P1..P5`, each with one VLAN and that VLAN as native
  (`subtree.ts` `gatewayOnSwitch`, A5). IT's diagram has one uplink.
  *Why it is five today:* a router's NICs are its legs, one per `nets[]` entry
  (`pass1_emit.py`: VyOS `eth(i+1)`). A link does not add a NIC. It says which
  switch port a leg's NIC plugs into (`switchmodel.py` `leg_port[(vm, net)]`
  → `attach-vm-to-switch-port`, one OVS port per NIC, `tag=` that network's
  VLAN). So a link with a VM end must name exactly one of the VM's networks:
  **NSW-060** ("v1 does no in-guest VLAN tagging", native-switches §12 S3).
  A single `vlans: [5 segments]` link to `hq-mx` is refused on Proxmox today.
  Options:
  - **(a) Author one link; the engine splits it per VLAN at render.** A
    router- or host-end link carrying N segments resolves to N ports on the
    switch, one per carried segment the VM has a leg on (declared or implied
    by `_legs_for`). Each port plugs that leg's NIC as an access port with its
    VLAN tag. The ports' names derive from the authored one (`P1` →
    `P1.<segment>`, or `P1`, `P1:2`, ...). The guest still sees N NICs, so
    nothing changes for `configure-router` or either adapter: they already
    take one port per NIC.
    *Contract diff:* NSW-060 narrows to "a VM-end link carries only networks
    the VM has (or is given) a leg on". The multi-network case becomes legal
    and is split in `switchmodel.py`'s explicit-ports pass.
    `VALIDATOR.md` §5.13, native-switches §2.4 / §12 S3 and topology-layers
    §2.3 say a VM-end trunk is a bundle of access ports. NET-120 (port reuse)
    and NSW-050 (port exists) learn the derived names. A SPAN source or port
    state naming `P1` covers every derived port. The tap plan's port selector
    already names a (device, segment), so it is unaffected.
    *Canvas:* Connect writes one trunk, `vlans:` = every shared segment,
    `native` empty. The legs come with it, as A5 gives them now. A second drag
    between the pair adds a second link with the same VLANs (a redundant uplink;
    the split then gives the VM two ports per segment on one NIC, which
    NSW-050's "one NIC, one switch port" refuses). So the second drag needs
    either (a2) a second NIC per leg, which is new planner scope, or a
    refusal until then. *Recommendation within (a): refuse the second drag,
    with the reason.*
  - **(b) In-guest 802.1Q.** One NIC per physical link, a trunk, with VyOS
    `vif` subinterfaces carrying the legs. This is the faithful model (one cable,
    tagged), and a second link is a second NIC. It is the biggest change: the
    planner's leg-to-NIC mapping, `configure-router` vif rendering on both VyOS
    paths, Debian routers (no VyOS), the libvirt adapter, the address on a vif,
    and NSW-060 retired. It is S3 as native-switches deferred it.
  - **(c) Canvas only, no contract change.** The te.yaml keeps one link per
    segment. The canvas draws a router↔switch pair's parallel single-segment
    links as ONE edge labelled with its VLANs, and the Link panel edits them
    as a group (state, delete). A second drag is refused ("already
    linked") or adds nothing. The authored file stays five links; the view
    and every gesture show one.
  **Recommendation: (c) now, (a) if the file itself must read as one link.**
  (c) fixes what was hit on the canvas (five edges, five panels, five
  clicks) with no validator, expansion or adapter change, and the corp
  twin's te.yaml stays deployable exactly as it is. (a) is the right
  engine change if the authored file must say "one uplink". Its cost is the
  derived-port naming threaded through NSW-050 / NET-120 / SPAN, plus a
  decision on redundant uplinks. (b) is the faithful model but reopens S3
  across the planner and both adapters. Nothing is built for D13.
  **Decided 2026-11-30 by the user: (b), in-guest 802.1Q.** Build plan (not
  started). Sub-decisions are marked **[Q]**, each with a recommendation.
  1. *Model.* An `up` trunk link between a router and a native switch is ONE
     NIC on the router. Each segment the link carries that the router has a
     leg on (declared, or implied by `_legs_for`) becomes a VLAN subinterface
     on that NIC, tagged with the switch model's `vlan_tag[net]`. A leg on a
     segment no trunk carries keeps its own NIC, as today. A single-network
     link (every link written so far) stays exactly as it is. No te.yaml or IR
     schema change: `links[]` already carries `vlans` / `native`.
     **[Q1] Native:** a link `native` rides untagged on the base interface;
     the canvas writes none, so every leg is tagged. *Recommend: as stated.*
  2. *Planner* (`pass1_emit.py`, `planner/fabric.py`): the NIC list becomes
     legs-not-in-a-trunk + one per trunk link. Each leg's interface name is
     `eth<n>` or `eth<n>.<vid>`, and that name flows into `configure-router`'s
     `lan_ifaces`, the OSPF interface list and VRRP (they already take a
     name). The switch side's `attach-vm-to-switch-port` gets `mode: trunk` +
     `trunks: [vids]` (the Proxmox NIC string's `trunks=`, the libvirt OVS
     port's trunk list; native-switches §2.4 already names this shape).
  3. *Adapters.* VyOS: an `ethN.V` name renders `set interfaces ethernet ethN
     vif V address …`, and OSPF / VRRP take `ethN.V`, which VyOS accepts.
     **[Q2] Debian routers** (QGA-configured, `ip link add … type vlan`):
     *recommend: VyOS only in this slice.* NSW-060 stays for a Debian
     router or a host end, with the reason "VLAN trunk to a VM: VyOS routers
     only". **[Q3] libvirt:** *recommend: Proxmox first.* libvirt keeps NSW-060
     until its OVS port path is done (same planner output, its own render).
  4. *Validator.* NSW-060 becomes "a VM-end trunk carrying more than one
     network is a VyOS router on a native switch (Proxmox); each network
     it carries is one of its legs". NSW-050's "one NIC, one switch port" is
     re-keyed to (vm, network). A logical switch (no `native-switch`) cannot
     trunk to a VM: refused, as now. `VALIDATOR.md` §5.13, OP_CATALOG
     (`configure-router` `lan_ifaces[].eth` may be `ethN.V`;
     `attach-vm-to-switch-port` trunk inputs) and native-switches §12 S3
     are updated with it.
     **[Q4] A second link between the same pair carrying the same segments**
     would give the router two interfaces in one subnet. *Recommend: refused
     (NSW-050), and the canvas refuses the second drag with that reason.* A
     bonded (LACP) uplink is a later slice.
     **[Q5] A tap port selector on a trunked leg:** the mirror would be the
     whole NIC. *Recommend: mirror the NIC with `select_vlan` = that leg's tag
     (OVS supports it), so the selector keeps its meaning.*
  5. *Canvas* (item 6): Connect router → switch writes ONE trunk, `vlans:` =
     every segment the switch carries, `native` empty, plus the legs A5 gives
     now. A second drag is refused per [Q4]. `gatewayOnSwitch` replaces an old
     per-segment set of links with the one trunk (one edit), so re-dragging
     converts a twin like corp-hq-combined.
  6. *Proof.* Engine unit tests for the planner (NIC list, names, trunk
     ports) and the VyOS render; a live deploy on dev45 of a router + native
     switch + two VLANs over one trunk, pinging hosts on both and checking
     `show interfaces` for `eth1.V`. Then the round-6 live run (step 2: one
     Connect drag, one link). The capture-flow gate is re-run: tapped traffic
     still reaches the sensor.
  **Built and live-verified 2026-11-30** (engine `switchmodel.py` /
  `pass1_emit.py` `_lan_nics` / `fabric_render.py` `render_lan_address`; canvas
  `subtree.ts` `gatewayOnSwitch`). dev45, twin `trunk-scratch` (VyOS gw, native
  access-sw, one trunk carrying office + voice): Proxmox wrote gw's
  `net1: …,trunks=10;20`, OVS `tap…i1 trunks=[10, 20]`; VyOS `eth1.10`
  10.73.10.1/24 and `eth1.20` 10.73.20.1/24 up; gw pinged both hosts, and
  ws-office reached ws-voice routed (ttl 63); the segment tap on voice mirrored
  gw's trunk port with `select_vlan: [20]` and the routed echoes left the tap's
  gretap toward XPress-SW-A tagged VLAN 20 (TX +22). Destroyed, dev45 clean. The
  native-untagged path (`tag=` with `trunks=`) is unit-tested, not exercised live.

## 9. Phases

1. **Devices.** The new panel shell (search, Devices, Tools, Recent), the
   drop popover, OS → role filtering, the needs hints, and image
   resolution. Needs D1, D2, D4.
2. **Built-in templates.** The template format, the drop-time settings form,
   and expansion through the duplicate-subtree engine. Ships the §5.1 set as
   read-only files. Needs D3's read side (GET only).
3. **Save as template.** Marquee → dialog → `POST /api/templates`, and My
   templates. Needs D3 in full.

## 10. Acceptance

- **Automated (phase 1):**
  - the panel shows exactly six device cards, Tools, Recent, and no
    Images or "From other twins";
  - search "file" → Server with role file-server preselected;
  - Windows filters roles to `os_family: windows`;
  - dropping a Server writes a host with the profile image and the persona;
  - a role with unmet `requires` shows the needs hint, and its button adds
    the peers.
- **Automated (phase 2):**
  - each built-in template expands with default settings into a document
    that passes the twin-config validator;
  - a drop is one undo step;
  - names carry the prefix and CIDRs don't collide.
- **Automated (phase 3):**
  - Save as template from a cast twin strips provenance and observed
    addresses;
  - counts become settings and outgoing links become ports;
  - the template round-trips (save → drop) to the same structure.
- **Live (eyes):** on an empty canvas, a user builds a branch office, an AD
  domain and a DMZ from the panel, wires them with drag-to-connect, and
  passes Check without opening a YAML file or the Advanced section.
