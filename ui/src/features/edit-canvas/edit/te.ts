/**
 * The twin config (`te.yaml`) as the canvas reads and edits it: segments,
 * node groups and their attachments (`net` / `nets[]`), read from the
 * working document's text, and the edits written back as LINE SPLICES so
 * every untouched line stays byte-for-byte (`yaml.ts`). The engine's loader
 * (`axrange.twinconfig`) is the authority on the file's meaning; this module
 * knows only the fields the canvas draws and changes.
 *
 * Every edit is `(text, ...) => text` and pure; the command stack
 * (`commands.ts`) keeps the before-text, so undo is a restore, not a reverse
 * edit.
 */
import {
  toPlain,
  contentEnd,
  encodeScalar,
  entry,
  get,
  insertLines,
  itemName,
  joinLines,
  parseYaml,
  removeSpan,
  replaceValueOnLine,
  rewriteFlowMap,
  scalarText,
  type YDoc,
  type YItem,
  type YMap,
  type YNode,
  type YSeq,
} from "./yaml";

export interface TeNet {
  segment: string;
  /** A pinned address, or `null` when the planner allocates one at deploy. */
  ip: string | null;
}

/** Provenance (`docs/design/topology-layers.md` §3.1): absent means `authored`. */
export type TeSource = "discovered" | "asserted" | "authored" | "unconfirmed";

export interface TeSegment {
  name: string;
  cidr: string;
  zoneType: string | null;
  isolated: boolean;
  /** `egress: true`: the segment is the twin's uplink (IR `Network.egress`), so a router with a leg on it is a gateway. */
  egress: boolean;
  /** `ospf_area:` (the fabric slice's OSPF area for router legs on this segment), or null. */
  ospfArea: number | null;
  /** `gateway:` as written (the hosts' default gateway), or null (the expander picks one). */
  gateway: string | null;
  /** `vrrp:` (design D5, 2026-11-21): a VIP the members float, the segment's gateway; or null. */
  vrrp: TeVrrp | null;
  source: TeSource | null;
  confidence: number | null;
}

/** A segment's first-hop redundancy (`vrrp:`, design D5): VIP, members, and the optional vrid / priorities. */
export interface TeVrrp {
  vip: string;
  members: string[];
  vrid: number | null;
  priority: Record<string, number> | null;
}

function vrrpOf(raw: YNode | null): TeVrrp | null {
  if (!raw) return null;
  const p = toPlain(raw) as Record<string, unknown> | null;
  if (!p || typeof p !== "object" || Array.isArray(p)) return null;
  const members = Array.isArray(p["members"]) ? (p["members"] as unknown[]).map(String) : [];
  const prio = p["priority"] && typeof p["priority"] === "object" ? Object.fromEntries(Object.entries(p["priority"] as Record<string, unknown>).map(([k, v]) => [k, Number(v)])) : null;
  return { vip: String(p["vip"] ?? ""), members, vrid: typeof p["vrid"] === "number" ? p["vrid"] : p["vrid"] != null ? Number(p["vrid"]) : null, priority: prio };
}

/** A `members[]` entry: one instance's role override (topology-layers §5). */
export interface TeMember {
  index: number;
  role: string | null;
  source: TeSource | null;
}

/** A `links[]` entry: a wire between two device ports (topology-layers §2.3). */
export interface TeLink {
  a: { device: string; port: string };
  b: { device: string; port: string };
  mode: "trunk" | "access";
  native: string | null;
  vlans: string[];
  state: "up" | "down" | "blocked";
  source: TeSource | null;
  confidence: number | null;
  /** The list index, for edits that address the entry. */
  index: number;
}

export interface TeNode {
  name: string;
  kind: "host" | "router" | "switch";
  role: string | null;
  /** Empty on an imageless switch (it deploys as nothing but its segments' vnets). */
  image: string;
  /** The `count` as written: a number, a `${PARAM:default}` reference, or 1 when absent. */
  count: number | string;
  /** The count as a number when it can be known (a param reference's default). */
  countValue: number;
  nets: TeNet[];
  requires: string[];
  /** `default_agents_off:` -- baked-in agents (`defense`, `exporter`) this host opts out of. */
  defaultAgentsOff: string[];
  /** `default_agents_on:` -- opt-in agents (`adversary`, the Sandcat agent) this host takes. */
  defaultAgentsOn: string[];
  resources: Record<string, string | number> | null;
  members: TeMember[];
  source: TeSource | null;
  confidence: number | null;
  /** `routing:` (the fabric slice's per-router intent, IR_SCHEMA §3.4): region, role, loopback as
   *  written, or null. Only these three are modelled; anything else in the block is kept as it is. */
  routing: TeRouting | null;
  /** Keys this reader does not model but the node carries (install, provides, joins, ...). */
  otherKeys: string[];
}

/** A router's `routing:` block, the three keys the canvas writes (round 3, 2026-11-21). */
export interface TeRouting {
  region: string | null;
  role: string | null;
  loopback: string | null;
}

/** A `fabric.regions[]` entry (IR_SCHEMA §3.4): its id and IGP (`ospf | isis | both | none`). */
export interface TeFabricRegion {
  id: string;
  igp: string | null;
}

/** A `conduits[]` entry: a declared inter-segment path (`twinconfig/schema.py` `TwinConfigConduit`). The
 *  engine's expansion refuses one that no node implements (a node with a leg on BOTH segments). */
export interface TeConduit {
  from: string;
  to: string;
  source: TeSource | null;
  confidence: number | null;
  vantage: string | null;
  /** The list index, for edits that address the entry. */
  index: number;
}

export interface TeModel {
  id: string | null;
  description: string | null;
  params: Record<string, string | number | boolean | null>;
  segments: TeSegment[];
  nodes: TeNode[];
  links: TeLink[];
  conduits: TeConduit[];
  /** `fabric.regions[]` (IR_SCHEMA §3.4), empty when the twin declares no fabric. */
  fabricRegions: TeFabricRegion[];
  /** What the reader could not make sense of; the engine's validator says more. */
  problems: string[];
}

/**
 * The node a link end names: the node itself, or -- as the engine's expansion resolves it
 * (`twinconfig/expand.py` `instance_ids`, `{name}{index:02d}`) -- one member of a `×N` group.
 * `member` is the 1-based index when the end names an instance, else null. An exact node name
 * always wins over an instance reading of it.
 */
export function nodeOfEnd(te: Pick<TeModel, "nodes">, device: string): { node: TeNode; member: number | null } | null {
  const exact = te.nodes.find((n) => n.name === device);
  if (exact) return { node: exact, member: null };
  for (const n of te.nodes) {
    if (n.countValue < 2 || !device.startsWith(n.name)) continue;
    const suffix = device.slice(n.name.length);
    if (!/^\d{2,}$/.test(suffix)) continue;
    const i = Number(suffix);
    if (i >= 1 && i <= n.countValue && `${n.name}${String(i).padStart(2, "0")}` === device) return { node: n, member: i };
  }
  return null;
}

const NODE_KEY_ORDER = ["name", "role", "kind", "stp", "image", "requires", "resources", "count", "net", "nets", "routing", "members", "source", "confidence", "vantage", "when", "install", "provides", "joins", "default_agents_off", "default_agents_on", "persona", "observation"];
const KNOWN_NODE_KEYS = new Set(["name", "role", "kind", "image", "count", "net", "nets", "requires", "resources", "routing", "members", "source", "confidence", "vantage", "default_agents_off", "default_agents_on"]);

function routingOf(raw: YNode | null): TeRouting | null {
  if (!raw || raw.kind !== "map") return null;
  return { region: scalarText(get(raw, "region")), role: scalarText(get(raw, "role")), loopback: scalarText(get(raw, "loopback")) };
}
const SOURCES = new Set(["discovered", "asserted", "authored", "unconfirmed"]);

function sourceOf(raw: YNode | null): TeSource | null {
  const s = scalarText(raw);
  return s && SOURCES.has(s) ? (s as TeSource) : null;
}

function numberOf(raw: YNode | null): number | null {
  const s = scalarText(raw);
  if (s === null) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

export function emptyTe(problem?: string): TeModel {
  return { id: null, description: null, params: {}, segments: [], nodes: [], links: [], conduits: [], fabricRegions: [], problems: problem ? [problem] : [] };
}

// ---------------------------------------------------------------------------
// Reading
// ---------------------------------------------------------------------------
export function countOf(raw: YNode | null): { count: number | string; value: number } {
  const t = scalarText(raw);
  if (t === null) return { count: 1, value: 1 };
  if (/^\d+$/.test(t)) return { count: Number(t), value: Number(t) };
  const m = /^\$\{[A-Za-z_][A-Za-z0-9_]*:(\d+)\}$/.exec(t);
  if (m) return { count: t, value: Number(m[1]) };
  return { count: t, value: 1 };
}

function netsOf(node: YNode): TeNet[] {
  const net = scalarText(get(node, "net"));
  const nets = get(node, "nets");
  const out: TeNet[] = [];
  if (net) out.push({ segment: net, ip: null });
  if (nets && nets.kind === "seq") {
    for (const it of nets.items) {
      if (it.value.kind === "map") {
        const seg = scalarText(get(it.value, "segment"));
        if (seg) out.push({ segment: seg, ip: scalarText(get(it.value, "ip")) });
      } else {
        const seg = scalarText(it.value);
        if (seg) out.push({ segment: seg, ip: null });
      }
    }
  }
  return out;
}

function stringList(node: YNode | null): string[] {
  if (!node || node.kind !== "seq") return [];
  return node.items.map((i) => scalarText(i.value)).filter((s): s is string => s !== null);
}

export function readTe(text: string): TeModel {
  const doc = parseYaml(text);
  const tc = get(doc.root, "twin_config");
  const problems: string[] = [];
  if (!tc || tc.kind !== "map") {
    return emptyTe("no `twin_config:` mapping at the top of the file");
  }
  const params: TeModel["params"] = {};
  const p = get(tc, "params");
  if (p && p.kind === "map") for (const e of p.entries) params[e.key] = e.value.kind === "scalar" ? e.value.value : null;
  const segments: TeSegment[] = [];
  const segs = get(tc, "segments");
  if (segs && segs.kind === "seq") {
    for (const it of segs.items) {
      const name = itemName(it);
      const cidr = scalarText(get(it.value, "cidr"));
      if (!name || !cidr) {
        problems.push(`segment at line ${it.line + 1} has no name or cidr`);
        continue;
      }
      segments.push({ name, cidr, zoneType: scalarText(get(it.value, "zone_type")), isolated: scalarText(get(it.value, "isolated")) === "true", egress: scalarText(get(it.value, "egress")) === "true", ospfArea: numberOf(get(it.value, "ospf_area")), gateway: scalarText(get(it.value, "gateway")) || null, vrrp: vrrpOf(get(it.value, "vrrp")), source: sourceOf(get(it.value, "source")), confidence: numberOf(get(it.value, "confidence")) });
    }
  }
  const nodes: TeNode[] = [];
  const ns = get(tc, "nodes");
  if (ns && ns.kind === "seq") {
    for (const it of ns.items) {
      const name = itemName(it);
      if (!name || it.value.kind !== "map") {
        problems.push(`node at line ${it.line + 1} has no name`);
        continue;
      }
      const c = countOf(get(it.value, "count"));
      const res = get(it.value, "resources");
      const resources: Record<string, string | number> = {};
      if (res && res.kind === "map") for (const e of res.entries) if (e.value.kind === "scalar" && e.value.value !== null && typeof e.value.value !== "boolean") resources[e.key] = e.value.value;
      const kindText = scalarText(get(it.value, "kind"));
      const members: TeMember[] = [];
      const ms = get(it.value, "members");
      if (ms && ms.kind === "seq") {
        for (const m of ms.items) {
          const index = numberOf(get(m.value, "index"));
          if (index === null) {
            problems.push(`node ${name}: a members[] entry at line ${m.line + 1} has no index`);
            continue;
          }
          members.push({ index, role: scalarText(get(m.value, "role")), source: sourceOf(get(m.value, "source")) });
        }
      }
      nodes.push({
        name,
        kind: kindText === "router" ? "router" : kindText === "switch" ? "switch" : "host",
        role: scalarText(get(it.value, "role")),
        image: scalarText(get(it.value, "image")) ?? "",
        count: c.count,
        countValue: c.value,
        nets: netsOf(it.value),
        requires: stringList(get(it.value, "requires")),
        defaultAgentsOff: stringList(get(it.value, "default_agents_off")),
        defaultAgentsOn: stringList(get(it.value, "default_agents_on")),
        resources: res ? resources : null,
        members,
        source: sourceOf(get(it.value, "source")),
        confidence: numberOf(get(it.value, "confidence")),
        routing: routingOf(get(it.value, "routing")),
        otherKeys: it.value.entries.map((e) => e.key).filter((k) => !KNOWN_NODE_KEYS.has(k)),
      });
    }
  }
  const links: TeLink[] = [];
  const ls = get(tc, "links");
  if (ls && ls.kind === "seq") {
    ls.items.forEach((it, index) => {
      const a = get(it.value, "a");
      const b = get(it.value, "b");
      const end = (raw: YNode | null) => {
        const device = scalarText(get(raw, "device"));
        const port = scalarText(get(raw, "port"));
        return device && port ? { device, port } : null;
      };
      const ea = end(a);
      const eb = end(b);
      const modeText = scalarText(get(it.value, "mode"));
      if (!ea || !eb || (modeText !== "trunk" && modeText !== "access")) {
        problems.push(`link at line ${it.line + 1} needs a and b {device, port} and a mode (trunk | access)`);
        return;
      }
      const stateText = scalarText(get(it.value, "state"));
      links.push({
        a: ea,
        b: eb,
        mode: modeText,
        native: scalarText(get(it.value, "native")),
        vlans: stringList(get(it.value, "vlans")),
        state: stateText === "down" || stateText === "blocked" ? stateText : "up",
        source: sourceOf(get(it.value, "source")),
        confidence: numberOf(get(it.value, "confidence")),
        index,
      });
    });
  }
  const conduits: TeConduit[] = [];
  const cs = get(tc, "conduits");
  if (cs && cs.kind === "seq") {
    cs.items.forEach((it, index) => {
      const from = scalarText(get(it.value, "from"));
      const to = scalarText(get(it.value, "to"));
      if (!from || !to) {
        problems.push(`conduit at line ${it.line + 1} needs a from and a to segment`);
        return;
      }
      conduits.push({ from, to, source: sourceOf(get(it.value, "source")), confidence: numberOf(get(it.value, "confidence")), vantage: scalarText(get(it.value, "vantage")), index });
    });
  }
  const fabricRegions: TeFabricRegion[] = [];
  const regs = get(tc, "fabric", "regions");
  if (regs && regs.kind === "seq") {
    for (const it of regs.items) {
      const id = scalarText(get(it.value, "id"));
      if (id) fabricRegions.push({ id, igp: scalarText(get(it.value, "igp")) });
    }
  }
  return { id: scalarText(get(tc, "id")), description: scalarText(get(tc, "description")), params, segments, nodes, links, conduits, fabricRegions, problems };
}

// ---------------------------------------------------------------------------
// Locating
// ---------------------------------------------------------------------------
class TeText {
  readonly doc: YDoc;
  readonly lines: string[];
  constructor(readonly text: string) {
    this.doc = parseYaml(text);
    this.lines = [...this.doc.lines];
  }
  get tc(): YMap {
    const tc = get(this.doc.root, "twin_config");
    if (!tc || tc.kind !== "map") throw new Error("the twin config has no `twin_config:` mapping to edit");
    return tc;
  }
  seq(key: "segments" | "nodes" | "links" | "conduits"): YSeq | null {
    const s = get(this.tc, key);
    if (!s) return null;
    if (s.kind !== "seq") {
      if (s.kind === "scalar" && s.value === null) return null;
      throw new Error(`\`${key}:\` is not a list`);
    }
    return s;
  }
  node(name: string): YItem {
    const ns = this.seq("nodes");
    const it = ns?.items.find((i) => itemName(i) === name);
    if (!it || it.value.kind !== "map") throw new Error(`no node group named '${name}'`);
    return it;
  }
  segment(name: string): YItem {
    const ss = this.seq("segments");
    const it = ss?.items.find((i) => itemName(i) === name);
    if (!it || it.value.kind !== "map") throw new Error(`no segment named '${name}'`);
    return it;
  }
  out(): string {
    return joinLines(this.lines, this.doc.trailingNewline);
  }
}

/** Where a new item of a list goes, and at what indent, matching the list's
 *  own style; for an empty or absent list, a fresh `key:` line is written
 *  under `twin_config` and the indent follows the mapping's. */
function listSlot(t: TeText, key: "segments" | "nodes" | "links" | "conduits"): { at: number; dashIndent: number; blankBefore: boolean } {
  const seq = t.seq(key);
  if (seq && !seq.flow && seq.items.length) {
    const last = seq.items[seq.items.length - 1]!;
    const prev = seq.items[seq.items.length - 2];
    const gap = prev ? contentEnd(t.lines, prev.end) : -1;
    const blankBefore = prev !== undefined && gap < last.start && t.lines[gap]?.trim() === "";
    return { at: contentEnd(t.lines, last.end), dashIndent: seq.indent, blankBefore };
  }
  const tc = t.tc;
  const e = entry(tc, key);
  if (e) {
    // `key: []` or `key:` with nothing under it: rewrite the key line as a bare `key:`.
    const raw = t.lines[e.line]!;
    t.lines[e.line] = raw.slice(0, raw.indexOf(key) + key.length + 1);
    return { at: e.line + 1, dashIndent: tc.indent + 2, blankBefore: false };
  }
  // No list at all: put one after the last entry that precedes it in the usual order.
  const order = ["id", "description", "params", "segments", "conduits", "nodes", "links"];
  const idx = order.indexOf(key);
  let at = contentEnd(t.lines, tc.end);
  for (const prior of tc.entries) {
    const pi = order.indexOf(prior.key);
    if (pi !== -1 && pi > idx) {
      at = prior.start;
      break;
    }
  }
  insertLines(t.lines, at, [`${" ".repeat(tc.indent)}${key}:`]);
  return { at: at + 1, dashIndent: tc.indent + 2, blankBefore: false };
}

// ---------------------------------------------------------------------------
// Segments
// ---------------------------------------------------------------------------
export function addSegment(text: string, seg: { name: string; cidr: string; zoneType?: string | null; ospfArea?: number | null; source?: TeSource | null }): string {
  const t = new TeText(text);
  if (t.seq("segments")?.items.some((i) => itemName(i) === seg.name)) throw new Error(`a segment named '${seg.name}' already exists`);
  const slot = listSlot(t, "segments");
  const pad = " ".repeat(slot.dashIndent);
  const zone = seg.zoneType ? `, zone_type: ${encodeScalar(seg.zoneType)}` : "";
  const ospf = typeof seg.ospfArea === "number" ? `, ospf_area: ${seg.ospfArea}` : "";
  const source = seg.source ? `, source: ${seg.source}` : "";
  insertLines(t.lines, slot.at, [`${pad}- { name: ${encodeScalar(seg.name)}, cidr: ${encodeScalar(seg.cidr)}${zone}${ospf}${source} }`]);
  return t.out();
}

export function setSegmentField(text: string, name: string, key: "name" | "cidr" | "zone_type" | "ospf_area" | "gateway", value: string | number | null): string {
  const t = new TeText(text);
  const it = t.segment(name);
  const m = it.value as YMap;
  if (m.flow) {
    rewriteFlowMap(t.lines, m, key, value === null ? null : encodeScalar(value));
    return t.out();
  }
  const e = entry(m, key);
  if (e) {
    if (value === null) removeSpan(t.lines, e.start, e.end, m.indent);
    else replaceValueOnLine(t.lines, e, encodeScalar(value));
  } else if (value !== null) {
    insertLines(t.lines, contentEnd(t.lines, it.end), [`${" ".repeat(m.indent)}${key}: ${encodeScalar(value)}`]);
  }
  return t.out();
}

/** Set (or with `null` remove) a segment's `vrrp:` block (design D5), written as one flow map. */
export function setSegmentVrrp(text: string, name: string, vrrp: TeVrrp | null): string {
  const t = new TeText(text);
  const it = t.segment(name);
  const m = it.value as YMap;
  const raw = vrrp === null ? null : `{ vip: ${encodeScalar(vrrp.vip)}, members: [${vrrp.members.map((x) => encodeScalar(x)).join(", ")}]${vrrp.vrid !== null ? `, vrid: ${vrrp.vrid}` : ""}${vrrp.priority && Object.keys(vrrp.priority).length ? `, priority: { ${Object.entries(vrrp.priority).map(([k, v]) => `${encodeScalar(k)}: ${v}`).join(", ")} }` : ""} }`;
  if (m.flow) {
    rewriteFlowMap(t.lines, m, "vrrp", raw);
    return t.out();
  }
  const e = entry(m, "vrrp");
  if (e) removeSpan(t.lines, e.start, e.end, m.indent);
  if (raw !== null) insertLines(t.lines, e ? e.start : contentEnd(t.lines, it.end), [`${" ".repeat(m.indent)}vrrp: ${raw}`]);
  return t.out();
}

export function removeSegment(text: string, name: string): string {
  const t = new TeText(text);
  const it = t.segment(name);
  const seq = t.seq("segments")!;
  removeSpan(t.lines, it.start, it.end, seq.indent);
  return t.out();
}

/** Rename a segment and every te reference to it: the attachments (`net` / `nets`), the conduits,
 *  and each link's `native` and `vlans` (round 6 item 1). The tap plan and the traffic profile are
 *  the caller's (`document.ts` `renameSegment`). */
export function renameSegment(text: string, from: string, to: string): string {
  if (from === to) return text;
  if (!NODE_NAME.test(to)) throw new Error(`'${to}' is not a name (letters, digits, '.', '_', '-')`);
  if (readTe(text).segments.some((s) => s.name === to)) throw new Error(`a segment named '${to}' already exists`);
  let out = setSegmentField(text, from, "name", to);
  const model = readTe(out);
  for (const l of model.links) {
    if (l.native === from) out = setLinkField(out, l.index, "native", to);
    if (l.vlans.includes(from)) out = setLinkField(out, l.index, "vlans", l.vlans.map((v) => (v === from ? to : v)));
  }
  for (const n of model.nodes) {
    if (n.nets.some((x) => x.segment === from)) {
      out = setNodeNets(out, n.name, n.nets.map((x) => (x.segment === from ? { ...x, segment: to } : x)));
    }
  }
  // A conduit names its segments too.
  for (const c of model.conduits) {
    if (c.from === from) out = setConduitEnd(out, c.index, "from", to);
    if (c.to === from) out = setConduitEnd(out, c.index, "to", to);
  }
  return out;
}

// ---------------------------------------------------------------------------
// Nodes
// ---------------------------------------------------------------------------
export interface NewNode {
  name: string;
  kind?: "host" | "router" | "switch";
  role?: string | null;
  image: string;
  count?: number | string;
  nets: TeNet[];
  requires?: string[];
  resources?: Record<string, string | number> | null;
  /** A switch's spanning tree (`native-switches.md` §2.2): `rstp`, or absent (off). */
  stp?: "rstp" | null;
  /** Provenance (topology-layers §3.1): an authored device says so. */
  source?: TeSource | null;
}

function netLines(indent: number, nets: readonly TeNet[]): string[] {
  const pad = " ".repeat(indent);
  if (nets.length === 0) return [];
  if (nets.length === 1 && nets[0]!.ip === null) return [`${pad}net: ${encodeScalar(nets[0]!.segment)}`];
  return [`${pad}nets:`, ...nets.map((n) => `${pad}  - { segment: ${encodeScalar(n.segment)}${n.ip ? `, ip: ${encodeScalar(n.ip)}` : ""} }`)];
}

export function addNode(text: string, node: NewNode): string {
  const t = new TeText(text);
  if (t.seq("nodes")?.items.some((i) => itemName(i) === node.name)) throw new Error(`a node group named '${node.name}' already exists`);
  const slot = listSlot(t, "nodes");
  const dash = " ".repeat(slot.dashIndent);
  const keyIndent = slot.dashIndent + 2;
  const pad = " ".repeat(keyIndent);
  const lines: string[] = [];
  if (slot.blankBefore) lines.push("");
  lines.push(`${dash}- name: ${encodeScalar(node.name)}`);
  if (node.role) lines.push(`${pad}role: ${encodeScalar(node.role)}`);
  if (node.kind === "router" || node.kind === "switch") lines.push(`${pad}kind: ${node.kind}`);
  if (node.stp) lines.push(`${pad}stp: ${node.stp}`);
  // An imageless switch deploys as nothing but its segments' vnets: no `image:` line.
  if (node.image || node.kind !== "switch") lines.push(`${pad}image: ${encodeScalar(node.image)}`);
  if (node.requires?.length) lines.push(`${pad}requires: [${node.requires.map(encodeScalar).join(", ")}]`);
  if (node.resources && Object.keys(node.resources).length) lines.push(`${pad}resources: { ${Object.entries(node.resources).map(([k, v]) => `${k}: ${encodeScalar(v)}`).join(", ")} }`);
  if (node.count !== undefined && node.count !== 1) lines.push(`${pad}count: ${typeof node.count === "number" ? node.count : encodeScalar(node.count)}`);
  lines.push(...netLines(keyIndent, node.nets));
  if (node.source) lines.push(`${pad}source: ${node.source}`);
  insertLines(t.lines, slot.at, lines);
  return t.out();
}

export function removeNode(text: string, name: string): string {
  const t = new TeText(text);
  const it = t.node(name);
  removeSpan(t.lines, it.start, it.end, t.seq("nodes")!.indent);
  return t.out();
}

/** The `links[]` indices whose either end names node group `name` or one of its instances (`web01`). */
export function linksNaming(te: Pick<TeModel, "nodes" | "links">, name: string): number[] {
  return te.links.filter((l) => [l.a.device, l.b.device].some((d) => d === name || nodeOfEnd(te, d)?.node.name === name)).map((l) => l.index);
}

/** Remove a node group AND every `links[]` entry naming it (B1, 2026-11-21: a deleted switch had left
 *  its links on the routers, which the engine refuses -- CV-040). `removeNode` alone stays the raw splice
 *  a caller re-adding the same name uses (`fabric.ts`, `members.ts`). */
export function removeNodeAndLinks(text: string, name: string): string {
  for (const i of linksNaming(readTe(text), name).sort((x, y) => y - x)) text = removeLink(text, i);
  return removeNode(text, name);
}

/** Drop segment `name` from every link that carries it (its native or a VLAN); a link left carrying
 *  nothing goes (B1: a removed segment had stayed on the links, CV-044). */
export function unlinkSegment(text: string, name: string): string {
  const te = readTe(text);
  for (const l of [...te.links].sort((x, y) => y.index - x.index)) {
    if (l.native !== name && !l.vlans.includes(name)) continue;
    const vlans = l.vlans.filter((v) => v !== name);
    const native = l.native === name ? null : l.native;
    if (!vlans.length && !native) {
      text = removeLink(text, l.index);
      continue;
    }
    if (l.native === name) text = setLinkField(text, l.index, "native", null);
    if (l.vlans.includes(name)) text = setLinkField(text, l.index, "vlans", vlans.length ? vlans : native ? [native] : []);
    if (l.mode === "access" && !vlans.length && native) text = setLinkField(text, l.index, "vlans", [native]);
  }
  return text;
}

/** Set (or with `null`, remove) a scalar field of a node group, keeping the
 *  node's other lines; a new key lands at its conventional place. */
export function setNodeField(text: string, name: string, key: "name" | "role" | "image" | "count" | "kind" | "stp", value: string | number | null): string {
  const raw = value === null ? null : typeof value === "number" ? String(value) : key === "count" && /^\$\{.*\}$/.test(value) ? JSON.stringify(value) : encodeScalar(value);
  return setNodeRaw(text, name, key, raw);
}

/** Add or remove one member of a node's agent list (`default_agents_off` / `default_agents_on`); the
 *  key is created as a flow sequence on first use and removed when the list empties. */
export function setNodeListMember(text: string, name: string, key: "default_agents_off" | "default_agents_on", value: string, present: boolean): string {
  const node = readTe(text).nodes.find((n) => n.name === name);
  if (!node) throw new Error(`no node group named '${name}'`);
  const cur = key === "default_agents_off" ? node.defaultAgentsOff : node.defaultAgentsOn;
  const next = present ? (cur.includes(value) ? cur : [...cur, value]) : cur.filter((x) => x !== value);
  if (next.length === cur.length && next.every((x, i) => x === cur[i])) return text;
  return setNodeRaw(text, name, key, next.length ? `[${next.map(encodeScalar).join(", ")}]` : null);
}

function setNodeRaw(text: string, name: string, key: string, raw: string | null): string {
  const t = new TeText(text);
  const it = t.node(name);
  const m = it.value as YMap;
  const e = entry(m, key);
  // A node written as one flow line is rewritten in place (2026-11-21: the line splices below cut it
  // apart, as `setNodeNets` once did -- an image switch on `- { name: agg-2, ... }` broke the node).
  if (m.flow && m.flowLine !== undefined) {
    rewriteFlowMap(t.lines, m, key, raw);
    return t.out();
  }
  if (e) {
    if (raw === null) removeSpan(t.lines, e.start, e.end, m.indent);
    else if (e.valueCol === -1) {
      removeSpan(t.lines, e.start, e.end, m.indent);
      insertLines(t.lines, e.start, [`${" ".repeat(m.indent)}${key}: ${raw}`]);
    } else replaceValueOnLine(t.lines, e, raw);
    return t.out();
  }
  if (raw === null) return text;
  const at = insertionLine(t, it, key);
  insertLines(t.lines, at, [`${" ".repeat(m.indent)}${key}: ${raw}`]);
  return t.out();
}

/** The line a new node key goes on: before the first existing key that
 *  follows it in the conventional order, else after the node's last line. */
function insertionLine(t: TeText, it: YItem, key: string): number {
  const m = it.value as YMap;
  const idx = NODE_KEY_ORDER.indexOf(key);
  for (const e of m.entries) {
    const ei = NODE_KEY_ORDER.indexOf(e.key);
    if (ei === -1) continue;
    if (ei > idx) return e.start;
  }
  return contentEnd(t.lines, it.end);
}

/** Set (or with `null`, remove) a router's `routing:` block (IR_SCHEMA §3.4), written as one flow
 *  map of the keys given; a key left null is not written. Replaces the whole block. */
export function setNodeRouting(text: string, name: string, routing: TeRouting | null): string {
  const t = new TeText(text);
  const it = t.node(name);
  const m = it.value as YMap;
  const pairs = routing ? (["region", "role", "loopback"] as const).filter((k) => routing[k]).map((k) => `${k}: ${encodeScalar(routing[k]!)}`) : [];
  const raw = pairs.length ? `{ ${pairs.join(", ")} }` : null;
  if (m.flow && m.flowLine !== undefined) {
    rewriteFlowMap(t.lines, m, "routing", raw);
    return t.out();
  }
  const e = entry(m, "routing");
  if (e) removeSpan(t.lines, e.start, e.end, m.indent);
  if (raw === null) return t.out();
  if (e) {
    insertLines(t.lines, e.start, [`${" ".repeat(m.indent)}routing: ${raw}`]);
    return t.out();
  }
  const t2 = new TeText(t.out());
  const it2 = t2.node(name);
  insertLines(t2.lines, insertionLine(t2, it2, "routing"), [`${" ".repeat((it2.value as YMap).indent)}routing: ${raw}`]);
  return t2.out();
}

/** Add a `fabric.regions[]` entry (IR_SCHEMA §3.4), writing `fabric:` / `regions:` when absent. A
 *  region of that id already there is refused; a `fabric:` the canvas cannot place an item in (a flow
 *  `regions: [...]`, a gated `fabric_when:`) is refused with the way. */
export function addFabricRegion(text: string, region: TeFabricRegion): string {
  const t = new TeText(text);
  const tc = t.tc;
  const pad = (n: number) => " ".repeat(n);
  const item = `- { id: ${encodeScalar(region.id)}${region.igp ? `, igp: ${encodeScalar(region.igp)}` : ""} }`;
  const fab = entry(tc, "fabric");
  if (!fab || (fab.value.kind === "scalar" && fab.value.value === null)) {
    const lines = [`${pad(tc.indent)}fabric:`, `${pad(tc.indent + 2)}regions:`, `${pad(tc.indent + 4)}${item}`];
    if (fab) {
      removeSpan(t.lines, fab.start, fab.end, tc.indent);
      insertLines(t.lines, fab.start, lines);
    } else insertLines(t.lines, contentEnd(t.lines, tc.end), lines);
    return t.out();
  }
  if (entry(tc, "fabric_when")) throw new Error("the twin's fabric: is gated by fabric_when; add the OSPF region in YAML");
  if (fab.value.kind !== "map" || fab.value.flow) throw new Error("fabric: is not a block mapping the canvas can add a region to; edit it in YAML");
  const fm = fab.value;
  const regs = entry(fm, "regions");
  if (!regs) {
    insertLines(t.lines, contentEnd(t.lines, fab.end), [`${pad(fm.indent)}regions:`, `${pad(fm.indent + 2)}${item}`]);
    return t.out();
  }
  if (regs.value.kind !== "seq" || regs.value.flow) throw new Error("fabric.regions is not a block list the canvas can add to; edit it in YAML");
  const seq = regs.value;
  if (seq.items.some((i) => scalarText(get(i.value, "id")) === region.id)) throw new Error(`a fabric region '${region.id}' already exists`);
  const last = seq.items[seq.items.length - 1];
  insertLines(t.lines, last ? contentEnd(t.lines, last.end) : regs.line + 1, [`${pad(last ? seq.indent : fm.indent + 2)}${item}`]);
  return t.out();
}

/** Replace a node group's attachments: `net: X` for one unpinned leg, a
 *  `nets:` list otherwise, written where the old attachment was. */
export function setNodeNets(text: string, name: string, nets: readonly TeNet[]): string {
  const t = new TeText(text);
  const it = t.node(name);
  const m = it.value as YMap;
  const seen = new Set<string>();
  for (const n of nets) {
    if (seen.has(n.segment)) throw new Error(`node '${name}' would attach to segment '${n.segment}' twice`);
    seen.add(n.segment);
  }
  // A node written as one flow line (`- { name: pc, image: x, nets: [...] }`) is re-serialised whole,
  // as `setLinkField` does a flow link: its entries are not lines of their own (2026-11-11: splicing
  // them dropped the node and left a stray `nets:` block).
  if (m.flow && m.flowLine !== undefined && m.flowCol !== undefined && m.flowEnd !== undefined) {
    const plain = toPlain(m) as Record<string, unknown>;
    const out: Record<string, unknown> = {};
    let placed = false;
    const put = () => {
      if (placed || nets.length === 0) return;
      placed = true;
      if (nets.length === 1 && nets[0]!.ip === null) out["net"] = nets[0]!.segment;
      else out["nets"] = nets.map((n) => (n.ip ? { segment: n.segment, ip: n.ip } : { segment: n.segment }));
    };
    for (const [k, v] of Object.entries(plain)) {
      if (k === "net" || k === "nets") put();
      else out[k] = v;
    }
    put();
    const raw = t.lines[m.flowLine]!;
    t.lines[m.flowLine] = raw.slice(0, m.flowCol) + flowText(out) + raw.slice(m.flowEnd);
    return t.out();
  }
  const old = m.entries.filter((e) => e.key === "net" || e.key === "nets");
  let at: number;
  if (old.length) {
    // The old attachment's own lines go (its comments stay); the new one lands where it began.
    at = old[0]!.start;
    for (const e of [...old].reverse()) t.lines.splice(e.start, e.end - e.start);
  } else at = insertionLine(t, it, "net");
  insertLines(t.lines, at, netLines(m.indent, nets));
  return t.out();
}

/** Rename a node group and every te reference to it (round 6 item 1): the `name:`, each link end
 *  naming it (or one instance of it, `web01` -> `app01`), and each segment's VRRP `members` and
 *  `priority` keys. The tap plan, the traffic profile and the layout are the callers' (`document.ts`
 *  `renameNode`, the page's pins); all of it is one edit. */
export function renameNode(text: string, from: string, to: string): string {
  const t = new TeText(text);
  if (from === to) return text;
  if (!NODE_NAME.test(to)) throw new Error(`'${to}' is not a name (letters, digits, '.', '_', '-')`);
  if (t.seq("nodes")?.items.some((i) => itemName(i) === to)) throw new Error(`a node group named '${to}' already exists`);
  const before = readTe(text);
  const node = before.nodes.find((n) => n.name === from);
  if (!node) throw new Error(`no node group named '${from}'`);
  let out = setNodeField(text, from, "name", to);
  const renamed = (device: string): string | null => {
    if (device === from) return to;
    const hit = nodeOfEnd(before, device);
    return hit && hit.node.name === from && hit.member !== null ? `${to}${device.slice(from.length)}` : null;
  };
  for (const l of before.links) {
    const a = renamed(l.a.device);
    const b = renamed(l.b.device);
    if (a) out = setLinkField(out, l.index, "a.device", a);
    if (b) out = setLinkField(out, l.index, "b.device", b);
  }
  for (const s of before.segments) {
    if (!s.vrrp || (!s.vrrp.members.includes(from) && !(s.vrrp.priority && from in s.vrrp.priority))) continue;
    const priority = s.vrrp.priority ? Object.fromEntries(Object.entries(s.vrrp.priority).map(([k, v]) => [k === from ? to : k, v])) : null;
    out = setSegmentVrrp(out, s.name, { ...s.vrrp, members: s.vrrp.members.map((m) => (m === from ? to : m)), priority });
  }
  return out;
}

const NODE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** The `twin_config.id` line, rewritten for a Save-As. */
export function setTwinId(text: string, id: string): string {
  return setTwinScalar(text, "id", id);
}

/** The `twin_config.description` line, rewritten (or added) for a Save-As that names one. */
export function setTwinDescription(text: string, description: string): string {
  return setTwinScalar(text, "description", description);
}

function setTwinScalar(text: string, key: "id" | "description", value: string): string {
  const t = new TeText(text);
  const e = entry(t.tc, key);
  if (!e) {
    insertLines(t.lines, t.tc.start, [`${" ".repeat(t.tc.indent)}${key}: ${encodeScalar(value)}`]);
    return t.out();
  }
  replaceValueOnLine(t.lines, e, encodeScalar(value));
  return t.out();
}

/** `{name}-{n}` names for N copies, skipping names the twin already holds. */
export function copyNames(base: string, count: number, taken: ReadonlySet<string>, numbered = false): string[] {
  const out: string[] = [];
  let n = 1;
  while (out.length < count) {
    // One node takes the bare name; numbered or not, the -N suffix is for N > 1 (round 3 item 5b). A
    // numbered single whose bare name is taken continues at -2 (`core`, then `core-2`).
    const candidate = count === 1 && !taken.has(base) ? base : count === 1 && numbered && n === 1 ? `${base}-2` : `${base}-${n}`;
    n++;
    if (!taken.has(candidate) && !out.includes(candidate)) out.push(candidate);
    if (n > count + taken.size + 1000) break;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Members (topology-layers §5) and links (§2.3)
// ---------------------------------------------------------------------------
/** Set (or with `null` remove) one instance's role override on a `count: N`
 *  group: `members: [{ index, role }]`, one flow-map entry per instance. */
export function setMemberRole(text: string, name: string, index: number, role: string | null): string {
  const t = new TeText(text);
  const it = t.node(name);
  const m = it.value as YMap;
  const e = entry(m, "members");
  const seq = e && e.value.kind === "seq" && !e.value.flow ? e.value : null;
  const found = seq?.items.find((x) => scalarText(get(x.value, "index")) === String(index)) ?? null;
  if (found) {
    if (role === null) {
      if (seq!.items.length === 1 && e) removeSpan(t.lines, e.start, e.end, m.indent);
      else removeSpan(t.lines, found.start, found.end, seq!.indent);
      return t.out();
    }
    if (found.value.kind === "map" && found.value.flow) rewriteFlowMap(t.lines, found.value, "role", encodeScalar(role));
    else if (found.value.kind === "map") {
      const re = entry(found.value, "role");
      if (re) replaceValueOnLine(t.lines, re, encodeScalar(role));
      else insertLines(t.lines, contentEnd(t.lines, found.end), [`${" ".repeat(found.value.indent)}role: ${encodeScalar(role)}`]);
    }
    return t.out();
  }
  if (role === null) return text;
  const line = (dashIndent: number) => `${" ".repeat(dashIndent)}- { index: ${index}, role: ${encodeScalar(role)} }`;
  if (seq && seq.items.length) insertLines(t.lines, contentEnd(t.lines, seq.end), [line(seq.indent)]);
  else if (e) {
    const raw = t.lines[e.line]!;
    t.lines[e.line] = raw.slice(0, raw.indexOf("members") + "members:".length);
    insertLines(t.lines, e.line + 1, [line(m.indent + 2)]);
  } else {
    const at = insertionLine(t, it, "members");
    insertLines(t.lines, at, [`${" ".repeat(m.indent)}members:`, line(m.indent + 2)]);
  }
  return t.out();
}

export interface NewLink {
  a: { device: string; port: string };
  b: { device: string; port: string };
  mode: "trunk" | "access";
  native?: string | null;
  vlans: string[];
  state?: "up" | "down" | "blocked" | null;
  source?: TeSource | null;
}

function linkLines(dashIndent: number, link: NewLink): string[] {
  const pad = " ".repeat(dashIndent + 2);
  const out = [`${" ".repeat(dashIndent)}- a: { device: ${encodeScalar(link.a.device)}, port: ${encodeScalar(link.a.port)} }`, `${pad}b: { device: ${encodeScalar(link.b.device)}, port: ${encodeScalar(link.b.port)} }`, `${pad}mode: ${link.mode}`];
  if (link.native) out.push(`${pad}native: ${encodeScalar(link.native)}`);
  out.push(`${pad}vlans: [${link.vlans.map((v) => encodeScalar(v)).join(", ")}]`);
  if (link.state && link.state !== "up") out.push(`${pad}state: ${link.state}`);
  if (link.source) out.push(`${pad}source: ${link.source}`);
  return out;
}

/** Append a `links[]` entry. */
export function addLink(text: string, link: NewLink): string {
  const t = new TeText(text);
  const slot = listSlot(t, "links");
  insertLines(t.lines, slot.at, linkLines(slot.dashIndent, link));
  return t.out();
}

export function removeLink(text: string, index: number): string {
  const t = new TeText(text);
  const seq = t.seq("links");
  const it = seq?.items[index];
  if (!seq || !it) return text;
  if (seq.items.length === 1) {
    const e = entry(t.tc, "links");
    if (e) removeSpan(t.lines, e.start, e.end, t.tc.indent);
  } else removeSpan(t.lines, it.start, it.end, seq.indent);
  return t.out();
}

/** Set one field of a `links[]` entry: `mode`, `state`, `native`, `vlans`
 *  (a list), or an end's `device` / `port` (`a.port`). `null` removes an
 *  optional key. */
/** A plain value as flow YAML: maps `{ k: v }`, lists `[a, b]`, scalars quoted as needed;
 *  `mode` / `state` / `source` values are bare words. */
function flowText(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map((x) => flowText(x)).join(", ")}]`;
  if (v && typeof v === "object") return `{ ${Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}: ${flowText(x)}`).join(", ")} }`;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  if (v === null || v === undefined) return "null";
  return encodeScalar(String(v));
}

export function setLinkField(text: string, index: number, key: "mode" | "state" | "native" | "vlans" | "a.device" | "a.port" | "b.device" | "b.port", value: string | string[] | null): string {
  const t = new TeText(text);
  const seq = t.seq("links");
  const it = seq?.items[index];
  if (!it || it.value.kind !== "map") throw new Error(`no link at index ${index}`);
  const m = it.value;
  // A link written as one flow line (`- { a: { device, port }, b: ..., mode, vlans }`) is
  // re-serialised whole: a nested flow map is not addressable on its own.
  if (m.flow && m.flowLine !== undefined && m.flowCol !== undefined && m.flowEnd !== undefined) {
    const plain = toPlain(m) as Record<string, unknown>;
    if (key.includes(".")) {
      const [end, field] = key.split(".") as ["a" | "b", "device" | "port"];
      if (typeof value !== "string" || !value.trim()) throw new Error(`a link end's ${field} is a non-empty string`);
      const endMap = plain[end];
      if (!endMap || typeof endMap !== "object") throw new Error(`link ${index} has no ${end} end`);
      (endMap as Record<string, unknown>)[field] = value.trim();
    } else if (value === null) delete plain[key];
    else plain[key] = value;
    const raw = t.lines[m.flowLine]!;
    t.lines[m.flowLine] = raw.slice(0, m.flowCol) + flowText(plain) + raw.slice(m.flowEnd);
    return t.out();
  }
  if (key.includes(".")) {
    const [end, field] = key.split(".") as ["a" | "b", "device" | "port"];
    const endNode = get(m, end);
    if (!endNode || endNode.kind !== "map") throw new Error(`link ${index} has no ${end} end`);
    if (typeof value !== "string" || !value.trim()) throw new Error(`a link end's ${field} is a non-empty string`);
    if (endNode.flow) rewriteFlowMap(t.lines, endNode, field, encodeScalar(value.trim()));
    else {
      const fe = entry(endNode, field);
      if (fe) replaceValueOnLine(t.lines, fe, encodeScalar(value.trim()));
      else insertLines(t.lines, contentEnd(t.lines, endNode.end), [`${" ".repeat(endNode.indent)}${field}: ${encodeScalar(value.trim())}`]);
    }
    return t.out();
  }
  const raw = value === null ? null : Array.isArray(value) ? `[${value.map((v) => encodeScalar(v)).join(", ")}]` : key === "mode" || key === "state" ? value : encodeScalar(value);
  const e = entry(m, key);
  if (e) {
    if (raw === null) removeSpan(t.lines, e.start, e.end, m.indent);
    else {
      const line = t.lines[e.line]!;
      t.lines[e.line] = line.slice(0, e.valueCol) + raw;
      if (e.end > e.line + 1) removeSpan(t.lines, e.line + 1, e.end, m.indent);
    }
  } else if (raw !== null) insertLines(t.lines, contentEnd(t.lines, it.end), [`${" ".repeat(m.indent)}${key}: ${raw}`]);
  return t.out();
}

// ---------------------------------------------------------------------------
// Conduits
// ---------------------------------------------------------------------------
/** Append a `conduits[]` entry (`source: authored`, as everything the canvas writes). */
export function addConduit(text: string, from: string, to: string): string {
  const t = new TeText(text);
  const slot = listSlot(t, "conduits");
  const pad = " ".repeat(slot.dashIndent + 2);
  insertLines(t.lines, slot.at, [`${" ".repeat(slot.dashIndent)}- from: ${encodeScalar(from)}`, `${pad}to: ${encodeScalar(to)}`, `${pad}source: authored`]);
  return t.out();
}

/** Remove the `conduits[]` entry at `index` (the whole key when it is the last). */
export function removeConduit(text: string, index: number): string {
  const t = new TeText(text);
  const seq = t.seq("conduits");
  const it = seq?.items[index];
  if (!seq || !it) throw new Error(`no conduit at index ${index}`);
  if (seq.items.length === 1) {
    const e = entry(t.tc, "conduits");
    if (e) removeSpan(t.lines, e.start, e.end, t.tc.indent);
  } else removeSpan(t.lines, it.start, it.end, seq.indent);
  return t.out();
}

/** A node's legs as the engine's expansion counts them (`expand.py` `_legs_for`): its `net`/`nets`,
 *  then every segment an `up` link naming it carries. */
function legSegments(te: Pick<TeModel, "nodes" | "links">, n: TeNode): string[] {
  const out = n.nets.map((l) => l.segment);
  for (const l of te.links ?? []) {
    if (l.state !== "up" || (l.a.device !== n.name && l.b.device !== n.name)) continue;
    for (const sg of [...(l.native ? [l.native] : []), ...l.vlans]) if (!out.includes(sg)) out.push(sg);
  }
  return out;
}

/** Each segment's router-reachable set (`expand.py` `router_components`): segments are vertices and
 *  every multi-homed `kind: router` joins the segments it has legs on. */
export function routerComponents(te: Pick<TeModel, "nodes" | "links">): Map<string, Set<string>> {
  const parent = new Map<string, string>();
  const find = (x: string): string => {
    if (!parent.has(x)) parent.set(x, x);
    while (parent.get(x) !== x) {
      parent.set(x, parent.get(parent.get(x)!)!);
      x = parent.get(x)!;
    }
    return x;
  };
  for (const n of te.nodes) {
    const segs = legSegments(te, n);
    segs.forEach(find);
    if (n.kind === "router" && new Set(segs).size > 1) for (const sg of segs.slice(1)) parent.set(find(sg), find(segs[0]!));
  }
  const groups = new Map<string, Set<string>>();
  for (const sg of parent.keys()) {
    const r = find(sg);
    if (!groups.has(r)) groups.set(r, new Set());
    groups.get(r)!.add(sg);
  }
  return new Map([...parent.keys()].map((sg) => [sg, groups.get(find(sg))!]));
}

/** The engine's conduit rule (`expand.py` `conduit_implemented`, 2026-11-20): one node with a leg on
 *  BOTH segments, or a chain of routers joining them (tier-test's users-a -> dist-a -> core -> srv). */
export function conduitImplemented(te: Pick<TeModel, "nodes" | "links">, a: string, b: string, components?: Map<string, Set<string>>): boolean {
  if (te.nodes.some((n) => { const segs = legSegments(te, n); return segs.includes(a) && segs.includes(b); })) return true;
  return Boolean((components ?? routerComponents(te)).get(a)?.has(b));
}

/** Point one end of the `conduits[]` entry at `index` at another segment. */
export function setConduitEnd(text: string, index: number, key: "from" | "to", segment: string): string {
  const t = new TeText(text);
  const it = t.seq("conduits")?.items[index];
  if (!it || it.value.kind !== "map") throw new Error(`no conduit at index ${index}`);
  const m = it.value;
  if (m.flow) rewriteFlowMap(t.lines, m, key, encodeScalar(segment));
  else {
    const e = entry(m, key);
    if (!e) throw new Error(`conduit ${index} has no '${key}'`);
    replaceValueOnLine(t.lines, e, encodeScalar(segment));
  }
  return t.out();
}

/** The `up` links that carry a segment one of their VM ends (a router or a host) has no leg on
 *  (CV-049, round 6 D12): the engine's NSW-050 leg clause, which it applies to native switches only,
 *  for every switch resolution. A segment the twin lacks is CV-044's; a down or blocked link deploys nothing. */
export function legGaps(te: Pick<TeModel, "nodes" | "links" | "segments">): Array<{ link: number; device: string; node: string; kind: TeNode["kind"]; segment: string }> {
  const segs = new Set(te.segments.map((s) => s.name));
  const out: Array<{ link: number; device: string; node: string; kind: TeNode["kind"]; segment: string }> = [];
  for (const l of te.links) {
    if (l.state !== "up") continue;
    const carried = [...new Set([...(l.native ? [l.native] : []), ...l.vlans])].filter((s) => segs.has(s));
    for (const end of [l.a, l.b]) {
      const n = nodeOfEnd(te, end.device)?.node;
      if (!n || n.kind === "switch") continue;
      for (const s of carried) if (!n.nets.some((x) => x.segment === s)) out.push({ link: l.index, device: end.device, node: n.name, kind: n.kind, segment: s });
    }
  }
  return out;
}
