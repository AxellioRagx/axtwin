/**
 * The pan/zoom canvas. Phase 1 (read-only): the `RF` rows of `SPEC.md`'s
 * feature table -- select, zoom-to-fit, minimap, zoom controls, dark/light
 * following the app theme, lock-all, find-node-and-centre, the hover card --
 * and the traffic overlay; the one write is a node's position after a drag,
 * reported to the page as a pin. Phase 2 (`edit` given): the gestures over
 * the working document -- a palette item dropped or click-placed onto a
 * segment, a host dragged onto another segment, a handle dragged from a host
 * to a segment bus or the sticky attach mode (Esc leaves it), right-click
 * menus, snap-to-grid with Alt bypass, align H/V, annotations -- each
 * reported to the page, which owns the command stack. The canvas never
 * writes the twin config itself.
 */
import {
  Background,
  MiniMap,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  useNodesInitialized,
  useNodesState,
  useOnViewportChange,
  useReactFlow,
  useStore,
  useStoreApi,
  type Edge,
  type Node,
  type NodeChange,
  type Viewport,
  getViewportForBounds,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import type { TopologyExport } from "../../api/types";
import { FAN_CHOICES, FAN_DEFAULT, fanLabel, fanOut } from "./canvas/fan";
import { decodePoints, nearestPolyline } from "./canvas/legs";
import { EMPTY_FILTER, isEmptyFilter, matchTraffic, type TrafficFilter } from "./canvas/overlay";
import { ID, absolutePosition, allNodesBounds, arcKey, pinKeyOf, type CanvasNode, type Placement } from "./canvas/placement";
import { dragFollowers, iconOf } from "./canvas/free";
import { useAppColorMode } from "./canvas/theme";
import { foldRefitViewport } from "./canvas/fit";
import { Inspector, Popover, Rail, StatusStrip, type InspectorTab, type RailButton } from "./chrome";
import { Icon } from "./icons";
import { newAnnotation, type Annotation, type AnnotationKind } from "./edit/annotations";
import { EditContext, type EditState, type PaletteItem } from "./edit/EditContext";
import type { DocModel } from "./edit/document";
import { boundaryAt, portOnLink, sameSelector, selectorOf, type TapSelector } from "./edit/tap";
import type { TeModel } from "./edit/te";
import { switchSegment } from "./edit/switches";
import { connectIntent, intentHint, type ConnectEnd, type ConnectIntent } from "./edit/connect";
import { LabOverlay, type LabSource } from "./canvas/LabOverlay";
import { MEMBERS_ZOOM, invZoom, nextLevel, nextMode, zoomBucket, type DetailLevel, type DetailMode } from "./model/detail";
import type { ConsoleGraph, GraphNode } from "./model/graph";
import { findByName, resolveSearch, type NameCandidate } from "./model/search";
import { TREE_ID } from "./canvas/tree";
import { AddContext, PALETTE_MIME } from "./add/AddContext";
import type { Selection } from "./SidePanel";
import type { FindingPin } from "./edit/check";
import { carriedBy, marqueeSubtree, subtreeCount, subtreeOrNull, subtreePrefixes, uplinksOf } from "./edit/subtree";
import { DEVICE_H, DEVICE_W } from "./layout/geometry";
import { twoOctetPrefix } from "./model/keys";
import { crossingText, DetailContext, edgeTypes, FindingsContext, FoldFindingsContext, GlowContext, LABELS_MODES, LabelsContext, legParts, NO_GLOW, nodeTypes, OverlayContext, ProvFilterContext, type Glow, type LabelsMode } from "./nodes";
import { arcScope, arcShown } from "./canvas/evidence";
import "./canvas.css";

export interface CanvasEditProps {
  model: DocModel;
  /** View mode: the deploy is running; nothing but annotations moves. */
  locked: boolean;
  selection: Selection;
  onSelection(sel: Selection): void;
  /** An Add-panel item landed (`docs/design/canvas-add-panel.md` §3): dragged, clicked (the selected
   *  segment, else the view's centre) or picked from the double-click quick-add. `segment` when it
   *  landed on one; `via`: on a router (a new segment under it, §7.1) or somewhere it cannot go;
   *  `screen`: the drop point in the canvas shell's pixels (where the drop popover opens). */
  onPlace(item: PaletteItem, segment: string | null, count: number, at: { x: number; y: number } | null, via?: PlaceVia | PlaceChoices, screen?: { x: number; y: number }): void;
  /** "Insert switch" on a segment's implied switch (§7.1): a real `kind: switch` carrying it. */
  onInsertSwitch?(segment: string): void;
  /** "Declare conduit to…" (a segment's menu, then a click on the other segment): a `conduits[]` entry. */
  onAddConduit?(from: string, to: string): void;
  /** A handle drag decided what to make (`edit/connect.ts`); `at` is the drop point on the pane (a new LAN). */
  onConnectIntent?(intent: ConnectIntent, at?: { x: number; y: number }): void;
  /** 2+ routers selected, the menu's "Connect as…": the bulk-wiring dialog. */
  onWireRouters?(routers: string[]): void;
  onAttach(node: string, segment: string): void;
  /** An existing chip was dropped onto another segment. */
  onMove(node: string, segment: string): void;
  onDetach(node: string, segment: string): void;
  /** Rule 6 (track 4): a router's drop dragged from one bus to another re-homes that leg. */
  onRehome(node: string, from: string, to: string): void;
  onRemoveNode(name: string): void;
  onRemoveSegment(name: string): void;
  /** Add a bus under the site of `near` (a segment name), else of the selection. */
  onAddSegment(near?: string): void;
  /** A segment tap's chip was dropped on another segment's switch (topology-layers §8): a `taps` change. */
  onMoveTap?(index: number, segment: string): void;
  /** A tap's chip was dropped on a segment, a router joining two segments (the boundary
   *  between them) or a link (a port on its VM end): one `taps` change (2026-11-09). */
  onRetargetTap?(index: number, sel: TapSelector): void;
  /** A member chip was dropped on another group (§5): that one member moves there (a topology change). */
  onMoveMember?(from: string, index: number, into: string): void;
  /** Copy the subtree under `root` (§6.2, §6.3): attached by a trunk to `attachTo`, else parked; a
   *  parked copy dropped on the canvas stands at `at` (its root's top-left); `prefix` re-allocates
   *  every copied segment under another site. The page selects the copy. */
  onDuplicateSubtree?(root: string, drop?: { attachTo?: string | null; at?: { x: number; y: number } | null; prefix?: string | null; sameUplinks?: boolean }): void;
  /** The attach tool between two devices or a device and a host, or a parked device dropped on another (§6.3, §6.4): one `links[]` entry. */
  onLink?(from: string, to: string): void;
  annotations: Annotation[];
  onAnnotations(list: Annotation[]): void;
  /** Devices to select once they are drawn (a template's open ports after its drop, canvas-add-panel
   *  §5.2); `n` re-fires it. Applied through the same selection a click makes. */
  highlight?: { names: string[]; n: number } | null;
  /** "Save as template…" on the selection (canvas-add-panel §5.3): the page opens its dialog. */
  onSaveTemplate?(): void;
}

export interface CanvasProps {
  graph: ConsoleGraph;
  /** The observed edges the overlay filters; `null` for an authored twin. */
  exportData: TopologyExport | null;
  placement: Placement;
  /** A node was dragged: save its absolute top-left under this pin key. */
  onPin: (key: string, at: { x: number; y: number }) => void;
  /** A bus was reordered: every lane of its site, re-ranked, as one change. */
  onPinMany: (pins: Record<string, { x: number; y: number }>) => void;
  /** A `+N more` fold was clicked (its key: `carrier:<device>`), or a switch's `+N` host fold (`hosts:<switch node id>`). */
  onToggleSite: (siteKey: string) => void;
  /** The rail's Fan-out: how many implied switches a carrier shows before folding (the page re-places). */
  fan?: number;
  onFan?: (n: number) => void;
  /** The Checks tab's provenance filter: the one source left bright, or null. */
  provFilter?: string | null;
  /** Whether the provenance overlay applies (R3-1): a cast twin's; a hand-authored twin has none (everything is authored). */
  provenanceOverlay?: boolean;
  initialViewport: Viewport | null;
  onViewport: (v: Viewport) => void;
  /** The free layout is on (B4): dragging a switch or a router carries what hangs from it. */
  freeLayout?: boolean;
  /** Lock-all's initial state (synced from the deploy state in edit mode). */
  locked?: boolean;
  /** What the inspector's Notes tab says about this twin. */
  notes: string[];
  /** The layout side-car's own group (unsaved moves, Save layout, Discard): floats at the
   *  canvas's bottom edge, beside the drawing it is about, not in the twin's bar. */
  layoutBar?: ReactNode;
  /** Phase 2: the editing gestures. Absent = Phase 1's read-only canvas. */
  edit?: CanvasEditProps;
  /** Edit mode: the Add panel, shown as a popover off the rail's `+`. */
  palette?: ReactNode;
  /** Edit mode: what floats over the canvas at a drop point (the Add panel's drop popover). */
  overlay?: ReactNode;
  /** Edit mode: the double-click quick-add's content (the Add panel's search); `pick` drops an item at the pointer. */
  quickAdd?: (pick: (item: PaletteItem) => void, close: () => void) => ReactNode;
  /** Edit mode: the inspector's Selection tab (the property panels) and its
   *  Checks tab (validation + pending changes), with the badge the tab wears. */
  inspector?: { selection: ReactNode; checks: ReactNode | null; checksBadge: string | null };
  /** The deployed (or default) target's lab, for the rail's Lab overlay (targets-and-lab §2.3); absent: no toggle. */
  lab?: LabSource | null;
  /** The last Check's findings pinned on the elements they name (`edit/check.ts`). */
  findings?: ReadonlyMap<string, FindingPin>;
  /** Zoom to the element a finding names (`node:<group>`, `segment:<name>`, `link:<i>`, `tap:<i>`); `n` re-fires it. */
  focus?: { key: string; n: number } | null;
}

const NO_FINDINGS: ReadonlyMap<string, FindingPin> = new Map();

/** The finding key a canvas node answers to (`nodes.tsx` `FindingBadge` reads the same), or null. */
export function findingKeyOf(d: CanvasNode["data"]): string | null {
  if (d.kind === "host") return `node:${d.nodeId}`;
  if (d.kind === "device" || d.kind === "router") return `node:${d.name}`;
  if (d.kind === "segment") return `segment:${d.name}`;
  if (d.kind === "tap") return `tap:${d.id}`;
  return null;
}

const DEFAULT_GLOW_SECONDS = 8;
const GRID = 24;
/** A fit never zooms past this: a two-bus twin at 2.5 filled the window with four icons. */
const FIT_MAX_ZOOM = 1.5;
/** A folded site group (rendering rule 3) is its label alone. */
const SITE_FOLDED_W = 220;
const SITE_FOLDED_H = 30;
/** The labels toggle (rendering rule 4), kept per user in this browser. */
const LABELS_KEY = "axr-canvas-labels";
function readLabels(): LabelsMode {
  try {
    const v = localStorage.getItem(LABELS_KEY);
    return v === "all" || v === "none" || v === "selected" ? v : "selected";
  } catch {
    return "selected";
  }
}
function nextLabels(m: LabelsMode): LabelsMode {
  return LABELS_MODES[(LABELS_MODES.indexOf(m) + 1) % LABELS_MODES.length]!;
}
/** The fan-out limit N (rendering rule 7), kept per user in this browser. */
const FAN_KEY = "axr-canvas-fan";
function readFan(): number {
  try {
    const v = localStorage.getItem(FAN_KEY);
    if (v === "all") return Number.POSITIVE_INFINITY;
    const n = Number(v);
    return v !== null && FAN_CHOICES.includes(n) ? n : FAN_DEFAULT;
  } catch {
    return FAN_DEFAULT;
  }
}
function nextFan(n: number): number {
  return FAN_CHOICES[(FAN_CHOICES.indexOf(n) + 1) % FAN_CHOICES.length]!;
}

export function Canvas(props: CanvasProps) {
  return (
    <ReactFlowProvider>
      <CanvasInner {...props} />
    </ReactFlowProvider>
  );
}

/** The segment whose box holds `at` (absolute canvas coordinates), by name. Pure. */
/** The device (a switch or a router) whose box contains `at`, by name. Pure. */
export function deviceAt(nodes: ReadonlyArray<Pick<CanvasNode, "id" | "position" | "parentId" | "data" | "width" | "height" | "measured">>, at: { x: number; y: number }): string | null {
  // Of the boxes under the point, the one whose centre is nearest (B2, 2026-11-21): a router's box
  // that reaches over a switch beside it no longer takes a drop aimed at the switch.
  let best: { name: string; d: number } | null = null;
  for (const n of nodes) {
    if (n.data.kind !== "device" && n.data.kind !== "router") continue;
    const abs = absolutePosition(nodes, n.id);
    const w = n.measured?.width ?? n.width ?? 0;
    const h = n.measured?.height ?? n.height ?? 0;
    if (!abs || at.x < abs.x || at.x > abs.x + w || at.y < abs.y || at.y > abs.y + h) continue;
    const d = Math.hypot(at.x - (abs.x + w / 2), at.y - (abs.y + h / 2));
    if (!best || d < best.d) best = { name: n.data.name, d };
  }
  return best?.name ?? null;
}

/** The data of the edge a tap chip was dropped on (a device link, or a segment's link). */
export type TapDropEdge = { kind?: string; index?: number; segment?: string };

/** Where a dropped tap chip lands (topology-layers §8), or null (it springs back). Pure: on a router joining two
 *  segments, the boundary between them; on a real switch, a segment tap on its segment; on an implied
 *  switch, `{scope: segment, target}`; on a
 *  device link, a port on its VM end; on a segment's link, that segment. `edgeAt` is read only when nothing
 *  under the chip's centre decided it. */
export function tapDropSelector(
  others: ReadonlyArray<Pick<CanvasNode, "id" | "position" | "parentId" | "data" | "width" | "height" | "measured">>,
  centre: { x: number; y: number },
  te: TeModel,
  edgeAt: () => TapDropEdge | undefined,
): TapSelector | null {
  const dev = deviceAt(others, centre);
  const atDevice = dev ? boundaryAt(te, dev) : null;
  if (atDevice) return atDevice;
  // On a real switch: a segment tap on the segment it stands for (§7.1, its drop rule), the chip riding it.
  const swSeg = dev && te.nodes.find((n) => n.name === dev)?.kind === "switch" ? switchSegment(te, dev).segment : null;
  if (swSeg) return { scope: "segment", target: swSeg };
  const seg = segmentAt(others, { x: centre.x, y: centre.y + 20 });
  if (seg) return { scope: "segment", target: seg };
  const data = edgeAt();
  if (data?.kind === "link" && typeof data.index === "number") return portOnLink(te, data.index);
  if (data?.kind === "seglink" && data.segment) return { scope: "segment", target: data.segment };
  return null;
}

/** The React Flow edge under a pointer event (its id), skipping the dragged node on top. jsdom has no
 *  `elementsFromPoint`: null there. */
function edgeUnder(e: { clientX?: number; clientY?: number } | null | undefined): string | null {
  if (!e || typeof e.clientX !== "number" || typeof e.clientY !== "number" || typeof document.elementsFromPoint !== "function") return null;
  for (const el of document.elementsFromPoint(e.clientX, e.clientY)) {
    const g = el.closest('[data-testid^="rf__edge-"]');
    if (g) return g.getAttribute("data-testid")!.slice("rf__edge-".length);
  }
  return null;
}

/** Where a host lands that is dropped on, or armed and clicked on, a device (§7.1 drop rules,
 *  2026-11-11): a real switch's segment (`switchSegment`: its one segment, else its uplink's native,
 *  else its busiest), a router's new segment, or a reason it cannot. Pure. */
export type PlaceVia = { router: string } | { blocked: string };
/** A segment target; `choices` when it came from a switch carrying several (the popover asks which, B2). */
export type PlaceOn = { segment: string; choices?: string[]; via?: string };
/** The segments a switch dropped on carries, when more than one: the popover asks which (B2). */
export type PlaceChoices = { choices: string[]; via: string | null };
export function placeOnDevice(te: TeModel, device: string): PlaceOn | PlaceVia | null {
  const n = te.nodes.find((x) => x.name === device);
  if (n?.kind === "router") return { router: device };
  if (n?.kind === "switch") {
    const { segment: seg, choices } = switchSegment(te, device);
    if (!seg) return { blocked: `${device} carries no segment yet: link it to a router or give it a port first` };
    return choices.length > 1 ? { segment: seg, choices, via: device } : { segment: seg, via: device };
  }
  // A host: its own segment (a card dropped on it, or clicked while it is selected, joins it).
  if (n && n.nets[0]) return { segment: n.nets[0].segment };
  return null;
}

/** Where a palette item dropped at `at` lands: the node the pointer is over (`hit`: the DOM's answer,
 *  B2), else an implied switch's segment, else a device's (above), else nowhere (`null`: the empty
 *  canvas). Pure. */
export function placeTarget(nodes: Parameters<typeof segmentAt>[0], at: { x: number; y: number }, te: TeModel, hit: string | null = null): PlaceOn | PlaceVia | null {
  const under = hit ? nodes.find((n) => n.id === hit) : undefined;
  if (under?.data.kind === "segment") return { segment: under.data.name };
  if (under && (under.data.kind === "device" || under.data.kind === "router")) {
    const t = placeOnDevice(te, under.data.name);
    if (t) return t;
  }
  const seg = segmentAt(nodes, at);
  if (seg) return { segment: seg };
  const dev = deviceAt(nodes, at);
  return dev ? placeOnDevice(te, dev) : null;
}

/** The React Flow node under a pointer event (its id), skipping the popovers and ghosts on top. jsdom
 *  has no `elementsFromPoint`: null there (the geometry decides). */
function nodeUnder(e: { clientX?: number; clientY?: number } | null | undefined): string | null {
  if (!e || typeof e.clientX !== "number" || typeof e.clientY !== "number" || typeof document.elementsFromPoint !== "function") return null;
  for (const el of document.elementsFromPoint(e.clientX, e.clientY)) {
    const id = el.closest(".react-flow__node")?.getAttribute("data-id");
    if (id) return id;
  }
  return null;
}

/** Whether a declared conduit's arc is drawn in the design view (2026-11-20, decluttered): the rail's
 *  Conduits toggle is on, the conduit (its arc) is selected, one of its segments is selected, or the
 *  last Check pinned a finding on it -- a failure is never hidden. Pure. */
export function conduitVisible(s: { on: boolean; selectedKey: string | null; selectedSegments: readonly string[]; findings: ReadonlyMap<string, unknown> }, pairs: ReadonlyArray<{ a: string; b: string }>, key: string): boolean {
  if (s.on || s.selectedKey === key) return true;
  return pairs.some((c) => s.selectedSegments.includes(c.a) || s.selectedSegments.includes(c.b) || s.findings.has(`conduit:${c.a < c.b ? `${c.a}|${c.b}` : `${c.b}|${c.a}`}`));
}

/** A selection a template can be saved from: nodes, segments or a subtree (§5.3). */
export function selectionSavable(sel: Selection): boolean {
  return (sel.kind === "node" && sel.names.length > 0) || (sel.kind === "segment" && sel.names.length > 0) || sel.kind === "subtree";
}

/** Whether a key belongs to the canvas (round 6 item 10): its target is inside the canvas shell, not
 *  in a panel (the rails, a popover, the Add panel, Find, the inspector are React Flow panels), a
 *  dialog, a field or a button. Single-key shortcuts, Space-pan, Delete and Ctrl+A act only then:
 *  typing with the focus elsewhere had toggled labels and tools, and Ctrl+A selected the page. */
export function keyOnCanvas(target: EventTarget | null, shell: HTMLElement | null): boolean {
  const el = target instanceof Element ? target : null;
  if (!el || !shell || !shell.contains(el)) return false;
  if (/^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(el.tagName) || (el as HTMLElement).isContentEditable) return false;
  return !el.closest(".react-flow__panel, [role=dialog], [data-testid=drop-popover], [data-testid=context-menu]");
}

type Box = { x: number; y: number; w: number; h: number };

/** Where a card clicked with nothing selected lands (round 6 item 4): the centre of a `w` x `h` box
 *  at `at` when that box is clear of every box in `boxes` (with `gap` around it), else the nearest
 *  clear spot on rings of grid steps around it. Never a hit-test: a click with no selection always
 *  places on the pane. */
export function freeSpotNear(boxes: readonly Box[], at: { x: number; y: number }, w: number, h: number, gap = 24): { x: number; y: number } {
  const clear = (c: { x: number; y: number }) => boxes.every((b) => c.x + w / 2 + gap <= b.x || c.x - w / 2 - gap >= b.x + b.w || c.y + h / 2 + gap <= b.y || c.y - h / 2 - gap >= b.y + b.h);
  if (clear(at)) return { x: Math.round(at.x), y: Math.round(at.y) };
  const sx = w + gap;
  const sy = h + gap;
  for (let r = 1; r <= 40; r++) {
    const ring: Array<{ x: number; y: number }> = [];
    for (let i = -r; i <= r; i++) for (let j = -r; j <= r; j++) if (Math.max(Math.abs(i), Math.abs(j)) === r) ring.push({ x: at.x + i * sx, y: at.y + j * sy });
    ring.sort((a, b) => Math.hypot(a.x - at.x, a.y - at.y) - Math.hypot(b.x - at.x, b.y - at.y));
    const hit = ring.find(clear);
    if (hit) return { x: Math.round(hit.x), y: Math.round(hit.y) };
  }
  return { x: Math.round(at.x), y: Math.round(at.y) };
}

/** The boxes a free spot must clear: every leaf node on the canvas (a site fold that holds others is not one), in flow coordinates. */
function leafBoxes(nodes: readonly CanvasNode[]): Box[] {
  const parents = new Set(nodes.map((n) => n.parentId).filter(Boolean));
  return nodes.flatMap((n) => {
    if (parents.has(n.id) || n.hidden) return [];
    const at = absolutePosition(nodes as CanvasNode[], n.id) ?? n.position;
    const w = n.measured?.width ?? n.width ?? 0;
    const h = n.measured?.height ?? n.height ?? 0;
    return w && h ? [{ x: at.x, y: at.y, w, h }] : [];
  });
}

/** How far (screen px) a router's drop line must be dragged before its release re-homes the leg. */
export const REHOME_MIN_DRAG = 8;

/** The segment a released leg drag re-homes to, or null (round 6 item 2): only a real drag -- the
 *  pointer moved REHOME_MIN_DRAG or more since the press -- onto another segment. A click on a drop
 *  line where it crosses another segment's box had re-homed the leg (live: n9k-tor's c3850-lan leg
 *  moved onto a new switch's eng-lan, which a Remove segment then took with it). */
export function rehomeOnRelease(d: { segment: string; down: { x: number; y: number } }, up: { x: number; y: number }, over: string | null): string | null {
  if (!over || over === d.segment) return null;
  return Math.hypot(up.x - d.down.x, up.y - d.down.y) >= REHOME_MIN_DRAG ? over : null;
}

export function segmentAt(nodes: ReadonlyArray<Pick<CanvasNode, "id" | "position" | "parentId" | "data" | "width" | "height" | "measured">>, at: { x: number; y: number }): string | null {
  for (const n of nodes) {
    if (n.data.kind !== "segment") continue;
    const abs = absolutePosition(nodes, n.id);
    const w = n.measured?.width ?? n.width ?? 0;
    const h = n.measured?.height ?? n.height ?? 0;
    if (abs && at.x >= abs.x && at.x <= abs.x + w && at.y >= abs.y && at.y <= abs.y + h) return n.data.name;
  }
  return null;
}

/** The two-octet site prefix of the implied switch or site fold nearest ABOVE `at` whose span covers its x
 *  (where a drop "under a site" lands), or null. Pure. */
export function siteAbove(nodes: ReadonlyArray<Pick<CanvasNode, "id" | "position" | "parentId" | "data" | "width" | "height" | "measured">>, at: { x: number; y: number }): string | null {
  let best: { y: number; prefix: string } | null = null;
  for (const n of nodes) {
    if (n.parentId) continue;
    const d = n.data;
    const prefix = d.kind === "segment" ? twoOctetPrefix(d.cidr) : d.kind === "overflow" && d.siteKey.startsWith("site:") ? d.siteKey.slice(d.siteKey.indexOf("|") + 1) : null;
    if (!prefix) continue;
    const w = n.measured?.width ?? n.width ?? 0;
    if (at.x < n.position.x || at.x > n.position.x + w || n.position.y > at.y) continue;
    if (!best || n.position.y > best.y) best = { y: n.position.y, prefix };
  }
  return best?.prefix ?? null;
}

/** Where a carried subtree copy would land at `at` (§6.3): onto a device not in the subtree (a
 *  trunk), else parked there -- re-allocated under the site above when that site's prefix is not
 *  one the subtree's segments already sit in. Pure. */
export function carryTarget(nodes: Parameters<typeof deviceAt>[0], at: { x: number; y: number }, inSubtree: readonly string[], prefixes: readonly string[]): { attachTo: string } | { prefix: string | null } {
  const device = deviceAt(nodes, at);
  if (device && !inSubtree.includes(device)) return { attachTo: device };
  const site = siteAbove(nodes, at);
  return { prefix: site && !prefixes.includes(site) ? site : null };
}

/** What a canvas node is to the connect gesture (`edit/connect.ts`). */
export function connectEndOf(node: Pick<CanvasNode, "data"> | undefined | null): ConnectEnd | null {
  const d = node?.data;
  if (!d) return null;
  if (d.kind === "router") return { kind: "router", name: d.name };
  if (d.kind === "device") return { kind: d.deviceKind === "router" ? "router" : "switch", name: d.name };
  if (d.kind === "host") return { kind: "host", name: d.nodeId };
  if (d.kind === "segment") return { kind: "segment", name: d.name };
  return null;
}

type MenuTarget = Parameters<EditState["onContextMenu"]>[1];
/** What a context menu is about: a node, a leg, a segment, or the empty pane
 *  (with the flow position under the pointer). */
type MenuSubject = MenuTarget | { kind: "pane"; at: { x: number; y: number } };

type Popover = "find" | "traffic" | "palette" | "annotate";

/** The Lab overlay's toggle (targets-and-lab §2.3), off by default, kept per user in this browser. */
/** The rail's Conduits toggle (off by default), per browser. */
const CONDUITS_KEY = "axr-canvas-conduits";
function readConduits(): boolean {
  try {
    return localStorage.getItem(CONDUITS_KEY) === "on";
  } catch {
    return false;
  }
}

const LAB_KEY = "axr-canvas-lab";
function readLab(): boolean {
  try {
    return localStorage.getItem(LAB_KEY) === "on";
  } catch {
    return false;
  }
}

/** The provenance overlay's toggle (§3.3), kept per user in this browser. */
const OVERLAY_KEY = "axr-canvas-overlay";
function readOverlay(): boolean {
  try {
    return localStorage.getItem(OVERLAY_KEY) === "on";
  } catch {
    return false;
  }
}

function CanvasInner({ graph, exportData, placement, onPin, onPinMany, onToggleSite, fan: fanProp, onFan, provFilter = null, provenanceOverlay = true, initialViewport, onViewport, locked: lockedAtStart = false, notes, layoutBar, edit, palette, overlay: dropOverlay, quickAdd, inspector, lab = null, findings = NO_FINDINGS, focus = null, freeLayout = false }: CanvasProps) {
  const colorMode = useAppColorMode();
  const rf = useReactFlow<CanvasNode>();
  const [nodes, setNodes, onNodesChangeBase] = useNodesState<CanvasNode>(placement.nodes);
  const [lockedAll, setLockedAll] = useState(lockedAtStart);
  // ---- the chrome (`SPEC.md` "Shell and chrome"): the rail's tool, which
  // popover is open, which inspector tab is open (null = the tab strip only;
  // a click on a node opens Selection), and the read-only selection.
  // Connect (C, edit mode): a drag from anywhere on a device draws a link instead of moving it; Esc or V returns to Select.
  const [tool, setTool] = useState<"select" | "pan" | "connect">("select");
  // Space held: pan with any button while it is down (a trackpad has no middle button).
  const [spaceHeld, setSpaceHeld] = useState(false);
  useEffect(() => {
    const isField = (t: EventTarget | null) => {
      const el = t as HTMLElement | null;
      return Boolean(el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable));
    };
    const down = (e: KeyboardEvent) => {
      if (e.code === "Space" && !isField(e.target) && keyOnCanvas(e.target, shellRef.current) && !e.repeat) {
        e.preventDefault();
        setSpaceHeld(true);
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === "Space") setSpaceHeld(false);
    };
    const blur = () => setSpaceHeld(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, []);
  const [popover, setPopover] = useState<Popover | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab | null>(null);
  const [roSel, setRoSel] = useState<{ kind: "host" | "router" | "device" | "segment"; id: string } | null>(null);
  const togglePopover = useCallback((which: Popover) => setPopover((cur) => (cur === which ? null : which)), []);
  // ---- node level of detail (`model/detail.ts`): the zoom's bucket from the
  // store (re-renders only on a crossing), hysteresis in state, and the
  // rail's toggle that pins a level or lets the zoom decide.
  const bucket = useStore((st) => zoomBucket(st.transform[2]));
  const [autoLevel, setAutoLevel] = useState<DetailLevel>("full");
  const [detailMode, setDetailMode] = useState<DetailMode>("auto");
  const [labels, setLabels] = useState<LabelsMode>(readLabels);
  useEffect(() => {
    try {
      localStorage.setItem(LABELS_KEY, labels);
    } catch {
      // no storage: the choice lives for the page
    }
  }, [labels]);
  // Site groups folded to their label (rendering rule 3): their segments and chips are hidden.
  const [folded, setFolded] = useState<string[]>([]);
  const toggleFolded = useCallback((key: string) => setFolded((xs) => (xs.includes(key) ? xs.filter((x) => x !== key) : [...xs, key])), []);
  // The fan-out limit (rendering rule 7) and the sites whose fans the operator opened by a click on the tint.
  const [fanN, setFanN] = useState<number>(() => fanProp ?? readFan());
  useEffect(() => {
    try {
      localStorage.setItem(FAN_KEY, fanLabel(fanN));
    } catch {
      // no storage: the choice lives for the page
    }
    onFan?.(fanN);
  }, [fanN]); // eslint-disable-line react-hooks/exhaustive-deps
  // The provenance overlay (§3.3): off, a dot on asserted and authored items; on, every state.
  const [overlayPref, setOverlay] = useState<boolean>(readOverlay);
  // The Lab overlay: chrome over the drawing, never a node and never an edit.
  const [conduitsOn, setConduitsOn] = useState<boolean>(readConduits);
  useEffect(() => {
    try {
      localStorage.setItem(CONDUITS_KEY, conduitsOn ? "on" : "off");
    } catch {
      // per-viewer convenience only
    }
  }, [conduitsOn]);
  const [labOn, setLabOn] = useState<boolean>(readLab);
  useEffect(() => {
    try {
      localStorage.setItem(LAB_KEY, labOn ? "on" : "off");
    } catch {
      // per-viewer convenience only
    }
  }, [labOn]);
  const overlay = provenanceOverlay && overlayPref;
  useEffect(() => {
    try {
      localStorage.setItem(OVERLAY_KEY, overlayPref ? "on" : "off");
    } catch {
      // no storage: the choice lives for the page
    }
  }, [overlayPref]);
  const [fanOpen, setFanOpen] = useState<string[]>([]);
  const toggleFanOpen = useCallback((key: string) => setFanOpen((xs) => (xs.includes(key) ? xs.filter((x) => x !== key) : [...xs, key])), []);
  useEffect(() => {
    if (bucket === "mid") return;
    setAutoLevel((prev) => nextLevel(prev, bucket === "hi" ? 1 : 0));
  }, [bucket]);
  const detail: DetailLevel = detailMode === "auto" ? autoLevel : detailMode;
  // `--inv` on the shell keeps a compact tile's text at a constant screen
  // size (`canvas.css`); written straight to the DOM on every viewport
  // change, so no React render rides on a pan or a zoom.
  const setInv = useCallback((zoom: number) => shellRef.current?.style.setProperty("--inv", invZoom(zoom).toFixed(3)), []);
  useOnViewportChange({ onChange: (v) => setInv(v.zoom), onEnd: (v) => setInv(v.zoom) });
  useEffect(() => setInv(rf.getZoom()), [rf, setInv, placement]);
  const locked = lockedAll || Boolean(edit?.locked);
  const [query, setQuery] = useState("");
  const [findNote, setFindNote] = useState<string | null>(null);
  const [filter, setFilter] = useState<TrafficFilter>(EMPTY_FILTER);
  const [glowSeconds, setGlowSeconds] = useState(String(DEFAULT_GLOW_SECONDS));
  const [glow, setGlow] = useState<Glow>(NO_GLOW);
  const [overlayNote, setOverlayNote] = useState<string | null>(null);
  const glowTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (glowTimer.current) clearTimeout(glowTimer.current);
  }, []);

  // ---- Phase 2 state: grid, snap, attach mode, menus, annotations ----
  const [grid, setGrid] = useState(true);
  const [snap, setSnap] = useState(true);
  const [alt, setAlt] = useState(false);
  const [attachArmed, setAttachArmed] = useState(false);
  const [attachFrom, setAttachFrom] = useState<string | null>(null);
  // "Declare conduit to…": the segment it starts from, until the next segment click (Esc cancels).
  const [conduitFrom, setConduitFrom] = useState<string | null>(null);
  const [showAnnotations, setShowAnnotations] = useState(true);
  const [menu, setMenu] = useState<{ x: number; y: number; target: MenuSubject } | null>(null);
  const shellRef = useRef<HTMLDivElement | null>(null);
  /** The last node a double-click zoomed to (the shell's `data-zoom-target`). */
  const [zoomTarget, setZoomTarget] = useState<string | null>(null);
  const editing = Boolean(edit) && !locked;

  // Keyed on the annotation list, not the edit props as a whole: the node
  // array is rebuilt from this (below), which drops every `selected` flag,
  // and the edit props change on every selection.
  const annotations = edit?.annotations;
  const annotationNodes = useMemo<CanvasNode[]>(() => {
    if (!annotations || !showAnnotations) return [];
    return annotations.filter((a) => !a.hidden).map((a) => ({
      id: `ann:${a.id}`,
      type: "annotation",
      position: { x: a.x, y: a.y },
      width: a.w,
      height: Math.max(a.h, a.kind === "line" ? 2 : 0),
      draggable: !a.locked,
      selectable: true,
      zIndex: -1,
      data: { kind: "annotation", ann: a },
    }));
  }, [annotations, showAnnotations]);
  useEffect(() => setNodes([...placement.nodes, ...annotationNodes]), [placement, annotationNodes, setNodes]);

  // Annotation resizes land in the annotation list when the resize ends.
  const onNodesChange = useCallback(
    (changes: NodeChange<CanvasNode>[]) => {
      onNodesChangeBase(changes);
      if (!edit) return;
      for (const c of changes) {
        if (c.type === "dimensions" && c.id.startsWith("ann:") && c.resizing === false && c.dimensions) {
          const id = c.id.slice(4);
          const dims = c.dimensions;
          edit.onAnnotations(edit.annotations.map((a) => (a.id === id ? { ...a, w: Math.round(dims.width), h: Math.round(dims.height) } : a)));
        }
      }
    },
    [onNodesChangeBase, edit],
  );

  // B4 (2026-11-21): in the free layout a dragged switch carries its hosts, a router the implied
  // switches it alone serves and their hosts, by the same offset; Alt drags the device alone.
  const followers = useRef<{ id: string; from: { x: number; y: number }; ids: Map<string, { x: number; y: number }> } | null>(null);
  const onNodeDragStart = useCallback(
    (e: MouseEvent | TouchEvent | React.MouseEvent, node: CanvasNode) => {
      followers.current = null;
      if (!editing || !edit || !freeLayout || ("altKey" in e && e.altKey) || (node.data.kind !== "device" && node.data.kind !== "router")) return;
      const all = rf.getNodes();
      const ids = dragFollowers(edit.model.te, all, node.data.name).filter((id) => id !== node.id && !all.find((x) => x.id === id)?.selected);
      if (!ids.length) return;
      followers.current = { id: node.id, from: { ...node.position }, ids: new Map(ids.map((id) => [id, { ...all.find((x) => x.id === id)!.position }])) };
    },
    [editing, edit, freeLayout, rf],
  );
  const onNodeDrag = useCallback(
    (_e: MouseEvent | TouchEvent | React.MouseEvent, node: CanvasNode) => {
      const f = followers.current;
      if (!f || f.id !== node.id) return;
      const dx = node.position.x - f.from.x;
      const dy = node.position.y - f.from.y;
      setNodes((ns) => ns.map((n) => {
        const p = f.ids.get(n.id);
        return p ? { ...n, position: { x: p.x + dx, y: p.y + dy } } : n;
      }));
    },
    [setNodes],
  );

  const onNodeDragStop = useCallback(
    (_e: unknown, node: CanvasNode) => {
      // B4: what the device carried lands with it, pinned where it was drawn.
      const f = followers.current;
      followers.current = null;
      if (f && f.id === node.id) {
        const dx = node.position.x - f.from.x;
        const dy = node.position.y - f.from.y;
        const all = rf.getNodes();
        const pins: Record<string, { x: number; y: number }> = {};
        for (const [id, p] of f.ids) {
          const n = all.find((x) => x.id === id);
          const k = n ? pinKeyOf(n) : null;
          if (k && n && !n.parentId) pins[k] = { x: Math.round((p.x + dx) * 100) / 100, y: Math.round((p.y + dy) * 100) / 100 };
        }
        if (Object.keys(pins).length && (dx || dy)) onPinMany(pins);
      }
      if (node.data.kind === "annotation" && edit) {
        const a = node.data.ann;
        edit.onAnnotations(edit.annotations.map((x) => (x.id === a.id ? { ...x, x: Math.round(node.position.x), y: Math.round(node.position.y) } : x)));
        return;
      }
      // A tap's chip moves the tap (§8, 2026-11-09; before the pin-key check: a tap has no pin, and that
      // early return was why a dragged tap never moved): dropped on a router joining two segments, the boundary
      // between them; on a segment, that segment; on a link, a port on its VM end. Elsewhere it springs back.
      if (node.data.kind === "tap") {
        const current = rf.getNodes();
        const moved = current.map((n) => (n.id === node.id ? { ...n, position: node.position } : n));
        const at = absolutePosition(moved, node.id);
        const others = moved.filter((n) => n.id !== node.id);
        const centre = at ? { x: at.x + (node.measured?.width ?? node.width ?? 0) / 2, y: at.y + (node.measured?.height ?? node.height ?? 0) / 2 } : null;
        const index = Number(node.data.id);
        const binding = edit?.model.tap?.bindings.find((b) => b.index === index) ?? null;
        let sel: TapSelector | null = null;
        if (editing && edit && centre) {
          sel = tapDropSelector(others, centre, edit.model.te, () => {
            const edgeId = edgeUnder(_e as unknown as { clientX?: number; clientY?: number });
            return (edgeId ? rf.getEdge(edgeId)?.data : undefined) as TapDropEdge | undefined;
          });
        }
        // The chip goes back to its spot either way; a move redraws it where the tap now sits.
        setNodes((ns) => ns.map((n) => (n.id === node.id ? { ...n, position: current.find((c) => c.id === node.id)?.position ?? n.position } : n)));
        if (sel && binding && !sameSelector(sel, selectorOf(binding))) {
          if (edit?.onRetargetTap) edit.onRetargetTap(index, sel);
          else if (edit?.onMoveTap && sel.scope === "segment" && node.data.scope === "segment") edit.onMoveTap(index, sel.target);
        }
        return;
      }
      const key = pinKeyOf(node);
      if (!key) return;
      const current = rf.getNodes();
      const moved = current.map((n) => (n.id === node.id ? { ...n, position: node.position } : n));
      const at = absolutePosition(moved, node.id);
      if (!at) return;
      // An implied switch drags free on the tree plane: its `segment:` pin is an absolute top-left (epoch 7).
      void onPinMany;
      // A parked device (no link names it) dropped on another device attaches there (§6.3).
      if (editing && edit?.onLink && (node.data.kind === "device" || node.data.kind === "router")) {
        const name = node.data.name;
        const parked = !edit.model.te.links.some((l) => l.a.device === name || l.b.device === name);
        const w = node.measured?.width ?? node.width ?? 0;
        const h = node.measured?.height ?? node.height ?? 0;
        const under = parked ? deviceAt(moved.filter((n) => n.id !== node.id), { x: at.x + w / 2, y: at.y + h / 2 }) : null;
        if (under && under !== name) {
          edit.onLink(under, name);
          return;
        }
      }
      // A host icon dropped on another segment's switch -- an implied one, or a real one (its segment by
      // the §7.1 drop rule) -- moves there; on a switch of a segment it is already on, it just takes the spot.
      if (editing && edit && node.data.kind === "host") {
        const w = node.measured?.width ?? node.width ?? 0;
        const h = node.measured?.height ?? node.height ?? 0;
        const nodeId = node.data.nodeId;
        const t = placeTarget(moved.filter((n) => n.id !== node.id), { x: at.x + w / 2, y: at.y + h / 2 }, edit.model.te);
        const under = t && "segment" in t ? t.segment : null;
        const group = edit.model.te.nodes.find((n) => n.name === nodeId);
        if (under && group && !group.nets.some((l) => l.segment === under)) {
          edit.onMove(nodeId, under);
          return;
        }
      }
      onPin(key, { x: Math.round(at.x * 100) / 100, y: Math.round(at.y * 100) / 100 });
    },
    [rf, onPin, onPinMany, edit, editing],
  );

  // Selection is explicit -- a click, a Shift-click to extend, an edge click,
  // the pane to clear, the marquee for many -- and mirrored into React Flow's
  // own `selected` flags so the drawing agrees with the side panel.
  const select = useCallback(
    (next: Selection, ids: string[]) => {
      if (!edit) return;
      // Compared against the page's CURRENT selection, not the last one sent: the page resets
      // its selection on a reload (a re-cast, a deploy), and the same node must open again.
      if (JSON.stringify(next) !== JSON.stringify(selectionRef.current)) {
        edit.onSelection(next);
        if (next.kind !== "none") setInspectorTab("selection");
      }
      setNodes((ns) => ns.map((n) => (n.selected === ids.includes(n.id) ? n : { ...n, selected: ids.includes(n.id) })));
    },
    [edit, setNodes],
  );
  const selectionRef = useRef<Selection>({ kind: "none" });
  if (edit) selectionRef.current = edit.selection;
  // A subtree selection the page set (after a duplicate) is mirrored into React Flow's flags,
  // so the drawing agrees and the echo in onSelectionChange reads as the subtree.
  const subtreeKey = edit?.selection.kind === "subtree" ? edit.selection.root : null;
  useEffect(() => {
    if (!edit || subtreeKey === null) return;
    const t = subtreeOrNull(edit.model, subtreeKey);
    if (!t) return;
    const ids = new Set([...t.devices.map((d) => (graph.routers.some((r) => r.name === d) ? ID.router(d) : `device:${d}`)), ...t.segments.map(ID.segment), ...t.hosts.map(ID.host)]);
    setNodes((ns) => ns.map((n) => (n.selected === ids.has(n.id) ? n : { ...n, selected: ids.has(n.id) })));
  }, [subtreeKey, edit?.model, graph, setNodes, edit]);
  // A highlight the page asked for (a template's open ports, canvas-add-panel §5.2): selected as a
  // click would select them, once every one of them is drawn; then done.
  const highlightDone = useRef<number | null>(null);
  const highlight = edit?.highlight ?? null;
  useEffect(() => {
    if (!edit || !highlight || highlightDone.current === highlight.n) return;
    const ids = highlight.names.map((n) => (graph.routers.some((r) => r.name === n) ? ID.router(n) : edit.model.te.nodes.find((x) => x.name === n)?.kind === "switch" ? `device:${n}` : ID.host(n)));
    if (!ids.every((id) => nodes.some((x) => x.id === id))) return;
    highlightDone.current = highlight.n;
    select({ kind: "node", names: highlight.names }, ids);
  }, [highlight, nodes, graph, edit, select]);
  /** Alt-click / the menu's Select subtree (§6.1): the device and everything below it, as one selection. */
  const selectSubtree = useCallback(
    (root: string) => {
      if (!edit) return;
      const t = subtreeOrNull(edit.model, root);
      if (!t) return;
      const ids = [...t.devices.map((d) => (graph.routers.some((r) => r.name === d) ? ID.router(d) : `device:${d}`)), ...t.segments.map(ID.segment), ...t.hosts.map(ID.host)];
      select({ kind: "subtree", root }, ids);
    },
    [edit, graph, select],
  );

  // Alt bypasses snap while held; Esc leaves the attach mode, disarms the
  // palette and closes a popover.
  useEffect(() => {
    if (!edit) return;
    const down = (e: KeyboardEvent) => {
      if (e.key === "Alt") setAlt(true);
      if (e.key === "Escape") {
        setTool((t) => (t === "connect" ? "select" : t));
        setCarry(null);
        setAttachArmed(false);
        setAttachFrom(null);
        setConduitFrom(null);
        setMenu(null);
        setPopover(null);
        select({ kind: "none" }, []);
      }
      // Delete removes the selection (nodes, segments, a leg, an annotation)
      // -- never from inside a field, never while the deploy locks the canvas.
      if (e.key === "Delete" || e.key === "Backspace") {
        if (!keyOnCanvas(e.target, shellRef.current)) return;
        const sel = edit.selection;
        if (sel.kind === "annotation") {
          e.preventDefault();
          edit.onAnnotations(edit.annotations.filter((a) => a.id !== sel.id || a.locked));
          select({ kind: "none" }, []);
          return;
        }
        if (locked) return;
        e.preventDefault();
        if (sel.kind === "node") sel.names.forEach((n) => edit.onRemoveNode(n));
        else if (sel.kind === "segment") sel.names.forEach((n) => edit.onRemoveSegment(n));
        else if (sel.kind === "leg") edit.onDetach(sel.node, sel.segment);
        else return;
        select({ kind: "none" }, []);
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.key === "Alt") setAlt(false);
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [edit, select, locked]);

  // The legs take no pointer events (a leg over a box must not catch the
  // box's drag or click), so the pane finds the leg under the pointer: the
  // nearest within 8 screen px. Hover marks it (`.hover` shows its label).
  const legAt = useCallback(
    (clientX: number, clientY: number): string | null => {
      const shell = shellRef.current;
      if (!shell) return null;
      const at = rf.screenToFlowPosition({ x: clientX, y: clientY }, { snapToGrid: false }); // the snap would move the point off the leg
      const legs: Array<{ id: string; pts: Array<{ x: number; y: number }> }> = [];
      for (const g of shell.querySelectorAll<SVGGElement>("g[data-leg]")) {
        const pts = decodePoints(g.dataset["pts"]);
        if (pts.length && g.dataset["leg"]) legs.push({ id: g.dataset["leg"], pts });
      }
      return nearestPolyline(at, legs, 8 / rf.getZoom());
    },
    [rf],
  );
  // A leg is picked where it crosses the pane, a site's tint or a bus's lane
  // (its drops run down the lane's port region): an icon or a router under the
  // pointer wins over the leg (round 2: a leg over a chip's lower half had been
  // selecting the leg's segment).
  const legUnder = useCallback(
    (target: EventTarget | null, clientX: number, clientY: number): string | null => {
      const el = target instanceof Element ? target : null;
      const node = el?.closest(".react-flow__node");
      if (node && !el?.closest('[data-testid="canvas-site"],[data-testid="canvas-segment"]')) return null;
      return legAt(clientX, clientY);
    },
    [legAt],
  );
  const hoveredLeg = useRef<string | null>(null);
  const onShellMouseMove = useCallback(
    (e: React.MouseEvent) => {
      const box = shellRef.current?.getBoundingClientRect();
      pointer.current = { x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0) };
      const id = legUnder(e.target, e.clientX, e.clientY);
      if (id === hoveredLeg.current) return;
      const shell = shellRef.current;
      if (hoveredLeg.current) shell?.querySelector(`g[data-leg="${CSS.escape(hoveredLeg.current)}"]`)?.classList.remove("hover");
      if (id) shell?.querySelector(`g[data-leg="${CSS.escape(id)}"]`)?.classList.add("hover");
      hoveredLeg.current = id;
      shell?.classList.toggle("over-leg", Boolean(id));
    },
    [legUnder],
  );

  // ---- rule 6 (track 4): a router's drop dragged from one bus to another re-homes the leg.
  // The legs take no pointer events, so the shell catches the press over one (by the
  // pane's hit-test), follows the pointer with a rubber line, highlights the bus under
  // it, and on release asks the page to move the attachment. The press is kept from
  // React Flow (no marquee, no pan) by stopping the native mousedown in the capture phase.
  const [legDrag, setLegDrag] = useState<{ node: string; segment: string; hue: string; from: { x: number; y: number }; to: { x: number; y: number }; over: string | null; down: { x: number; y: number } } | null>(null);
  const legDragRef = useRef<typeof legDrag>(null);
  // ---- the connect drag (2026-11-20, round 2): a press on a device's connect zone -- a router's or
  // switch's ring, a host's dots -- or anywhere on a device while the Connect tool is on, draws a
  // rubber line from its icon; released on another device or a segment it makes what
  // `edit/connect.ts` says (a transit, an attach, a link), on the empty pane a router's new LAN. The
  // icon itself stays the move zone. Our own gesture, not React Flow's handle drag: it starts from
  // any zone, and it runs (and is tested) without layout.
  const [wire, setWire] = useState<{ from: string; end: ConnectEnd; down: { x: number; y: number }; start: { x: number; y: number }; to: { x: number; y: number }; over: string | null; moved: boolean } | null>(null);
  const wireRef = useRef<typeof wire>(null);
  wireRef.current = wire;
  // ---- §6.2 / §6.3: Ctrl+D (or the menu) carries a floating copy of the subtree under the cursor;
  // a press drops it -- onto a switch or router (a trunk), or on the canvas (parked where it lands,
  // re-allocated under the site it lands under); Enter parks it in place, Esc or the right button cancels.
  const [carry, setCarry] = useState<{ root: string; label: string; devices: string[]; prefixes: string[]; uplinks: string[]; same: boolean; x: number; y: number; target: ReturnType<typeof carryTarget> | null } | null>(null);
  const carryRef = useRef<typeof carry>(null);
  carryRef.current = carry;
  const pointer = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  const startCarry = useCallback(
    (root: string) => {
      if (!edit || !edit.onDuplicateSubtree || edit.locked) return;
      const t = subtreeOrNull(edit.model, root);
      if (!t) return;
      const label = `copy of ${root} · ${subtreeCount(edit.model, t)}`;
      setCarry({ root, label, devices: t.devices, prefixes: subtreePrefixes(edit.model, root), uplinks: uplinksOf(edit.model, root), same: false, x: pointer.current.x, y: pointer.current.y, target: null });
    },
    [edit],
  );
  const dropCarry = useCallback(
    (clientX: number | null, clientY: number | null) => {
      const c = carryRef.current;
      if (!c || !edit?.onDuplicateSubtree) return;
      setCarry(null);
      const same = c.same && c.uplinks.length > 0;
      if (clientX === null || clientY === null) {
        edit.onDuplicateSubtree(c.root, same ? { sameUplinks: true } : undefined);
        return;
      }
      const at = rf.screenToFlowPosition({ x: clientX, y: clientY }, { snapToGrid: false });
      const t = carryTarget(rf.getNodes(), at, c.devices, c.prefixes);
      if ("attachTo" in t) edit.onDuplicateSubtree(c.root, { attachTo: t.attachTo });
      else edit.onDuplicateSubtree(c.root, { at: { x: at.x - DEVICE_W / 2, y: at.y - DEVICE_H / 2 }, prefix: t.prefix, ...(same ? { sameUplinks: true } : {}) });
    },
    [edit, rf],
  );
  useEffect(() => {
    if (!carry) return;
    const move = (e: PointerEvent | MouseEvent) => {
      const shell = shellRef.current?.getBoundingClientRect();
      const at = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }, { snapToGrid: false });
      const c = carryRef.current;
      const target = c ? carryTarget(rf.getNodes(), at, c.devices, c.prefixes) : null;
      setCarry((d) => (d ? { ...d, x: e.clientX - (shell?.left ?? 0), y: e.clientY - (shell?.top ?? 0), target } : d));
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Enter") {
        e.preventDefault();
        dropCarry(null, null);
      }
      // U: the copy takes the same uplinks as the original (B3), or is parked again.
      if (e.key === "u" || e.key === "U") {
        e.preventDefault();
        setCarry((d) => (d && d.uplinks.length ? { ...d, same: !d.same } : d));
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("keydown", key);
    };
  }, [carry !== null, rf, dropCarry]); // eslint-disable-line react-hooks/exhaustive-deps
  legDragRef.current = legDrag;
  const onShellPointerDownCapture = useCallback(
    (e: React.PointerEvent) => {
      // A press on the canvas gives it the keyboard (round 6 item 10); one in a panel or a field does not.
      const shellEl = shellRef.current;
      if (shellEl && e.target instanceof Element && keyOnCanvas(e.target, shellEl) && document.activeElement !== shellEl) shellEl.focus({ preventScroll: true });
      if (carryRef.current) {
        // The press drops (or, with any other button, cancels) the carried copy, and nothing under it reacts.
        e.stopPropagation();
        e.preventDefault();
        if (e.button === 0) dropCarry(e.clientX, e.clientY);
        else setCarry(null);
        return;
      }
      if (!editing || !edit || e.button !== 0) return;
      if (tool !== "pan" && !spaceHeld) {
        const el = e.target instanceof Element ? e.target : null;
        const nodeEl = el?.closest(".react-flow__node");
        const zone = el?.closest("[data-connect-zone]");
        const nodeId = nodeEl?.getAttribute("data-id") ?? null;
        const node = nodeId && (zone || tool === "connect") ? rf.getNode(nodeId) : undefined;
        const end = connectEndOf(node);
        if (node && nodeId && end && end.kind !== "segment" && end.kind !== "pane") {
          const shell = shellRef.current?.getBoundingClientRect();
          const abs = absolutePosition(rf.getNodes(), nodeId) ?? node.position;
          const icon = iconOf({ type: node.type, kind: node.data.kind, x: abs.x, y: abs.y, w: node.measured?.width ?? node.width ?? 0, h: node.measured?.height ?? node.height ?? 0 });
          const c = rf.flowToScreenPosition({ x: icon.cx, y: icon.cy });
          const at = { x: e.clientX - (shell?.left ?? 0), y: e.clientY - (shell?.top ?? 0) };
          setWire({ from: nodeId, end, down: { x: e.clientX, y: e.clientY }, start: { x: c.x - (shell?.left ?? 0), y: c.y - (shell?.top ?? 0) }, to: at, over: null, moved: false });
          // Kept from React Flow: no node drag, no marquee (the native mousedown is stopped below too).
          e.preventDefault();
          e.stopPropagation();
          return;
        }
      }
      const id = legUnder(e.target, e.clientX, e.clientY);
      const parts = id ? legParts(id) : null;
      if (!parts || parts.kind !== "leg") return;
      const router = rf.getNode(ID.router(parts.node));
      const hue = router?.data.kind === "router" ? router.data.hue : "";
      const shell = shellRef.current?.getBoundingClientRect();
      const port = router ? rf.flowToScreenPosition({ x: router.position.x + (router.measured?.width ?? router.width ?? 0) / 2, y: router.position.y + (router.measured?.height ?? router.height ?? 0) }) : { x: e.clientX, y: e.clientY };
      const from = { x: port.x - (shell?.left ?? 0), y: port.y - (shell?.top ?? 0) };
      const to = { x: e.clientX - (shell?.left ?? 0), y: e.clientY - (shell?.top ?? 0) };
      setLegDrag({ node: parts.node, segment: parts.segment, hue, from, to, over: null, down: { x: e.clientX, y: e.clientY } });
      e.preventDefault();
    },
    [editing, edit, legUnder, rf, dropCarry, tool, spaceHeld],
  );
  const onShellMouseDownCapture = useCallback((e: React.MouseEvent) => {
    if (legDragRef.current || carryRef.current || wireRef.current) {
      e.stopPropagation();
      e.preventDefault();
    }
  }, []);
  const wireOn = wire !== null;
  useEffect(() => {
    if (!wireOn) return;
    const shellEl = shellRef.current;
    /** The node under the pointer (by hit-test where the browser has one, else the event's target), not the one the drag left. */
    const nodeUnder = (e: PointerEvent): string | null => {
      const hit = typeof document.elementFromPoint === "function" ? document.elementFromPoint(e.clientX, e.clientY) : null;
      const el = hit ?? (e.target instanceof Element ? e.target : null);
      const id = el?.closest(".react-flow__node")?.getAttribute("data-id") ?? null;
      return id && id !== wireRef.current?.from ? id : null;
    };
    const lit = (id: string | null) => {
      shellEl?.querySelectorAll(".react-flow__node.cv-wire-over").forEach((n) => n.classList.remove("cv-wire-over"));
      if (id) shellEl?.querySelector(`.react-flow__node[data-id="${CSS.escape(id)}"]`)?.classList.add("cv-wire-over");
    };
    const move = (e: PointerEvent) => {
      const box = shellEl?.getBoundingClientRect();
      const over = nodeUnder(e);
      lit(over);
      setWire((w) => (w ? { ...w, to: { x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0) }, over, moved: w.moved || Math.hypot(e.clientX - w.down.x, e.clientY - w.down.y) > 4 } : w));
    };
    const up = (e: PointerEvent) => {
      const w = wireRef.current;
      lit(null);
      setWire(null);
      if (!w || !edit?.onConnectIntent) return;
      const moved = w.moved || Math.hypot(e.clientX - w.down.x, e.clientY - w.down.y) > 4;
      if (!moved) return; // a press and release in place: the click (React Flow's) selects
      const over = nodeUnder(e);
      const to = over ? connectEndOf(rf.getNode(over)) : null;
      if (to) {
        edit.onConnectIntent(connectIntent(edit.model.te, w.end, to));
        return;
      }
      // Off any node, inside the canvas: a router's new LAN where it was dropped; anything else springs back.
      const hit = typeof document.elementFromPoint === "function" ? document.elementFromPoint(e.clientX, e.clientY) : (e.target instanceof Element ? e.target : null);
      if (over || w.end.kind !== "router" || !hit || !shellEl?.contains(hit) || hit.closest(".react-flow__node")) return;
      const at = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      edit.onConnectIntent(connectIntent(edit.model.te, w.end, { kind: "pane" }), { x: Math.round(at.x), y: Math.round(at.y) });
    };
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        lit(null);
        setWire(null);
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", cancel);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", cancel);
    };
  }, [wireOn, edit, rf]);
  useEffect(() => {
    if (!legDrag) return;
    const move = (e: PointerEvent) => {
      const shell = shellRef.current?.getBoundingClientRect();
      const at = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }, { snapToGrid: false });
      const over = segmentAt(rf.getNodes(), at);
      setLegDrag((d) => (d ? { ...d, to: { x: e.clientX - (shell?.left ?? 0), y: e.clientY - (shell?.top ?? 0) }, over } : d));
    };
    const up = (e: PointerEvent) => {
      const d = legDragRef.current;
      setLegDrag(null);
      if (!d || !edit) return;
      const at = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }, { snapToGrid: false });
      const to = rehomeOnRelease(d, { x: e.clientX, y: e.clientY }, segmentAt(rf.getNodes(), at));
      if (to) edit.onRehome(d.node, d.segment, to);
    };
    const cancel = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLegDrag(null);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", cancel);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", cancel);
    };
  }, [legDrag !== null, rf, edit]); // eslint-disable-line react-hooks/exhaustive-deps

  // A fold opened or closed refits the view once the tree has re-laid out (R5-2, 2026-11-29): when
  // the new drawing no longer fits the view, an animated fit to all of it, padded; below 50 % zoom
  // the router plus the open site's row (or its rail) instead (`canvas/fit.ts` `foldRefitViewport`).
  const pendingFit = useRef<{ key: string } | null>(null);
  const rfStore = useStoreApi();
  useEffect(() => {
    const want = pendingFit.current;
    if (!want) return;
    const t = window.setTimeout(() => {
      pendingFit.current = null;
      const { width, height } = rfStore.getState();
      if (!width || !height) return;
      const next = foldRefitViewport(placement, want.key, { width, height }, rf.getViewport(), { maxZoom: FIT_MAX_ZOOM });
      if (next) void rf.setViewport(next, { duration: 300 });
    }, 60);
    return () => window.clearTimeout(t);
  }, [placement, rf, rfStore]);

  const onNodeClick = useCallback(
    (e: React.MouseEvent, node: CanvasNode) => {
      if (node.data.kind === "overflow") {
        pendingFit.current = { key: node.data.siteKey };
        onToggleSite(node.data.siteKey);
      }
      // The "Not carried" box: a click selects its segments, so they can be found (2026-11-20, round 2).
      if (node.data.kind === "uncarried" && edit) {
        const segs = node.data.segments ?? [];
        if (segs.length) select({ kind: "segment", names: segs, uncarried: true }, segs.map(ID.segment));
        return;
      }
      // A switch's host fold (`+N`, the per-switch host budget) opens or closes in place.
      if (node.data.kind === "hostfold") {
        onToggleSite(node.data.key);
        return;
      }
      const fold = e.target instanceof Element ? e.target.closest<HTMLElement>("[data-site-collapse]") : null;
      if (fold?.dataset["siteCollapse"]) {
        toggleFolded(fold.dataset["siteCollapse"]);
        return;
      }
      if ((node.data.kind === "site" || node.data.kind === "segment") && edit) {
        const leg = legParts(legAt(e.clientX, e.clientY) ?? "");
        if (leg) {
          select({ kind: "leg" as const, node: leg.node, segment: leg.segment }, []);
          return;
        }
      }
      // A click on the tint itself (rule 7): open or close the site's fans.
      if (node.data.kind === "site") {
        if (!legAt(e.clientX, e.clientY)) toggleFanOpen(node.data.key);
        return;
      }
      if (!edit) {
        const d = node.data;
        if (d.kind === "host") setRoSel({ kind: "host", id: d.nodeId });
        else if (d.kind === "router") setRoSel({ kind: "router", id: d.name });
        else if (d.kind === "device") setRoSel({ kind: "device", id: d.name });
        else if (d.kind === "segment") setRoSel({ kind: "segment", id: d.name });
        else return;
        setInspectorTab("selection");
        return;
      }
      const d = node.data;
      const cur = selectionRef.current;
      // "Declare conduit to…" armed: the clicked segment (an implied switch, or the one segment a real switch carries) is its other end.
      if (editing && conduitFrom && edit.onAddConduit && (d.kind === "segment" || d.kind === "device")) {
        const to = d.kind === "segment" ? d.name : switchSegment(edit.model.te, d.name).segment;
        if (to && to !== conduitFrom) {
          edit.onAddConduit(conduitFrom, to);
          setConduitFrom(null);
          return;
        }
      }
      if (d.kind === "tap") {
        select({ kind: "tap", index: Number(d.id) }, [node.id]);
        return;
      }
      if ((d.kind === "router" || d.kind === "device") && e.altKey && editing) {
        selectSubtree(d.name);
        return;
      }
      if (d.kind === "host" || d.kind === "router" || d.kind === "device") {
        const name = d.kind === "host" ? d.nodeId : d.name;
        const names = e.shiftKey && cur.kind === "node" ? [...cur.names.filter((n) => n !== name), name] : [name];
        select({ kind: "node", names }, names.map((n) => (graph.routers.some((r) => r.name === n) ? ID.router(n) : edit.model.te.nodes.find((x) => x.name === n)?.kind === "switch" ? `device:${n}` : ID.host(n))));
      } else if (d.kind === "segment") {
        // While a gesture is armed a segment is its TARGET, not the selection's subject.
        if (!(editing && attachArmed && attachFrom)) {
          const names = e.shiftKey && cur.kind === "segment" ? [...cur.names.filter((n) => n !== d.name), d.name] : [d.name];
          select({ kind: "segment", names }, names.map(ID.segment));
        }
      } else if (d.kind === "annotation") {
        select({ kind: "annotation", id: d.ann.id }, [node.id]);
      }
      if (!editing) return;
      if (node.data.kind === "segment") {
        if (attachArmed && attachFrom) {
          edit.onAttach(attachFrom, node.data.name);
          setAttachFrom(null);
          return;
        }
      }
      if (attachArmed && (node.data.kind === "host" || node.data.kind === "router" || node.data.kind === "device")) {
        const name = node.data.kind === "host" ? node.data.nodeId : node.data.name;
        // The second click of the tool on a node (not a segment) wires a link when a device is at either end (§6.4).
        if (attachFrom && attachFrom !== name && edit.onLink) {
          const kindOf = (n: string) => edit.model.te.nodes.find((x) => x.name === n)?.kind ?? "host";
          if (kindOf(attachFrom) !== "host" || kindOf(name) !== "host") {
            edit.onLink(attachFrom, name);
            setAttachFrom(null);
            return;
          }
        }
        setAttachFrom(name);
      }
    },
    [onToggleSite, toggleFolded, toggleFanOpen, edit, editing, attachArmed, attachFrom, conduitFrom, select, selectSubtree, legAt, graph],
  );

  // A click on a link edge (the device tree, §2.3) selects it for the inspector's link row.
  const onEdgeClick = useCallback(
    (_e: React.MouseEvent, edge: Edge) => {
      const d = edge.data as { kind?: string; index?: number; conduits?: Array<{ a: string; b: string }> } | undefined;
      if (!edit || !d) return;
      // A declared conduit's arc: its (first) conduit.
      if (d.kind === "arc" && d.conduits?.length) {
        const p = d.conduits[0]!;
        const c = edit.model.te.conduits.find((x) => (x.from === p.a && x.to === p.b) || (x.from === p.b && x.to === p.a));
        if (c) {
          select({ kind: "conduit", index: c.index }, []);
          setInspectorTab("selection");
        }
        return;
      }
      if (d.kind !== "link" || typeof d.index !== "number") return;
      select({ kind: "link", index: d.index }, []);
    },
    [edit, select],
  );


  // A marquee selects many at once; a single pick is the click handlers' above.
  const paneCleared = useRef(false);
  const onSelectionChange = useCallback(
    ({ nodes: sel }: { nodes: Node[]; edges: Edge[] }) => {
      if (!edit || sel.length < 2 || paneCleared.current) return;
      // A subtree selection (§6.1) is many nodes by design: React Flow echoing it back (also
      // while the page re-places after a duplicate) is not a marquee. A pane click clears it first.
      if (selectionRef.current.kind === "subtree") return;
      const data = sel.map((n) => n.data as CanvasNode["data"]);
      // Only what the document still has: an undo that took the selected nodes away is echoed back
      // by React Flow before they leave its store, and must not put them back in the selection.
      const te = edit.model.te;
      const hosts = data.filter((d) => d.kind === "host" || d.kind === "router" || d.kind === "device").map((d) => (d.kind === "host" ? d.nodeId : d.kind === "router" || d.kind === "device" ? d.name : "")).filter((n) => te.nodes.some((x) => x.name === n));
      const segs = data.filter((d) => d.kind === "segment").map((d) => (d.kind === "segment" ? d.name : "")).filter((n) => te.segments.some((x) => x.name === n));
      if (hosts.length + segs.length < 2) return;
      const next: Selection = hosts.length ? { kind: "node", names: hosts } : segs.length ? { kind: "segment", names: segs } : { kind: "none" };
      if (JSON.stringify(next) !== JSON.stringify(selectionRef.current)) edit.onSelection(next);
    },
    [edit],
  );

  // A marquee that took a switch and only devices below it is that switch's subtree (§6.1).
  const onSelectionEnd = useCallback(() => {
    if (!edit) return;
    const picked = rf.getNodes().filter((n) => n.selected).flatMap((n) => (n.data.kind === "device" || n.data.kind === "router" ? [n.data.name] : []));
    const root = marqueeSubtree(edit.model, picked);
    if (root) selectSubtree(root);
  }, [edit, rf, selectSubtree]);

  /** Where an Add-panel item lands at `at` (§7.1 drop rules): on the segment or switch under it, on a
   *  router (a new segment under it), else on the empty pane. One path for a drag, a click and the quick-add. */
  const dropItem = useCallback(
    (item: PaletteItem, at: { x: number; y: number }, screen: { x: number; y: number }, hit: string | null = null) => {
      if (!edit || !editing) return;
      const t = placeTarget(rf.getNodes(), at, edit.model.te, hit);
      if (t && "segment" in t) edit.onPlace(item, t.segment, item.count ?? 1, at, t.choices ? { choices: t.choices, via: t.via ?? null } : undefined, screen);
      else edit.onPlace(item, null, item.count ?? 1, at, t ?? undefined, screen);
    },
    [edit, editing, rf],
  );
  /** A card's click (§3): onto the selected segment or device, else on the pane near the centre of the view (never a hit-test). */
  const addHere = useCallback(
    (item: PaletteItem) => {
      if (!edit || !editing) return;
      const box = shellRef.current?.getBoundingClientRect();
      const screen = { x: Math.round((box?.width ?? 800) / 2), y: Math.round((box?.height ?? 600) / 2) };
      const sel = selectionRef.current;
      // The view's centre in flow coordinates: where a card clicked onto a selection falls back to when
      // its switch has no known spot (round 3 item 3a: hosts had landed at the origin, off screen).
      const centre = rf.screenToFlowPosition({ x: (box?.left ?? 0) + screen.x, y: (box?.top ?? 0) + screen.y });
      if (sel.kind === "segment" && sel.names[0]) {
        edit.onPlace(item, sel.names[0], item.count ?? 1, centre, undefined, screen);
        return;
      }
      // A selected switch (B2, 2026-11-21: it had dropped at the view's centre, "on a new segment under
      // agg-1"), host or router is where the card lands, as a drop on it would.
      const on = sel.kind === "node" && sel.names.length === 1 ? placeOnDevice(edit.model.te, sel.names[0]!) : null;
      if (on && !(item.kind === "device" && (item.card === "router" || item.card === "l3switch" || item.card === "switch") && !("router" in on))) {
        if ("segment" in on) edit.onPlace(item, on.segment, item.count ?? 1, centre, on.choices ? { choices: on.choices, via: on.via ?? null } : undefined, screen);
        else edit.onPlace(item, null, item.count ?? 1, centre, on, screen);
        return;
      }
      // Nothing selected (round 6 item 4): never a hit-test of whatever is under the view's centre (a
      // segment there had made it "Switch on c3850-lan", refused; a router, a leg under it). The pane,
      // at a clear spot near the centre, so six clicks make six switches side by side.
      edit.onPlace(item, null, item.count ?? 1, freeSpotNear(leafBoxes(rf.getNodes() as CanvasNode[]), centre, DEVICE_W, DEVICE_H), undefined, screen);
    },
    [edit, editing, rf],
  );
  const addContext = useMemo(() => ({ addHere }), [addHere]);
  // The double-click quick-add (§3): the Add panel's search, at the pointer on the empty canvas.
  const [quick, setQuick] = useState<{ left: number; top: number; at: { x: number; y: number } } | null>(null);
  const onShellDoubleClick = useCallback(
    (e: React.MouseEvent) => {
      if (!edit || !editing || !quickAdd) return;
      const el = e.target as Element | null;
      if (!el?.closest?.(".react-flow__pane") || el.closest(".react-flow__node")) return;
      const box = shellRef.current?.getBoundingClientRect();
      setQuick({ left: e.clientX - (box?.left ?? 0), top: e.clientY - (box?.top ?? 0), at: rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }) });
    },
    [edit, editing, quickAdd, rf],
  );

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      if (!edit || !editing) return;
      const raw = e.dataTransfer.getData(PALETTE_MIME);
      if (!raw) return;
      e.preventDefault();
      let item: PaletteItem & { count?: number };
      try {
        item = JSON.parse(raw) as PaletteItem & { count?: number };
      } catch {
        return;
      }
      const box = shellRef.current?.getBoundingClientRect();
      dropItem(item, rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }), { x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0) }, nodeUnder(e));
    },
    [edit, editing, rf, dropItem],
  );

  const onContextMenu = useCallback<EditState["onContextMenu"]>((e, target) => {
    e.preventDefault();
    e.stopPropagation();
    const shell = (e.currentTarget as HTMLElement).closest(".canvas-shell") as HTMLElement | null;
    const box = shell?.getBoundingClientRect();
    setMenu({ x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0), target });
  }, []);

  const onNodeContextMenu = useCallback(
    (e: React.MouseEvent, node: CanvasNode) => {
      if (node.data.kind !== "site" || !edit) return;
      const leg = legParts(legAt(e.clientX, e.clientY) ?? "");
      if (leg) onContextMenu(e, { kind: "leg" as const, node: leg.node, segment: leg.segment });
    },
    [edit, legAt, onContextMenu],
  );

  const onPaneContextMenu = useCallback(
    (e: MouseEvent | React.MouseEvent) => {
      e.preventDefault();
      const box = shellRef.current?.getBoundingClientRect();
      const leg = legParts(legAt(e.clientX, e.clientY) ?? "");
      const at = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      setMenu({ x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0), target: leg ? { kind: "leg" as const, node: leg.node, segment: leg.segment } : { kind: "pane", at } });
    },
    [rf, legAt],
  );

  // Double-click a segment (or a site) to zoom to it: past the detail
  // threshold the tile expands to its chips.
  // Member chips (§5): open by a double-click, and for every `×N` group past `MEMBERS_ZOOM`
  // (re-rendered only on the crossing); a double-click past it closes one.
  const [membersOpened, setMembersOpened] = useState<ReadonlySet<string>>(() => new Set());
  const [membersClosed, setMembersClosed] = useState<ReadonlySet<string>>(() => new Set());
  const chipsZoom = useStore((st) => st.transform[2] >= MEMBERS_ZOOM);
  const teNodes = edit?.model.te.nodes;
  const membersOpen = useMemo<ReadonlySet<string>>(() => {
    if (!chipsZoom || !teNodes) return membersOpened;
    return new Set([...membersOpened, ...teNodes.filter((n) => n.countValue > 1 && !membersClosed.has(n.name)).map((n) => n.name)]);
  }, [chipsZoom, teNodes, membersOpened, membersClosed]);
  const toggleMembers = useCallback(
    (name: string) => {
      const shown = membersOpen.has(name);
      const flip = (s: ReadonlySet<string>, on: boolean) => { const n = new Set(s); if (on) n.add(name); else n.delete(name); return n; };
      setMembersOpened((s) => flip(s, !shown));
      setMembersClosed((s) => flip(s, shown));
    },
    [membersOpen],
  );
  // Esc folds every open strip back to its `×N` (R4-10), the ones the zoom opened included.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || membersOpen.size === 0) return;
      setMembersOpened(new Set());
      setMembersClosed((s) => new Set([...s, ...membersOpen]));
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
  }, [membersOpen]);
  const onNodeDoubleClick = useCallback(
    (_e: React.MouseEvent, node: CanvasNode) => {
      // R3-8: a double-click anywhere on a `×N` group's icon (not only its badge) opens its member chips.
      if (node.data.kind === "host" && edit) {
        const name = node.data.nodeId;
        const group = edit.model.te.nodes.find((n) => n.name === name);
        if (group && group.countValue > 1) toggleMembers(name);
        return;
      }
      if (node.data.kind !== "segment" && node.data.kind !== "site") return;
      setZoomTarget(node.id);
      void rf.fitView({ nodes: [{ id: node.id }], duration: 300, maxZoom: 1.5, padding: 0.15 });
    },
    [rf, edit, toggleMembers],
  );

  // The edges are controlled, so the selected leg's flag is derived here.
  // The legs are structure and always drawn; an arc is evidence, drawn only
  // while lit by the overlay or touching the selection.
  // The arc a selected conduit is drawn on (its anchors' key).
  const selectedConduitKey = (() => {
    if (edit?.selection.kind !== "conduit") return null;
    const c = edit.model.te.conduits.find((x) => x.index === (edit.selection as { index: number }).index);
    if (!c) return null;
    return (placement.edges.find((e) => e.type === "arc" && (e.data as { conduits?: Array<{ a: string; b: string }> } | undefined)?.conduits?.some((p) => (p.a === c.from && p.b === c.to) || (p.a === c.to && p.b === c.from)))?.data as { key?: string } | undefined)?.key ?? null;
  })();
  const selectedSegments = edit?.selection.kind === "segment" ? edit.selection.names : [];
  const conduitShown = useCallback(
    (pairs: ReadonlyArray<{ a: string; b: string }>, key: string) => conduitVisible({ on: conduitsOn, selectedKey: selectedConduitKey, selectedSegments, findings }, pairs, key),
    [conduitsOn, selectedConduitKey, selectedSegments.join("\n"), findings], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const selectedLegs = edit?.selection.kind === "leg" ? [`leg:${edit.selection.node}>${edit.selection.segment}`, `stub:${edit.selection.node}>${edit.selection.segment}`] : edit?.selection.kind === "link" ? [`link:${edit.selection.index}`] : [];
  const selectedNodes = useMemo(() => nodes.filter((n) => n.selected), [nodes]);
  const scope = useMemo(() => arcScope(selectedNodes, graph, exportData, placement.anchorByName), [selectedNodes, graph, exportData, placement.anchorByName]);
  // Rule 7: a selected router opens every fan it has; a click on a site's tint opens that site's.
  const fansOpen = useMemo(() => {
    const open = new Set(fanOpen);
    for (const n of selectedNodes) if (n.data.kind === "router") open.add(n.data.name);
    return open;
  }, [fanOpen, selectedNodes]);
  const edges = useMemo(() => {
    // The tree folds per carrier (`placeTree`'s `fan`); the bus plane's fan collapse is not applied to its legs.
    const structural = placement.edges.filter((e) => e.type === "leg" && e.data?.kind === "leg");
    void fanOut;
    void fansOpen;
    const others = placement.edges.flatMap((e) => {
      if (e.type === "leg" && e.data?.kind === "leg") return [];
      // A declared conduit in the design view (decluttered): drawn while the Conduits toggle is on, while it
      // or one of its segments is selected, or while the last Check pins a finding on it (never hidden);
      // observed pairs stay evidence.
      if (e.type === "arc") {
        if (e.data?.kind !== "arc") return [];
        if (edit && e.data.arcKind === "asserted") return conduitShown(e.data.conduits ?? [], e.data.key) ? [selectedConduitKey === e.data.key ? { ...e, selected: true } : e] : [];
        return arcShown(e.data.key, scope, glow.arcs) ? [e] : [];
      }
      return [selectedLegs.includes(e.id) ? { ...e, selected: true } : e];
    });
    return [...others, ...structural.map((e) => (selectedLegs.includes(e.id) ? { ...e, selected: true } : e))];
  }, [placement.edges, selectedLegs.join(","), scope, glow.arcs, fanN, fansOpen, Boolean(edit), selectedConduitKey, conduitShown]); // eslint-disable-line react-hooks/exhaustive-deps

  const rehomeTarget = legDrag?.over ?? null;
  // Members (§5): which `×N` groups show their chips (per page), the chip gestures.
  const onToggleMembers = toggleMembers;
  const onSelectMember = useCallback((name: string, index: number) => { if (edit) { edit.onSelection({ kind: "member", node: name, index }); setInspectorTab("selection"); } }, [edit]);
  const onMoveMember = useCallback((from: string, index: number, into: string) => edit?.onMoveMember?.(from, index, into), [edit]);
  const editState = useMemo<EditState | null>(() => (edit ? { model: edit.model, locked, attachArmed, attachFrom, rehomeTarget, onContextMenu, membersOpen, onToggleMembers, onSelectMember, onMoveMember } : null), [edit, locked, attachArmed, attachFrom, rehomeTarget, onContextMenu, membersOpen, onToggleMembers, onSelectMember, onMoveMember]);

  const align = useCallback(
    (axis: "h" | "v") => {
      const current = rf.getNodes();
      // A bus is ranked, not placed: only hosts and routers align.
      const sel = current.filter((n) => n.selected && pinKeyOf(n) && n.data.kind !== "segment");
      if (sel.length < 2) return;
      const abs = sel.map((n) => ({ n, at: absolutePosition(current, n.id)! }));
      const ref = axis === "h" ? Math.min(...abs.map((a) => a.at.y)) : Math.min(...abs.map((a) => a.at.x));
      const moved = new Map<string, { x: number; y: number }>();
      for (const { n, at } of abs) {
        const target = axis === "h" ? { x: at.x, y: ref } : { x: ref, y: at.y };
        moved.set(n.id, target);
        onPin(pinKeyOf(n)!, target);
      }
      setNodes((ns) =>
        ns.map((n) => {
          const t = moved.get(n.id);
          if (!t) return n;
          const parent = n.parentId ? absolutePosition(ns, n.parentId) : null;
          return { ...n, position: parent ? { x: t.x - parent.x, y: t.y - parent.y } : t };
        }),
      );
    },
    [rf, onPin, setNodes],
  );

  const addAnnotation = useCallback(
    (kind: AnnotationKind, where?: { x: number; y: number }) => {
      if (!edit) return;
      const v = rf.getViewport();
      const shell = document.querySelector<HTMLElement>(".canvas-shell");
      const w = shell?.clientWidth || 800;
      const h = shell?.clientHeight || 500;
      const at = where ? { x: Math.round(where.x), y: Math.round(where.y) } : { x: Math.round((-v.x + w / 2) / v.zoom), y: Math.round((-v.y + h / 2) / v.zoom) };
      edit.onAnnotations([...edit.annotations, newAnnotation(kind, at)]);
      setShowAnnotations(true);
    },
    [edit, rf],
  );

  const centreOn = useCallback(
    (id: string) => {
      setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id })));
      void rf.fitView({ nodes: [{ id }], duration: 300, maxZoom: 1.5, padding: 0.4 });
    },
    [rf, setNodes],
  );

  // A finding on an element a fold hides is counted on the fold: a segment behind a `+N more` / site
  // fold (its anchor is the fold), a host behind its switch's `+N` (or its segment's fold).
  const foldFindings = useMemo(() => {
    const out = new Map<string, { count: number; severity: "error" | "warning" }>();
    if (!findings.size) return out;
    const ids = new Set(placement.nodes.map((n) => n.id));
    const drawn = new Set(placement.nodes.map((n) => findingKeyOf(n.data)).filter((k): k is string => k !== null));
    const bump = (id: string, sev: "error" | "warning") => {
      const cur = out.get(id) ?? { count: 0, severity: "warning" as const };
      out.set(id, { count: cur.count + 1, severity: cur.severity === "error" || sev === "error" ? "error" : "warning" });
    };
    const foldOfSegment = (seg: string): string | null => {
      const a = placement.anchorByName[seg];
      return a && a !== seg && ids.has(a) ? a : null;
    };
    for (const [key, pin] of findings) {
      if (drawn.has(key)) continue;
      const n = pin.messages.length;
      for (let i = 0; i < n; i++) {
        if (key.startsWith("segment:")) {
          const f = foldOfSegment(key.slice(8));
          if (f) bump(f, pin.severity);
        } else if (key.startsWith("node:") && edit) {
          const seg = edit.model.te.nodes.find((x) => x.name === key.slice(5))?.nets[0]?.segment;
          if (!seg) continue;
          const f = foldOfSegment(seg);
          const sw = placement.anchorByName[seg] === seg ? ID.segment(seg) : placement.anchorByName[seg];
          const hostFold = sw ? `hostfold:${sw}` : null;
          if (f) bump(f, pin.severity);
          else if (hostFold && ids.has(hostFold)) bump(hostFold, pin.severity);
        }
      }
    }
    return out;
  }, [findings, placement, edit]);

  // A finding clicked in the Checks tab: zoom to the element it names (a link or a transit
  // segment by its two ends). The page has already selected it.
  const focusN = focus?.n ?? 0;
  useEffect(() => {
    if (!focus) return;
    const ids = rf.getNodes().filter((n) => findingKeyOf(n.data) === focus.key).map((n) => n.id);
    if (!ids.length) {
      for (const e of rf.getEdges()) {
        const d = e.data as { kind?: string; index?: number; segment?: string } | undefined;
        const conduitHit = d?.kind === "arc" && (e.data as { conduits?: Array<{ a: string; b: string }> }).conduits?.some((c) => `conduit:${c.a < c.b ? `${c.a}|${c.b}` : `${c.b}|${c.a}`}` === focus.key);
        if ((d?.kind === "link" && `link:${d.index}` === focus.key) || (d?.kind === "seglink" && `segment:${d.segment}` === focus.key) || conduitHit) ids.push(e.source, e.target);
      }
    }
    if (!ids.length) return;
    // Selected on the canvas too (the inspector stays on Checks, so the next finding is one click away).
    const own = rf.getNodes().filter((n) => findingKeyOf(n.data) === focus.key).map((n) => n.id);
    if (own.length) setNodes((ns) => ns.map((n) => ({ ...n, selected: own.includes(n.id) })));
    void rf.fitView({ nodes: ids.map((id) => ({ id })), duration: 300, maxZoom: FIT_MAX_ZOOM, padding: 0.4 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusN]);

  // Round 6 item 9: every node and segment Find (and the Hosts tab) can land on, by name -- the design's
  // te when editing (switches included), else the drawn graph's routers, hosts, devices and segments.
  const candidates = useMemo<NameCandidate[]>(() => {
    if (edit) return [...edit.model.te.nodes.map((n): NameCandidate => ({ kind: n.kind === "router" ? "router" : n.kind === "switch" ? "switch" : "host", name: n.name })), ...edit.model.te.segments.map((s): NameCandidate => ({ kind: "segment", name: s.name }))];
    const devices = placement.nodes.flatMap((n): NameCandidate[] => (n.data.kind === "device" && n.data.deviceKind === "switch" ? [{ kind: "switch", name: n.data.name }] : []));
    return [...graph.routers.map((r): NameCandidate => ({ kind: "router", name: r.name })), ...devices, ...graph.nodes.map((n): NameCandidate => ({ kind: "host", name: n.id })), ...graph.segments.map((s): NameCandidate => ({ kind: "segment", name: s.name }))];
  }, [edit, graph, placement.nodes]);
  const switchRows = useMemo(() => (edit ? edit.model.te.nodes.filter((n) => n.kind === "switch").map((n) => ({ name: n.name, where: carriedBy(edit.model.te, n.name).join(", ") })) : candidates.filter((c) => c.kind === "switch").map((c) => ({ name: c.name, where: "" }))), [edit, candidates]);

  /** Centre on a node or segment by name (round 6 item 9); one a closed fold holds is revealed first --
   *  its segment's `+N more` / site fold, else its switch's host fold opens -- and centred once drawn. */
  const pendingReveal = useRef<{ target: NameCandidate; tries: number } | null>(null);
  const revealNode = useCallback(
    (target: NameCandidate, tries = 0): void => {
      const ids = new Map(placement.nodes.map((n) => [n.id, n]));
      const anchorOf = (seg: string) => placement.anchorByName[seg] ?? null;
      const segOf = (): string | null => {
        if (target.kind === "segment") return target.name;
        const te = edit?.model.te;
        const own = te?.nodes.find((n) => n.name === target.name);
        if (own) return own.nets[0]?.segment ?? (target.kind === "switch" ? (carriedBy(te!, target.name)[0] ?? null) : null);
        const g = graph.nodes.find((n) => n.id === target.name);
        return g?.segment ? (graph.segmentByCidr.get(g.segment)?.name ?? null) : null;
      };
      const seg = segOf();
      const id = target.kind === "router" ? ID.router(target.name) : target.kind === "switch" ? TREE_ID.device(target.name) : target.kind === "host" ? ID.host(target.name) : seg ? (anchorOf(seg) === seg ? ID.segment(seg) : (anchorOf(seg) ?? ID.segment(seg))) : null;
      const drawn = id ? ids.get(id) : undefined;
      if (drawn && drawn.data.kind !== "overflow" && drawn.data.kind !== "hostfold") {
        pendingReveal.current = null;
        centreOn(drawn.id);
        return;
      }
      // Hidden: open what holds it, then try again when the tree is laid out anew.
      const anchor = seg ? anchorOf(seg) : null;
      const fold = anchor ? ids.get(anchor) : undefined;
      const swNode = seg ? (anchor === seg ? ID.segment(seg) : anchor) : null;
      const hostFold = swNode ? ids.get(`hostfold:${swNode}`) : undefined;
      if (tries < 4 && fold?.data.kind === "overflow") {
        pendingReveal.current = { target, tries: tries + 1 };
        onToggleSite(fold.data.siteKey);
      } else if (tries < 4 && target.kind === "host" && hostFold?.data.kind === "hostfold" && !hostFold.data.open) {
        pendingReveal.current = { target, tries: tries + 1 };
        onToggleSite(hostFold.data.key);
      } else {
        pendingReveal.current = null;
        if (drawn) centreOn(drawn.id);
        else if (fold) centreOn(fold.id);
      }
    },
    [placement, edit, graph, centreOn, onToggleSite],
  );
  useEffect(() => {
    const p = pendingReveal.current;
    if (p) revealNode(p.target, p.tries);
  }, [placement, revealNode]);

  const find = useCallback(() => {
    const r = resolveSearch(graph, query);
    if (r.zoom?.level === "host") {
      setFindNote(r.note);
      revealNode({ kind: "host", name: r.zoom.key });
      return;
    }
    if (r.zoom?.level === "segment") {
      setFindNote(r.note);
      const seg = graph.segmentByCidr.get(r.zoom.cidr);
      if (seg) revealNode({ kind: "segment", name: seg.name });
      return;
    }
    // A name, or a piece of one (a switch, a segment): round 6 item 9.
    const byName = findByName(candidates, query);
    setFindNote(byName.hit ? byName.note : r.note);
    if (byName.hit) revealNode(byName.hit);
  }, [graph, query, candidates, revealNode]);

  const applyOverlay = useCallback(() => {
    if (glowTimer.current) clearTimeout(glowTimer.current);
    if (!exportData) {
      setOverlayNote("an authored twin has no observed traffic to overlay");
      return;
    }
    if (isEmptyFilter(filter)) {
      setGlow(NO_GLOW);
      setOverlayNote("set a protocol, port, byte floor or peer");
      return;
    }
    const m = matchTraffic(exportData, graph, filter);
    const arcs = new Set<string>();
    for (const pair of m.pairKeys) {
      const [a, b] = pair.split("|") as [string, string];
      arcs.add(arcKey(placement.anchorByName[a] ?? a, placement.anchorByName[b] ?? b));
    }
    setGlow({ hosts: m.hostIds, arcs });
    const seconds = Math.max(1, Number(glowSeconds) || DEFAULT_GLOW_SECONDS);
    setOverlayNote(`${m.matched} of ${m.total} observed edges match · ${m.hostIds.size} hosts lit for ${seconds}s${m.problems.length ? ` · ${m.problems.join("; ")}` : ""}`);
    glowTimer.current = setTimeout(() => {
      setGlow(NO_GLOW);
      setOverlayNote((n) => (n ? `${n} · faded` : n));
    }, seconds * 1000);
  }, [exportData, filter, graph, glowSeconds, placement]);

  const status = useMemo(() => {
    const parts: string[] = [];
    if (placement.hiddenSegments) parts.push(`${placement.hiddenSegments} segments behind "+N more" tiles`);
    if (placement.siteSegments) parts.push(`${placement.siteSegments} segments in closed site folds`);
    if (placement.hiddenPairs) parts.push(`${placement.hiddenPairs} observed pairs not drawn (the top ${placement.edges.filter((e) => e.type === "arc").length} by volume are)`);
    return parts;
  }, [placement]);

  // Zoom to fit over EVERY node (round 3 item 3b): React Flow's fitView counts only measured nodes.
  const fitAll = useCallback(
    (duration?: number) => {
      const b = allNodesBounds(rf.getNodes());
      const box = shellRef.current?.getBoundingClientRect();
      if (!b || !box || !box.width || !box.height) {
        void rf.fitView({ duration, maxZoom: FIT_MAX_ZOOM });
        return;
      }
      void rf.setViewport(getViewportForBounds(b, box.width, box.height, 0.1, FIT_MAX_ZOOM, 0.1), { duration });
    },
    [rf],
  );

  // The rail's shortcuts: only when the keyboard is on the canvas itself (round 6 item 10), never in a
  // field, a popover, the Add panel, Find or the inspector.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (!keyOnCanvas(e.target, shellRef.current)) return;
      // Ctrl+A on the canvas selects its devices and hosts, never the page's text.
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {
        e.preventDefault();
        const picked = rf.getNodes().filter((n) => n.data.kind === "router" || n.data.kind === "device" || n.data.kind === "host");
        const names = [...new Set(picked.map((n) => (n.data.kind === "host" ? n.data.nodeId : (n.data as { name: string }).name)))];
        if (edit && names.length) select({ kind: "node", names }, picked.map((n) => n.id));
        return;
      }
      // Ctrl+D duplicates the selected subtree (or the selected device's), parked (§6.2).
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d" && edit?.onDuplicateSubtree && !edit.locked) {
        const sel = selectionRef.current;
        const root = sel.kind === "subtree" ? sel.root : sel.kind === "node" && sel.names.length === 1 ? sel.names[0]! : null;
        if (root) {
          e.preventDefault();
          startCarry(root);
        }
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      switch (e.key) {
        case "v": setTool("select"); break;
        case "h": setTool("pan"); break;
        case "c": if (edit && !locked) setTool("connect"); break;
        case "f": fitAll(300); break;
        case "+": case "=": void rf.zoomIn({ duration: 200 }); break;
        case "-": void rf.zoomOut({ duration: 200 }); break;
        case "l": if (!edit?.locked) setLockedAll((l) => !l); break;
        case "d": setDetailMode(nextMode); break;
        case "n": setLabels(nextLabels); break;
        case "o": if (provenanceOverlay) setOverlay((o) => !o); break;
        case "/": e.preventDefault(); togglePopover("find"); break;
        case "t": togglePopover("traffic"); break;
        case "a": if (edit) togglePopover("palette"); break;
        default: return;
      }
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
  }, [rf, edit, locked, togglePopover, provenanceOverlay, startCarry, fitAll, select]);

  const centreOnListed = useCallback((id: string, kind: "host" | "router" | "switch") => revealNode({ kind, name: id }), [revealNode]);

  const viewTools: RailButton[] = [
    { name: "Select", key: "V", icon: <Icon.select />, pressed: tool === "select", onClick: () => setTool("select") },
    { name: "Pan", key: "H, or hold Space", icon: <Icon.pan />, pressed: tool === "pan" || spaceHeld, onClick: () => setTool("pan") },
    { name: "Zoom in", key: "+", icon: <Icon.zoomIn />, onClick: () => void rf.zoomIn({ duration: 200 }) },
    { name: "Zoom out", key: "-", icon: <Icon.zoomOut />, onClick: () => void rf.zoomOut({ duration: 200 }) },
    { name: "Zoom to fit", key: "F", icon: <Icon.fit />, onClick: () => fitAll(300) },
    { name: lockedAll ? "Unlock all" : "Lock all", key: "L", icon: lockedAll ? <Icon.lock /> : <Icon.unlock />, pressed: lockedAll, disabled: Boolean(edit?.locked), onClick: () => setLockedAll((l) => !l) },
    { name: `Node detail: ${detailMode}`, key: "D", icon: detailMode === "auto" ? <Icon.detailAuto /> : detailMode === "full" ? <Icon.detailFull /> : <Icon.detailCompact />, pressed: detailMode !== "auto", onClick: () => setDetailMode(nextMode), testId: "rail-detail" },
    { name: `Labels: ${labels}`, key: "N", icon: Icon.labelsMode(labels), pressed: labels !== "selected", onClick: () => setLabels(nextLabels), testId: "rail-labels" },
    { name: `Fan-out: ${fanLabel(fanN)}`, icon: <Icon.fan />, pressed: fanN !== FAN_DEFAULT, onClick: () => setFanN(nextFan), testId: "rail-fan" },
    ...(provenanceOverlay ? [{ name: overlay ? "Provenance overlay: on" : "Provenance overlay: off", key: "O", icon: <Icon.overlay />, pressed: overlay, onClick: () => setOverlay((o) => !o), testId: "rail-overlay" }] : []),
    ...(edit ? [{ name: conduitsOn ? "Conduits: shown" : "Conduits: hidden (a selected or failing one still shows)", icon: <Icon.conduit />, pressed: conduitsOn, onClick: () => setConduitsOn((v) => !v), testId: "rail-conduits" }] : []),
    ...(lab ? [{ name: labOn ? "Lab overlay: on" : "Lab overlay: off", icon: <Icon.lab />, pressed: labOn, onClick: () => setLabOn((v) => !v), testId: "rail-lab" }] : []),
    { name: "Light up traffic", key: "T", icon: <Icon.light />, pressed: popover === "traffic", onClick: () => togglePopover("traffic") },
    { name: "Find a node", key: "/", icon: <Icon.find />, pressed: popover === "find", onClick: () => togglePopover("find") },
  ];
  const editTools: RailButton[] | null = edit
    ? [
        { name: "Add to the design", key: "A", icon: <Icon.plus />, pressed: popover === "palette", onClick: () => togglePopover("palette"), testId: "rail-add" },
        { name: "Connect", key: "C", icon: <Icon.connect />, pressed: tool === "connect", disabled: !editing, onClick: () => setTool((t) => (t === "connect" ? "select" : "connect")), testId: "rail-connect" },
        { name: attachArmed ? (attachFrom ? `Attach ${attachFrom} → click a segment` : "Attach: click a host") : "Attach", icon: <Icon.attach />, pressed: attachArmed, disabled: !editing, onClick: () => { setAttachArmed((a) => !a); setAttachFrom(null); }, testId: "rail-attach" },
        { name: "Snap to grid", icon: <Icon.snap />, pressed: snap, onClick: () => setSnap((v) => !v), testId: "rail-snap" },
        { name: "Show grid", icon: <Icon.grid />, pressed: grid, onClick: () => setGrid((g) => !g), testId: "rail-grid" },
        { name: "Align horizontally", icon: <Icon.alignH />, disabled: !editing, onClick: () => align("h"), testId: "rail-align-h" },
        { name: "Align vertically", icon: <Icon.alignV />, disabled: !editing, onClick: () => align("v"), testId: "rail-align-v" },
        { name: "Annotate", icon: <Icon.annotate />, pressed: popover === "annotate", onClick: () => togglePopover("annotate"), testId: "rail-annotate" },
      ]
    : null;

  // Fit ONCE, when the first nodes are measured, unless the session kept a
  // viewport; never on an edit (2026-11-05: the view jumped after a placement).
  // Zoom to fit (F) is the explicit way.
  const viewportProps = initialViewport ? { defaultViewport: initialViewport } : {};
  const nodesReady = useNodesInitialized();
  const fitted = useRef(Boolean(initialViewport));
  useEffect(() => {
    if (nodesReady && !fitted.current) {
      fitted.current = true;
      void rf.fitView({ maxZoom: FIT_MAX_ZOOM });
    }
  }, [nodesReady, rf]);

  // Compact keeps the host icons: on the device tree they are the switches' leaves (2026-11-11),
  // bounded by the per-switch host budget; only their captions go (`canvas.css`).
  const shownNodes = useMemo(() => {
    const foldedSites = new Set(folded);
    const hiddenIds = new Set<string>();
    return nodes.map((n) => {
      let out = n;
      if (n.data.kind === "site" && foldedSites.has(n.data.key)) out = { ...out, width: SITE_FOLDED_W, height: SITE_FOLDED_H, data: { ...n.data, collapsed: true } };
      // A parent comes before its children in the placement's order.
      if (n.parentId && (foldedSites.has(n.parentId) || hiddenIds.has(n.parentId))) {
        hiddenIds.add(n.id);
        out = { ...out, hidden: true };
      }
      return out;
    });
  }, [nodes, detail, folded]);

  // The tree plane draws a leg as the straight line between its two boxes
  // (`LegEdge`'s fallback); the gutter routing of the bus plane is gone with it.

  const menuItems = useMemo((): Array<{ label: string; run(): void; danger?: boolean }> => {
    if (!menu) return [];
    const t = menu.target;
    const items: Array<{ label: string; run(): void; danger?: boolean }> = [];
    if (t.kind === "pane") {
      items.push({ label: "Zoom to fit", run: () => fitAll(300) });
      items.push({ label: lockedAll ? "Unlock all" : "Lock all", run: () => setLockedAll((l) => !l) });
      items.push({ label: "Find a node…", run: () => setPopover("find") });
      if (edit && editing) {
        // B6: a multi-selection's Wire… from the pane's menu too.
        const picked = selectionRef.current.kind === "node" ? selectionRef.current.names : [];
        const routersPicked = picked.filter((n) => edit.model.te.nodes.find((x) => x.name === n)?.kind === "router");
        if (routersPicked.length >= 2 && edit.onWireRouters) items.unshift({ label: `Wire ${routersPicked.length} routers… (mesh, chain, ring, hub)`, run: () => edit.onWireRouters!(routersPicked) });
        if (edit.onSaveTemplate && selectionSavable(selectionRef.current)) items.push({ label: "Save as template…", run: () => edit.onSaveTemplate!() });
        items.push({ label: "Add a segment", run: () => edit.onAddSegment(segmentAt(rf.getNodes(), t.at) ?? undefined) });
        items.push({ label: "Annotate here (text)", run: () => addAnnotation("text", t.at) });
        items.push({ label: "Annotate here (rect)", run: () => addAnnotation("rect", t.at) });
      }
      return items;
    }
    if (!edit) return [];
    if (t.kind === "host" || t.kind === "router") {
      const group = edit.model.te.nodes.find((n) => n.name === t.name);
      // B3: two or more routers selected (this one among them) -- wire them as a chain, ring, mesh or hub.
      const picked = selectionRef.current.kind === "node" ? selectionRef.current.names : [];
      const routersPicked = picked.filter((n) => edit.model.te.nodes.find((x) => x.name === n)?.kind === "router");
      // B6 (2026-11-21): first in the menu, so it is found -- on any device of the multi-selection.
      if (group && (group.kind === "router" || group.kind === "switch") && routersPicked.length >= 2 && picked.includes(t.name) && edit.onWireRouters) items.push({ label: `Wire ${routersPicked.length} routers… (mesh, chain, ring, hub)`, run: () => edit.onWireRouters!(routersPicked) });
      if (edit.onSaveTemplate && selectionSavable(selectionRef.current)) items.push({ label: "Save as template…", run: () => edit.onSaveTemplate!() });
      if (group && (group.kind === "switch" || group.kind === "router")) items.push({ label: "Select subtree", run: () => selectSubtree(t.name) });
      if (group && (group.kind === "switch" || group.kind === "router") && edit.onDuplicateSubtree) items.push({ label: "Duplicate subtree (Ctrl+D)", run: () => startCarry(t.name) });
      items.push({
        label: "Attach to a segment… (then click one)",
        run: () => {
          setAttachArmed(true);
          setAttachFrom(t.name);
        },
      });
      for (const leg of group?.nets ?? []) items.push({ label: `Detach from ${leg.segment}`, run: () => edit.onDetach(t.name, leg.segment) });
      items.push({ label: `Remove ${t.name}`, run: () => edit.onRemoveNode(t.name), danger: true });
    } else if (t.kind === "leg") {
      items.push({ label: `Detach ${t.node} from ${t.segment}`, run: () => edit.onDetach(t.node, t.segment), danger: true });
    } else if (t.kind === "segment") {
      if (attachArmed && attachFrom) items.push({ label: `Attach ${attachFrom} here`, run: () => edit.onAttach(attachFrom, t.name) });
      if (edit.onInsertSwitch) items.push({ label: "Insert switch", run: () => edit.onInsertSwitch!(t.name) });
      if (edit.onAddConduit) items.push({ label: "Declare conduit to… (then click the other segment)", run: () => setConduitFrom(t.name) });
      items.push({ label: "Add a segment in this site", run: () => edit.onAddSegment(t.name) });
      items.push({ label: `Remove segment ${t.name}`, run: () => edit.onRemoveSegment(t.name), danger: true });
    }
    return items;
  }, [menu, edit, editing, attachArmed, attachFrom, lockedAll, rf, addAnnotation, startCarry, fitAll]);

  return (
    <FindingsContext.Provider value={findings}>
    <FoldFindingsContext.Provider value={foldFindings}>
    <GlowContext.Provider value={glow}>
      <EditContext.Provider value={editState}>
      <AddContext.Provider value={editing ? addContext : null}>
      <DetailContext.Provider value={detail}>
      <LabelsContext.Provider value={labels}>
      <OverlayContext.Provider value={overlay}>
      <ProvFilterContext.Provider value={provFilter}>
        <div
          ref={shellRef}
          tabIndex={-1}
          onMouseMove={onShellMouseMove}
          onPointerDownCapture={onShellPointerDownCapture}
          onMouseDownCapture={onShellMouseDownCapture}
          className={`canvas-shell${editing ? " editing" : ""}${attachArmed ? " attaching" : ""}${wire ? " connecting" : ""}${tool === "connect" ? " connect-tool" : ""}${detail === "compact" ? " compact" : ""}${legDrag ? " rehoming" : ""}${carry ? " carrying" : ""}${overlay ? " overlay" : ""}`}
          data-testid="canvas"
          data-overlay={overlay ? "on" : "off"}
          data-zoom-target={zoomTarget ?? undefined}
          data-detail={detail}
          data-detail-mode={detailMode}
          data-panning={tool === "pan" || spaceHeld ? "true" : "false"}
          data-tool={tool}
          data-locked={locked ? "true" : "false"}
          data-color-mode={colorMode}
          data-mode={edit ? (locked ? "view" : "edit") : "readonly"}
          onClick={() => setMenu(null)}
          onDoubleClick={onShellDoubleClick}
        >
          {editing && dropOverlay ? dropOverlay : null}
          {editing && quick && quickAdd ? (
            <div className="cv-quick-add" style={{ left: quick.left, top: quick.top }} data-testid="quick-add" onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}>
              {quickAdd(
                (item) => {
                  const q = quick;
                  setQuick(null);
                  dropItem(item, q.at, { x: q.left, y: q.top });
                },
                () => setQuick(null),
              )}
            </div>
          ) : null}
          {lab && labOn ? (
            <LabOverlay
              lab={lab}
              taps={shownNodes.filter((n) => n.data.kind === "tap").map((n) => ({ nodeId: n.id, sensors: (n.data as { sensors?: string[] }).sensors ?? [] }))}
              version={shownNodes}
            />
          ) : null}
          <ReactFlow<CanvasNode>
            nodes={shownNodes}
            edges={edges}
            onNodesChange={onNodesChange}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            colorMode={colorMode}
            nodesDraggable={!locked && tool !== "connect"}
            nodesConnectable={false}
            elementsSelectable
            panOnDrag={tool === "pan" || spaceHeld ? true : [1]}  // select mode: middle button pans; the right button is the pane menu
            selectionOnDrag={tool === "select" && !spaceHeld}
            selectionMode={SelectionMode.Partial}
            deleteKeyCode={null}
            zoomOnDoubleClick={false}
            minZoom={0.1}
            maxZoom={2.5}
            snapToGrid={editing && snap && !alt}
            snapGrid={[GRID, GRID]}
            onNodeDragStart={onNodeDragStart}
            onNodeDrag={onNodeDrag}
            onNodeDragStop={onNodeDragStop}
            onNodeClick={onNodeClick}
            onEdgeClick={onEdgeClick}
            onSelectionChange={onSelectionChange}
            onSelectionEnd={onSelectionEnd}
            onDrop={onDrop}
            onDragOver={(e) => {
              if (editing) {
                e.preventDefault();
                e.dataTransfer.dropEffect = "copy";
              }
            }}
            onPaneClick={(e) => {
              setMenu(null);
              // A multi-selection is always cleared by a click on the canvas (B9, 2026-11-21): no leg
              // under the pointer takes the click instead, and React Flow echoing the old set back
              // in the same tick is ignored (`paneCleared`).
              const cur = selectionRef.current;
              const multi = cur.kind === "subtree" || ((cur.kind === "node" || cur.kind === "segment") && cur.names.length > 1);
              const leg = multi ? null : legParts(legAt(e.clientX, e.clientY) ?? "");
              if (multi) {
                paneCleared.current = true;
                requestAnimationFrame(() => (paneCleared.current = false));
              }
              select(leg ? { kind: "leg" as const, node: leg.node, segment: leg.segment } : { kind: "none" }, []);
            }}
            onNodeContextMenu={onNodeContextMenu}
            onPaneContextMenu={onPaneContextMenu}
            onNodeDoubleClick={onNodeDoubleClick}
            onMoveEnd={(_e, v) => onViewport(v)}
            proOptions={{ hideAttribution: true }}
            {...viewportProps}
          >
            {grid ? <Background gap={GRID} /> : null}
            <MiniMap pannable zoomable nodeStrokeWidth={2} position="bottom-right" />
            <Panel position="top-left" className="cv-chrome-left">
              <Rail view={viewTools} edit={editTools}>
                {popover === "find" ? (
                  <Popover title="Find a node" onClose={() => setPopover(null)} testId="popover-find">
                    <form
                      className="row"
                      onSubmit={(e) => {
                        e.preventDefault();
                        find();
                      }}
                    >
                      <input type="text" aria-label="Find node" placeholder="name, address, role or CIDR" value={query} onChange={(e) => setQuery(e.target.value)} autoFocus />
                      <button type="submit">Find</button>
                    </form>
                    {findNote ? <p className="muted" role="status">{findNote}</p> : null}
                  </Popover>
                ) : null}
                {popover === "traffic" ? (
                  <Popover title="Light up traffic" onClose={() => setPopover(null)} testId="popover-traffic">
                    <form
                      className="cv-overlay"
                      aria-label="Traffic overlay"
                      onSubmit={(e) => {
                        e.preventDefault();
                        applyOverlay();
                      }}
                    >
                      <label className="cv-field"><span className="cv-field-label">Protocol</span><input type="text" aria-label="Protocol" placeholder="tcp, udp…" value={filter.proto} onChange={(e) => setFilter({ ...filter, proto: e.target.value })} /></label>
                      <label className="cv-field"><span className="cv-field-label">Port</span><input type="text" aria-label="Port" placeholder="443" value={filter.port} onChange={(e) => setFilter({ ...filter, port: e.target.value })} /></label>
                      <label className="cv-field"><span className="cv-field-label">Minimum bytes</span><input type="text" aria-label="Minimum bytes" placeholder="bytes ≥" value={filter.minBytes} onChange={(e) => setFilter({ ...filter, minBytes: e.target.value })} /></label>
                      <label className="cv-field"><span className="cv-field-label">Peer</span><input type="text" aria-label="Peer" placeholder="address or prefix" value={filter.peer} onChange={(e) => setFilter({ ...filter, peer: e.target.value })} /></label>
                      <div className="row">
                        <label className="cv-count">
                          for
                          <input type="text" aria-label="Glow seconds" value={glowSeconds} onChange={(e) => setGlowSeconds(e.target.value)} className="cv-seconds" />
                          s
                        </label>
                        <button type="submit" className="primary">Light up</button>
                      </div>
                    </form>
                    {overlayNote ? <p className="muted" role="status" data-testid="overlay-note">{overlayNote}</p> : null}
                  </Popover>
                ) : null}
                {popover === "palette" && palette ? (
                  <Popover title="Add to the design" onClose={() => setPopover(null)} wide testId="popover-palette">
                    {palette}
                  </Popover>
                ) : null}
                {popover === "annotate" && edit ? (
                  <Popover title="Annotate" onClose={() => setPopover(null)} testId="popover-annotate">
                    <div className="row" aria-label="Annotations">
                      <button type="button" onClick={() => addAnnotation("text")}>text</button>
                      <button type="button" onClick={() => addAnnotation("rect")}>rect</button>
                      <button type="button" onClick={() => addAnnotation("ellipse")}>ellipse</button>
                      <button type="button" onClick={() => addAnnotation("line")}>line</button>
                    </div>
                    <div className="row">
                      <button type="button" aria-pressed={!showAnnotations} onClick={() => setShowAnnotations((v) => !v)}>
                        {showAnnotations ? "Hide all" : "Show annotations"}
                      </button>
                    </div>
                    <p className="muted">a new annotation lands at the viewport's centre; drag it, resize it, and edit its text in the inspector</p>
                  </Popover>
                ) : null}
              </Rail>
            </Panel>
            <Panel position="top-right" className="cv-chrome-right">
              <Inspector
                open={inspectorTab}
                onOpen={setInspectorTab}
                selection={inspector ? inspector.selection : <ReadOnlySelection graph={graph} sel={roSel} placement={placement} />}
                graph={graph}
                onCentre={centreOnListed}
                switches={switchRows}
                notes={notes}
                checks={inspector?.checks ?? null}
                checksBadge={inspector?.checksBadge ?? null}
                hasSelection={edit ? edit.selection.kind !== "none" : roSel !== null}
              />
            </Panel>
            {status.length ? (
              <Panel position="bottom-left" className="cv-chrome-bottom">
                <StatusStrip lines={status} />
              </Panel>
            ) : null}
            {layoutBar ? (
              <Panel position="bottom-center" className="cv-chrome-layout">
                {layoutBar}
              </Panel>
            ) : null}
          </ReactFlow>
          {legDrag ? (
            <svg className="cv-rubber" aria-hidden="true" data-testid="rehome-rubber" data-over={legDrag.over ?? undefined}>
              <line x1={legDrag.from.x} y1={legDrag.from.y} x2={legDrag.to.x} y2={legDrag.to.y} style={{ stroke: legDrag.hue || "var(--accent)" }} />
              <circle cx={legDrag.to.x} cy={legDrag.to.y} r={4} style={{ fill: legDrag.hue || "var(--accent)" }} />
            </svg>
          ) : null}
          {wire && wire.moved ? (
            <svg className="cv-rubber" aria-hidden="true" data-testid="connect-rubber" data-over={wire.over ?? undefined}>
              <line x1={wire.start.x} y1={wire.start.y} x2={wire.to.x} y2={wire.to.y} style={{ stroke: "var(--accent)" }} />
              <circle cx={wire.to.x} cy={wire.to.y} r={4} style={{ fill: "var(--accent)" }} />
            </svg>
          ) : null}
          {wire && wire.moved && edit ? <WireHint te={edit.model.te} from={wire.end} over={wire.over ? connectEndOf(rf.getNode(wire.over)) : null} /> : null}
          {conduitFrom ? <div className="cv-rehome-hint muted" role="status" data-testid="conduit-hint">conduit from {conduitFrom}: click the other segment · Esc cancels</div> : null}
          {legDrag ? <div className="cv-rehome-hint muted" role="status">{legDrag.over && legDrag.over !== legDrag.segment ? `drop: ${legDrag.node} ${legDrag.segment} → ${legDrag.over}` : `drag ${legDrag.node}'s ${legDrag.segment} port onto another bus · Esc cancels`}</div> : null}
          {carry ? (
            <div className="cv-carry-ghost" role="status" data-testid="carry-ghost" data-target={carry.target ? ("attachTo" in carry.target ? `device:${carry.target.attachTo}` : `park:${carry.target.prefix ?? ""}`) : undefined} style={{ left: carry.x + 14, top: carry.y + 14 }}>
              <strong>{carry.label}</strong>
              <span>{carry.target && "attachTo" in carry.target ? `drop: trunk it from ${carry.target.attachTo}` : `drop: ${carry.same && carry.uplinks.length ? `place it here with the same uplinks (${carry.uplinks.join(", ")})` : "park it here (not attached)"}${carry.target && carry.target.prefix ? `, re-allocated under ${carry.target.prefix}` : ""} · or on a switch or router`}</span>
              <span className="muted" data-testid="carry-keys">{carry.uplinks.length ? `U: ${carry.same ? "parked instead" : `same uplinks as the original (${carry.uplinks.join(", ")})`} · ` : ""}Enter {carry.same && carry.uplinks.length ? "places" : "parks"} it in place · Esc cancels</span>
            </div>
          ) : null}
          {menu && menuItems.length ? (
            <ul className="cv-menu" role="menu" style={{ left: menu.x, top: menu.y }} data-testid="context-menu">
              {menuItems.map((m) => (
                <li key={m.label} role="menuitem">
                  <button
                    type="button"
                    className={m.danger ? "danger" : undefined}
                    onClick={(e) => {
                      e.stopPropagation();
                      setMenu(null);
                      m.run();
                    }}
                  >
                    {m.label}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      </ProvFilterContext.Provider>
      </OverlayContext.Provider>
      </LabelsContext.Provider>
      </DetailContext.Provider>
      </AddContext.Provider>
      </EditContext.Provider>
    </GlowContext.Provider>
    </FoldFindingsContext.Provider>
    </FindingsContext.Provider>
  );
}

/** The inspector's Selection tab without an editor (a cast or authored
 *  twin): the clicked host's or segment's facts, read from the graph. */
function ReadOnlySelection({ graph, sel, placement }: { graph: ConsoleGraph; sel: { kind: "host" | "router" | "device" | "segment"; id: string } | null; placement: Placement }) {
  if (!sel) return <p className="muted">click a host, a router, a switch or a segment</p>;
  if (sel.kind === "device") {
    const drawn = placement.nodes.find((n) => n.id === `device:${sel.id}`)?.data;
    const dd = drawn?.kind === "device" ? drawn : null;
    return (
      <div className="cv-ro" data-testid="ro-device">
        <h3 className="mono">{dd ? <span className="cv-hue-swatch" style={{ background: dd.hue }} aria-hidden="true" /> : null}{sel.id}</h3>
        <dl className="facts">
          <dt>kind</dt><dd>{dd?.deviceKind ?? "switch"}{dd?.role ? ` · ${dd.role}` : ""}</dd>
          <dt>ports</dt><dd className="mono">{dd?.ports.join(", ") || "none"}</dd>
          <dt>segments</dt><dd className="mono">{dd?.segments.join(", ") || "none"}</dd>
          <dt>provenance</dt><dd>{dd?.source ?? "authored"}</dd>
        </dl>
      </div>
    );
  }
  if (sel.kind === "segment") {
    const seg = graph.segmentByName.get(sel.id);
    if (!seg) return <p className="muted">segment {sel.id} is not in the graph</p>;
    return (
      <div className="cv-ro" data-testid="ro-segment">
        <h3 className="mono">{seg.name}</h3>
        <dl className="facts">
          <dt>observed</dt><dd className="mono">{seg.observedCidr}</dd>
          {seg.deployedCidr ? <><dt>deployed</dt><dd className="mono">{seg.deployedCidr}</dd></> : null}
          <dt>hosts</dt><dd>{seg.hostCount}{seg.ghostCount ? ` (${seg.ghostCount} ghosts)` : ""}</dd>
          {seg.zoneType ? <><dt>zone</dt><dd>{seg.zoneType}</dd></> : null}
        </dl>
      </div>
    );
  }
  if (sel.kind === "router") {
    const r = graph.routers.find((x) => x.name === sel.id);
    const drawn = placement.nodes.find((n) => n.id === ID.router(sel.id))?.data;
    const rd = drawn?.kind === "router" ? drawn : null;
    return (
      <div className="cv-ro" data-testid="ro-router">
        <h3 className="mono">{rd ? <span className="cv-hue-swatch" style={{ background: rd.hue }} aria-hidden="true" /> : null}{sel.id}</h3>
        <dl className="facts">
          <dt>ports</dt><dd>{r ? r.segments.join(", ") : "none"}</dd>
          {rd?.uplink || rd?.crossing ? <><dt>WAN</dt><dd>{rd.uplink ? "the config's uplink" : "the gateway by observed crossing traffic"}</dd></> : null}
          {rd?.crossing ? <><dt>crossing</dt><dd data-testid="ro-crossing">{crossingText(rd.crossing)}</dd></> : null}
        </dl>
      </div>
    );
  }
  const n: GraphNode | undefined = graph.nodeById.get(sel.id);
  if (!n) return <p className="muted">{sel.id} is not in the graph</p>;
  return (
    <div className="cv-ro" data-testid="ro-host">
      <h3 className="mono">{n.address ?? n.id}</h3>
      <dl className="facts">
        <dt>key</dt><dd className="mono">{n.id}</dd>
        <dt>segment</dt><dd className="mono">{n.segment ?? "unplaced"}</dd>
        <dt>role</dt><dd>{n.role ?? <span className="muted">not discovered</span>}{n.roleEvidenceClass ? <span className="muted"> · {n.roleEvidenceClass}</span> : null}</dd>
        {n.listenPorts.length ? <><dt>listens</dt><dd className="mono">{n.listenPorts.join(", ")}</dd></> : null}
        {n.occupancy !== null ? <><dt>occupancy</dt><dd>{Math.round(n.occupancy * 100)}%</dd></> : null}
        {n.isGhost ? <><dt>ghost</dt><dd>{n.ghostReasons.join(", ")}</dd></> : null}
      </dl>
    </div>
  );
}

/** The live hint while a handle is dragged (B1): what the drop would make, from the node under the
 *  pointer (or the empty pane). */
/** The connect drag's live hint: what dropping here would make (`edit/connect.ts`), or why not. */
function WireHint({ te, from, over }: { te: DocModel["te"]; from: ConnectEnd; over: ConnectEnd | null }) {
  const i = connectIntent(te, from, over ?? { kind: "pane" });
  // Off a device, only a router makes something (a new LAN); anything else just springs back.
  const text = !over && from.kind !== "router" && from.kind !== "pane" ? `drop ${from.name} on a router, a switch or a segment · Esc cancels` : intentHint(i);
  return (
    <div className={`cv-rehome-hint cv-connect-hint${i.kind === "refused" ? " refused" : ""}`} role="status" data-testid="connect-hint" data-intent={i.kind}>
      {text}
    </div>
  );
}
