/**
 * The canvas's node and edge components over React Flow primitives (the
 * `RF+` rows of `SPEC.md`). On the device tree (topology-layers §7, plane
 * epoch 7, 2026-11-11) a router is a box in its hue, a switch a `DeviceNode`,
 * a segment no switch carries an `ImpliedSwitchNode` (dashed switch glyph,
 * "implied" mark), a host an icon of its own under its switch, a switch's
 * `+N` host fold a `HostFoldNode`; the leg, link and arc edges below. No
 * segment is drawn as a box. (The earlier header, for the components the
 * tree no longer places -- the site tint, the bus lane:) On the BUS plane
 * (track 4, 2026-11-06): a site
 * as a tint, a segment as a bus lane -- one line, name and CIDR at its left
 * end, a host-count badge at its right end, the routers' hue dots -- a host
 * as an icon sitting on the bus, a router as a box in its hue, a leg as a
 * drop in that hue, an observed arc with a `log(bytes)` width, and the fixed
 * chrome (Internet). Nothing here edits anything.
 */
import { BaseEdge, Handle, NodeResizer, Position, getSmoothStepPath, useInternalNode, type EdgeProps, type NodeProps } from "@xyflow/react";
import { createContext, useContext, useEffect, useRef, useState } from "react";

import { ARC_DEPTH_MAX, ARC_DEPTH_MIN, ARC_DEPTH_PER_DX } from "./layout/geometry";
import { evidenceClassName, saturationFor } from "./model/evidence";
import type { DetailLevel } from "./model/detail";
import { SWITCH_ROLES, switchBadge } from "./model/roles";
import { encodePoints, type Point } from "./canvas/legs";
import { dropPoint, midOf, roundedPath } from "./canvas/orthogonal";
import { HANDLE, type CanvasEdge, type CanvasNode, type EdgeRoute } from "./canvas/placement";
import { alongLine, canonicalEnds, iconOf, type PillAt } from "./canvas/free";
import type { FindingPin } from "./edit/check";
import { useEdit } from "./edit/EditContext";
import { conduitImplemented } from "./edit/te";
import { Icon, RoleIcon } from "./icons";

/** The last Check's findings pinned on the elements they name (`edit/check.ts` `findingPins`),
 *  keyed `node:<group>`, `segment:<name>`, `link:<i>`, `tap:<i>`; empty when nothing was checked. */
export const FindingsContext = createContext<ReadonlyMap<string, FindingPin>>(new Map());

/** Findings on elements a fold hides, counted on the fold node (keyed by its node id). */
export const FoldFindingsContext = createContext<ReadonlyMap<string, { count: number; severity: "error" | "warning" }>>(new Map());

/** The count a fold wears for the findings on what it hides. */
function FoldFindingBadge({ id }: { id: string }) {
  const pin = useContext(FoldFindingsContext).get(id);
  if (!pin) return null;
  return (
    <span className={`cv-finding-badge ${pin.severity}`} data-testid="finding-badge-fold" data-severity={pin.severity} title={`${pin.count} finding${pin.count === 1 ? "" : "s"} behind this fold`}>
      {pin.count}
    </span>
  );
}

/** The pin a Check's findings put on one element: a count in the worst severity's colour, the messages on hover. */
export function FindingBadge({ k }: { k: string }) {
  const pin = useContext(FindingsContext).get(k);
  if (!pin) return null;
  return (
    <span className={`cv-finding-badge ${pin.severity}`} data-testid="finding-badge" data-key={k} data-severity={pin.severity} title={pin.messages.join("\n")}>
      {pin.messages.length}
    </span>
  );
}

/** The level of detail (`model/detail.ts`), read by the nodes and edges
 *  through context so a zoom crossing never rebuilds the node array. At
 *  `compact` a bus carries a glyph row instead of its icons (the canvas
 *  hides them), routers and the chrome are icons, arc labels are off. */
export const DetailContext = createContext<DetailLevel>("full");

/** The labels toggle: a host icon's caption is drawn for every icon, the
 *  selected ones only, or none; name, address and role stay on the hover
 *  card and in the inspector. The rail's toggle, kept per user. */
export type LabelsMode = "all" | "selected" | "none";
export const LABELS_MODES: readonly LabelsMode[] = ["all", "selected", "none"];
export const LabelsContext = createContext<LabelsMode>("selected");


/** The provenance overlay (`docs/design/topology-layers.md` §3.3): off, a
 *  small dot marks an asserted or authored item; on, the four states render
 *  (solid / accent border + badge / dashed) and the taps light up. */
export const OverlayContext = createContext<boolean>(false);
/** The Checks tab's provenance filter (§3.3): the one source left bright, or `null`. */
export const ProvFilterContext = createContext<string | null>(null);

/** `cv-dim` when a provenance filter is on and this item's source is not the one. */
function useDim(source: string | null | undefined): string {
  const filter = useContext(ProvFilterContext);
  return filter && (source ?? "authored") !== filter ? " cv-dim" : "";
}

/** The provenance mark an icon wears: nothing for a discovered item with the
 *  overlay off; a dot for an asserted or authored one; with the overlay on,
 *  the state's own badge. */
export function ProvenanceMark({ source, confidence }: { source?: string | null; confidence?: number | null }) {
  const overlay = useContext(OverlayContext);
  const s = source ?? "authored";
  if (!overlay) {
    if (s === "asserted" || s === "authored") return <span className={`cv-prov-dot cv-prov-${s}`} data-testid="prov-dot" data-source={s} title={`${s}: survives a re-cast`} />;
    return null;
  }
  const word = s === "discovered" && typeof confidence === "number" ? `${s} ${confidence.toFixed(2)}` : s;
  return <span className={`cv-prov-badge cv-prov-${s}`} data-testid="prov-badge" data-source={s} title={word}>{s === "discovered" ? "D" : s === "asserted" ? "A" : s === "authored" ? "+" : "?"}</span>;
}

/** How many role glyphs a compact bus carries before folding the rest. */
export const TILE_GLYPH_MAX = 6;

/** What the traffic overlay lit: host ids and arc keys, read by the nodes
 *  through context so a highlight never rebuilds the node array. */
export interface Glow {
  hosts: ReadonlySet<string>;
  arcs: ReadonlySet<string>;
}
export const NO_GLOW: Glow = { hosts: new Set(), arcs: new Set() };
export const GlowContext = createContext<Glow>(NO_GLOW);

/** Every node offers the three handles the edges attach to. They only anchor edges (the tree's
 *  routes, the smoothstep fallback): no handle starts or ends a connection -- the connect zones below do. */
function Handles(_: { role?: "host" | "segment" | "none" } = {}) {
  return (
    <>
      <Handle type="target" position={Position.Top} id={HANDLE.top} isConnectable={false} />
      <Handle type="source" position={Position.Bottom} id={HANDLE.bottom} isConnectable={false} />
      <Handle type="target" position={Position.Bottom} id={HANDLE.bottomIn} isConnectable={false} />
    </>
  );
}

/** A device's connect zone (2026-11-20, round 2): the ring around a router's or switch's icon (the
 *  icon itself is the move zone) or around a host, with four dots that show on hover. A press on it
 *  starts the canvas's connect drag (`Canvas.tsx`, `data-connect-zone`); edit mode only. */
function ConnectRing({ shape }: { shape: "circle" | "box" | "host" }) {
  const edit = useEdit();
  if (!edit || edit.locked) return null;
  // Two layers: the zone (on top, hollowed by its clip-path so the icon under its middle stays the
  // move zone) takes the press; the dashed ring and its dots under it are drawn only.
  return (
    <>
      <span className={`cv-connect-ring cv-connect-${shape}`} aria-hidden="true">
        <i className="cv-connect-dot top" />
        <i className="cv-connect-dot right" />
        <i className="cv-connect-dot bottom" />
        <i className="cv-connect-dot left" />
      </span>
      <span className={`cv-connect-zone cv-connect-${shape} nodrag`} data-connect-zone="ring" data-testid="connect-ring" title="drag to connect" />
    </>
  );
}

/** The id of a leg edge is `leg:<router>><segment>`; of a stub `stub:<host>><segment>`. */
export function legParts(id: string): { node: string; segment: string; kind: "leg" | "stub" } | null {
  const kind = id.startsWith("leg:") ? "leg" : id.startsWith("stub:") ? "stub" : null;
  if (!kind) return null;
  const body = id.slice(kind.length + 1);
  const at = body.indexOf(">");
  if (at === -1) return null;
  return { node: body.slice(0, at), segment: body.slice(at + 1), kind };
}

type P = NodeProps<CanvasNode>;

function posAttrs(p: P, key: string) {
  return { "data-key": key, "data-x": String(p.positionAbsoluteX), "data-y": String(p.positionAbsoluteY) };
}

/** Rule 5: the site group is a faint band behind its buses with a small
 *  label and the collapse caret -- no border, no title bar; the caret folds
 *  it to its label (the canvas hides its lanes, `data-site-collapse` is the
 *  click the canvas reads). */
export function SiteNode(p: P) {
  const d = p.data;
  if (d.kind !== "site") return null;
  const count = d.shown < d.total ? `${d.shown} of ${d.total} segments` : `${d.total} segment${d.total === 1 ? "" : "s"}`;
  return (
    <div className={`cv-site${p.selected ? " selected" : ""}${d.collapsed ? " collapsed" : ""}`} data-testid="canvas-site" data-collapsed={d.collapsed || undefined} {...posAttrs(p, d.key)} style={{ width: p.width, height: p.height }}>
      <div className="cv-site-label" data-testid="site-label">
        <button type="button" className="cv-site-toggle nodrag" data-site-collapse={d.key} aria-expanded={!d.collapsed} aria-label={d.collapsed ? `Expand ${d.label}` : `Collapse ${d.label}`} title={d.collapsed ? "show this group's segments" : "fold this group to its label"}>
          {d.collapsed ? "▸" : "▾"}
        </button>
        <span className="mono">{d.label}</span>
        <span className="muted"> · {count}{d.collapsed ? " folded" : ""}</span>
      </div>
      <Handles />
    </div>
  );
}

/** An IMPLIED switch (§7.1 rule 2, 2026-11-11): a segment no real switch carries, drawn as the
 *  switch glyph with a dashed outline and an "implied" mark, the segment's name above it (a
 *  landmark, like a switch's name) and its CIDR under it when labels are on. Its data is the
 *  segment's, so a click selects the segment, a drop lands on it, and its hover card names the
 *  segment's name, CIDR and zone type. Its hosts are nodes of their own below it. Presentation only:
 *  nothing writes it to the twin config ("Insert switch" makes a real one). */
export function ImpliedSwitchNode(p: P) {
  const d = p.data;
  const edit = useEdit();
  const card = useHoverCard(p.dragging);
  const labels = useContext(LabelsContext);
  const overlay = useContext(OverlayContext);
  const dim = useDim(d.kind === "segment" ? d.source : null);
  if (d.kind !== "segment") return null;
  const target = Boolean(edit && !edit.locked && (edit.attachFrom || edit.rehomeTarget === d.name));
  const served = d.served ?? [];
  const legend = [...d.roleBadges].sort((a, b) => b.count - a.count).map((g) => `${g.role} ${g.count}`).join(" · ");
  const hostsWord = `${d.hosts} host${d.hosts === 1 ? "" : "s"}${d.ghosts ? ` · ${d.ghosts} ghost${d.ghosts === 1 ? "" : "s"}` : ""}`;
  return (
    <div
      className={`cv-router cv-device cv-implied${p.selected ? " selected" : ""}${target ? " cv-target" : ""}${overlay ? ` cv-ov cv-ov-${d.source ?? "authored"}` : ""}${dim}`}
      data-testid="canvas-segment"
      data-implied="true"
      data-label-side={d.labelSide}
      data-cidr={d.cidr}
      data-name={d.name}
      data-source={d.source ?? undefined}
      {...posAttrs(p, `segment:${d.cidr}`)}
      style={{ width: p.width, height: p.height, ...(d.hue ? ({ "--hue": d.hue } as React.CSSProperties) : {}) }}
      ref={card.el}
      onMouseEnter={card.enter}
      onMouseLeave={card.close}
      onPointerDown={card.close}
      onContextMenu={edit ? (e) => edit.onContextMenu(e, { kind: "segment", name: d.name }) : undefined}
    >
      <span className="mono cv-icon-name cv-segment-name">{d.name}</span>
      {labels !== "none" ? <span className="mono muted cv-icon-sub cv-segment-cidr">{d.cidr}</span> : null}
      <span className="cv-icon-box" aria-hidden="true">
        <Icon.switch />
        <span className="cv-implied-mark" data-testid="implied-mark" title="implied: no switch in the config carries this segment">implied</span>
        <span className="badge cv-segment-count" title={hostsWord} data-testid="segment-count">{d.hosts}</span>
        <ProvenanceMark source={d.source} confidence={d.confidence} />
      </span>
      <FindingBadge k={`segment:${d.name}`} />
      {card.open ? (
        <div className={`cv-card${card.flip.left ? " flip-left" : ""}${card.flip.up ? " flip-up" : ""}`} role="tooltip" data-testid="canvas-hover-card">
          <div className="mono">{d.name}</div>
          <dl className="facts">
            <dt>Segment</dt>
            <dd className="mono">{d.cidr}{d.deployedCidr && d.deployedCidr !== d.cidr ? ` → ${d.deployedCidr} deployed` : ""}</dd>
            <dt>Zone</dt>
            <dd>{d.zoneType ?? <span className="muted">none</span>}</dd>
            <dt>Hosts</dt>
            <dd>{hostsWord}{legend ? <span className="muted"> · {legend}</span> : null}</dd>
            {served.length ? (
              <>
                <dt>Routers</dt>
                <dd className="mono">{served.map((s) => s.router).join(", ")}</dd>
              </>
            ) : null}
            <dt>Switch</dt>
            <dd className="muted">implied: no switch in the config carries it</dd>
            <dt>Provenance</dt>
            <dd>{d.source ?? "authored"}{typeof d.confidence === "number" ? ` (${d.confidence.toFixed(2)})` : ""}</dd>
          </dl>
        </div>
      ) : null}
      <Handles role="segment" />
    </div>
  );
}

/** A switch's `+N` host fold (§7.6), last on its host row: a click shows the rest, open it folds them back. */
export function HostFoldNode(p: P) {
  const d = p.data;
  if (d.kind !== "hostfold") return null;
  return (
    <div className="cv-host-fold-node" style={{ width: p.width, height: p.height }}>
      <button
        type="button"
        className={`cv-host-fold nodrag${d.open ? " open" : ""}`}
        data-host-fold={d.key}
        data-testid="host-fold"
        title={d.open ? "fold the hosts back to the budget" : `${d.hidden} more host icon${d.hidden === 1 ? "" : "s"}: click to show them`}
      >
        {d.open ? "fold" : `+${d.hidden}`}
      </button>
      <FoldFindingBadge id={p.id} />
      <Handles />
    </div>
  );
}

/** The hover card opens after this long over an icon, so a click or a drag never raises one. */
export const HOVER_CARD_MS = 350;

/** The hover card's own hooks: opens after `HOVER_CARD_MS` over the icon, closes on a press,
 *  a leave or a drag, and flips left / up when it would run off the canvas shell. */
function useHoverCard(dragging: boolean | undefined) {
  const [open, setOpen] = useState(false);
  const [flip, setFlip] = useState<{ left: boolean; up: boolean }>({ left: false, up: false });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const el = useRef<HTMLDivElement | null>(null);
  const cancel = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  const close = () => {
    cancel();
    setOpen(false);
  };
  const enter = () => {
    cancel();
    timer.current = setTimeout(() => {
      const chip = el.current;
      const shell = chip?.closest<HTMLElement>(".canvas-shell");
      if (chip && shell) {
        const c = chip.getBoundingClientRect();
        const s = shell.getBoundingClientRect();
        setFlip({ left: c.left + 260 > s.right, up: c.bottom + 200 > s.bottom });
      }
      setOpen(true);
    }, HOVER_CARD_MS);
  };
  useEffect(() => cancel, []);
  useEffect(() => {
    if (dragging) close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dragging]);
  return { open, flip, el, enter, close };
}

/** A host on its bus (rule 1): the role glyph in the evidence ring, the
 *  `×N` badge inside the icon's bounds, a switch-class host's role badge
 *  (rule 3), its caption under the line when labels are on; name, address
 *  and role on the hover card and in the inspector. */
/** The member chip being dragged (HTML5 drag; the data rides here, not in dataTransfer, so jsdom and the browser agree). */
let draggingMember: { from: string; index: number } | null = null;

/** The `×N` group's member chips (§5): one per instance under the icon, each
 *  a click to the member panel and a drag onto another group (a move of one). */
function MemberChips({ name, count, members }: { name: string; count: number; members: ReadonlyArray<{ index: number; role: string | null }> }) {
  const edit = useEdit();
  return (
    <div className="cv-members-strip nodrag" data-testid="member-chips" onPointerDown={(e) => e.stopPropagation()}>
      {Array.from({ length: count }, (_, i) => i + 1).map((i) => {
        const m = members.find((x) => x.index === i) ?? null;
        return (
          <button
            key={i}
            type="button"
            className={`cv-member-chip${m ? " overridden" : ""}`}
            data-testid="member-chip"
            data-overridden={m ? "true" : undefined}
            data-index={i}
            draggable={!edit?.locked}
            title={`${name}${String(i).padStart(2, "0")}${m?.role ? ` · ${m.role}` : ""}`}
            onClick={(e) => {
              e.stopPropagation();
              edit?.onSelectMember(name, i);
            }}
            onDragStart={(e) => {
              draggingMember = { from: name, index: i };
              try {
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("text/plain", `${name}:${i}`);
              } catch {
                /* jsdom */
              }
            }}
            onDragEnd={() => {
              draggingMember = null;
            }}
          >
            {String(i).padStart(2, "0")}
          </button>
        );
      })}
    </div>
  );
}

export function HostNode(p: P) {
  const d = p.data;
  const glow = useContext(GlowContext);
  const edit = useEdit();
  const card = useHoverCard(p.dragging);
  const overlay = useContext(OverlayContext);
  const dim = useDim(d.kind === "host" ? d.source : null);
  if (d.kind !== "host") return null;
  const lit = glow.hosts.has(d.nodeId);
  // In edit mode the icon is a node GROUP of the working document: its count and pinned address ride along.
  const group = edit?.model.te.nodes.find((n) => n.name === d.nodeId) ?? null;
  // An external group of the traffic profile (Internet users / services): emulated, hatched, its count a chip.
  const external = group ? null : (edit?.model.tfc?.emulated.find((e) => e.external && e.group === d.nodeId) ?? null);
  const pinned = group?.nets[0]?.ip ?? null;
  const armed = edit?.attachFrom === d.nodeId;
  const labels = useContext(LabelsContext);
  const labelled = labels === "all" || (labels === "selected" && Boolean(p.selected));
  const sw = d.role !== null && SWITCH_ROLES.has(d.role);
  return (
    <div
      className={`cv-host bare ${evidenceClassName(d.evidence)}${p.selected ? " selected" : ""}${lit ? " glow" : ""}${d.isGhost ? " ghost" : ""}${armed ? " cv-armed" : ""}${sw ? " cv-switch" : ""}${d.multi ? " cv-multi" : ""}${external ? " cv-emulated" : ""}${overlay ? ` cv-ov cv-ov-${d.source ?? "authored"}` : ""}${dim}`}
      data-testid="canvas-host"
      data-emulated={external ? "external" : undefined}
      data-node-id={d.nodeId}
      data-source={d.source ?? undefined}
      data-role={d.roleLabel}
      data-switch={sw || undefined}
      data-multi={d.multi || undefined}
      data-address={pinned ?? d.address ?? undefined}
      {...posAttrs(p, `host:${d.nodeId}`)}
      style={{ width: p.width, height: p.height }}
      ref={card.el}
      onMouseEnter={card.enter}
      onMouseLeave={card.close}
      onPointerDown={card.close}
      onContextMenu={edit ? (e) => edit.onContextMenu(e, { kind: "host", name: d.nodeId }) : undefined}
      onDragOver={edit && !edit.locked && group ? (e) => { if (draggingMember && draggingMember.from !== d.nodeId) { e.preventDefault(); e.stopPropagation(); } } : undefined}
      onDrop={edit && !edit.locked && group ? (e) => { const m = draggingMember; if (!m || m.from === d.nodeId) return; draggingMember = null; e.preventDefault(); e.stopPropagation(); edit.onMoveMember(m.from, m.index, d.nodeId); } : undefined}
    >
      <ConnectRing shape="host" />
      <span className="cv-ring" style={{ opacity: saturationFor(d.roleConfidence) }} title={d.role ?? "no role discovered"} data-role={d.roleLabel}>
        {sw ? <Icon.switch /> : <RoleIcon label={d.roleLabel} />}
      </span>
      {sw ? <span className="cv-role-badge" data-testid="role-badge" title={`role: ${d.role}`}>{switchBadge(d.role!)}</span> : null}
      {external ? null : <ProvenanceMark source={d.source} confidence={d.confidence} />}
      <FindingBadge k={`node:${d.nodeId}`} />
      {labelled ? <span className="cv-host-label mono" title={d.label}>{d.short}</span> : null}
      {external ? <span className="badge cv-count-badge" data-testid="emulated-count" title={`${external.count} emulated instances (no VM): an external group of the traffic profile, answered by a planned TRex generator`}>×{external.count}</span> : null}
      {group && group.countValue > 1 ? (
        <span className={`badge cv-count-badge${group.members.length ? " has-overrides" : ""}${edit?.membersOpen.has(d.nodeId) ? " open" : ""}`} data-testid="count-badge" data-overrides={group.members.length || undefined} title={`${group.countValue} instances (count: ${String(group.count)})${group.members.length ? `; ${group.members.length} with a role override` : ""}; double-click for the members`} onDoubleClick={(e) => { e.stopPropagation(); edit?.onToggleMembers(d.nodeId); }}>
          ×{group.countValue}
          {group.members.length ? <span className="cv-count-dot" aria-hidden="true">·</span> : null}
        </span>
      ) : null}
      {group && group.countValue > 1 && edit?.membersOpen.has(d.nodeId) ? <MemberChips name={d.nodeId} count={group.countValue} members={group.members} /> : null}
      {card.open ? (
        <div className={`cv-card${card.flip.left ? " flip-left" : ""}${card.flip.up ? " flip-up" : ""}`} role="tooltip" data-testid="canvas-hover-card">
          <div className="mono">{d.nodeId}</div>
          <dl className="facts">
            <dt>Address</dt>
            <dd className="mono">{pinned ?? d.address ?? "none"}</dd>
            <dt>Role</dt>
            <dd>
              {d.role ?? <span className="muted">{edit ? "none" : "not discovered"}</span>}
              {typeof d.roleConfidence === "number" ? ` (${d.roleConfidence.toFixed(2)})` : ""}
              {d.roleEvidence ? <span className="muted"> · {d.roleEvidence}</span> : null}
            </dd>
            {group && group.nets.length > 1 ? (
              <>
                <dt>Segments</dt>
                <dd className="mono">{group.nets.map((l) => l.segment).join(", ")}</dd>
              </>
            ) : null}
            {d.evidence ? (
              <>
                <dt>Evidence</dt>
                <dd>{d.evidence}</dd>
              </>
            ) : null}
            {typeof d.occupancy === "number" ? (
              <>
                <dt>Occupancy</dt>
                <dd>{d.occupancy.toFixed(2)}{d.isGhost ? " · ghost" : ""}</dd>
              </>
            ) : null}
            {d.listen.length ? (
              <>
                <dt>Listens</dt>
                <dd className="mono">{d.listen.join(", ")}</dd>
              </>
            ) : null}
            <dt>Provenance</dt>
            <dd>{d.source ?? "authored"}{typeof d.confidence === "number" ? ` (${d.confidence.toFixed(2)})` : ""}</dd>
          </dl>
        </div>
      ) : null}
      <Handles role="host" />
    </div>
  );
}

/** A switch of the device tree (§2.2, §7.2): the switch glyph in its branch's
 *  hue, the `L2` / `L3` / `FW` badge, its name above (a landmark, like a
 *  router's); ports, carried segments and provenance on the hover card. */
export function DeviceNode(p: P) {
  const d = p.data;
  const edit = useEdit();
  const card = useHoverCard(p.dragging);
  const overlay = useContext(OverlayContext);
  const dim = useDim(d.kind === "device" ? d.source : null);
  if (d.kind !== "device") return null;
  const armed = edit?.attachFrom === d.name;
  return (
    <div
      className={`cv-router cv-device${p.selected ? " selected" : ""}${armed ? " cv-armed" : ""}${d.standby ? " cv-standby" : ""}${overlay ? ` cv-ov cv-ov-${d.source ?? "authored"}` : ""}${dim}`}
      data-testid="canvas-device"
      data-node-id={d.name}
      data-label-side={d.labelSide}
      data-device-kind={d.deviceKind}
      data-standby={d.standby ? "true" : undefined}
      title={d.standby ? `${d.name}: reached only through a down or blocked link; nothing deploys for it` : undefined}
      data-hue={d.hue}
      data-source={d.source ?? undefined}
      {...posAttrs(p, `host:${d.name}`)}
      style={{ width: p.width, height: p.height, "--hue": d.hue } as React.CSSProperties}
      ref={card.el}
      onMouseEnter={card.enter}
      onMouseLeave={card.close}
      onPointerDown={card.close}
      onContextMenu={edit ? (e) => edit.onContextMenu(e, { kind: "host", name: d.name }) : undefined}
    >
      <span className="mono cv-icon-name">{d.name}</span>
      <span className="muted cv-icon-sub">{d.ports.length ? `${d.ports.length} port${d.ports.length === 1 ? "" : "s"}` : `${d.segments.length} segment${d.segments.length === 1 ? "" : "s"}`}</span>
      <span className="cv-icon-box" aria-hidden="true">
        <ConnectRing shape={d.deviceKind === "switch" ? "box" : "circle"} />
        {d.deviceKind === "switch" ? <Icon.switch /> : <Icon.router />}
        <span className="cv-role-badge cv-device-badge" data-testid="device-badge">{d.badge}</span>
        {d.parked ? <span className="cv-parked-badge" data-testid="parked-badge" title="parked: not attached to a switch or router; a Check reports it">not attached</span> : null}
        <ProvenanceMark source={d.source} confidence={d.confidence} />
      </span>
      <FindingBadge k={`node:${d.name}`} />
      {card.open ? (
        <div className={`cv-card${card.flip.left ? " flip-left" : ""}${card.flip.up ? " flip-up" : ""}`} role="tooltip" data-testid="canvas-hover-card">
          <div className="mono">{d.name}</div>
          <dl className="facts">
            <dt>Kind</dt>
            <dd>{d.deviceKind}{d.role ? ` · ${d.role}` : ""}</dd>
            <dt>Image</dt>
            <dd className="mono">{d.image ?? <span className="muted">none: deploys as its segments' vnets</span>}</dd>
            <dt>Ports</dt>
            <dd className="mono">{d.ports.join(", ") || "none"}</dd>
            <dt>Segments</dt>
            <dd className="mono">{d.segments.join(", ") || "none"}</dd>
            <dt>Provenance</dt>
            <dd>{d.source ?? "authored"}{typeof d.confidence === "number" ? ` (${d.confidence.toFixed(2)})` : ""}</dd>
          </dl>
        </div>
      ) : null}
      <Handles role="host" />
    </div>
  );
}

/** A tap chip on a segment or a device (§8): amber, the sensor names on
 *  hover; a click opens its row, a segment tap drags to another switch. */
export function TapNode(p: P) {
  const d = p.data;
  const overlay = useContext(OverlayContext);
  const filter = useContext(ProvFilterContext);
  const provDim = useDim(d.kind === "tap" ? d.source : null);
  if (d.kind !== "tap") return null;
  // The Checks tab's "taps need a sensor" row leaves only the taps with none bright.
  const dim = filter === "no-sensor" ? (d.sensors.length ? " cv-dim" : "") : provDim;
  return (
    <div className={`cv-tap${p.selected ? " selected" : ""}${overlay ? " cv-ov-tap" : ""}${dim}`} data-sensors={d.sensors.length} data-source={d.source ?? "authored"} data-testid="canvas-tap" data-tap={d.id} data-target={d.target} data-scope={d.scope} style={{ width: p.width, height: p.height }} title={`tap on ${d.scope} ${d.target}${d.sensors.length ? ` → ${d.sensors.join(", ")}` : " (no sensor named)"}`}>
      <span className="cv-tap-chip">tap</span>
      <ProvenanceMark source={d.source} />
      <FindingBadge k={`tap:${d.id}`} />
      <Handles />
    </div>
  );
}

/** A collapsed role band: the band's ring with its count as the one `×N`
 *  badge style, the role's label only when labels are on. */
export function RungsNode(p: P) {
  const d = p.data;
  const labels = useContext(LabelsContext);
  if (d.kind !== "rungs") return null;
  const words = d.rungs.map((r) => `${r.count} ${r.rung}`).join(" · ");
  const labelled = labels === "all";
  return (
    <div className="cv-host bare cv-rungs" data-testid="canvas-rungs" style={{ width: p.width, height: p.height }} title={`${d.count} ${d.role} hosts, over the band budget: ${words}`}>
      <span className="cv-ring" data-role={d.roleLabel}><RoleIcon label={d.roleLabel} /></span>
      {labelled ? <span className="cv-host-label">{d.roleLabel}</span> : null}
      <span className="badge cv-count-badge" data-testid="count-badge">×{d.count}</span>
      <Handles />
    </div>
  );
}

/** The crossing figure a gateway router carries: the WAN badge's title, the hover card's row and the inspector's fact. */
export function crossingText(c: { edges: number; bytes: number; flows: number; inferred: boolean }): string {
  return `${c.edges} crossing edge${c.edges === 1 ? "" : "s"} · ${c.bytes.toLocaleString()} bytes · ${c.flows.toLocaleString()} flows${c.inferred ? " (inferred from observed traffic)" : ""}`;
}

/** A router (rule 2): its icon ring in its one hue, its name and leg count above; the WAN badge when it is the gateway.
 *  An L3 switch (a router with `role: l3-switch`, A4) wears its own icon and an `L3` badge, as a switch its `L2`. */
export function RouterNode(p: P) {
  const d = p.data;
  const edit = useEdit();
  const card = useHoverCard(p.dragging);
  const overlay = useContext(OverlayContext);
  const dim = useDim(d.kind === "router" ? d.source : null);
  if (d.kind !== "router") return null;
  const armed = edit?.attachFrom === d.name;
  const gateway = d.uplink || d.crossing !== null;
  const wan = d.uplink ? "the config's uplink" : d.crossing ? "the gateway by observed crossing traffic" : null;
  return (
    <div
      className={`cv-router${p.selected ? " selected" : ""}${armed ? " cv-armed" : ""}${overlay ? ` cv-ov cv-ov-${d.source ?? "authored"}` : ""}${dim}`}
      data-testid="canvas-router"
      data-node-id={d.name}
      data-label-side={d.labelSide}
      data-gateway={gateway || undefined}
      data-l3={d.l3 || undefined}
      data-hue={d.hue}
      data-source={d.source ?? undefined}
      {...posAttrs(p, `host:${d.name}`)}
      style={{ width: p.width, height: p.height, "--hue": d.hue } as React.CSSProperties}
      ref={card.el}
      onMouseEnter={card.enter}
      onMouseLeave={card.close}
      onPointerDown={card.close}
      onContextMenu={edit ? (e) => edit.onContextMenu(e, { kind: "router", name: d.name }) : undefined}
    >
      {/* Name and leg count above, the icon flush with the box's bottom edge: the legs leave from the bottom-centre handle, so they meet the icon. */}
      <span className="mono cv-icon-name">{d.name}</span>
      <span className="muted cv-icon-sub">{d.segments.length} leg{d.segments.length === 1 ? "" : "s"}</span>
      <span className="cv-icon-box" aria-hidden="true">
        <ConnectRing shape="circle" />
        {d.l3 ? <Icon.l3switch /> : <Icon.router />}
        {d.l3 ? <span className="cv-role-badge cv-device-badge" data-testid="device-badge">L3</span> : null}
        {gateway ? <span className="cv-wan-badge" data-testid="wan-badge" title={wan ?? undefined}><Icon.globe /></span> : null}
        <ProvenanceMark source={d.source} confidence={d.confidence} />
      </span>
      <FindingBadge k={`node:${d.name}`} />
      {card.open ? (
        <div className={`cv-card${card.flip.left ? " flip-left" : ""}${card.flip.up ? " flip-up" : ""}`} role="tooltip" data-testid="canvas-hover-card">
          <div className="mono">{d.name}</div>
          <dl className="facts">
            {d.l3 ? (
              <>
                <dt>Kind</dt>
                <dd>L3 switch (router · l3-switch)</dd>
              </>
            ) : null}
            <dt>Ports</dt>
            <dd className="mono">{d.segments.join(", ") || "none"}</dd>
            {wan ? (
              <>
                <dt>WAN</dt>
                <dd>{wan}</dd>
              </>
            ) : null}
            {d.crossing ? (
              <>
                <dt>Crossing</dt>
                <dd>{crossingText(d.crossing)}</dd>
              </>
            ) : null}
          </dl>
        </div>
      ) : null}
      <Handles role="host" />
    </div>
  );
}

/** An annotation: text, a rectangle, an ellipse or a line, resizable while
 *  selected and unlocked. Presentation only; it never touches the twin. */
export function AnnotationNode(p: P) {
  const d = p.data;
  if (d.kind !== "annotation") return null;
  const a = d.ann;
  const w = p.width ?? a.w;
  const h = p.height ?? a.h;
  return (
    <div className={`cv-ann cv-ann-${a.kind}${a.locked ? " locked" : ""}${p.selected ? " selected" : ""}`} data-testid="canvas-annotation" data-ann-id={a.id} data-ann-kind={a.kind} style={{ width: w, height: Math.max(h, a.kind === "line" ? 2 : h) }}>
      {a.kind !== "text" && !a.locked ? <NodeResizer isVisible={p.selected} minWidth={20} minHeight={a.kind === "line" ? 0 : 20} /> : null}
      {a.kind === "text" ? <span className="cv-ann-text">{a.text}</span> : null}
      {a.kind === "rect" ? <svg width={w} height={h} aria-hidden="true"><rect x={1} y={1} width={Math.max(0, w - 2)} height={Math.max(0, h - 2)} rx={6} /></svg> : null}
      {a.kind === "ellipse" ? <svg width={w} height={h} aria-hidden="true"><ellipse cx={w / 2} cy={h / 2} rx={Math.max(0, w / 2 - 1)} ry={Math.max(0, h / 2 - 1)} /></svg> : null}
      {a.kind === "line" ? <svg width={w} height={Math.max(2, h)} aria-hidden="true"><line x1={0} y1={1} x2={w} y2={Math.max(1, h - 1)} /></svg> : null}
      {a.locked ? <span className="badge cv-ann-lock" title="locked">lock</span> : null}
    </div>
  );
}

/** The `+N more` lane of an over-budget site; a site fold (closed, or open as its group frame's
 *  header: the same words and counts, a chevron marking it open); an open
 *  carrier's `fold N back`; and an open site's own "Show N more" inside its frame. The whole tile
 *  is the toggle. */
export function OverflowNode(p: P) {
  const d = p.data;
  if (d.kind !== "overflow") return null;
  const site = Boolean(d.label);
  const hosts = `${d.hosts ?? 0} host${d.hosts === 1 ? "" : "s"}`;
  const cls = `cv-overflow${site ? " cv-site-fold" : ""}${site && d.expanded ? " cv-fold-head" : ""}${d.inFold ? " cv-fold-more" : ""}`;
  const title = site ? (d.expanded ? `site ${d.label}: click to fold its segments back` : `site ${d.label}: click to show its segments`) : d.expanded ? "fold these back" : "show the rest of this branch";
  return (
    <div className={cls} data-testid="canvas-overflow" data-fold={d.siteKey} data-expanded={d.expanded || undefined} style={{ width: p.width, height: p.height }} title={title} aria-expanded={site ? d.expanded : undefined}>
      {site ? (
        <>
          <span className="cv-fold-label">
            {d.expanded ? <span className="cv-fold-chevron" aria-hidden="true">{"\u25BE"}</span> : null}
            {d.label}
          </span>
          <span className="muted">{hosts}</span>
        </>
      ) : (
        <>
          <span>{d.expanded ? `fold ${d.hidden} back` : d.inFold ? `Show ${d.hidden} more` : `+${d.hidden} more`}</span>
          <span className="muted">{d.expanded ? "click to collapse" : `of ${d.total} segments · ${hosts}`}</span>
        </>
      )}
      <FoldFindingBadge id={p.id} />
      <Handles />
    </div>
  );
}

/** An open site's group frame: a faint rounded box behind its header (a tab on its top edge), its
 *  row and their host rows. Presentation only: it takes no pointer events (`canvas.css`). */
export function FoldFrameNode(p: P) {
  const d = p.data;
  if (d.kind !== "foldframe") return null;
  return <div className="cv-fold-frame" data-testid="canvas-fold-frame" data-frame={d.siteKey} style={{ width: p.width, height: p.height, ["--fold-hue" as string]: d.hue }} aria-hidden="true" />;
}

export function ChromeNode(p: P) {
  const d = p.data;
  if (d.kind !== "internet" && d.kind !== "uncarried") return null;
  const internet = d.kind === "internet";
  return (
    <div className={`cv-chrome ${internet ? "cv-internet" : "cv-uncarried"}`} data-testid={internet ? "canvas-internet" : "canvas-uncarried"} style={{ width: p.width, height: p.height }} title={d.title}>
      {internet ? <span className="cv-icon-box" aria-hidden="true"><Icon.globe /></span> : null}
      <span className="cv-icon-text">
        <span className="cv-icon-name">{d.label}</span>
        <span className="muted cv-icon-sub">{d.sub}</span>
      </span>
      <Handles />
    </div>
  );
}

export function UnplacedNode(p: P) {
  const d = p.data;
  if (d.kind !== "unplaced") return null;
  return (
    <div className="cv-segment cv-unplaced" data-testid="canvas-unplaced" style={{ width: p.width, height: p.height }}>
      <div className="cv-segment-header">
        <span>unplaced</span>
        <span className="muted"> {d.count} local entit{d.count === 1 ? "y" : "ies"} in no segment</span>
      </div>
      <Handles />
    </div>
  );
}

export const nodeTypes = {
  site: SiteNode,
  // §7.1 rule 2: a segment no real switch carries is drawn as its implied switch.
  impliedSwitch: ImpliedSwitchNode,
  hostfold: HostFoldNode,
  host: HostNode,
  rungs: RungsNode,
  router: RouterNode,
  device: DeviceNode,
  // R3-7: a switch is its own node type (`.react-flow__node-switch`), drawn by the device component.
  switch: DeviceNode,
  tap: TapNode,
  overflow: OverflowNode,
  foldframe: FoldFrameNode,
  chrome: ChromeNode,
  unplaced: UnplacedNode,
  annotation: AnnotationNode,
};

// ---------------------------------------------------------------------------
// Edges
// ---------------------------------------------------------------------------
type E = EdgeProps<CanvasEdge>;

/** An observed segment pair: a cubic leaving both buses' bottom edges and
 *  dipping below them, deeper the further apart they are (the lifted arc
 *  depth rule), with the engine's log-scaled stroke. */
export function ArcEdge(e: E) {
  const glow = useContext(GlowContext);
  const detail = useContext(DetailContext);
  const edit = useEdit();
  const findings = useContext(FindingsContext);
  const [hover, setHover] = useState(false);
  const d = e.data;
  if (!d || d.kind !== "arc") return null;
  const dx = Math.abs(e.targetX - e.sourceX);
  const depth = Math.min(ARC_DEPTH_MAX, ARC_DEPTH_MIN + dx * ARC_DEPTH_PER_DX);
  const base = Math.max(e.sourceY, e.targetY) + depth;
  const path = `M ${e.sourceX} ${e.sourceY} C ${e.sourceX} ${base}, ${e.targetX} ${base}, ${e.targetX} ${e.targetY}`;
  const lit = glow.arcs.has(d.key);
  // The design view: a declared conduit is a thin dotted connector labelled "conduit", in the warning
  // colour when no node implements it (a leg on BOTH segments -- the engine refuses that).
  const conduits = edit && d.arcKind === "asserted" ? (d.conduits ?? []) : [];
  if (conduits.length) {
    const open = conduits.filter((c) => !conduitImplemented(edit!.model.te, c.a, c.b));
    const keys = conduits.map((c) => `conduit:${c.a < c.b ? `${c.a}|${c.b}` : `${c.b}|${c.a}`}`);
    const pinned = keys.map((k) => findings.get(k)).filter((p): p is FindingPin => Boolean(p));
    const pin = pinned.length ? { severity: pinned.some((p) => p.severity === "error") ? "error" : "warning", messages: pinned.flatMap((p) => p.messages) } : null;
    // Labels collapse (2026-11-20): "conduit" on hover or selection only; a failing one keeps "no route".
    const full = `conduit${conduits.length > 1 ? ` ×${conduits.length}` : ""}${open.length ? " · no route" : ""}`;
    const label = e.selected || hover ? full : open.length ? "no route" : undefined;
    const title = conduits.map((c) => `${c.a} ↔ ${c.b}${conduitImplemented(edit!.model.te, c.a, c.b) ? "" : " (no node on both segments, no chain of routers between them)"}`).join("\n");
    return (
      <g data-testid="canvas-conduit" data-label={label ?? ""} onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)} data-key={d.key} data-open={open.length || undefined} data-conduits={conduits.map((c) => `${c.a}|${c.b}`).join(",")} className={`cv-conduit${open.length ? " open" : ""}${e.selected ? " selected" : ""}`}>
        <title>{title}</title>
        <BaseEdge id={e.id} path={path} className="cv-arc cv-arc-conduit" label={label} labelX={(e.sourceX + e.targetX) / 2} labelY={base - 6} labelShowBg interactionWidth={12} />
        {pin ? (
          <g className={`cv-finding-badge-edge ${pin.severity}`} data-testid="finding-badge" data-key={keys[0]} data-severity={pin.severity} transform={`translate(${(e.sourceX + e.targetX) / 2}, ${base - 22})`}>
            <title>{pin.messages.join("\n")}</title>
            <circle r={8} />
            <text textAnchor="middle" dy="0.35em">{pin.messages.length}</text>
          </g>
        ) : null}
      </g>
    );
  }
  return (
    <g data-testid="canvas-arc" data-key={d.key} className={lit ? "glow" : ""}>
      <BaseEdge id={e.id} path={path} style={e.style} className={`cv-arc cv-arc-${d.arcKind}${lit ? " glow" : ""}`} label={detail === "full" ? d.label : undefined} labelX={(e.sourceX + e.targetX) / 2} labelY={base - 6} labelShowBg />
    </g>
  );
}

/** The side of a router's drawn icon box (`.cv-icon-box`), flush with the bottom-centre of its node. */
export const ROUTER_ICON = 34;

/** The tree's orthogonal route for this edge (`canvas/tree.ts`), while both ends still stand where
 *  it was routed (a dragged end voids it: the edge then draws a
 *  smoothstep until Re-layout). */
function useTreeRoute(e: E): Point[] | null {
  const route = (e.data as { route?: EdgeRoute } | undefined)?.route;
  const src = useInternalNode(e.source);
  const dst = useInternalNode(e.target);
  const srcTop = useInternalNode(src?.parentId ?? e.source);
  const dstTop = useInternalNode(dst?.parentId ?? e.target);
  if (!route || !srcTop || !dstTop) return null;
  const a = srcTop.internals.positionAbsolute;
  const b = dstTop.internals.positionAbsolute;
  const [ra, rb] = route.at;
  return Math.abs(a.x - ra.x) < 0.5 && Math.abs(a.y - ra.y) < 0.5 && Math.abs(b.x - rb.x) < 0.5 && Math.abs(b.y - rb.y) < 0.5 ? route.points : null;
}

/** A free-layout edge's two ends (`canvas/free.ts`): centre to centre between the two icons, clipped
 *  at each outline, in canonical order (the smaller node id's end first) so the line is the same
 *  whichever way it was dragged; read from the live nodes, so it follows a drag. Null off the free layout. */
function useFreeEnds(e: E): { p: Point; q: Point; flipped: boolean } | null {
  const free = Boolean((e.data as { free?: boolean } | undefined)?.free);
  const src = useInternalNode(e.source);
  const dst = useInternalNode(e.target);
  if (!free || !src || !dst) return null;
  const icon = (n: NonNullable<typeof src>) =>
    iconOf({ type: n.type, kind: (n.data as { kind?: string }).kind, x: n.internals.positionAbsolute.x, y: n.internals.positionAbsolute.y, w: n.measured?.width ?? n.width ?? 0, h: n.measured?.height ?? n.height ?? 0 });
  return canonicalEnds(e.source, e.target, icon(src), icon(dst));
}

const straight = (p: Point, q: Point) => `M ${p.x} ${p.y} L ${q.x} ${q.y}`;

/** The radius of the port dot where a drop meets its bus. */
export const PORT_DOT = 3.5;

/** A router's leg onto an implied switch, a host's access edge from its switch
 *  (a `leg` too: an attachment; a real switch's first one of each segment keeps
 *  its VLAN label on, `data.vlan`), a multi-homed host's stub (rule 4), a fan's trunk
 *  onto a site, or the rail inside the site: the orthogonal polyline the
 *  tree routed through the gutters (`canvas/orthogonal.ts`), with rounded
 *  corners; until it is wired, a straight line from the one box's border
 *  towards the other's centre (`legs.ts`). In edit mode a leg is an
 *  ATTACHMENT of the working document: labelled with the pinned address (or
 *  the segment). It takes no pointer events (`canvas.css`): the pane finds
 *  it under the pointer by its `data-pts` for the click, the hover label,
 *  the menu and the re-home drag. */
export function LegEdge(e: E) {
  const edit = useEdit();
  const src = useInternalNode(e.source);
  const dst = useInternalNode(e.target);
  const kind = e.data?.kind;
  const tree = useTreeRoute(e);
  const routed = tree;
  // The free layout (B2): icon centre to icon centre, clipped at both outlines (`canvas/free.ts`).
  const fe = useFreeEnds(e);
  // No route (an end was dragged): an orthogonal smoothstep between the handles, never a diagonal through a box.
  const step = routed || fe ? null : getSmoothStepPath({ sourceX: e.sourceX, sourceY: e.sourceY, sourcePosition: Position.Bottom, targetX: e.targetX, targetY: e.targetY, targetPosition: Position.Top, borderRadius: 6 });
  const pts: Point[] = routed ?? (fe ? (fe.flipped ? [fe.q, fe.p] : [fe.p, fe.q]) : [{ x: e.sourceX, y: e.sourceY }, { x: e.sourceX, y: (e.sourceY + e.targetY) / 2 }, { x: e.targetX, y: (e.sourceY + e.targetY) / 2 }, { x: e.targetX, y: e.targetY }]);
  // A router's leg labels its own drop into the target; every other edge its route's middle.
  const mid = src?.type === "router" ? dropPoint(pts) : midOf(pts);
  const freeMid = fe ? alongLine(fe.p, fe.q, { t: 0.5, off: 0 }) : null;
  const [path, labelX, labelY] = routed ? [roundedPath(routed), mid.x, mid.y] : fe ? [straight(fe.p, fe.q), freeMid!.x, freeMid!.y] : [step![0], step![1], step![2]];
  const folded = kind === "leg" || kind === "stub" ? ((e.data as { folded?: number }).folded ?? 0) : 0;
  const parts = folded || (kind !== "leg" && kind !== "stub") ? null : legParts(e.id);
  const leg = edit && parts ? (edit.model.te.nodes.find((n) => n.name === parts.node)?.nets.find((l) => l.segment === parts.segment) ?? null) : null;
  // The label (the pinned address, else the segment) draws only while the
  // leg is selected or hovered (`canvas.css`): forty labelled legs from one
  // router were a wedge of text. A folded leg names its count instead; a
  // fan's badge (its count) is always on.
  const label = kind === "fan" ? (e.data as { label: string }).label : kind === "bus" ? (e.data as { segment: string }).segment : kind === "carry" ? (e.data as { label: string }).label : folded ? (e.data as { label?: string }).label : edit && parts ? (leg?.ip ?? parts.segment) : undefined;
  const hue = kind === "leg" || kind === "fan" || kind === "bus" || kind === "carry" ? (e.data as { hue?: string }).hue : undefined;
  const cls = kind === "fan" ? " cv-leg-fan" : kind === "bus" ? " cv-leg-bus" : kind === "carry" ? ((e.data as { dashed?: boolean }).dashed ? " cv-leg-carry cv-leg-dashed" : " cv-leg-carry") : kind === "stub" ? " cv-leg-stub" : folded ? " cv-leg-folded" : "";
  const end = pts[pts.length - 1];
  // A drop ends in a port dot on its bus (a stub in a hollow one); a fan's trunk ends at the site's edge, no dot.
  const dot = end && kind !== "fan" && !(kind === "leg" && folded) && dst?.type === "segment";
  // A real switch's first access edge of each segment keeps its VLAN label on (§7.1 rule 1).
  const vlan = kind === "leg" ? (e.data as { vlan?: string }).vlan : undefined;
  return (
    <g data-testid="canvas-leg" data-leg={e.id} data-pts={encodePoints(pts)} data-kind={kind} data-folded={folded || undefined} data-fan={kind === "fan" ? (e.data as { count: number }).count : undefined} data-bus={kind === "bus" || undefined} data-routed={routed ? "true" : undefined} data-free={fe ? "true" : undefined} data-vlan={vlan} className={`${e.selected ? "selected" : ""}${folded ? " folded" : ""}`} style={hue ? ({ "--hue": hue } as React.CSSProperties) : undefined}>
      <BaseEdge id={e.id} path={path} className={`cv-leg${e.selected ? " selected" : ""}${cls}`} style={hue ? { ...e.style, stroke: hue } : e.style} label={vlan && !e.selected ? vlan : label} labelX={labelX} labelY={labelY} labelShowBg interactionWidth={0} />
      {dot ? <circle className={`cv-port${kind === "stub" ? " cv-port-stub" : ""}`} cx={end.x} cy={end.y} r={PORT_DOT} style={hue ? { fill: hue, stroke: hue } : undefined} data-testid="port-dot" /> : null}
    </g>
  );
}

/** The trunk from the Internet down to each gateway router. */
export function TrunkEdge(e: E) {
  const routed = useTreeRoute(e);
  const [path] = routed ? [roundedPath(routed)] : getSmoothStepPath({ sourceX: e.sourceX, sourceY: e.sourceY, sourcePosition: Position.Bottom, targetX: e.targetX, targetY: e.targetY, targetPosition: Position.Top });
  return <BaseEdge id={e.id} path={path} className="cv-trunk" style={e.style} />;
}

/** A `links[]` entry (§2.3): an orthogonal wire between two devices in the
 *  branch's hue, dashed when down, blocked or unconfirmed; the port pair,
 *  mode, VLANs and state on hover or while selected; clickable, so the
 *  inspector can show its row. */
export function LinkEdge(e: E) {
  const overlay = useContext(OverlayContext);
  const routed = useTreeRoute(e);
  const fe = useFreeEnds(e);
  const d = e.data;
  if (!d || (d.kind !== "link" && d.kind !== "seglink")) return null;
  // A transit segment's pill sits on its own drop into the child router; a link labels its middle.
  const mid = routed ? (d.kind === "seglink" ? dropPoint(routed) : midOf(routed)) : null;
  // The free layout: icon to icon, the pill on its own line where `freeLayout` found it room.
  const pillAt = fe ? alongLine(fe.p, fe.q, ((d as { pill?: PillAt }).pill ?? { t: 0.5, off: 0 })) : null;
  const [path, labelX, labelY] = routed && mid ? [roundedPath(routed), mid.x, mid.y] : fe && pillAt ? [straight(fe.p, fe.q), pillAt.x, pillAt.y] : getSmoothStepPath({ sourceX: e.sourceX, sourceY: e.sourceY, sourcePosition: Position.Bottom, targetX: e.targetX, targetY: e.targetY, targetPosition: Position.Top, borderRadius: 6 });
  if (d.kind === "seglink") {
    // A segment only routers are on (a transit, fab-link): one thick router-to-router wire, its
    // segment a pill (name · CIDR) on the drop into the child router.
    return (
      <g data-testid="canvas-seglink" data-segment={d.segment} data-path={fe ? path : undefined} data-source={d.source ?? undefined} data-label-at={`${labelX},${labelY}`} className={`cv-link-edge cv-seglink${e.selected ? " selected" : ""}${overlay ? ` cv-ov-edge-${d.source ?? "authored"}` : ""}`} style={{ "--hue": d.hue } as React.CSSProperties}>
        {/* C1: the pill (name · CIDR) shows at every Labels setting; C2: unconfirmed under the overlay is a "?" on it, never a dash. */}
        <BaseEdge id={e.id} path={path} className="cv-link" style={{ ...e.style, stroke: d.hue }} label={`${overlay && d.source === "unconfirmed" ? "? " : ""}${d.cidr ? `${d.segment} · ${d.cidr}` : d.segment}`} labelX={labelX} labelY={labelY} labelShowBg labelBgPadding={[6, 2]} labelBgBorderRadius={8} labelBgStyle={{ stroke: d.hue, strokeWidth: 1 }} interactionWidth={14} />
        <EdgeFindingBadge k={`segment:${d.segment}`} x={labelX} y={labelY - 14} />
      </g>
    );
  }
  const weak = d.state !== "up" || d.source === "unconfirmed";
  return (
    <g data-testid="canvas-link" data-link={d.index} data-state={d.state} data-mode={d.mode} data-source={d.source ?? undefined} className={`cv-link-edge${e.selected ? " selected" : ""}${weak ? " weak" : ""}${overlay ? ` cv-ov-edge-${d.source ?? "authored"}` : ""}`} style={{ "--hue": d.hue } as React.CSSProperties}>
      <BaseEdge id={e.id} path={path} className={`cv-link${e.selected ? " selected" : ""}${weak ? " cv-link-weak" : ""}`} style={{ ...e.style, stroke: d.hue }} label={e.selected ? d.label : undefined} labelX={labelX} labelY={labelY} labelShowBg interactionWidth={14} />
      <EdgeFindingBadge k={`link:${d.index}`} x={labelX} y={labelY} />
    </g>
  );
}

/** A Check's pin on an edge (a link, a transit segment): a dot with the count at the edge's label point. */
function EdgeFindingBadge({ k, x, y }: { k: string; x: number; y: number }) {
  const pin = useContext(FindingsContext).get(k);
  if (!pin) return null;
  return (
    <g className={`cv-finding-badge-edge ${pin.severity}`} data-testid="finding-badge" data-key={k} data-severity={pin.severity} transform={`translate(${x}, ${y})`}>
      <title>{pin.messages.join("\n")}</title>
      <circle r={8} />
      <text textAnchor="middle" dy="0.35em">{pin.messages.length}</text>
    </g>
  );
}

export const edgeTypes = { arc: ArcEdge, leg: LegEdge, trunk: TrunkEdge, link: LinkEdge };
