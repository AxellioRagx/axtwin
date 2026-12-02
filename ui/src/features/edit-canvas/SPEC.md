# edit-canvas — the twin design canvas

## What it is

The network-design surface of the console: a pan/zoom canvas on which a twin
is drawn as a device tree -- routers, switches (real or implied) and the hosts
under them, a segment drawn as the switch that carries it -- first to
**view** a discovered or authored twin (C2) and then to **edit** it (C3) —
place hosts on segments, add segments, duplicate sections, annotate — writing
the result back as a twin-config. It serves the **view & customize** step of
the loop.

**2026-11-07:** the twin model and this canvas's rendering are redesigned in
`docs/design/topology-layers.md` (a device tree with `kind: switch` and
`links[]`, provenance, three change kinds, members, subtree duplicate, a
dagre layout). That document supersedes the "no link objects" premise of the
next paragraph and the "Rendering rules" below; both stay here as the record
of what is built until track 5 lands.

It is a canvas over axRange's own model, not an emulator's. A twin has no link
objects: a node attaches to one or more L2 segments (`net` / `nets[]`), and
the API already serves that as a bipartite host↔segment graph. The editing
gesture is therefore "drop a host onto a segment", never "wire interface to
interface". Exporters to emulator formats (containerlab, GNS3, CORE) are a
separate, later feature over the expanded IR and are not this canvas.

## Seam

A consumer of the control-plane API only (`ui/Spec.md`); it defines no
endpoint and holds no orchestration logic. Mounted as `/canvas/:id`; `/` (XTwin,
the home link) and `/canvas/new` are this page over an untitled design;
`/twins/:id/canvas` reaches the same page from a twin's page. There is no
Canvas menu: an existing twin opens through the bar's Open… (the Twins
page's list, `areas/twins/TwinList.tsx`, as a picker).

| Reads | Route |
|---|---|
| authored twin graph | `GET /api/scenarios/{id}/topology` (`TopologyDTO`: nodes typed `host\|router\|switch\|network`, edges host→network with `ip`) |
| cast twin graph with observed evidence | `GET /api/twins/{id}/topology` (`TopologyExportDTO`: weighted `src/dst/proto/bytes/flows/evidence_class` edges, census) |
| Add panel | `GET /api/personas` (roles: `category`, `label`, `blurb`), `GET /api/image-profiles?target=` (card + OS → image, resolved for the twin's target platform -- D6: its `cluster:`, else its deployed target, else the default; the Add panel's "images for <target> · <platform>" line and picker write `cluster:`); spec: `docs/design/canvas-add-panel.md` |
| positions | the layout document (`axr-layout`), extended with `host:<name>` pins beside the existing `site:` and `segment:` pins |

| Writes | Route |
|---|---|
| undeployed config: Save / Save-As (each on a passing Check) | A3 `POST /api/twin-configs`, `PUT /api/twin-configs/{id}` |
| untitled design: first Save (a Save-As), its layout draft | A3 `POST /api/twin-configs`, `PUT /api/twins/{id}/layout` |
| deployed twin: Apply / Persist push the working copy, then run; Reset | A2 `GET\|PUT /api/deploys/{id}/config`, `config/apply`, `config/reset` |
| Save as draft (always), Save draft, a draft's Replace <origin> | A3d `POST\|PUT /api/drafts[/{id}]`; Replace is A3 `PUT /api/twin-configs/{origin}` |
| Check (the bar's button, Ctrl+Enter) -- on demand only | `POST /api/validate` |
| positions and annotations | `PUT` of the layout document, ETag-guarded, on an explicit **Save layout** (or with a document Save / Persist) -- never a write per drag |

The twin config never carries presentation. Positions, free text and shapes
live only in the layout side-car (the pattern containerlab's TopoViewer uses
with its annotations file); shapes are stored as raw positioned SVG snippets
there, the way GNS3 stores drawings.

**Stack:** `@xyflow/react` (React Flow, MIT) is the single dependency added to
`ui/`; it supplies pan/zoom, selection, drag, connection handles, a minimap
and DOM-rendered custom nodes. Segments render as compound (group) nodes,
hosts as chips with role badge and evidence ring, routers as nodes spanning
the segments they join, observed traffic as arcs with `log(bytes)` width. The
frozen console's pure `o2/console/src/layout/` and `model/` modules are lifted
for deterministic initial placement and the evidence/zoom model; its `views/`
and `edit/` (which edit imprint assertions, not the twin config) are not.
React Flow ships neither auto-layout nor undo/redo: initial layout comes from
the lifted tiered engine, undo/redo from a command stack over the working copy.

**Modes.** Edit mode when the twin is undeployed or the working copy is open;
view mode, canvas locked except annotations, while its deploy is running —
the same two-mode discipline CORE's GUI uses.

**The edit model: on-demand Check, explicit saves (2026-11-20).** Nothing
validates and nothing is written while the operator edits. A command refuses
only a request it cannot express (a node that no longer exists); anything it
can write lands, incomplete or not -- a parked switch included (its `not
attached` badge stays). **Check** (the bar's button, Ctrl+Enter, bound page-wide from the moment the page is shown, when no text field
has focus) sends the files on screen to `POST /api/validate`, folds in the
canvas's own structural findings (`validate.ts`), each parked switch
(`CV-PARK`) and an empty untitled design (`CV-EMPTY`), and records the answer
with exactly those files (`edit/check.ts`). Its badge (bar and Checks tab):
`unchecked`, `valid`, `invalid (N)`, `changed since check`. Findings are
pinned as badges on the device, segment, link or tap they name (the canvas's
own by location, the engine's by the names they quote) and listed in the
Checks tab, where a click selects the element and zooms to it.
Every exit that overwrites a twin -- **Save** (A3 `PUT`), **Save As**,
**Persist**, **Apply**, a draft's **Replace <origin>** -- opens only while the
last Check passed AND the files are the ones it judged; the API validates
again on the write and a 422 lands as the Check's findings, never as a
rollback. A copy under a new id (Save As, Save as draft, a clone's first
Save) rewrites the id in the te file and `twin.yaml` **and in every tier
file** (`traffic-profile.target`, `tap-plan.target`, `exercise.twin`, and the
old id in each file's header comment; `edit/manifest.ts` `retargetTierFile`,
2026-11-24); the API's Check refuses a tier file naming another twin
(`TIER-TARGET`; a deploy id `<id>-<8 hex>` of this twin is fine). **Save layout** stays separate and needs no Check. **Save as
draft** is always open: a copy under a new id (suggested `<id>-draft`,
checked against the twins and drafts) written to the drafts area (A3d)
without the gate; the twin it came from is never touched. A draft
(`/canvas/drafts/:id`, labelled `draft`, layout kept in this browser, no
Deploy) has **Save draft** and, on a passing Check, **Replace <origin>**
after an explicit confirm. On a **deployed** twin edits stay in this browser
(the undo stack and the edited text survive a reload while the working copy
is the text they were made over); Apply and Persist push the working copy
and then run; a failing edit can only go to a draft; the poll still adopts
another console's change but never over local edits.

**Conduits in the design view (2026-11-20).** A `conduits[]` entry is drawn
in Design view (decluttered the same day) only while the rail's **Conduits**
toggle is on (off by default, per browser), while it or one of its segments is
selected, or while the last Check pins a finding on it (a failure is never
hidden); its label shows `conduit` on hover or selection only, a failing one
keeping a short `no route`. It is a thin dotted connector between
its two segments' anchors (implied or real switch, or the fold that holds
one), on the arc geometry, never through a box; a conduit nothing implements
(no node with a leg on BOTH segments and no chain of routers joining them --
the engine's expansion refuses it, 2026-11-20) is drawn in the warning colour. Observed flows stay evidence (Light-up or a
selection). Selecting a conduit opens its panel: whether it is implemented,
*Add a router leg to fix* (a router on one segment gets a leg on the other),
Remove, and its provenance. Declare one from a segment's menu (*Declare
conduit to…*, then a click on the other segment). Each is one undo step
(`te.ts` `addConduit` / `removeConduit`); removing or renaming a segment
carries its conduits with it. **Findings on the canvas:** the API answers a
document problem found while expanding (the conduit cross-check, a leg on an
unknown segment, a bad link) as a FAIL finding with a `subject`, not as a
failed request; the canvas pins each finding on the element its subject (else
its location, else the names it quotes) names, and a fold that hides one
wears the count. "The API could not validate" is left for a request that
failed (network, 5xx); a 4xx on Check is a failing finding with its reason.

**Connect gestures (2026-11-20, `edit/connect.ts`).** In edit mode hovering
a router, switch or host shows its **connect zone**: a dashed ring around its
icon with four dots, titled "drag to connect". For a router or switch the
ring is the connect zone (crosshair) and the icon the move zone (move
cursor); a host's ring likewise. A drag that starts on the ring draws a link;
one that starts on the icon moves the node. The rail's **Connect** tool (C)
makes a drag from anywhere on a device draw a link instead of moving it (no
node moves while it is on); Esc or V returns to Select. The gesture is the
canvas's own pointer drag (a rubber line from the icon), not React Flow's
handle drag: handles only anchor edges. The drop decides what it makes, one
undo step each, with a live hint ("new transit r1--r2 10.254.0.0/30") and the
device under the pointer lit: **router -> router** a transit segment
`<a>--<b>`, the two router names sorted so the drag's direction does not show
(`-2`, `-3` when taken; existing names untouched), the next free `/30` of the transit pool
(`10.254.0.0/16`), `zone_type: vlan` (as the catalog's transit, datacenter's
`fab-link`), a leg for each router at the `/30`'s `.1` and `.2`; a pair that
already shares a segment is refused with the reason. **router -> empty pane** a
new LAN (the next free `/24`, as the palette's Segment) with the router's leg,
its implied switch standing where it was dropped. **Allocation ranges
(2026-11-21, `edit/allocate.ts`):** transits take `/30`s from `TRANSIT_POOL`
(`10.254.0.0/16`), skipping any LAN in play; a LAN never takes an address
there. Every LAN-making path (palette drop, router -> empty pane, *Add a
segment*, a host on a router, a template with `subnet: auto`) takes its site
prefix from the LANs only (`lanSitePrefix`: every CIDR inside the transit pool
or the internet's, `INTERNET_POOL` `10.250.0.0/16`, is left out -- B7, 2026-11-21:
a template rack had landed on `10.250.1.0/24` beside the internet's `/24`), and
with no LAN yet uses `DEFAULT_LAN_PREFIX` `10.200` (`10.200.0.0/24`,
`10.200.1.0/24`, …; a template too since B7 -- one LAN pool for both paths;
it had fallen back to its own placeholders); `nextFreeSlash24` fences the
internet pool off as it does the transit pool, except for the Internet tool's own prefix;
`nextFreeSlash24` never returns a `/24` overlapping the pool, and a copied
transit (a template's, a duplicate's) takes the next free `/30` instead. **router / host -> segment**
attaches; **router (or L3 switch) <-> switch** (2026-11-21, `subtree.ts` `gatewayOnSwitch`, either
direction, also the Attach tool and a template's port) makes the router the GATEWAY of every segment
the switch carries: a leg on each, pinned at the lowest free of `.1`..`.9` (`allocate.ts`
`gatewayAddress`: the first router `.1`, the second `.2`), wired by one single-segment link per
segment (a trunk whose native is that segment, as Insert switch writes), one undo step; links already
between the pair are replaced, so wiring an old bare trunk again repairs it, and a pair already wired
so is refused. It had been one bare trunk with no leg: the router was not the LAN's gateway (the
inspector showed the segment under "add a leg on…") and the engine refuses such a link to a VM
(NSW-050, a segment the router has no leg on; NSW-060, a VM trunk carries one segment). **switch <->
switch / host** links (`attachDevices`), unchanged.
**An image the target cannot deploy (2026-11-21, A7):** a Check (`POST /api/validate` with a
document and no `?target=`) also runs the target preflight's image half for the twin's `cluster:`
target (`twin.yaml`), else the default target, and reports an image with no binding for that
target's platform as a WARNING (`TARGET-IMAGE`, "image vyos@2026.06 has no binding for platform libvirt
on target kvm1: the deploy preflight refuses it"); no target configured, nothing is said. Per-platform
profiles are design D6 (proposed).
**Two gateways on one LAN (2026-11-21, `catalog.ts` `twoGatewayLans`):** a segment outside the
transit pool with legs of two or more routers and a host on it (round 3 item 5c: never the internet
segment -- by name, `egress` or the internet pool -- nor its sink's, nor a LAN with no host yet; server
and user LANs only) is a design hint, on the
health line, at the top of the segment's panel and as a note when the second gateway is wired:
"rack1-srv has two gateways (agg-1, agg-2) and no shared VIP — servers will use only one".
**The LAN's gateway (2026-11-21):** the engine gives a segment a gateway only from an explicit
`gateway:` or ONE unpinned router leg (two router legs and no `gateway:` is read as a transit: none),
so A5 writes the segment's `gateway:` -- the first router's address -- when it adds a router there
(`vrrp.ts` `joinGateway`); a router deleted or detached hands it on (`leaveGateways`).
**Shared gateway (VRRP, design D5, decided and built 2026-11-21, `edit/vrrp.ts`):** the segment
panel of a LAN with two or more router legs offers "Share one gateway (VRRP) at <gateway> between
agg-1, agg-2": a `vrrp: { vip, members }` block, the VIP the address hosts route through today, a
member pinned at it re-pinned at the next free of `.2`..`.9`, the `gateway:` line gone (the VIP is
the gateway), and -- ticked by default when a member is not on VyOS -- those members switched to the
`l3-switch` profile's image, one undo step; the two-gateway hint goes. Shared, the panel shows the
VIP (editable; no node's address), the members (the first is master by default priority) and Stop
sharing (the first member's address becomes the `gateway:`). A router wired to a VRRP LAN joins its
members; a member deleted leaves (a group of one goes); Duplicate copies the group onto the copy at
the same host offset (`10.200.1.1`). The engine: NET-150, `configure-router` `vrrp`.
**Delete takes what hangs on it (2026-11-21, `document.ts` `removeNode` / `removalPlan`):**
removing a node removes every `links[]` entry naming it (or one of its instances) and its traffic
binding; removing a switch also removes the segments it alone carried, each with the legs on it and
its carrying on every link (a link left carrying nothing goes; `removeSegment` does the same for any
segment). A segment with hosts still on it is kept by default -- it draws as an implied switch again
-- and the node panel's "keep <segment> (N hosts on it)" unticked removes it too; the panel says what
goes ("removes 2 links and segment rack1-srv with it"). A link naming a node or a segment the twin
does not have is a design hint ("1 dangling link") with a one-click remove (`removeDanglingLinks`).
**Bulk wiring:** 2+ routers selected, the menu's *Wire N routers… (mesh, chain, ring, hub)*
(2026-11-21, B6: first in the menu of any device of the multi-selection, and in the pane's menu;
it had been *Connect N routers as…*, which a user building a three-tier DC did not find):
chain, ring, full mesh, hub & spoke (the first selected is the hub), one
undo step for the batch. **N routers dropped (B6):** a Router or L3 switch card with count N makes N
named nodes and leaves them selected (two or more); when routers were selected before the drop, the dialog opens
on **across** -- each of the selected to each of the new (`wirePairs` `across`, none within a set).
A Switch card's count makes N switches, each on a LAN of its own. The dialog lists each pair as "new: a--b" (the real,
sorted transit name) or "already linked: <its transit>"; a pair already linked
keeps its transit, and when every pair is linked it says "all pairs already
linked" and Connect applies only the OSPF / image choices (nothing ticked:
refused, nothing to change). *Run OSPF on these links* sets `ospf_area` on
every transit of the selection's pairs, new or already drawn, in the same undo
step. Ticked, the dialog
lists each selected router not on the `router-ospf` image profile
(`catalog/image-profiles.yaml`, `vyos@2026.06`; the default `router` profile stays
what a dropped router gets) and offers "switch these routers to vyos@2026.06",
checked by default, in the same undo step. The created segment, its CIDR and the leg addresses edit in the
inspector as any; a transit's inspector (two routers and nothing else on it,
or one with `ospf_area` already) has an **OSPF area** field: a whole number
writes `ospf_area` (and turns OSPF on for its routers, below), empty removes it (off),
so one link is set without the dialog. The field's hint says whether it is off or which area runs.

**OSPF writes (round 3, 2026-11-21, `edit/ospf.ts`).** `ospf_area` alone does not bring OSPF up:
the planner emits `configure-routing` only for a router whose `routing.region` is a
`fabric.regions[]` entry with `igp: ospf` (IR_SCHEMA §3.4). So the ticked wiring dialog and the
transit's OSPF area field also write, in the same undo step: one region `{ id: dc, igp: ospf }`
when the twin has no OSPF region (an existing `ospf`/`both` region is reused); on each router
without one, `routing: { region, role, loopback }` -- role `spine` for a `core*` name, `leaf` for
`agg*` (the prefixes the L3 switch's core / aggregation tier seeds; the tier itself is not written),
else `area`; the loopback the next free `/32` of `LOOPBACK_POOL` (`10.255.0.0/24`, outside the
transit, LAN and internet pools and the lab's `10.255.251.0/24` transport; a LAN /24 never lands in
it); no `ospf.router_id` (the renderer derives it from the loopback). A router whose `routing:`
names a non-OSPF region is left as it is and named. Each router's other legs (its LANs, its
internet leg) take `ospf_area` too: the renderer runs OSPF only on an interface whose network has
an area, and `routing.redistribute` is not rendered, so this is how a rack /24 and the internet
sink's segment reach the other routers. No default route is originated: every VyOS router egresses
through its own eth0 WAN with masquerade (`configure-router`). **Follow-up** (`ospfFollow`, run on
every edit in `useEditor.apply`): a leg NEW in an edit on a router that runs OSPF (a peer link such as
`agg-1--agg-2`, a switch it becomes the gateway of, a Duplicate with the same uplinks) takes the
router's area when its segment has none; a router whose loopback another already holds (a copy)
gets the next free one. A segment whose area the user cleared is not re-set (only new legs are
followed). The router inspector shows its `routing:` line.

**Free layout (2026-11-20, `canvas/free.ts`).** An untitled design or a draft
opens in the **free** layout (every catalog twin, authored or cast, and every
deployed one opens in the **tree** unless its side-car says `mode: free` --
corrected the same day: finished twins had opened free):
every box stays where it was dropped or dragged (its pin in the side-car), the
first placement the tree's own -- except that routers joined by transits which
have no position yet are spread (2026-11-21, `free.ts` `spreadRouters`): left
to right in the order of their chain, alternately on two rows (a zig-zag, so
no three stand on one line), each a pill's width and a margin past the last,
each carrying the switches and hosts under it that have no position either
(shape kept), no two carried groups overlapping; a router with a pin or a
settled position never moves (dagre had stacked a triangle in a column a few px
apart, every pill across another line) -- nothing folds, and every edge is drawn point
to point (straight, a router's legs from the router itself, each host's
access edge from its switch, hued by segment as in the tree; never a comb).
**Edge drawing (2026-11-20, round 2):** every device-to-device edge (transit,
leg, link) runs from the centre of one ICON to the centre of the other,
clipped at each icon's outline (a router's circle, a switch's rounded box, a
host's circle); no fixed top/bottom handle, and the same line whichever end
the drag started from. Free edges draw under the nodes, and a device's name
wears a halo. **Names (2026-11-21):** a router's, switch's or implied
switch's name and sub line stand above its icon unless an edge would cross
them there; then they stand beside the icon (right, else left), else below it
(`free.ts` `labelSides`: the first side no edge crosses), so no edge crosses a
name label. **The "Not carried" box** stands just above the one segment it
holds, or beside the first when it holds several (the other spot, or the left,
when that is taken), never more than a row away (`free.ts` `uncarriedSpot`);
it keeps its tooltip, and a click selects its segments with the same words in
the Selection panel ("Not carried": one row per segment, each a click that
selects that segment). A transit keeps its pill on
its own line at the midpoint; one that would cover a node's name or another
pill is nudged along its line (up to ±30% of its length), then off it, never
onto a name; nor where another edge's line runs under it (2026-11-21), when any
spot near its own line is clear of the others (three routers stacked a few px
apart, as the first free placement can stack them, leave none). Zoomed out (compact detail) a transit's pill hides unless the transit is hovered or selected
(2026-11-21, B9: in a core/aggregation mesh the pills sat across one another's lines). A click on
the empty canvas always clears a multi-selection (B9): no leg under the pointer takes the click
then, and React Flow echoing the old set back in the same frame is ignored. The router's "N legs"
counts its `nets` -- its addressed legs, which A5 makes the LANs it is the gateway of.
Every transit, in the free layout and the tree, wears the one
neutral transit colour (`canvas/hues.ts` `TRANSIT_HUE`), not a router's hue.
**Placement of dropped nodes (2026-11-20, round 2, `add/placeDrop.ts`):** in
the free layout everything a drop or a template makes gets a pin near the drop
point: a device the drop or the template's layout placed keeps that spot; a
new segment's implied switch stands just above its first host (or just below
the router it hangs from); a host group stands in the row under its switch
(the real switch carrying its segment, else the implied one) with the tree's
spacing, continuing a row the segment already has; a template's layout applies
relative to the drop point, and its hosts, which the layout does not name, join
that row. Nothing a drop creates is left without a position (they had landed
at the canvas's top-left corner). A drop on the pane or a template never lands
on a box already there (2026-11-21, `clearOf`): when any new pin overlaps an
existing box (24px apart), the whole group moves, shape kept, to the nearest
clear spot. **At the pointer (2026-11-21, B5):** a card's device, a template's root and the
Internet tool's switch are centred on the drop point (a device's top-left had been; the Internet
tool had no position at all and stood at the centre); a template or the Internet tool moves off a
box only within `NEAR_RINGS` rings of it, else it lands at the pointer over it (a crowded canvas had
sent a rack to the bottom edge). **A dragged device carries what hangs from it (2026-11-21, B4, `free.ts` `dragFollowers`):** in the
free layout a switch dragged moves the hosts it hangs (their first leg on a segment it carries) by the
same offset, and a router the implied switches of the segments it alone serves (no real switch, no
other router) with their hosts; all of them are pinned where they land. **Alt**-drag moves the device
alone; a follower that is itself selected moves with the selection as React Flow moves it.
The tree keeps its own placement. The layout bar's
*Layout: tree | free* switches it, saved in the side-car (`mode`); Re-layout
in free mode tidies with the hierarchical (dagre) pass and stays free.

**Two kinds of edit, classified by the API, shown by the canvas.** An
attribute edit (persona, intensity, schedule, cadence, tap binding, a role
change that keeps the image) applies live through the tier's playout; a
topology edit (segment, node, attachment, count, image) requires a re-plan.
The canvas does not decide this: it reads the per-change classification A2
reports and shows each pending edit's blast radius — *live* or *re-plan* —
before Apply, and Apply is enabled only when every pending change is live.
A working copy with a topology change offers Persist / Save-As and a
"redeploy from baseline" action instead.

**Two layers, one rule.** The canvas edits the twin-config (the cast). When
an operator is correcting discovery rather than designing — a host's role,
two segments that are one VLAN — the edit is offered a **promote to
assertion** action that writes it through the imprint's assertions seam,
re-casts, and re-opens the working copy; the canvas never writes assertions
directly and never edits the imprint in place. A twin designed from scratch
starts as an untitled design at `/` -- no segment and no nodes,
held in the browser -- and has no imprint and no promote action. The engine
refuses a config with no segment, so Save waits for one (with the reason).

## Feature set

The interaction set EVE-NG and GNS3 operators expect, reimplemented at the
concept level over React Flow (**RF** = built-in; **RF+** = a custom node or
edge on RF primitives; **app** = application code; **API** = needs a seam).
The two incumbents' editing primitives are table stakes; what reads as
sleek is undo/redo, a side panel instead of modals, and state visible on the
canvas — the first two are what neither incumbent documents.

| Area | Items | Tag |
|---|---|---|
| Palette & placement | **The Add panel** (2026-11-20, replacing the palette): the spec is `docs/design/canvas-add-panel.md` (§3 panel, §4 devices and the drop popover, §6 tools). Search; six device cards (Router / firewall, **L3 switch** -- 2026-11-21: `kind: router`, `role: l3-switch` on the `l3-switch` image profile, `vyos@2026.06`; recognised on the canvas by the role; its own icon and an `L3` badge, its inspector headed "L3 switch <name>"; its popover's Tier, core or aggregation, seeds the prefix only -- Switch, Server, Workstation, OT device); a count on Router or L3 switch makes N separate named nodes (`core-1`, `core-2`), never one fanned-out group; Tools (Internet, Sensor / tap; no Attacker until an attack-framework registry exists); recent and favourites (this browser); the design-health line. A card is dragged, clicked (the selected segment or device; with nothing selected, the pane at a clear spot near the view's centre -- never what lies under it, round 6 item 4) or picked from the double-click quick-add; its popover (its role list scrolled to the preselected role) writes the drop and every choice as one undo step. **Names (round 3 item 5, 2026-11-21):** one device takes the bare prefix (`rack1-tor`, `core`; a taken one continues at `-2`), a count N names `{prefix}-1` .. `{prefix}-N` (`core-1`, `core-2`); a host group of count N is one node under the bare prefix (its instances `rack1-web01`..). A switch dropped on the pane stands on a LAN named after it -- its prefix without the last token, `-lan` (`rack1-tor` -> `rack1-lan`, `sw` -> `sw-lan`; `add/drop.ts` `lanStemOf`) -- so Duplicate's shared-prefix renumbering gives `rack2-lan`, `rack3-lan` as it gives `rack2-tor`; a host dropped on the pane names its segment for its role, else the card (`file-server-lan`), `-2`, `-3` when taken; a template's own segment names are unchanged. **Core uplink (5d):** the L3 switch's popover, tier core, has "uplink to internet" (on by default when the design has an `internet` segment): each core gets a leg on it pinned as a gateway (`.1`, `.2`, ... -- two unpinned router legs would share the planner's `.1`), the internet and its sink (the `linux-server` image) made when absent. Templates (§5.2, phase 2): a card with a preview and device counts; its settings form at the drop point; the fragment expanded (`add/template.ts`) and copied in by the duplicate-subtree engine (`edit/subtree.ts` `copyInto`, which Duplicate subtree also runs on), one undo step, its open ports selected. Save as template (§5.3, phase 3): a selection's menu → the dialog (`add/saveTemplate.ts` proposes the settings, clean names and ports and strips provenance, observed addresses and taps; by default it takes the segments the selected routers and switches carry and their host groups when no unselected router or switch joins them -- a checked option, "Include the segments and hosts under the selected devices (N segments, M host groups)", unchecked the bare selection -- and only links and legs leaving that set become ports; `add/SaveTemplateDialog.tsx`) → `POST /api/templates`; it lists under My templates at once. `add/` (`catalog.ts`, `drop.ts`, `template.ts`, `saveTemplate.ts`, `AddPanel.tsx`, `DropPopover.tsx`, `Templates.tsx`, `QuickAdd.tsx`) | app over RF `onDrop` |
| | snap-to-grid with Alt bypass, grid toggle, align selection H/V, helper lines while dragging | RF, align/helpers app |
| | layout menu: preset (the lifted tiered engine), hierarchical, force, radial | app |
| Attaching (the twin's "linking") | drag a host onto a segment or from a host's connect ring to a segment's switch; sticky attach mode with Esc; address auto-allocated and shown as an editable end label; second leg on a router or multi-homed host | app pointer drag + state machine |
| | per-attachment label modes (all / selected / hidden); straight, bezier and orthogonal styles with curvature; colour, width, dash; state colours | RF, RF+ for labels and state |
| | right-click on an attachment: capture, suspend, style, detach; impairment badge once the IR has an impairment concept | app; impairment API |
| Node visuals | SVG icon sets and custom upload; resize; run-state tint and badges (locked, capturing, dirty); label style and position; hover card with address, role, evidence ring | RF+ |
| | segments as compound nodes with colour and transparency; tag-driven auto-sizing zones (site, VLAN); z-order | RF groups, smart zones app |
| Annotations | inline text with a typography dialog; rect, ellipse, line, Bézier with rotation; image or wallpaper at low z; per-item lock; hide-all; stored as positioned SVG in the layout side-car | app node types over RF resizer |
| Ergonomics | marquee and Shift/Ctrl multi-select, delete, select-all; Ctrl+C/V/D and Ctrl+Z/Y over the command stack; state-dependent right-click menus on node, attachment, canvas, selection; persistent property side panel, never a modal; find node and centre; zoom-to-fit, mini-map, zoom controls; dark/light theme; lock-all synced from the deploy state; viewport and positions restored from the side-car | RF for select/zoom/theme/lock; command stack, menus, panel, find app |
| Run-time | per-node and twin-wide power actions with live progress; click-to-open console in a tabbed terminal with pop-out; **traffic overlay**: a filter over the observed edges (`proto`, port, bytes, peer) makes matching attachments glow in a chosen colour for a timeout, rendered from `TopologyExportDTO` evidence with no backend change; live counters at both ends of an attachment; PNG/SVG export | overlay RF+; console, power API |
| Configurability | per-user console, theme, grid and label defaults; twin properties (description, params, containment claim) in the panel; template forms with `{name}-{n}` and interface patterns; per-node overrides; whole-twin text export beside the layout side-car | app |

Phase 1 (read-only, **built 2026-10-30**) covers the RF rows and the traffic
overlay. Phase 2 (**built 2026-10-30**) adds the palette (searchable,
categorised, N copies as `{name}-{n}`, drag-drop and click-to-place,
snap-to-grid with Alt bypass, grid toggle, align H/V), attaching (drop onto
a segment, a handle drag to the segment bus, the sticky attach mode with
Esc, addresses allocated by the lifted `allocate.ts`, a second leg, labels,
right-click detach), the command stack (Ctrl+Z/Y; undo restores the
pre-edit text byte-for-byte because every edit is a line splice over the
YAML text -- `edit/yaml.ts`, no YAML library is in the lock), the side
panel (never a modal: node, segment, attachment, annotation and twin
properties, persona / intensity / schedule through the traffic profile,
validation state, the pending changes with their *live* / *re-plan*
classification), the exits (Save / Save-As; Apply only when every pending
change is live, Reset, Persist, redeploy from baseline), promote to
assertion (a cast twin's role change or segment merge through
`PUT /api/imprints/{pit}/assertions` and a re-cast), and annotations (text,
rect, ellipse, line, per-item lock, hide-all). Not in Phase 2: the layout
menu's hierarchical / force / radial presets, helper lines while dragging,
per-attachment styles, icon sets and node resize, Ctrl+C/V/D, PNG/SVG
export, the run-time row. **2026-10-31** (superseded 2026-11-20 by the
on-demand Check above): every mutation was validated by
`POST /api/validate {document}`, debounced. Annotations live in the
layout side-car's `annotations` list (positioned SVG snippets with lock and
hidden flags, written with the pins, a set an earlier build kept in
localStorage migrated once; the server refuses script,
foreignObject, `on*=` and href by name, and the canvas escapes every typed
character that could spell one). Promote-to-assertion is keyed by the cast
roster (`GET /api/twins/{id}/cast`): a twin-config node name is a cast
*group* name (`role-band-segment-rung`) and a segment's `cidr` the deployed,
possibly relocated network, and the assertions seam resolves neither; the
roster's `members` (each group's observed entity keys, off the sidecar's
`count` row) and `observed_cidr` (the relocation's replaced value) are what
the records carry, one override per member. A node or segment the roster
cannot key -- hand-added, synthetic, a router, a cast older than the row --
shows the promote action disabled with that reason. Fault injection and
attachment impairments wait for an IR concept. **The layout side-car is a
draft** (user rule 2026-10-31, `edit/useLayoutDraft.ts`): every drag, align,
placement and annotation change lands on the canvas and counts as unsaved
(the header says how many); the document is written only by **Save layout**
-- one PUT of every pin and annotation as they stand, the etag as the
precondition -- or alongside a document Save / Persist; **Discard** returns
to the layout as last loaded or saved; a 412 keeps the draft, takes the
fresh etag and says another console saved meanwhile; leaving the page with
unsaved moves asks first. An earlier build wrote the side-car on every drag.

### Emulated instances and traffic lines (trafficgen, 2026-11-24)

Design `docs/design/traffic-generation-trex-astf.md` §4; engine contract
`engine/src/axrange/trafficgen/SPEC.md`. Every edit here writes the tfc
profile only (`budget`, `emulated[]`, `lines[]`); te is never written, except
that Internet users / services make the `internet` segment (and its sink)
when the design has none.

- **Instances** (a host group's panel): `Real N · Emulated M`. Real is the te
  `count` (aria label still "Count"); 0 is not written: te refuses it (T4
  open), shown as a hint ("keep 1 and set it to no traffic"). Emulated is the
  group's `emulated[]` entry (0 removes it); only a host group on one segment
  can have it.
- **Traffic lines** (`SidePanel.tsx` `TrafficLines`): the lines touching the
  group, each row *calls* (the group is `from`) or *serves* (`to`) a peer
  (host groups on one segment and external groups), an app mix (only
  `drive: trex-astf` mixes whose `emits` name the server end's role), rate
  (cps) and a concurrency cap. A row is addable only when the group has
  emulated instances. A first line brings `budget: { cps: 100, mbps: 60 }`
  (raised to the planned cps when that is higher).
- **Row reasons** (`edit/traffic.ts` `lineReasons`, the canvas's mirror of the
  engine; Check runs the real TGN rules and the planner): TGN-010 / 020 (an end
  with no emulated instances), TGN-030 (an end or mix that does not resolve, a
  mix that emits to no peer of that role), TGN-040 (over budget), and the
  planner's limit, "*g* would need two generators: line *x* puts it on
  *gen-a*, this line on *gen-b*".
- **Derived, read-only:** the group's badge (client, server, both) and each
  line's E-W / N-S tag (N-S when an end is an external group).
- **No traffic** (group and member persona dropdowns): no binding drives those
  real VMs, which stay up idle. Written with no new key: their own `node:`
  bindings go, and a `role:` binding that covers them is replaced by `node:`
  bindings (same persona, intensity, schedule) for the role's other hosts.
  The TRex app mixes stay out of every persona dropdown (UI review 2a).
- **Internet users / Internet services** (Add panel → Tools): an `emulated[]`
  group with `external: true` on the `internet` segment, a count, and a role
  (users `internet-user`; services a server role the installed mixes emit to,
  default `web-tier`). Addresses are free addresses of the segment, as the gate
  run used. Drawn as a hatched host group with an emulated-count chip
  (`documentGraph` adds it, `source: emulated`), selectable (its own panel:
  name, role, count, lines, remove), and a peer in every lines table.
- **Emulated group** (Add panel → Tools, 2026-11-25; design §9 T11 decided D):
  the same kind of tfc-only group (`external: true`) on the segment it is
  dropped or clicked onto (a switch: its segment pick), so a group that both
  serves and calls across segments is modelled as two groups. Off a segment
  it is refused ("drop the Emulated group on a segment or a switch"). The
  popover asks name (default `<segment>-emulated`, made unique against node
  groups and emulated groups), count (default 4) and role (the segment's own
  host roles first, then the roles the installed mixes serve). Drawn and
  selected like Internet users; its panel is headed "Emulated group". A line
  is N-S only when an end is an external group on the `internet` segment, so
  this group's lines are E-W.
- **Twin summary** (nothing selected): lines, planned cps against the budget,
  planned generator count (one per distinct client segment, server segment);
  the budget is editable there.
- **Live** (a deployed twin): the canvas's **Traffic** button and the twin
  page's deploy panel show the tfc deploy's generators with their ops
  (`GET /api/deploys/{tfc}`, ops now carry `scope`) and each line's counters
  (`GET /api/tfc?deploy_id=`), re-read every 10 s (`areas/shell/TrafficLive.tsx`).
- **Parameters** (T14, T15; contract only: the engine side is built
  2026-12-02, the canvas side is not): a line row opens one block per app of
  its mix that declares tunables (`GET /api/traffic-apps`, `tunables`, typed).
  The form comes from the types, with no per-app code: `int` / `number` a
  number field with min, max and unit; `text` a text field; `bool` a switch;
  `choice` a select; `list` a list editor (add, remove, reorder, a weight per
  element when the list is weighted, up to `max_items`). Each field shows its
  inherited value as the placeholder, labelled "from mix" (`GET
  /api/personas`, `mix[].tunables`) or "default" (the app's). Peer
  placeholders are never fields. Editing writes only the names changed,
  under `lines[i].tunables.<app id>.<name>`; clearing a field removes its
  key, and an app map or `tunables` left empty is removed too, so a line
  nobody edited writes no `tunables` key and the file stays byte-identical.
  `variants` (T17a) is a number per app, 1..32, written to
  `lines[i].variants.<app id>` and hidden for an app that opens with a server
  message. Row reasons mirror TGN-110, TGN-120 and TGN-130 per field, in the
  rules' own text. On a deployed twin a parameter change applies at the next
  tfc deploy, which restarts that line (its open flows end); the panel says
  so. te is never written.
- **Keys the canvas does not edit** (contract, not built): today a canvas
  edit rewrites the whole `lines:` block from {id, from, to, mix, rate_cps,
  max_concurrent} (`edit/tfc.ts` `blockLines`), which drops a line's
  `tunables`, `variants` and `schedule` and skips a line with no
  `rate_cps`. The canvas must keep every line key it does not edit byte for
  byte, and show a `per_host_every` line with its computed rate, read-only
  in the rate column.
- Not here: traffic arcs on the canvas, schedules, live rate edit, a "Show
  generators" toggle.

## Config

None of its own. The telemetry base URL and everything else come from
`ui/Spec.md`'s single served config; the canvas reads what the API enumerates
and names no image, persona or platform in code.

## Acceptance

`ui/Spec.md`'s C2 and C3 tests are the acceptance; this feature adds no
criteria of its own beyond them.

- **trafficgen (2026-11-24):** `test/canvas.trafficgen.model.test.ts` (Emulated,
  external groups and lines write tfc only, te byte-identical; badges, tags,
  generators; row reasons; no traffic), `test/canvas.trafficgen.panel.test.tsx`
  (the panel, the Add panel's Internet users and Emulated group), `test/traffic.live.test.tsx`
  (generators and counters in the deploy view), `test/canvas.edit.model.test.ts`
  (Save-As rewrites every tier file's target).

- **Automated (Vitest, the node gate):** C2 — the authored and cast graphs
  render with every segment, host and router present and positions stable
  across two renders of the same layout document. C3.1–C3.6 as written in
  `ui/Spec.md`: add node and segment, duplicate a section onto a segment with
  segment-appropriate addressing (the lifted `allocate.ts`), Save-As from both
  states, invalid edits blocked with the validator's reason, dirty marker on a
  deployed twin, Reset to baseline across two open consoles. Undo returns the
  working copy byte-equivalent to the pre-edit document. A persona change on
  a deployed twin shows *live* and Apply is enabled; adding a segment shows
  *re-plan* and Apply is disabled while Persist and Save-As stay enabled;
  promote-to-assertion on a cast twin re-opens a working copy whose
  baseline carries the change.
- **Automated, New / Open (2026-11-19, *`canvas.untitled.test.tsx`*):**
  - New: `/` (XTwin) and `/canvas/new` are an editable, blank, untitled canvas -- no form, no
    read of a stored twin (twin, tree, topology, cast, deploys, twin-config,
    layout), no Deploy. Its files, undo stack and layout draft are kept in this
    browser (`twin:__untitled__`) and survive a reload.
  - Segment gate: with no segment, a Check fails with "add at least one
    segment before saving" (`CV-EMPTY`) and Save stays closed; the engine's
    rule is not relaxed and no segment is added behind the operator.
  - Save-As on first save (on a passing Check; Save as draft is the other first save): Save asks for an id (the API's id rule and the
    catalog's ids checked before any request) and an optional description
    (`twin_config.description`, `twin.description`); A3 writes it, the layout
    draft and the undo stack move to the new id, the browser copy is dropped,
    and the page is `/canvas/<id>`, clean. A named design's Save is unchanged.
  - Open (the bar's Open…, Ctrl+O): the Twins page's list as a searchable
    picker -- origin, deploy state per tier; a pick (its link or the row)
    opens it on the canvas.
  - Clone (Open's one row action, `/canvas/new?from=<id>`): the twin's
    saved twin-config (the catalog baseline, not a deploy's working copy) and
    its layout become the untitled design, ids renamed, nothing written; it is
    unsaved from the start (the guard applies, a reload keeps it), the pill
    says "copy of <id>", and the first Save suggests `<id>-copy`. The source
    twin is never written.
  - Unsaved guard: a non-blank untitled design, an undeployed design or a draft
    with unsaved changes, or a deployed twin's edits not yet pushed, asks before a reload/close (the
    browser's own question), an in-app link (XTwin, Open's rows, the top menu) or the browser's Back
    leaves it. **Round 3 item 4 (2026-11-21):** the question is the page's own dialog, not a yes/no:
    *Save as draft…* (the draft dialog; once the draft is written the page goes where the link
    pointed -- Back stays on the draft), *Discard* (an untitled design drops its browser copy; a
    deployed twin's unpushed edits say "Leave (edits stay in this browser)"), *Cancel*. Back is caught
    by a sentinel history entry pushed while there is unsaved work (`areas/shell/leaveGuard.ts`; a
    plain router cannot cancel a popstate, so the sentinel absorbs it). An untitled design with work
    is kept under `axr-canvas-undo:twin:__untitled__` (files and stack). **Open's rows settle:** a click
    on a picker row that appeared or moved less than `ROW_SETTLE_MS` (300 ms) ago is dropped at the
    window's capture phase (`TwinList`), so a list loading under the pointer opens nothing
    (`canvas.leave.test.tsx`).
    **Clean rule (2026-11-20, round 2):** an untitled design is clean when its document is at its
    blank start (a clone never is) and it has no live layout pin and no annotation. A pin whose node
    no longer exists (removed, or undone away) is dormant on a design kept in this browser: kept, so a
    redo puts its node back where it stood, but neither an unsaved change nor "something on the
    canvas". The layout bar's count is the same rule: what differs (live pins, annotations, the mode)
    from the layout as last loaded, saved or discarded to -- not a tally of gestures. Undone back to
    its blank start, the untitled design's browser copy (stack and layout) is cleared, so the next New
    opens empty.
  - Selection after a document change (an edit, an undo, a redo): pruned to what still exists;
    nothing left is no selection, and the inspector shows the Twin summary.
- **Automated, on-demand Check and drafts (2026-11-20, *`canvas.edit.test.tsx`*,
  *`canvas.exits.test.tsx`*, *`canvas.drafts.test.tsx`*, *`canvas.subtree.test.tsx`*):**
  - No `POST /api/validate` fires on load or on an edit; the badge reads `unchecked`, then
    `valid` after Check, then `changed since check` after one more edit; Ctrl+Enter checks.
  - Save (and Save As, Persist, Apply) is disabled unless the last Check is valid and the files
    are unchanged since it; a 422 on the write lands as the Check's findings, the edit kept.
  - A failing Check leaves only Save as draft open; the draft call (`POST /api/drafts`) carries
    the draft's own id and the origin, and the original twin is not written.
  - A draft's Replace <origin> needs a passing Check of unchanged files and the confirm; it is the
    origin's own `PUT`, the document renamed to the origin's id; the draft is kept.
  - A deployed twin's edits make no `PUT` of the working copy until Apply or Persist; they survive
    a reload over the same copy and are dropped when the copy changed meanwhile.
  - Conduits (*`canvas.conduits.test.tsx`*): every conduit is an arc of the design placement;
    an unimplemented one draws dotted, labelled and warning-coloured with its `TC-CONDUIT` finding
    pinned; Check returns that finding (not a failed request) and it selects the conduit; Remove
    and *Add a router leg to fix* each clear it by the next Check; *Declare conduit to…* adds one
    (one undo step each).
  - Findings pin on the element they name (a node, a segment, a link, a tap, a parked switch);
    a click on one in the Checks tab selects it. Drafts are labelled in Open and on the Twins list.
- **Automated, connect and free layout (2026-11-20, *`canvas.connect.test.tsx`*):** router ->
  router makes one transit with a `/30` and a leg each at `.1` / `.2`, a second drag refused;
  router -> pane makes a LAN segment; a full mesh of 4 makes 6 transits, a linked pair is refused;
  the free layout keeps a dropped position, draws every edge point to point and gives a
  triangle's three transits three different paths; the mode toggle is saved with the layout.
  Round 2: in a 3-router triangle every edge end lies on its router icon's outline (within
  2 px) and the drawing is the same whichever way each link was dragged; a transit is named
  for its routers sorted; every transit wears `TRANSIT_HUE`; a pill is nudged off a name; a
  drag from a router's ring makes a transit, from its icon draws nothing (it moves), and in
  Connect mode a drag from the icon makes a transit; a ring dropped on a segment attaches.
- **Automated, round 2 placement and clean rule (2026-11-20, *`canvas.dropplace.test.tsx`*,
  *`canvas.clean.test.tsx`*):** a File server with "Add 5 workstations" dropped on the empty
  canvas and the Branch office template each land with every node within a template's box of the
  drop point (no edge longer than it); routers placed, linked and undone back to empty leave no
  layout change, no leave prompt and nothing in browser storage, and a redo restores the router's
  spot; a selection undone away shows the Twin summary.
- **Automated, round 2 Add panel and small fixes (2026-11-20, *`canvas.savetemplate.test.tsx`*,
  *`canvas.connect.test.tsx`*, *`canvas.smallfixes.test.tsx`*):** Branch office's router + switch
  saves as 2 devices, 1 segment, 1 host group (10 users) and no port, the bare selection when the
  option is unchecked; OSPF ticked lists each router off `router-ospf`'s image and switches them in
  the wiring's undo step, or says no profile names one; routers are `router-1..3`; a drop's
  segment is `file-server-lan`, then `-2`; the role list scrolls to File server; the "add at least
  one segment" notice is the neutral `notice info`; a brand-new untitled design has no note (its
  state is on the pill); the "Not carried" box says "segment-4 isn't on any router: nothing outside
  it can reach it" on hover and a click selects the segment.
- **Automated, live check of 2026-11-20 (*`canvas.livecheck1120.test.tsx`*):** a File server
  dropped on a transits-only design (and router -> pane, a host on a router, every built-in
  template) gets a LAN outside `10.254.0.0/16`, a design with LANs keeps its prefix; the wiring
  dialog on an all-linked triangle lists "already linked: <transit>" per pair, creates nothing and
  sets `ospf_area` on the 3 transits in one undo step, with the `fabric:` region, a `routing:` block on
  each router and `ospf_area` on their other legs (`canvas.ospf.test.ts`); a transit's OSPF area field writes and
  clears `ospf_area`; the "Not carried" box sits just above its segment wherever it is dragged
  (beside the first of several) and, clicked, lists its segments in the Selection panel; in the
  free 3-router triangle no edge crosses a name label; Ctrl+Enter on the document right after the
  page mounts runs a validate. Follow-ups: a File server dropped where router1-1 stands moves
  clear with its LAN (shape kept), one dropped in clear space stays put; in a spread triangle no
  transit's pill has another edge under it; with no positions a triangle opens as a
  zig-zag (pills clear, names uncrossed), a router with a position stays put, and each router's
  LAN and hosts come along with no two groups overlapping.
- **Automated, rendering fixes (2026-11-20, *`canvas.render-fixes.test.tsx`*):** a transit's
  pill (name · CIDR) shows at every Labels setting; under the Provenance overlay a transit is not
  dashed and an unconfirmed one wears "?" on its pill; a host label is cut to its column (icon +
  gap) and shown whole on hover or selection.
- **Acceptance (eyes):** 3 routers on an empty canvas can be wired as a triangle in 3 drags and
  pass Check once each has a role and an image.
- **Automated, edge routing (2026-11-20, *`canvas.orthogonal.test.ts`*):** two legs of one
  router get distinct lane y's and exit x's; the hosts and role bands of one switch (real or
  implied) share a lane, one per segment; a seglink's pill sits on the child's vertical drop; a bridge / fold edge
  lanes by its source.
- **Live (eyes), tier-cast:** gw's four legs render as four separate paths; no two legs share a
  horizontal or a vertical; each segment label sits on its own leg.
- **Live (eyes):** the largest cast twin in the catalog renders and pans at
  interactive rate; the element budgets below are measured, not assumed.

### Segments drawn as switches (2026-11-11, topology-layers §9 D15)

A UI-only change: the model, schema, validator, engine and deploy mapping are
untouched; a segment stays the L2 primitive a host's `net` names. The drawing
is one uniform tree, router → switch (real | implied) → hosts (Rendering rules
1–9 below).

**Drop rules** (an Add-panel card dragged, clicked or quick-added -- see
`docs/design/canvas-add-panel.md` §3/§4.1 for what each card writes;
`Canvas.tsx` `placeTarget` / `placeOnDevice`, `edit/switches.ts`, `add/drop.ts`):

- on an **implied switch**: the host joins that segment (a peer of its hosts);
- on a **real switch** of one segment: that segment; of several: the native
  VLAN of its uplink trunk (one to a router first), else its most-populated
  segment (`switchSegment`), and the drop popover asks which (a Segment
  picker, that one preselected; 2026-11-21); the host's inspector then offers the **VLAN
  picker** (`hostSwitch`, a `moveTo` re-addressed in the chosen segment);
  a switch that carries nothing refuses, with the reason. **Which node a drop is on
  (2026-11-21, B2):** the node the browser has under the pointer, else the geometry -- of the
  boxes under the point the one whose centre is nearest (a router's box reaching over a switch
  beside it had taken drops aimed at the switch); a card CLICKED while a switch, host or router is
  selected lands on it as a drop would (it had gone to the view's centre: "on a new segment under
  agg-1"); a host dropped on joins that host's segment;
- on a **router**: a new segment, the next free /24 in the router's site
  (`newSegmentOnRouter`, `edit/allocate.ts`), `zone_type: vlan`, the router's
  leg on it and the host on it -- one command, one undo step; it draws under
  a new implied switch;
- a router lands on the pane (it joins segments by legs), or with the segment
  it was dropped on as its first leg; a switch on a segment makes that
  segment's implied switch real (Insert switch), on the pane it gets a new
  segment of its own; a host on the empty pane gets a new segment of its own;
- a host dragged onto another segment's switch moves there; a tap chip
  dragged onto a real switch becomes a segment tap on its segment.

**Insert switch** (an implied switch's segment panel, or its context menu;
`insertSwitch`): a `kind: switch` node `sw-<segment>`, imageless, `role:
l2-switch`, `source: authored`; a trunk from the router with a leg on the
segment to it (`native` and only VLAN the segment, free ports at both ends);
an access link from it to each single-instance host whose first leg is the
segment. A `count > 1` group cannot be named by a link (§5; the expander
refuses it), so it stays on its `net:` and draws under the new switch, which
now carries its segment; the panel says so. The implied switch is gone. One
command through the stack (Undo restores the text byte for byte), validated
through `POST /api/validate` like any edit. Refused for a segment a switch
already carries, and for one with no router leg and no single host.

**Inspector.** An implied switch's panel is the segment's, with the note that
it is implied and the Insert switch button; a carried segment's panel names
its switch. A switch's panel lists the segments it carries under *Segments
(VLANs)*, each a click to the segment's panel (a carried segment has no node
of its own to click).

- [x] Implied switch for a switch-less segment (canvas-test, datacenter, the
      tree fixtures), no `segment` node type anywhere, hosts as nodes of their
      own under real switches (switch-test, corp-shaped) — `canvas.tree.test.tsx`,
      `canvas.orthogonal.test.ts`.
- [x] A `/30` stays a router–router line — `canvas.orthogonal.test.ts` (routers).
- [x] Boundary tap: one chip on the router; segment tap on its switch; a tap
      dropped on a real switch — `canvas.inspector.test.tsx`, `canvas.tapdrag.test.tsx`,
      `canvas.tree.test.tsx` (`boundaryRouter`).
- [x] Each drop rule, the VLAN picker, Insert switch through the command stack
      (Undo / Redo byte-equal) into a config the canvas's checks accept —
      `canvas.switches.test.ts`, `canvas.switches.page.test.tsx`. The real
      engine validator (`POST /api/validate`, :8080, 2026-11-11) returned PASS,
      0 errors, 0 warnings on canvas-test after Insert switch on `servers`, on
      `office`, and after a host dropped on `gw`.
- [x] Pins from epoch 6 are not applied — `canvas.place.test.tsx`,
      `canvas.tree.test.tsx` (epoch 7 pins).
- [x] No edge crosses a node and every structural edge is routed, folded and
      fully open, on canvas-test, datacenter, switch-test, corp-enterprise,
      corp-twin (also with 10.180 and every host fold open) and
      `pit-395a61f04e-1780405200` — `canvas.orthogonal.test.ts`.
- [x] Eyes (headless shots, 2026-11-11): no segment boxes on canvas-test,
      switch-test, datacenter, corp-twin (folded and 10.180 open), the pit
      twin and corp-tree; folded widths against the pill plane: canvas-test
      580 → 408, switch-test 580 → 408, datacenter 1562 → 1158, corp-twin
      2100 → 1740, pit 1332 → 972 (narrower everywhere; one rank taller, the
      hosts' own). corp-twin with 10.180 open is 2451 → 2540 (+3.6 %).
- [x] switch-test draws gw → (access-sw, its tap chip → the ×2 workstations)
      and (implied `servers` → file-server): the down link is gone, the tap a
      `segment` tap on `office` (a `port` tap on the imageless access-sw would
      resolve to no tap point); the engine validator PASSes the bundle.
- [x] SPAN on a native switch (`docs/design/native-switches.md` §6, 2026-11-12):
      a `span` binding reads and writes as a splice (`edit/tap.ts`
      `addSpanBinding` / `setSpanSources`), its chip rides the switch, and a
      switch's panel (and the span tap's own) lists the switch's link ports
      with a direction (off / rx / tx / both) and, on a trunk, the VLANs to
      narrow to; an automatic `<host>.<leg>` port is added by name. switch-test's
      tap is now `span` on access-sw SFP1 — `canvas.span.test.ts`.
- [x] The bridge-VM conversion offer (`native-switches.md` §12 S5, D11,
      2026-11-12): a bridge VM's panel (a `kind: host`, `role: l2-switch` node
      with an image) offers "Convert the fabric (N bridge VMs)". It asks the
      engine (`POST /api/fabric-conversion`) and applies the answer as one
      edit (`edit/fabric.ts` `applyFabricPlan`), so one undo restores every
      bridge VM; a converted switch's panel lists the engine's notes and the
      native-switch rule problems; a refusal shows in place and changes
      nothing. The whole fabric converts, never one bridge (its neighbours
      would trunk to the remaining bridge VMs, NSW-060) — `canvas.fabric.test.tsx`
      (corp-twin's plan applied to its files; the offer on a three-node twin).

### The device tree checklist (topology-layers, tracks 5a–5d, 2026-11-07)

Each line names where it is proven: a Vitest file, or the eye check's shot in
the session scratchpad (`t5-*`, `t5b-*`, `t5c-*`, `t5d-*`, `t6-*`).

- [x] `kind: switch`, `links[]`, `members[]`, `source` read from the twin config
      and carried through the document pipeline — `canvas.tree.test.tsx`.
- [x] The tree: routers at rank 0, switches by depth, each pill under its deepest
      carrier, hosts on the pill, the `L2` / `L3` / `FW` badge — `canvas.tree.test.tsx`;
      switch-test, corp-tree (`t5-*.png`).
- [x] Links drawn between devices, dashed when down / blocked / unconfirmed,
      clickable to the link row — `canvas.tree.test.tsx`; `t5-switch-test.png`.
- [x] One hue per router down its branch; folds per carrier on the Fan-out;
      the 120-box budget — `canvas.tree.test.tsx`; datacenter, corp-twin (`t6-*.png`).
- [x] The provenance overlay (`O`): dots off, badges and borders on — `canvas.tree.test.tsx`.
- [x] Plane epoch 6: absolute pins; a pill drags free — `canvas.tree.test.tsx`.
- [x] The inspector by tier: Identity & placement / Traffic / Taps / Members /
      Provenance — `canvas.inspector.test.tsx`; `t5b-switch-node.png`.
- [x] The link panel edits ports, mode, native, VLANs, state — `canvas.inspector.test.tsx`.
- [x] Taps as chips on pills and devices; the tap panel; Add / Remove on a segment;
      a plan created on a twin without one; a segment tap moved by drag —
      `canvas.inspector.test.tsx`; `t5b-switch-tap.png`.
- [x] Confirm / mark unconfirmed / assert through the seam as `confirm` / `doubt` /
      `device_kind` / `link` / `tap` records keyed by the cast roster; blocked with the
      reason otherwise — `canvas.inspector.test.tsx`.
- [x] The Checks tab's Provenance summary and its canvas filter —
      `canvas.inspector.test.tsx`; `t5b-corp-tree-checks.png`.
- [x] Members: the `×N·` dot, chips on double-click, the member panel, Detach, Move,
      chip drag between groups, the split form, merge — `canvas.members.test.tsx`;
      `t5c-members.png`.
- [x] Subtree select (Alt-click, menu), its count, Ctrl+D parked copy with `-2` names
      and the next free `/24`, Duplicate onto a device, attach device-device and
      device-host, a parked device dropped on a device — `canvas.subtree.test.tsx`;
      `t5d-*.png`.
- [x] The engine side: IR 4, the seven rules, the planner skipping an imageless
      switch, A2's three kinds, the seam v2 — `engine/tests/test_topology_layers.py`,
      `discovery/tests/test_synth_topology_layers.py`; the dev45 deploy of switch-test.
- [x] Built 2026-11-08 (rules 11 and 12 above): multi-select member rows, the split
      recorded as an assertion, the chips' zoom threshold — `canvas.members.test.tsx`,
      `canvas.inspector.test.tsx`; the floating copy, drop on the canvas, re-allocation
      under another site, the marquee as a subtree — `canvas.subtree.test.tsx`, eye on
      corp-tree (`E1-*.png`, nothing saved).
- [ ] Not built: the copy's pills carried along with its pinned root; the planner's L2
      port table for an imaged switch is the expander's and not drawn.

### Review round 3 checklist (2026-11-07, `docs/design/canvas-review-2026-11-05.md` R3-1..R3-10)

Shots in the session scratchpad (`A-*`, `B-*`, `C-*`).

Track A — provenance and validation:

- [x] R3-1: the cast writes `source` + `confidence` + `vantage` on every segment, node
      group and tap binding (the gateway placeholder: `unconfirmed` + `vantage`); operator
      taps re-applied after the cast are `asserted` — `discovery/tests/test_synth_compiler.py`.
      A missing `source` reads `discovered` on a twin cast from an imprint and `authored`
      on a hand-authored one; the overlay toggle (rail and `O`) exists only on a cast twin —
      `canvas.round3.test.tsx`, `canvas.tree.test.tsx`. Eye: corp-apcn-reader-20261028 (cast
      2026-10-28, before the cast wrote `source`) reads discovered 135 / authored 0 with the
      overlay on (`A-apcn.png`); switch-test has no overlay button.
- [x] R3-3: a pass with warnings reads `valid` — `canvas.round3.test.tsx`. The IPv6 /64 on
      corp-apcn-reader-20261028 is the canvas's own CV-012 error (the engine's validator
      takes IPv6); the Checks tab now counts it apart from the API line and labels it
      `error`, and its message says the cast drops IPv6 segments (it has since the twin was
      cast) — that twin still reads `invalid` until the segment is removed or it is re-cast.
- [x] R3-7: a switch is a `switch` node (`.react-flow__node-switch`) — `canvas.round3.test.tsx`;
      one on switch-test's DOM.
- [x] R3-9: the blocked banner clears on the next change (an edit, Undo, Redo); the
      working-copy poll's failure is its own line, cleared by the next good poll; the
      "N local entities in no segment" count is a Notes line, not a box —
      `canvas.round3.test.tsx`; Evidence on corp-apcn-reader-20261028 shows 111 in Notes
      and no box (`A-evidence-notes.png`).

Track B — the hierarchical device tree (brief "Canvas rendering"):

- [x] Ranks: edge routers (an uplink, else the router with most segments) → other routers
      by hops → switches by hops (a router-less component rooted at its most-linked switch)
      → pills → hosts. With switches, a segment is a label (on its trunk and on its host
      leaf) and a router whose branch reaches a pill by a trunk draws no leg of its own to it;
      with none, router → pills → hosts. A segment only routers are on (`fab-link`) is a
      router-to-router link labelled with it — `canvas.tree.test.tsx`,
      `canvas.orthogonal.test.ts`; datacenter shows `fab-r1 —fab-link— fab-r2` (`B1-datacenter.png`).
- [x] R3-4: orthogonal edges routed through the gutters between ranks (`canvas/orthogonal.ts`:
      down from the source, horizontal only in a gutter, one lane per segment (2026-11-20; was
      one per parent), down a long edge's reserved dagre column, into the target from above); a dragged end draws a
      smoothstep until Re-layout. The geometry test runs `placeTree` over canvas-test,
      datacenter, switch-test, corp-enterprise and corp-twin, folded and fully open, and
      asserts every structural edge is routed, axis-aligned and crosses no box —
      `canvas.orthogonal.test.ts`. Eye: switch-test's gw→office no longer crosses the trunk;
      corp-enterprise's fan is orthogonal (`B2-*.png`).
- [x] R3-5: a hue per router only with two or more routers; a one-router twin is neutral
      (`HUE_NEUTRAL`) — `canvas.orthogonal.test.ts`; canvas-test, switch-test, corp-enterprise,
      corp-twin neutral, datacenter three hues.
- [x] Folding, folded by default: per carrier, segments of one site (two-octet prefix) fold
      into one site pill (`10.20 · 11 segments`), the carrier shows `fan` items and `+N more`,
      an opened fold leaves a `fold` tile to close it; a pill shows eight host icons and `+N`;
      `×N` folds a group; a click opens in place and the tree re-ranks (the session's settled
      positions are dropped on a fold change, kept on a document edit) — `canvas.test.tsx`,
      `canvas.orthogonal.test.ts`, `canvas.round3.test.tsx`; corp-twin and
      corp-apcn-reader-20261028 open folded.
- [x] Open site as a parent (2026-11-29): the header centred over its row on the rail's tier;
      its legs on one bus; the open subtree's columns clear of its siblings' (a switch and its
      hosts, a router's branch), every host under its own switch; the group frame behind the
      members; the refit fits the whole drawing when it no longer fits the view; closed
      placements unchanged (every catalog twin folded, fan 1000 and carrier-open compared
      position for position) — `canvas.openfold.test.ts` over new-corp-v3 (fixture copy),
      `canvas.orthogonal.test.ts` (corp-twin with 10.180 open: routed, uncrossed). Eye:
      new-corp-v3 opened on a scratch dev server, the 10.78 frame between gw's rail siblings.
- [x] R3-8: a double-click anywhere on a `×N` icon opens and closes its member chips (each
      selectable, draggable onto another group: track 5c) — `canvas.members.test.tsx`.
- [x] Positions: side-car pins override dagre; Re-layout (beside Save layout) drops them as
      one unsaved change — `canvas.round3.test.tsx`.
- [x] Archived the bus plane's geometry (`archive/ui-bus-plane/`: `wiring.ts`, `route.ts`,
      `layout/plane.ts`, `layout/viewport.ts`). `layout/level0.ts` / `level1.ts` stay: the tree
      reads what they decide is drawn and discards their positions.
- [x] R3-6, measured on the :8080 build (headless chromium, 1622×980): first paint was
      ~7 s on every twin (datacenter 6.5 s, corp-twin 7.1 s) because the page's load listed
      and read EVERY twin-config for the palette before drawing; the palette now loads after
      the drawing — corp-twin 3.0 s, pit-395a61f04e-1780405200 2.0 s. Pan holds 61 fps (worst
      frame 17 ms) folded; corp-twin with every fold open (168 nodes) re-renders in ~250 ms
      and each zoom step settles in ~300 ms. The 30 s freeze did not reproduce: the per-render
      A* wiring of the bus plane (`route.ts`, now archived) was already disabled at 5a.

Track C — duplicate subtree and console polish:

- [x] R3-2: a switch no router reaches (a parked duplicate, a switch just placed — `edit/subtree.ts`
      `parkedDevices`; a down link carries nothing) wears a `not attached` badge and is a Check
      finding (`CV-PARK`, from 2026-11-20; it used to hold every edit and exit HERE).
      The copy is one undo step; taps never copy; a parked copy keeps what its original's
      uplink carried as its own ports, so the attach tool trunks exactly those. A new box that
      would land on a settled one moves right into free space — `canvas.subtree.test.tsx`,
      `canvas.orthogonal.test.ts`. Eye, switch-test (deployed): Duplicate on access-sw parks
      `access-sw-2` with its `office-2` beside the original, the bar says "held here", Apply is
      disabled with the reason, NO write reaches the working copy; Undo removes it (`C-dup2.png`).
- [x] Twins list: twin (name over id), origin (`authored` / `cast from <imprint>` linked),
      per-tier deploy state (the canvas pill's words), hosts, segments, last changed (the API's
      new `modified_at`: the newest config-file mtime, the layout side-car excluded), Canvas ·
      Deploy · Delete…; no Apply sentence, no "As of: unknown", no "Confidence: none"; Delete
      lives on the detail pages — `imprints.page.test.tsx`, `engine/tests/test_api.py`; `C-twins.png`.
- [x] Imprint page: "Cast into a twin" a primary button at the top; assertions as a list with
      their note and origin; the JSON under Advanced — `imprints.page.test.tsx`; `C-imprint.png`.
- [x] Discovery run form: vantage, window, subbuckets defaulted from the source (its defaults,
      else its last probe) under Advanced; the run starts without opening it —
      `run.flow.test.tsx`; `C-source.png`.
- [x] One name+id presentation (`EntityName`), one date style (`When`: `YYYY-MM-DD HH:mm`
      local, UTC in the title), rows and buttons for navigation (`LinkRow`, `.linkbutton`).
      Census bounds on the source probe and the run window keep their seconds-precise UTC.

## Routers

A router joins segments rather than living on one (user, 2026-11-05), so it
places without a segment: the Add panel's **Router / firewall** card (image:
the `router` image profile, `catalog/image-profiles.yaml`) lands on the pane
with a click or a drop, or with a selected or dropped-on segment as its first
leg; an *edge* one is also uplinked to the internet segment
(`docs/design/canvas-add-panel.md` §4, §6). Its legs are the attach gesture or the node
panel's *Attach to segment*. An unattached router is a **warning** (CV-024,
`validate.ts`), not an error: a router is placed first and attached after,
and a Check of a design mid-way should not fail for it.

## Shell and chrome

Decided 2026-11-05 after measuring the live canvas against GNS3's web UI
(`docs/design/ui-shell-and-auth.md` has the measurements). The canvas is the
page, not a card in one:

- **Frame.** `/canvas/:id` opts out of `.main`'s 1100 px column. The React
  Flow container is fixed to the viewport under the top bar; no subbar, no
  page heading, no card border or padding; the dot grid runs edge to edge;
  `fitView` on load. **Built 2026-11-05**: `AppFrame` renders a canvas
  route into `main.canvas-main` (the frame is exactly the window) and the
  page is `position: absolute; inset: 0`; a saved viewport is restored,
  otherwise `fitView`.
- **Top bar.** One bar carries the twin name, the origin pill (cast /
  authored), the state pill (read-only / dirty) and the exits (Save layout,
  Discard; in edit mode Apply / Reset / Persist / Save-As). Nothing
  twin-specific sits below it. **Built 2026-11-05**: `CanvasPage` renders
  them into the bar's middle through `areas/shell/topbar.tsx`
  (`TopbarPortal`); the title is the twin id, linking its summary page.
  Load / save errors and notes float as a strip over the drawing's top edge
  (`.cv-strip`). The plane meets a window's shape: a site's tile columns are
  the engine's count at most and otherwise chosen so the one row of sites
  comes nearest `PLANE_ASPECT_TARGET` 1.8 (`placement.ts` `chooseSiteCols`;
  the chip-sized tiles are twice the engine's width, and at three across a
  five-site cast was 4.5 : 1 with a fitView in the middle third of the
  window). Plane epoch 2: pins saved before 2026-11-05 are read but not
  applied, and the page says so. The bar is one row at 1622 px on a cast twin's long id
  (measured headless): one pill carries origin and mode, Undo / Redo are
  glyph buttons, Save-as is an 8 em field, the title ellipsizes past 240 px;
  below about 1500 px the exits wrap to a second row and the drawing
  shrinks by it. **2026-11-06 (canvas review):** the state pill reads every
  tier (`te completed · tfc failed · tap completed`, red when one failed,
  with a "Re-apply <tier> from baseline" exit); the document's word is
  *applied · unpersisted* or *unapplied changes*; an Apply or Reset in
  flight shows its tier and elapsed time with a Cancel; the exits are
  grouped history | working copy | save-as behind separators, and the
  layout group (unsaved moves, Save layout, Discard) floats at the canvas's
  bottom edge (`layoutBar`), so the bar stays one row with "layout: 1
  unsaved change" showing. A note on the strip fades after 8 s; an error
  stays until dismissed.
- **Positions.** The view fits ONCE, when the first nodes are measured (or
  the session's viewport is restored), never on an edit; F / Zoom to fit is
  the explicit way, and it frames EVERY node the layout holds -- absolute positions and declared
  sizes, hidden ones left out (`placement.ts` `allNodesBounds`; round 3 item 3b: React Flow's own
  fitView counts only measured nodes). **Hosts added to a selected switch (round 3 item 3a):** a card
  clicked with a switch, segment or host selected stands in the row under that switch, centred on
  it, like a template's layout (`placeDropped` with no drop point), and falls back to the view's
  centre when the switch has no known spot -- it had landed at the origin, off screen. In the design view a site's or segment's computed
  position settles for the session (`CanvasPage` `settled`): a mutation
  packs only what has no position yet, so adding a node never shuffles its
  neighbours. A box without a pin never lands under a pinned one: it takes
  the nearest free spot (`placement.ts` `freeSlot`) and the site grows to
  hold it. **Round 2 (2026-11-06):** a site's box is the union of its packed
  box and every child's box with its padding, so a segment dragged out in
  any direction takes the site's edge with it rather than leaving a hole.
  Legs draw above the boxes they cross (`EDGE_Z` 3, over site 0 / segment 1
  / chip 2) but take NO pointer events (`LEG_CLASS` in `canvas.css`): a drag
  or a click on a box under a leg reaches the box. A leg is a straight line
  from the border of the node it leaves towards the centre of its segment,
  clipped at both borders (`canvas/legs.ts` `clipLine`; a router's box is its
  34 px icon, not its span), so it points at its target from whichever side
  the segment was dragged to; overlapping boxes get the centre-to-centre
  line. The pane finds the leg under the pointer (`Canvas.tsx` `legAt`,
  nearest within 8 screen px, only over the pane or a site's background: a
  chip, segment or router wins): hover shows its label, click selects it,
  right-click opens its menu. The command stack is stored per document
  (`axr-canvas-undo:<deploy id>` or `twin:<id>`) and restored only when it
  still fits the text loaded (`stackFits`: the last command's after-text,
  or the next redo's before-text, is what the server holds).
- **Left rail.** A floating vertical icon rail (`<Panel position="top-left">`,
  ~40 px, translucent): select, pan, zoom in/out, fit, lock-all, light-up,
  find; tooltip with name and shortcut on hover. Edit mode adds **+**, which
  opens the Add panel (`add/AddPanel.tsx`) as a popover, never a permanent sidebar; the
  `220px 1fr 320px` grid in `canvas.css` goes. **Built 2026-11-05**
  (`chrome.tsx`, `icons.tsx`): the rail's view tools (V/H select or pan —
  select drags a marquee, pan drags the plane; +/−/F zoom; L lock; T
  light-up; / find) and, in edit mode, the "Edit tools" group (+ palette,
  attach, snap, grid, align H/V, annotate). Find, traffic, the palette and
  the annotation tools are popovers beside the rail, one open at a time,
  Esc closes. React Flow's `<Controls>` is gone; the mini-map sits
  bottom-right in the rail's treatment.
- **Right inspector.** `SidePanel.tsx` becomes one floating, collapsible,
  tabbed card (~280 px):
  *Selection* (the clicked node's address, role, image, persona, evidence —
  where C3's property editing lives), *Hosts* (filterable list, click to
  centre), *Notes*. Collapsed to a tab strip until a node is clicked. The
  run-time warnings become a dismissible status strip. **Built 2026-11-05**:
  `Inspector` in `chrome.tsx`, 300 px, `top-right`; a node click opens
  *Selection* (in read-only mode the graph's facts for the host, router or
  segment; in edit mode `SidePanel.tsx`'s panels). A fourth tab, *Checks*,
  holds what the old panel also carried — the last Check and, on a
  deployed twin, the pending changes — and wears the Check's word
  (`unchecked` / `valid` / `invalid (N)` / `changed since check`) as its badge so the gate reads at a
  glance. The reason a command refused a request is on the canvas's message strip. The placement warnings (segments
  behind "+N more", pairs not drawn) are the dismissible strip bottom-left;
  the page's notes (authored twin, cast omissions, layout on another plane,
  annotation count) are the *Notes* tab. The inspector's width is per tab
  (300 px; Checks 460 px, whose rule ids, locations and change paths wrap
  into noise narrower) until the operator drags its left edge; a double-click
  on the edge restores the tab's width; clamped to 240 px … 60 % of the window.
- **Level of detail.** Switched on `useViewport().zoom`. Below ~0.6 a segment
  is a tile with CIDR, host count and up to ~6 role glyphs, and edge byte
  labels are hidden; above it the tile expands to host chips (icon + short
  name; address and role on hover; detail in the inspector). Routers and the
  gateway are icon nodes. **Built 2026-11-05** (`model/detail.ts`, user
  decision: 0.6 with a rail toggle): expand at zoom ≥ 0.6, collapse below
  0.5, hold between (hysteresis); the rail's **Node detail** button (D)
  cycles auto → full → compact. Compact: the chips and rungs are React Flow
  `hidden` nodes (state keeps them, so a selection survives a zoom), the
  tile's header grows and a glyph row (`segment-glyphs`, up to six role
  glyphs by count, a `+N` fold, a ghost glyph) sits beneath it, arc labels
  are off, routers and the chrome drop their sub-line. Full: a chip is the
  role glyph inside the evidence ring plus the short name (`shortName`: a
  `hostname:` key's first label, an `address:` key's `.c.d`, a design node's
  group name); the address and role ride as `data-address` / `data-role` and
  on the hover card. A tile keeps its layout size at both levels, so no pin
  moves (the chip and tile constants are in the plane stamp: changing them
  drops every saved layout, so sizes are tuned inside the boxes). A compact
  tile's header text keeps a constant screen size through `--inv` (1/zoom,
  capped at 2.5, written to the shell on every viewport change without a
  render); the CIDR gives way first; the glyph row (54 × 32 canvas px per
  glyph) shows as many as the tile holds under the header
  (`glyphCapacity`), the rest fold into `+N`. A full chip's label is 15 px
  canvas (9 px on screen at 0.6). Role glyphs are `RoleIcon` in
  `icons.tsx`, keyed by the badge label.
  A router keeps its `DEVICE_W × DEVICE_H` slot (the band's spacing and the
  saved pins depend on it); the icon sits on the slot's bottom edge, where the
  legs' source handle is, with the name and leg count above it. The Internet
  pill and the WAN edge keep their slots (widened to 300 / 360 px; they are
  centred over the content and pin nothing): the icon box is the slot's
  full-height centre, so the trunk's handles touch it, and a short label
  hangs to its right (`Gateway gw01` / `Egress (inferred)`, `12 crossing ·
  1.2 GB`, `41 non-local`), ellipsized at the slot's edge with the full
  wording in the node's title.
- **Surface.** One accent for selection, one for lit traffic; UI text
  12–13 px; mini-map styled like the rail. **Started 2026-11-05**: the
  armed state and selection share `--accent`, routers lose the ink border,
  no in-chip text under 11 px, every floating box shares one translucent
  treatment (`--float-bg`, `--float-shadow`); the tiles' own sizes wait for
  the level-of-detail step.
- **Basics now, not Phase 2.** Marquee select, Delete, Esc, double-click a
  segment to zoom to it, right-click menus. Undo/redo waits for the command
  stack. **Built 2026-11-05**: the marquee came with the rail's select tool;
  Delete / Backspace removes the selection (nodes, segments, a leg; an
  annotation even in view mode; never from inside a field, never while the
  deploy locks the canvas); double-click a segment or a site fits the view to
  it (`maxZoom` 1.5, so the tile expands past the detail threshold; the shell
  records `data-zoom-target`); right-click on the empty pane opens a menu
  (Zoom to fit, Lock/Unlock all, Find a node, and in edit mode Add a segment
  and Annotate here at the pointer). Node, leg and segment menus as before.

Order: frame + surface, then rail + inspector, then level of detail (mockups
first) — all three built 2026-11-05, the basics the same evening.

### Rendering rules

Decided 2026-11-07 (user, `docs/design/topology-layers.md` §7) and **built
as track 5a the same day**; the bus plane of track 4 (2026-11-06) is gone
from the code and lives in git (`42c00de`). The canvas is the **device
tree**: a layered layout (`@dagrejs/dagre`, `canvas/tree.ts`) under the
device that carries each segment, read top to bottom. **2026-11-11 (user,
topology-layers §9 D15):** a segment is no longer a box ("pill"); it is drawn
as the switch that carries it, real or implied. Rules 1, 2, 4, 5, 6, 8 and 9
below are the current ones.

**The model.** A segment is the L2 primitive (one vnet). A host is on the
segments its `net` / `nets[]` name. A router has one leg per segment it
serves. A `kind: switch` is a device wired by `links[]` (trunk or access,
`native`, `vlans[]`, `state`); a switch carries the segments its links and
its own L2 ports name. Every segment, node and link carries `source`
(`discovered` / `asserted` / `authored` / `unconfirmed`) and a discovered
one its `confidence`.

1. **Ranks: router → switch (real | implied) → hosts.** The Internet (drawn
   only on evidence of non-local peers or a configured uplink) over the
   gateway routers; routers at rank 0; switches by depth along their up links
   from a router (`treeDepths`); every host a node of its own one rank under
   its switch. A segment is drawn as a switch, never a box:
   (a) a **real carrier** -- the deepest `kind: switch` whose up access or
   trunk link, or own L2 port, carries it (`carriersOf`) -- stands for it: the
   segment's hosts hang directly off that switch, the segment shows as the
   VLAN label on their access edges, on hover and in the inspector, and
   `anchorByName[segment]` is the switch's node id;
   (b) no switch carries it: an **implied switch**, node id `vsw:<segment>`
   (`ID.segment`), type `impliedSwitch`, data the segment's
   (`kind: "segment"`, `implied: true`), under the router with a leg on it.
   It is presentation only and never written to the twin config;
   (c) only routers are on it (a `/30`, `fab-link`, a transit): one
   router-to-router `seglink`, drawn as a transit (rule 5);
   (d) a multi-homed host is a child of its first segment's switch and
   draws between it and the switch of each further segment (a `stub` from
   that switch, which also ranks above it).
   Each host's home segment is its first leg's NAME (`TreeStructure.homes`),
   so two segments on one CIDR (§9 D3) never share a host. No switches
   (canvas-test, datacenter) is the same tree: router → implied switches →
   hosts. There is no site tint.
2. **Icons only.** Router, switch (`DeviceNode`: the switch glyph with the
   `L2` / `L3` / `FW` badge), **implied switch** (`ImpliedSwitchNode`: the
   switch glyph with a dashed outline, an `implied` mark at its left and the
   host count at its corner; the segment's name above, its CIDR under the
   name when labels are on), host (the role glyph in the evidence ring, the
   `×N` badge inside it), the `+N more` fold, a switch's `+N` host fold, and
   the provenance mark. Routers and switches keep a short name above the
   icon; the rail's **Labels** toggle captions host icons (all / selected /
   none). Compact detail keeps the host icons (they are the leaves) and
   drops their captions.
3. **Hover** is the facts: a host's name, address, role, segments,
   provenance; a device's kind, image, ports, segments, provenance; an
   implied switch's segment name, CIDR, zone type, hosts, routers and
   provenance; a link's port pair, mode, VLANs and state while selected.
4. **One hue per router** (`canvas/hues.ts`, eight then grey) on its ring,
   on every device its links reach (`hueOfDevice`), on the links, the
   implied switches and the access edges below it. On a real switch of two
   or more segments each segment's access edges wear their own hue
   (`hueOf(k)` by the segment's place on that switch).
5. **Edges.** A `links[]` entry is a `link` edge between two devices (or
   from a device to a host), orthogonal, in the branch's hue, dashed when
   `down`, `blocked` or `unconfirmed`, clickable (the inspector's link row).
   A host's **access edge** is a `leg` from its switch (real or implied),
   id `leg:<host>><segment>` (an attachment: click and Delete detach it);
   on a real switch the first access edge of each segment keeps its VLAN
   label on (`data.vlan`); a host an up link already wires to the switch
   draws only that link. A router's legs are the config's `nets[]`: one
   `leg` edge per implied switch it serves (to a carrier outside its own
   branch, to that switch; none to a segment its own link reaches); a leg to
   a folded segment goes to the fold, once. Observed flows stay evidence:
   arcs under Light-up or for the selection.
   **Routing (2026-11-20).** Every structural edge is orthogonal
   (`canvas/orthogonal.ts`): down from its source, horizontal only in the
   gutter between two ranks, into its target from above; no edge crosses a
   box. Each lane has its own y in a gutter, and the lane is the **segment**
   (`laneOf`, `seg:<name>`) for every edge of one segment -- a router's leg, a
   seglink, a switch's access edge to a host or to a role band -- so a
   router's legs are separate lines and a switch's hosts and role bands on
   one segment share one (a switch of several segments: one line per
   segment). An edge of no single segment (a bridge's `via`, a fold, a host
   fold, a link, a stub) lanes by its source. Every edge leaving an **open
   site's header** lanes by the header (2026-11-29): one stem down from it,
   one bus, a drop into each switch of its row and the dashed one into its
   `Show N more`, the shape a switch's host fan has. A **router's edges leave spread across the lower arc of its ring**,
   left to right in their targets' order (`ROUTER_EXIT_STEP`, inside the
   ring), so no two legs share a vertical; one source's lanes nest (the
   farthest-going on top) so a fan never crosses itself. A **transit** (a
   seglink) is drawn solid at twice an access leg's weight (3.5 vs 1.75), in
   the parent router's hue, with its segment as a pill (`name · CIDR`) on its
   own drop into the child router; a router leg's hover label sits on its drop
   too. Dashed stays reserved for weak / unconfirmed / presentation-only
   edges.
6. **Folding, per switch.** A switch (real or implied) shows at most
   `TREE_HOST_BUDGET` (8) host icons and a `+N` host fold last on its row
   (`hostfold:<switch node id>`, expand key `hosts:<switch node id>`); its
   role bands and the `×N` badges are per switch too. Each host row is one
   block centred under its switch, packed left to right in its rank clear of
   every other box and of the columns dagre reserved for longer edges
   (`packHostRows`). The implied switches of one site (two-octet prefix)
   under a carrier fold into a site fold, and **every site fold is always on
   the carrier's rail**. Real switches are devices ranked by their links and
   are not folded. The **Fan-out** (the rail's button; 2 / 4 / 8 / all,
   default 4) budgets the loose (site-less) implied switches: past it a
   dashed `+N more`
   (`overflow:carrier:<device>`) holds only the loose segments beyond it; a
   click expands that carrier in place (`expanded` carries
   `carrier:<device>`) and its tile reads `fold N back`, the same N. An open
   site shows Fan-out of its segments on its own row under the rail, then
   its own `+N more` (`overflow:more:site:<c>|<p>`, drawn `Show N more`),
   which opens the next page (`site:<c>|<p>#2`, `#3`, ...); closing the site
   closes its pages. **An open site is an ordinary parent** (2026-11-29,
   `openFoldColumns`): its header (`overflow:open:site:<c>|<p>`) stays on the
   rail's tier, centred over its row; every item of a rail that holds an open
   site is a column as wide as its whole subtree (a switch with its host row
   centred under it; the open site with its row of such columns), the columns
   laid in rail order and centred under the carrier, and every other box at or
   below the carrier moves aside (left or right, as one piece per side) to
   clear them -- a host is never moved out from under its switch. The header
   keeps its closed words and counts (`10.78 · 12 segments`, `46 hosts`) with
   a `▾`, and the whole header closes it; a faint rounded frame
   (`foldframe:<key>`, 1 px, behind every box and line, no pointer events)
   holds its row and their hosts, the header a tab on its top edge. A rail
   with no open site keeps dagre's columns in rail order (`orderRows`), so a
   closed drawing and saved pins are as before. After a fold opens or closes,
   when the whole drawing no longer fits the view the view animates to fit
   all of it, padded; when that needs less than 50 % zoom it frames the
   router plus the row that changed instead (never below 50 %, a row too wide
   framed from its left edge); when the drawing still fits, the view stays.
   The status strip counts the segments behind `+N more` folds and, apart,
   those in closed site folds (R5-2). Segments no device carries
   fold under `none`. A `×N` group folds its instances; a segment over the
   band budget folds its role bands. The box budget is 120 drawn boxes after
   folding (`TREE_BUDGET_BOXES`; a switch's host row counts as one box);
   past it, the list and the matrix.
7. **Provenance overlay** (rail button, `O`): off, a dot marks an asserted
   (accent) or authored (green) item; on, every item wears its state's badge
   (`D` discovered with its confidence, `A` asserted, `+` authored, `?`
   unconfirmed) and border (accent / green / dashed amber). Kept per user.
8. **Positions.** dagre's, then the layout side-car's pins override them:
   `host:<name>` (a host, a router or a switch) and `segment:<cidr>` (an
   implied switch) are absolute top-lefts on this plane -- **plane epoch 7**
   (2026-11-11); pins saved on the pill plane (epoch 6) are read but not
   applied, and the page says so. A session's settled position is never
   kept under a key two nodes share (two segments on one CIDR). An implied
   switch drags free; a host dropped on another segment's switch (implied,
   or real by the drop rule below) moves there; "Add a segment" lands the
   new implied switch under the selection's carrier at dagre's next free
   slot.
9. **Taps** (topology-layers §8, **built 2026-11-07, track 5b**; placement
   2026-11-11): every binding of the tap plan is an amber `tap` chip beside
   the icon of what it names -- a `segment` tap on the segment's switch (real
   or implied), a `boundary` tap ONE chip on the router with a leg on both
   its segments (`boundaryRouter`; when no one router forms it, a chip on
   each side's switch), a `port` tap on the device (or, for a host's port,
   on the host's switch, at its top-left). A click opens the tap's panel; a
   segment tap drags onto another implied switch, or a real switch (a
   segment tap on its segment), and moves there (`moveTap` / `retargetTap`,
   a `taps` change). The tap plan
   is `tap/*.yaml` read and spliced by `edit/tap.ts`; "Add tap" on a segment
   with no plan creates `tap/default.yaml` and wires `twin.yaml`'s tier.
10. **The inspector by tier** (§7.4, built with 9): a node's panel is
   *Identity & placement · topology* (name, kind, role, image, count,
   attachments, links and ports), *Traffic · tfc, live* (persona, intensity,
   schedule), *Taps · tap, live* (port taps on a device), *Members* (a ×N
   group: one row per instance, its `members[]` role override and its
   tfc persona by instance id) and *Provenance* (source and confidence;
   **Confirm** / **Mark unconfirmed** through the assertions seam as
   `confirm` / `doubt` marks keyed by the cast roster -- a node's observed
   members, a segment's observed CIDR, a link's two ports on those keys;
   **Assert: a switch** as a `device_kind` override; a link's and a tap's
   panels assert them as `link` / `tap` adds; every action is blocked with
   the reason on a twin that was not cast or on a subject the roster cannot
   key). A segment's panel carries its taps (rows, sensors, Add / Remove)
   and provenance; the link panel edits ports, mode, native, the segments
   carried and state. The *Checks* tab's **Provenance** summary counts the
   sources over segments, nodes and links; a row filters the canvas (the
   rest dims, `cv-dim`).

11. **Members** (§5, **built 2026-11-07, track 5c**, `edit/members.ts`): a
   `×N` badge with role overrides wears a dot (`×5·`); its double-click opens
   the member chips under the icon (`01 … NN`, an overridden one outlined);
   a chip's click opens the **member panel** (the instance id, its role
   override, its own persona / intensity / schedule by instance id, *Detach
   as its own group*, *Move to…* a group of the same image and segments); a
   chip dragged onto another such group moves that one member there (a
   detach, then a merge of the `×1`). The Members block picks members and
   **splits** them off as a named group (the original keeps the rest,
   re-indexed; overrides and instance bindings follow; the group binding
   copies); the node panel **merges** the group into another of the same
   image and segments (the count grows, a differing role becomes a member
   override, bindings re-key, links naming the group re-point). All four are
   topology changes. **Built 2026-11-08**: multi-select rows (Shift-click a
   range, the header box for all; two or more picked get a bulk row that sets
   their role override or persona at once, one undo step); *Split and assert*
   on a cast twin, an override `field: group` per observed host the operator
   names in a second step, as many as the instances split off (the cast ties
   no instance to a host, so nothing is guessed); past zoom
   1.6 (`MEMBERS_ZOOM`) every `×N` group shows its chips, a double-click still
   closes one.

12. **Subtree select, duplicate, attach** (§6, **built 2026-11-07, track
   5d**, `edit/subtree.ts`): Alt-click a switch or router (or the menu's
   *Select subtree*) selects it and everything below it -- the deeper
   devices, the segments whose deepest carrier is in the subtree, the host
   groups on them or wired to them, the links among them; the panel counts
   it (`1 switch · 2 segments · 6 hosts`). **Ctrl+D** (or the menu) copies
   the subtree parked: names `-2`, `-3`…; every copied segment takes the
   next free `/24` in its two-octet prefix (`edit/allocate.ts`) and its
   hosts addresses in it; roles, images, counts, member overrides and
   traffic bindings copy; taps never do; the copy is selected. The subtree
   panel's *Duplicate onto…* a device writes the copy's uplink as a trunk
   from the device's next free port, with the original uplink's native and
   VLANs mapped. **Attach**: the rail tool's second click on a device or a
   host (one end a device) writes one `links[]` entry -- a trunk carrying
   what the deeper device carries, or an access link on the host's first
   segment -- with free ports at both ends; a parked device dragged onto
   another device attaches the same way. A parked switch is CV-048 on the
   canvas and NET-140 in the engine, but the expander refuses it outright,
   so a Check fails on it (`CV-PARK`) until it is attached. **Built
   2026-11-08**: Ctrl+D (or the menu) carries a floating copy under the cursor
   that says where it would land; a press drops it on a switch or router (a
   trunk) or on the canvas (parked, its root pinned where it landed); dropped
   under a pill or site fold of another two-octet prefix every copied segment
   re-allocates there (`duplicateSubtree`'s `prefix`); Enter parks in place,
   Esc cancels; a marquee that takes a switch and only devices below it is
   that switch's subtree (`marqueeSubtree`). Not built: the copy's pills follow
   the tree's placement, not the pinned root. **The next rack (2026-11-21, B3):**
   a root named `<stem><n>…` (`rack1-tor`) renumbers every copied name that
   starts with `<stem><n>` to the first free number (`rack2-tor`, `rack2-web`,
   `rack2-srv`, then `rack3`; `nextNumberedRename`), other names keep `-2`; the
   copy's devices, implied switches AND hosts keep their places relative to its
   root (`copyPositions`), its root at the drop point or, with none (Enter, the
   panel), just right of the original (`besideSubtree`), clear of every box;
   **same uplinks as the original** (the carried copy's **U**, the panel's
   duplicate choice) wires the copy to every device the original hangs from
   (`uplinksOf`: the routers and switches an up link joins to its root, the
   routers with a leg on its segments) -- a router as the copy's LAN gateway
   (A5's `gatewayOnSwitch`), a switch by a trunk -- in the same undo step.

Acceptance (Vitest, `ui/test/canvas.tree.test.tsx`; the inspector and the
taps in `ui/test/canvas.inspector.test.tsx`: the tap plan reader and
splices, `links[]` / `members[]` edits, the five blocks, a member's role,
the link panel's state / mode / vlans, tap chips and the segment panel's
Add / Remove, the plan created on a twin without one, the Checks summary
and its filter, and on a cast twin the confirm / doubt / assert-switch /
assert-link / assert-tap records the seam receives): the reader carries
`kind: switch`, `links[]`, `members[]` and `source`; `treeDepths`,
`carriersOf`, `linkSegments`, `pillSize`; on the switch-test shape one
router, one device with the `L2` badge, two pills (office carried by the
switch, servers by the router), the trunk link gw→switch in hue 0, the down
access link to the file server dashed and `unconfirmed`, two legs, one carry
edge, no arcs; pins absolute; on a corp shape the switches chain by depth,
each pill under its deepest carrier, the fold per carrier at fan 2 with its
`legs:` edge and its expansion, the branch in hue 0; the budget fallback past
120 boxes; on the page the device, its badge, the pills' carriers, the `×N`
badge, the overlay's dots and badges (`O` toggles), the link's panel on
click.

**Seen (2026-11-07, :8080, Playwright 1622 × 980, `scratchpad/shot.cjs`,
shots `t5-*.png`):** switch-test as above with the trunk orthogonal in red
and the down link dashed; canvas-test and corp-enterprise as router → pills →
hosts; datacenter's three hues with `fab-link` under both fabric routers and
gw's fifth segment folded; corp-twin (unconverted) as hq-mx over its first
four pills and two folds; **corp-tree** (corp-twin converted: 12 switches, 13
trunk links, an untracked fixture) as hq-mx and mx-sw over ms120 over the
six access switches, the 9k pair and the 8325 pair chained below, 28 pills
drawn and 26 folded; the largest cast twin as one router, four pills and a
`+36 more` fold. **5b (`t5b-*.png`):** switch-test's switch panel in its
blocks, its boundary tap as a chip on both pills with the tap panel on
click, corp-tree's Checks tab with the Provenance rows and the `asserted`
filter dimming the whole canvas. **5c (`t5c-members.png`):** switch-test's
`×2·` badge opened into chips `01 02`, the overridden `02` outlined, and its
member panel with the role `jump-host` and *Detach as its own group*.
`ui/test/canvas.members.test.tsx` (22): split / merge / detach / move-one
over the document, the badge dot, the chips, the member panel's Detach,
the chip drag onto another group, the split form and the merge select.
**5d (`t5d-subtree.png`, `t5d-dup.png`, `t5d-dup-deployed.png`):**
corp-tree's `labswitch` subtree selected and counted, Ctrl+D's parked
`labswitch-2` with its two pills at the top right and the panel reading
"none (parked)", and the deployed switch-test refusing the parked copy with
the expander's reason. `ui/test/canvas.subtree.test.tsx` (23): depths,
carriage, the subtree of a switch / of core / of a host, free ports,
duplicate onto a device and parked, the refusals, attach device-device and
device-host, Alt-click + Ctrl+D on the page, the panel's duplicate onto a
device, the attach tool between a device and a host and between devices.

## Notes

- Prerequisites are the A3 then A2 seams and the `host:` pin kind in the
  layout document. A canvas with nothing to save into repeats the frozen
  console's fate; read-only C2 may land first, editing waits for A3.
- Element budgets: the frozen console's tile/band/matrix caps stay as the
  guard against DOM-node blow-up; beyond them the observed census falls back
  to the matrix view, not to a denser canvas.
- Do not import emulator UI code: EVE-NG's UI is proprietary, GNS3's is
  GPLv3; both are incompatible with this repository's license. Their UX ideas
  (palette, interface picker, drawings, edit/run lock) are reimplemented, not
  copied.
- The old console's edit path writes imprint assertions; this feature writes
  twin-configs. Keep the two apart.

### Canvas follow-ups (2026-11-08)

- [x] The lifted level-0 / level-1 engine is archived (`archive/ui-level0-engine/`): the tree
      reads `graph.segments`, `graph.unplacedLocal`, `canvas/bands.ts` (role bands) and
      `canvas/pairs.ts` (east-west pairs, merged on the boxes they are drawn between, keyed as
      the selection keys them). Shown segments and bands checked identical on the 17 catalog
      twins with a `te.yaml` before the move — `canvas.pairs.test.ts`.
- [x] No orphan segments: a host with legs on two segments bridges them; what nothing reaches
      sits under a dashed *Not carried* box (superseded for the bridged ones by R4-2b below: a
      bridged segment joins the carrier's rail, it no longer ranks under the host's pill) —
      `canvas.orthogonal.test.ts` (corp-twin folded and open: no box without an incoming edge);
      eye `D2-corp-twin.png`.
- [x] R3-6 re-measured on this build: first paint corp-twin 3.0 s, pit-395a61f04e-1780405200
      2.0 s, corp-tree 2.7 s; pan 61 fps; on corp-twin each fold opens in 70–165 ms up to 175
      nodes, a host fold in under 190 ms. The 30 s freeze still does not reproduce.
- [x] R3-6 found (later 2026-11-08): no main-thread long task over 92 ms through load, every
      fold, zoom, pan, marquee, drag and the overlay, but the page sent a dozen slow requests
      while drawing — the twin-config listing (4 s alone, 8.8 s under load), a read of every
      other twin's config, and the 5 s validate beside them — so the first clicks waited ~10 s.
      The palette's other-twin items now load when the palette first opens; the engine's
      catalog listing memoises each file's head (LES-283 key) and skips YAML that never spells
      `twin_config` (repeat listing 3.25 s → 0.07 s). corp-twin goes quiet in 4.3 s, was 10.7 s
      — `canvas.edit.test.tsx` (R3-6), `engine/tests/test_twinconfig_registry.py`.
- [x] A copy dropped on the canvas keeps the original's shape: every copied device and pill is
      pinned at its original's position shifted by the root's offset (`copyPositions`) —
      `canvas.subtree.test.tsx`; eye `I1-3-dropped.png` (corp-tree, nothing saved).
- [x] *Split and assert* asks which observed hosts the split instances are (the cast ties no
      instance to a host); the override goes on the hosts named, as many as split off; the
      count-mismatch refusal is gone — `canvas.inspector.test.tsx`. No live cast carries member
      keys yet (older casts), so on the serve the button shows its reason.

### Review round 4 checklist (2026-11-08, R4-2b / R4-3 / R4-4 / R4-7 / R4-8 / R4-10)

Seen on the rebuilt build at :8080 (headless, shots `R4-*` in the session scratchpad).

- [x] R4-3: a subtree is the device, the deeper devices its `up` links reach, the segments
      they carry, the hosts ON those segments and the links among that set; a down or blocked
      link never extends it, a host on a segment outside it is never copied, a copied link (or
      the new trunk) never carries an original segment — `canvas.subtree.test.tsx`. Eye:
      switch-test, access-sw → Duplicate → drop on gw: exactly `access-sw-2`, `office-2`,
      `corp-workstation-2` and one `gw eth2 → access-sw-2 SFP1` trunk carrying `office-2`;
      `servers` still holds file-server alone. Reset afterwards: the working copy equals the
      baseline (`R4-dup-dropped.png`).
- [x] Provenance on what the canvas writes: one pass at the editor's apply stamps every new or
      changed segment, node, link, member override and tap binding `source: authored` and drops
      `confidence` / `vantage`; `asserted` keeps its mark; a discard back to the baseline is not
      stamped; a promote adopts the re-cast baseline's marks — `canvas.provenance.test.ts`. Eye:
      the switch-test working copy after the duplicate carries `source: authored` on the three
      copies and on the attach link.
- [x] R4-4: the cast already wrote `source` / `confidence` / `vantage` (all 89 node groups and
      44 segments of a fresh cast; only the synthetic sink and gateway lack a confidence, by
      §3.2), but `GET /api/twins/{id}/tree` had no field for them and the scenario topology
      route dropped a segment's. Both now carry them — `engine/tests/test_twin_tree.py`;
      `discovery/tests/test_synth_topology_layers.py` keeps the cast side. Eye: a fresh cast of
      pit-094b299eb4-1791313200 into `r4-scratch` — tree: segments 40 discovered / 4
      unconfirmed, nodes 71 / 17, `gw` unconfirmed; the overlay draws them
      (`R4-scratch.png`); deleted afterwards.
- [x] R4-2b: a segment no device carries but a bridging host reaches sits on the carrier's
      rail with its site, dashed from the router `via <host>`; each rail is one row, site then
      CIDR, the `+N more` last and a leaf — `canvas.tree.test.tsx` (rail), `canvas.orthogonal`
      (bridged). Eye: corp-twin collapsed — hq-mx, then 10.100 · 10.101 · 10.120 · 10.121 ·
      `+41 more of 54 segments` in one row; nothing chains down the left; opened, 10.180 (24
      segments), 10.192 (2) and 10.199 (7) are site tiles on the same row (`R4-corp-*.png`).
- [x] R4-8: an open site is one tile on the rail, its segments in their own row below it (the
      router's legs drawn from the tile), never chained through a pill; opening or closing a
      fold refits the view to the tile and its row, or back to the rail — `canvas.tree.test.tsx`.
      Eye: corp-twin, 10.180 opened: 24 pills in one row under the tile; closed, the view
      returns to the rail. A 24-segment row is ~3,400 px wide, so its fit sits near 17 % zoom
      (superseded by R5-2: the row pages by the budget, the refit never goes below 50 %).
- [x] R4-10: double-click (or the zoom threshold) opens one chip per instance below the group's
      label; a chip opens the member panel and drags onto another group; Esc folds every open
      strip; an overridden member's chip wears the dot — `canvas.members.test.tsx`. Eye:
      switch-test `corp-workstation` ×2: chips 01, 02•; Esc closes them (`R4-members3-crop.png`).
- [x] R4-7: one timestamp style, `model/time.ts`: local time with the zone, to the minute
      (`2026-10-06 14:00 CDT`), the exact UTC instant in the tooltip; the pages' `When` and the
      Discovery pages' `formatTs` / `formatIso` go through it — `time.test.ts`. Eye (the
      headless browser runs in UTC): Imprints, a source page, Twins and Designs all read
      `2026-10-06 19:00 UTC`-style. The canvas shows no timestamp of its own.
- [ ] corp-apcn-reader-20261028 still reads invalid (its IPv6 /64, CV-012); fresh casts drop
      the segment. Re-cast, remove it, or rule on non-IPv4 in the engine: the user's call.

### Review round 5 checklist (2026-11-08, re-test of 08:00: R5-1 / R5-2)

Seen on the rebuilt build at :8080 (headless, viewport 1622 × 980, shots `R5-*` in the session
scratchpad).

- [x] R5-1: the re-test read the cast through `GET /api/twin-configs/{id}`, whose segment and
      node summary rows had no provenance fields; the YAML already carried them. The rows now
      carry `source` / `confidence` / `vantage`, and the cast writes `source` on every conduit
      (`discovered` with the PIT's vantage, or `asserted`; no confidence: nothing scores a
      cross-segment pair) — `discovery/tests/test_synth_topology_layers.py` (no node, segment,
      conduit, link or tap without a source; one asserted conduit is `asserted`),
      `engine/tests/test_twin_tree.py` (the detail route). Eye: a fresh cast of
      pit-094b299eb4-1791313200 into `r5-probe` through the API — 44 segments (40 discovered /
      4 unconfirmed) and 89 nodes (71 / 18), none without a source; 43 of each kind carry a
      confidence (only the synthetic sink and `gw` do not); 47 conduits and 43 tap bindings
      all `discovered`. The overlay marks 14 discovered and 10 unconfirmed drawn items. Deleted
      afterwards. The UI's default-by-origin stays the fallback for old twins.
- [x] R5-2 collapsed: every site pill on the rail, loose pills up to the budget, `+N more` holds
      only loose segments — `canvas.foldbudget.test.tsx` over the real corp-twin bundle. Eye:
      corp-twin — 10.100 · 10.101 · `10.120 · 10 segments` · 10.121 · 10.155 · `10.180 · 24` ·
      `10.192 · 2` · `10.199 · 7` · `+7 more` in one row at 73 % zoom (`R5-corp-twin-collapsed`).
- [x] R5-2 expanded: 10.180 once — a row of 4 under its tile and `+20 more`, the refit on the
      router and the row at 65 %; twice — 8 and `+16 more`, at the 50 % floor framed from the
      row's left edge (the rest is a pan away); closed — back on the rail at 62 %. Switches stay
      host leaves on their segment (`R5-corp-twin-open-*`).
- [x] R5-2 one count: `+7 more`, the strip's `7 segments behind "+N more" tiles` and the opened
      tile's `fold 7 back` agree (were 54 vs 43); with 10.180 open the strip reads 27 = 7 + 20.
      Closed sites have their own line (`43 segments in closed site folds`). Eye on the fresh
      cast too: `10.20 · 11`, `10.80 · 20`, `192.168 · 2`, `+7 more`; 10.80 pages 4 at a time.
- [x] switch-test left reset (no working copy); dev45 not touched.

### Full-cycle test checklist (2026-11-09: cast → edit → plan/deploy → live tap apply → destroy)

Five defects from the full-cycle run on switch-test, fixed and re-run by eye on the rebuilt build
at :8080 (headless, 1622 × 980; shots `C*`, `D*`, `M*`, `X*` in the session scratchpad).

- [x] 1 — no taps is a valid plan: the last Remove tap drops `tap/default.yaml` and the manifest's
      `tiers.tap` (one undo puts both back); the loader reads `bindings: []` as no taps; Apply of
      a copy with no taps left tears the tap tier down. `canvas.inspector.test.tsx`,
      `test_api_edit_model.py` (`..._no_taps_left_tears_the_tap_tier_down`), `test_o2_taps.py`.
      A deploy of a twin with no taps stands te and tfc up and shows tap `—`
      (`test_deploy_follow_on.py`).
- [x] 2 — a cast lands as a twin folder (`twin.yaml`, `te.yaml`, `tfc/default.yaml`,
      `tap/default.yaml`, `generated/`); a legacy bundle still renders, with a Notes line.
      Eye: pit-094b299eb4-1791313200 cast into `cycle-scratch-1109` through the API in ~4 s —
      the three current files, 43 bindings `source: discovered`; the canvas draws the chips on
      the opening fold's pills (4 of 43: the rest sit on folded sites), all `discovered`.
- [x] 4 — Add tap waits for a sensor; the field offers the target's EXTERNAL_SENSORS
      (`Tcpdump-SW-A`, `XPress-SW-A`, `o2-suricata` on dev45). Eye on the scratch cast: Checks
      "43 taps need a sensor" (a TIER-LOAD warning, Save open); the row dims every host and leaves
      the taps bright; "Set on all 43" with XPress-SW-A clears it; Save wrote 43
      `sensors: [XPress-SW-A]`. Found and fixed on the way: the set re-stamped all 43 taps
      `authored` — a sensor is a lab fact, not a re-placement; now they stay `discovered`
      (`canvas.provenance.test.ts`). Scratch twin deleted (204).
- [x] 3 — Deploy from the Twins page stands te → tap → tfc. Eye on switch-test: plan
      `switch-test-aac3bb66` (4 VMs), deploy `switch-test-3743f618`; the twin page, never
      reloaded, read `te running · tap queued · tfc queued` → 225 s `te completed · tap running`
      → 231 s `tap completed · tfc running` → 240 s `tfc completed`. Canvas pill `te ✓ · tap ✓ ·
      tfc ✓`; `/api/taps` mirrors office and servers (the boundary). Start tap / Start tfc:
      `canvas.exits.test.tsx`, `test_deploy_follow_on.py` (not clicked live: both tiers stood).
- [x] 5 — the office⇄servers boundary chip dragged onto the servers pill: one `taps` change
      (`live · taps`), the chip redrawn on servers as `segment`; Apply in 12 s; `/api/taps` then
      lists the servers mirror only. Found and fixed on the way: the drag-stop returned at the
      pin-key check before the tap branch (a tap has no pin), which was the snap-back. Inspector
      Scope / Target: `canvas.inspector.test.tsx`. Drop on a router = its two segments'
      boundary; on a link = a port on its VM end (unit-tested; not dragged live).
- [x] Destroy from the canvas bar with the applied-unpersisted copy acknowledged: `tfc · tap · te`
      down in ~31 s (the first live destroy with all three tiers standing), the canvas back to
      `twin config · edit · undeployed`, the Twins row Deploy again; `/api/deploys` empty, the
      follow-on record gone. The catalog's switch-test is unchanged (the move lived in the copy).
      Nothing deployed on dev45.

### Round 6 checklist (2026-11-30, rebuilding the corp twin by hand: `corp-hq-combined`)

- [x] 1 — **Rename** rewrites every reference to the name as one edit (one undo step). A node
      (`edit/document.ts` `renameNode` over `te.ts` `renameNode`): its `name:`, every link end naming
      it or one instance of it (`crowd02` → `mob02`), each segment's VRRP `members` / `priority`; the
      tap plan's port selectors and SPAN switch (`tap.ts` `renameInTap`); the traffic profile's
      `node:` bindings, `emulated[].group` and `lines[]` ends; its layout pin follows (the old one
      stays dormant, so Undo finds it). A segment (`renameSegment`): attachments, conduits, link
      `native` / `vlans`, tap segment / boundary / port selectors and SPAN `vlans`, and
      `emulated[].segment`. A name already taken, or not a name, is refused with nothing changed.
      Live it had renamed the node only: an inserted switch renamed to `telstar-switch` left its 10
      links on the old name (CV-040 ×10, the switch drawn parked). `canvas.round6.test.ts`.
- [x] 2 — **Remove segment detaches only that segment** (it always did; `canvas.round6.test.ts`
      holds it: a router on three segments keeps the other two legs). The live loss had two
      causes upstream of it. (a) A press on a router's drop line starts a re-home drag; the release
      re-homed the leg onto whatever segment box lay under the pointer, with no movement needed. A
      plain click where `n9k-tor`'s `c3850-lan` line crossed a newly parked switch's `eng-lan` box
      moved that leg to `eng-lan` (so `n9k-tor` showed "on this segment", never attached), and
      Remove segment then took it: `net: seg-10-80-34-0`. Now a release re-homes only after a drag of
      `REHOME_MIN_DRAG` (8 px) onto another segment (`Canvas.tsx` `rehomeOnRelease`). (b) A drop
      under a router gives that router a leg on the new segment (§7.1), intended: the undo label
      says so ("under n9k-tor (a new segment with n9k-tor's leg on it)") and a note names the leg
      (`document.ts` `routerLegsAdded`). A link carrying a segment its router end has no leg on is
      **CV-049** (a warning, D12): an `up` link carrying a segment its router or host end declares no
      leg on. The engine's expansion gives that leg at deploy (`expand.py` `_legs_for`), unpinned and
      on a later NIC, so the twin deploys; the warning says te.yaml does not declare it. The health
      line counts the router gaps and **Add the missing legs** declares them in one edit.
- [x] 3 — **A Switch dropped on a segment takes the typed name.** The popover's Name prefix shows
      `sw-<segment>` as its default ("Switch on `<segment>`"); whatever is typed is the name, the
      trunk and access links naming it (`switches.ts` `insertSwitch(..., base)`, `-2` when taken).
      It had always written `sw-<segment>`. `canvas.round6.test.tsx`.
- [x] 4 — **A card click with nothing selected never hit-tests the canvas.** It lands on the pane
      ("on a new segment" for a switch or a host, "on its own" for a router), centred on the nearest
      spot near the view's centre clear of every box (`Canvas.tsx` `freeSpotNear`, rings of grid steps).
      Only a selection or a drag-drop sets a target. Live, the click took whatever was under the
      centre ("Switch on `c3850-lan`", refused; then the switch just added). Six Switch clicks make
      six switches on six new segments, side by side (`canvas.addpanel.test.tsx`, `canvas.round6.test.tsx`).
- [x] 5 — **A switch reached only through a `down` or `blocked` link is standby, not parked.** No
      CV-PARK and no parked hold on the page. It is drawn dashed (`cv-standby`, a title saying
      nothing deploys for it) and the design-health line counts it ("N switches behind a down or
      blocked link (deploys nothing)"), a hint, never a Check (`edit/subtree.ts` `standbyDevices`;
      `parkedDevices` now parks only what no link of any state reaches). The engine already
      passed it: `corp-hq-combined` with `telstar-switch#P11 ↔ hwlab2960s#P1` set to `down`
      validates 0 errors through `POST /api/validate`; CV-PARK alone had failed Check. A switch
      with an up uplink and a second, blocked one is simply attached. No validator contract change
      (CV-PARK is canvas-side; NET-140 asks only whether any link names the switch).
- [x] 7 — **A switch leg is address-less by default.** "Add a leg on…" (`document.ts` `attach`) and a
      switch placed on a segment give it no `ip`; the address field stays, optional ("none
      (optional management address)", NSW-080 says it is not deployed). A switch that has a
      management address and moves to another segment takes the next free address of that CIDR from
      `.1`, not `.10`. Hosts are numbered from `.10` as before. Live, a switch could not take a leg
      on `transit-1` (10.254.0.0/29: "room for 0 more hosts from .10 upward").
- [x] 8 — **Check rows resolve by identity.** After an edit the Checks tab still lists the last Check's
      findings ("changed since check"), now resolved on the model that Check judged and followed
      into the files on screen (`check.ts` `resolveFinding`): a link by its two ends (the k-th of
      equal ones), a tap by its selector, a node, segment or conduit by name. A row whose object is
      gone is greyed with no button (`data-gone`); the canvas pins resolve the same way. Before, a
      row selected `twin_config.links[N]`, so after removing link 9 the row "link 8" could select
      another link.
- [x] 9 — **Finding and selecting devices.** The Hosts tab lists every node with its kind (routers,
      switches with the segments they carry, hosts; "filter N nodes by name, kind, …"). Find matches
      by name after an address, an entity key or a CIDR: an exact node name, an exact segment name,
      then a piece of a node's name, then of a segment's, case-insensitive; the note counts the
      matches (`model/search.ts` `findByName`). A hit, or a Hosts row, that a closed fold holds is
      revealed: its segment's `+N more` / site fold, else its switch's host fold, opens, and the
      view centres on it once drawn (`Canvas.tsx` `revealNode`). Live, the tab had no switches, Find
      matched neither `sw-seg-10-80-16-0-20` nor `seg-10-80-16`, and a hit in a fold centred on nothing.
- [x] 10 — **Keys act on the canvas only when it has the keyboard** (`Canvas.tsx` `keyOnCanvas`): a press
      on the canvas focuses it; a key whose target is a panel (rails, popovers, the Add panel, Find,
      the inspector), a dialog, a field, a button or anything outside the canvas is not the canvas's.
      Live, typing with the focus outside a text field toggled labels and tools, and Ctrl+A selected
      the page. Ctrl+A on the canvas selects its devices and hosts (the page's text never).

      **Single-key shortcuts** (none fires off the canvas):

      | Key | Does | Changes the twin-config |
      |---|---|---|
      | V / H | Select / Pan tool | no |
      | Space (held) | pan while held | no |
      | C | Connect tool (edit mode) | no (a drag with it does) |
      | F | zoom to fit | no |
      | + or = / - | zoom in / out | no |
      | L | lock / unlock all positions | no |
      | D | node detail: auto / compact / full | no |
      | N | labels: selected / all / hidden | no |
      | O | provenance overlay | no |
      | / | Find a node | no |
      | T | Light up traffic | no |
      | A | the Add panel (edit mode) | no (a drop from it does) |
      | Esc | close popovers and menus, leave a tool or carry, clear the selection (global: it only closes) | no |
      | Delete / Backspace | remove the selection: nodes, segments, a leg, an annotation | **yes**, one undo step |
      | Enter (while carrying a copy) | drop the copy parked | **yes**, one undo step |
      | U (while carrying a copy) | toggle "same uplinks" for the copy | no |

      Delete / Backspace and Enter during a carry are the single keys that write; both stay on the
      canvas only, and Undo (Ctrl+Z) takes each back. Chords: Ctrl+Z / Ctrl+Y (or Ctrl+Shift+Z) undo /
      redo, Ctrl+D carry a copy of the selected subtree, Ctrl+Enter Check, Ctrl+O Open, Ctrl+A select
      all on the canvas.
- [x] 6 — **One Connect drag, one trunk** (D13, in-guest 802.1Q, `docs/design/canvas-add-panel.md`
      §8): router → switch gives the router its legs as before (A5) and writes ONE trunk link,
      `vlans:` every segment the switch carries, `native` empty (set it in the Link panel; it then
      rides untagged). The engine gives the router one NIC with a VyOS vif per segment. Re-dragging
      over the per-segment links of before replaces them with the one trunk (one edit). A second
      drag between the pair is refused ("a second uplink carrying the same segments would give
      <router> two interfaces in one subnet", NSW-050). Only a VyOS router takes a VLAN trunk
      (`subtree.ts` `vlanTrunkRouter`): another router keeps one link per segment, and a note says
      so; switch its image to VyOS (`vyos@2026.06`) and drag again for the one trunk. Live it had
      written `eth2..eth6 ↔ P1..P5`, one VLAN each.
- [x] **Live (eyes), 2026-11-30**, headless on :8080 against a fresh Save as of `new-corp-v3`
      (`corp-hq-r6`), no YAML: (1) Switch on `seg-10-80-16-0-20` named `telstar-switch` at the drop
      (the popover showed `sw-seg-10-80-16-0-20`, took the typed name), renamed to `telstar-renamed`
      and back: Check valid each time, nothing of the temporary name left. (2) Four address-less legs
      on `telstar-switch`; `gw` set to `vyos@2026.06`; one Connect drag `gw` → `telstar-switch`: ONE
      trunk `gw#eth1 ↔ telstar-switch#P1` carrying the five segments, native empty, Check valid.
      (3) `hwlab2960s` on a new segment (card click, nothing selected), wired under `telstar-switch`
      (`P11 ↔ P1`), set `down`: drawn dashed (`data-standby`), Check valid. (4) An empty
      `Add a segment` removed, and a segment a `gw` → pane drag made (`gw`'s 15th leg) removed:
      te.yaml parses equal before and after; the only byte change is `gw`'s `nets:` rewritten in
      flow style by the add-and-remove round trip.
