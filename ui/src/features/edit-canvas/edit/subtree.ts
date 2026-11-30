/**
 * Subtree select, duplicate and attach (`docs/design/topology-layers.md` §6,
 * track 5d; the rule tightened by R4-3, 2026-11-08). A device's subtree is the
 * device and the deeper devices its `up` links reach, the segments they carry
 * (their deepest carrier is in the set), the host groups ON those segments,
 * their member overrides and the links among that set only. A down or blocked
 * link never extends it; a host whose segment is outside it is never copied; a
 * copied link that would point outside it is dropped. Duplicate
 * copies the lot under `{name}-{n}` names, every copied segment taking the
 * next free `/24` in its two-octet prefix and its hosts addresses in it;
 * roles, personas, counts and member overrides copy; taps never do; the copy
 * is authored. Attach writes one `links[]` entry between two devices (a
 * trunk carrying what the deeper one carries) or a device and a host (an
 * access link on the host's first segment), with free ports at both ends.
 */
import { allocateHostAddresses, gatewayAddress, inTransitPool, shiftAddress, ipv4Range, nextFreeSlash24, nextFreeTransit, takenAddresses } from "./allocate";
import type { Files } from "./commands";
import { readDoc, setPersona, type DocModel, type WorkingDoc } from "./document";
import { instanceId } from "./members";
import { joinGateway } from "./vrrp";
import { addConduit as teAddConduit, addLink, addNode, addSegment, nodeOfEnd, removeLink, setMemberRole, setNodeNets, setSegmentField, setSegmentVrrp, type TeLink, type TeModel, type TeNet, type TeNode } from "./te";

export interface Subtree {
  root: string;
  /** The root and every device below it (switches and routers), the root first. */
  devices: string[];
  /** The segments whose deepest carrier is in the subtree. */
  segments: string[];
  /** The host groups on those segments (a host wired to a subtree device but on no such segment is not). */
  hosts: string[];
  /** The `links[]` indices with both ends in the subtree (the uplink excluded). */
  links: number[];
  /** The link from the root up to a shallower device, or null when the root is parked or a root of its own. */
  uplink: TeLink | null;
}

function isDevice(n: TeNode): boolean {
  return n.kind === "switch" || n.kind === "router";
}

function segmentsOf(l: Pick<TeLink, "native" | "vlans">): string[] {
  const out: string[] = [];
  for (const s of [...(l.native ? [l.native] : []), ...l.vlans]) if (!out.includes(s)) out.push(s);
  return out;
}

/** Depth from the routers (0) along `up` links between devices; a device the routers do not reach has none. */
export function deviceDepths(te: TeModel): Map<string, number> {
  const devices = new Set(te.nodes.filter(isDevice).map((n) => n.name));
  const adj = new Map<string, string[]>();
  for (const l of te.links) {
    if (l.state !== "up" || !devices.has(l.a.device) || !devices.has(l.b.device)) continue;
    adj.set(l.a.device, [...(adj.get(l.a.device) ?? []), l.b.device]);
    adj.set(l.b.device, [...(adj.get(l.b.device) ?? []), l.a.device]);
  }
  const depth = new Map<string, number>();
  const queue: string[] = [];
  for (const n of te.nodes) if (n.kind === "router") { depth.set(n.name, 0); queue.push(n.name); }
  while (queue.length) {
    const d = queue.shift()!;
    for (const o of adj.get(d) ?? []) if (!depth.has(o)) { depth.set(o, depth.get(d)! + 1); queue.push(o); }
  }
  return depth;
}

/** The segments a device carries: its own legs (a switch's) and those of its `up` links (as the tree draws it). */
export function carriedBy(te: TeModel, device: string): string[] {
  const n = te.nodes.find((x) => x.name === device);
  const out: string[] = [];
  if (n?.kind === "switch") for (const l of n.nets) if (!out.includes(l.segment)) out.push(l.segment);
  for (const l of te.links) if (l.state === "up" && (l.a.device === device || l.b.device === device)) for (const s of segmentsOf(l)) if (!out.includes(s)) out.push(s);
  return out;
}

/** `subtreeOf`, or null when `root` is not (or no longer) a node of the document. */
export function subtreeOrNull(model: DocModel, root: string): Subtree | null {
  return model.te.nodes.some((n) => n.name === root) ? subtreeOf(model, root) : null;
}

export function subtreeOf(model: DocModel, root: string): Subtree {
  const te = model.te;
  const rootNode = te.nodes.find((n) => n.name === root);
  if (!rootNode) throw new Error(`no node group named '${root}'`);
  const depth = deviceDepths(te);
  const deviceNames = new Set(te.nodes.filter(isDevice).map((n) => n.name));
  const below = (d: string): number => depth.get(d) ?? Number.POSITIVE_INFINITY;
  const devices: string[] = [];
  let uplink: TeLink | null = null;
  if (isDevice(rootNode)) {
    // Only an `up` link extends the subtree (R4-3): a down or blocked one deploys nothing, so
    // whatever hangs off it is not below this device.
    for (const l of te.links) {
      const other = l.a.device === root ? l.b.device : l.b.device === root ? l.a.device : null;
      if (other && deviceNames.has(other) && below(other) < below(root) && (!uplink || (uplink.state !== "up" && l.state === "up"))) uplink = l;
    }
    const seen = new Set<string>([root]);
    const queue = [root];
    while (queue.length) {
      const d = queue.shift()!;
      devices.push(d);
      for (const l of te.links) {
        if (l.state !== "up") continue;
        const other = l.a.device === d ? l.b.device : l.b.device === d ? l.a.device : null;
        if (!other || !deviceNames.has(other) || seen.has(other)) continue;
        const deeper = below(other) > below(d) || (below(d) === Number.POSITIVE_INFINITY && below(other) === Number.POSITIVE_INFINITY);
        if (deeper) {
          seen.add(other);
          queue.push(other);
        }
      }
    }
  }
  const inTree = new Set(devices);
  // A segment belongs to the subtree when its deepest carrier does (ties go to the subtree). A
  // carrier is a device whose up links (or own legs) carry the segment; a router's own legs count,
  // so the segments it serves directly stay with it rather than with any copy of a switch below.
  const carried = (d: string): string[] => {
    const own = te.nodes.find((n) => n.name === d)?.kind === "router" ? (te.nodes.find((n) => n.name === d)?.nets.map((l) => l.segment) ?? []) : [];
    return [...new Set([...carriedBy(te, d), ...own])];
  };
  const segments: string[] = [];
  const carrier = new Map<string, { device: string; depth: number }>();
  for (const d of deviceNames) for (const s of carried(d)) {
    const cur = carrier.get(s);
    const dd = below(d);
    if (!cur || dd > cur.depth || (dd === cur.depth && inTree.has(d) && !inTree.has(cur.device))) carrier.set(s, { device: d, depth: dd });
  }
  for (const [s, c] of carrier) if (inTree.has(c.device)) segments.push(s);
  // The hosts ON those segments, and only those: a host wired to a subtree device but on a segment
  // outside the set (the file server behind a down port) is never copied.
  const hosts: string[] = [];
  for (const n of te.nodes) {
    if (isDevice(n)) continue;
    if (n.name === root || n.nets.some((l) => segments.includes(l.segment))) hosts.push(n.name);
  }
  // The links among that set only: both ends in it, the uplink aside.
  const members = new Set([...devices, ...hosts]);
  const links = te.links.filter((l) => l !== uplink && members.has(l.a.device) && members.has(l.b.device)).map((l) => l.index);
  return { root, devices, segments, hosts, links, uplink };
}

/** What a subtree holds, as the panel and the carried copy say it: `1 switch · 2 segments · 4 hosts`. */
export function subtreeCount(model: DocModel, t: Subtree): string {
  const te = model.te;
  const switches = t.devices.filter((d) => te.nodes.find((n) => n.name === d)?.kind === "switch").length;
  const routers = t.devices.length - switches;
  const instances = t.hosts.reduce((sum, h) => sum + (te.nodes.find((n) => n.name === h)?.countValue ?? 1), 0);
  return [routers ? `${routers} router${routers === 1 ? "" : "s"}` : "", switches ? `${switches} switch${switches === 1 ? "" : "es"}` : "", `${t.segments.length} segment${t.segments.length === 1 ? "" : "s"}`, `${instances} host${instances === 1 ? "" : "s"}`].filter(Boolean).join(" · ");
}

/** The subtree a marquee picked (§6.1, "marquee works too"): when the picked devices are a switch
 *  and devices below it, that switch's subtree; otherwise (no device, a router at the top, devices
 *  from two branches) null and the marquee stays a plain selection. */
export function marqueeSubtree(model: DocModel, picked: readonly string[]): string | null {
  const te = model.te;
  const devices = picked.filter((name) => te.nodes.some((n) => n.name === name && isDevice(n)));
  if (!devices.length) return null;
  const depth = deviceDepths(te);
  const at = (d: string) => depth.get(d) ?? Number.POSITIVE_INFINITY;
  const root = [...devices].sort((a, b) => at(a) - at(b) || (a < b ? -1 : 1))[0]!;
  if (te.nodes.find((n) => n.name === root)?.kind !== "switch") return null;
  const t = subtreeOf(model, root);
  return devices.every((d) => t.devices.includes(d)) ? root : null;
}

/** The next free port name on a device (`P<n>` on a switch, `eth<n>` otherwise). */
export function freePort(te: TeModel, device: string): string {
  const n = te.nodes.find((x) => x.name === device);
  const used = new Set<string>();
  for (const l of te.links) {
    if (l.a.device === device) used.add(l.a.port);
    if (l.b.device === device) used.add(l.b.port);
  }
  const prefix = n?.kind === "switch" ? "P" : "eth";
  for (let i = 1; i < 10000; i++) if (!used.has(`${prefix}${i}`)) return `${prefix}${i}`;
  return `${prefix}x`;
}

export interface DuplicateResult {
  files: Files;
  /** Old name → new name for every copied device, host and segment. */
  names: Record<string, string>;
  root: string;
  /** Each copied segment's (new name's) CIDR. */
  cidrs: Record<string, string>;
}

type Point = { x: number; y: number };

/** Where a copy dropped on the canvas stands: its root at `at`, and every copied device and
 *  segment the original has a position for at that position shifted by the same offset, so
 *  the copy keeps the original's shape instead of its implied switches going wherever the tree puts
 *  them (2026-11-08). `positions` is what is on screen, by pin key (`host:<name>`,
 *  `segment:<cidr>`); an item without one (folded away) is left to the tree. */
export function copyPositions(model: DocModel, root: string, result: Pick<DuplicateResult, "names" | "root" | "cidrs">, positions: Readonly<Record<string, Point>>, at: Point): Record<string, Point> {
  const out: Record<string, Point> = { [`host:${result.root}`]: { x: Math.round(at.x), y: Math.round(at.y) } };
  const from = positions[`host:${root}`];
  if (!from) return out;
  const dx = at.x - from.x;
  const dy = at.y - from.y;
  const shift = (p: Point): Point => ({ x: Math.round(p.x + dx), y: Math.round(p.y + dy) });
  const t = subtreeOf(model, root);
  for (const d of t.devices) {
    const p = positions[`host:${d}`];
    const nn = result.names[d];
    if (p && nn && d !== root) out[`host:${nn}`] = shift(p);
  }
  for (const s of t.segments) {
    const cidr = model.te.segments.find((x) => x.name === s)?.cidr;
    const p = cidr ? positions[`segment:${cidr}`] : undefined;
    const nn = result.names[s];
    const ncidr = nn ? result.cidrs[nn] : undefined;
    if (p && ncidr) out[`segment:${ncidr}`] = shift(p);
  }
  // The hosts keep their place relative to the root too (B3, 2026-11-21: they had landed far from their switch).
  for (const h of t.hosts) {
    const p = positions[`host:${h}`];
    const nn = result.names[h];
    if (p && nn && h !== root) out[`host:${nn}`] = shift(p);
  }
  return out;
}

/** The next rack's names (B3, 2026-11-21): when the subtree's root is named `<stem><n>...` (`rack1-tor`),
 *  every copied name that starts with `<stem><n>` takes `<stem><k>`, k the first number past n that no
 *  node or segment of the target starts with (`rack2`, then `rack3`); any other name (or a clash) takes
 *  `-2`, `-3`. Null when the root carries no such number (the caller keeps `-2`). */
export function nextNumberedRename(target: Pick<TeModel, "nodes" | "segments">, root: string): ((name: string, taken: ReadonlySet<string>) => string) | null {
  const m = /^([A-Za-z][A-Za-z_]*?)(\d+)(?=[-_.]|$)/.exec(root);
  if (!m) return null;
  const stem = m[1]!;
  const n = Number(m[2]);
  const head = `${stem}${m[2]}`;
  const all = [...target.nodes.map((x) => x.name), ...target.segments.map((x) => x.name)];
  const used = (k: number) => all.some((x) => x === `${stem}${k}` || new RegExp(`^${stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}${k}[-_.]`).test(x));
  let k = n + 1;
  while (used(k)) k++;
  return (name, taken) => {
    if (name === head || name.startsWith(`${head}-`) || name.startsWith(`${head}_`) || name.startsWith(`${head}.`)) {
      const nn = `${stem}${k}${name.slice(head.length)}`;
      if (!taken.has(nn)) return nn;
    }
    return copyName(name, taken);
  };
}

/** The devices the original subtree hangs from (B3): the routers and switches outside it that an `up`
 *  link joins to its root, and the routers with a leg on one of its segments (a gateway). In document order. */
export function uplinksOf(model: DocModel, root: string): string[] {
  const te = model.te;
  const t = subtreeOf(model, root);
  const inside = new Set([...t.devices, ...t.hosts]);
  const out = new Set<string>();
  for (const l of te.links) {
    if (l.state !== "up") continue;
    const other = l.a.device === root ? l.b.device : l.b.device === root ? l.a.device : null;
    const n = other ? te.nodes.find((x) => x.name === other) : undefined;
    if (n && isDevice(n) && !inside.has(n.name)) out.add(n.name);
  }
  for (const n of te.nodes) if (n.kind === "router" && !inside.has(n.name) && n.nets.some((l) => t.segments.includes(l.segment))) out.add(n.name);
  return te.nodes.filter((n) => out.has(n.name)).map((n) => n.name);
}

/** `{name}-2`, `{name}-3`, … the first not taken (§6.2: the copy is the second of its name). */
function copyName(base: string, taken: ReadonlySet<string>): string {
  for (let n = 2; n < 10000; n++) if (!taken.has(`${base}-${n}`)) return `${base}-${n}`;
  return `${base}-copy`;
}

function prefixOf(cidr: string): string | null {
  const m = /^(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\/\d{1,2}$/.exec(cidr);
  return m ? m[1]! : null;
}

export interface DuplicateOptions {
  /** Re-allocate every copied segment under this two-octet prefix (`10.180`): the copy was dropped
   *  under another site (§6.3). Absent: each copy stays in its original's prefix. */
  prefix?: string | null;
  /** "Same uplinks as the original" (B3): the copy is wired to every device the original hangs from
   *  (`uplinksOf`) -- a router as that LAN's gateway (`gatewayOnSwitch`, A5), a switch by a trunk. */
  sameUplinks?: boolean;
}

/** The two-octet prefixes the subtree's segments sit in. */
export function subtreePrefixes(model: DocModel, root: string): string[] {
  const t = subtreeOf(model, root);
  const out: string[] = [];
  for (const s of t.segments) {
    const p = prefixOf(model.te.segments.find((x) => x.name === s)?.cidr ?? "");
    if (p && !out.includes(p)) out.push(p);
  }
  return out;
}

/** What `copyInto` copies from a source document: devices, segments, host groups and links by index. */
export interface CopySet {
  devices: readonly string[];
  segments: readonly string[];
  hosts: readonly string[];
  links: readonly number[];
}

export interface CopyOptions {
  /** The name a copied node or segment takes, given the names already taken (default: `{name}-2`, `-3`, …). */
  rename?: (name: string, taken: ReadonlySet<string>) => string;
  /** Re-allocate every copied segment under this two-octet prefix (see `DuplicateOptions.prefix`). */
  prefix?: string | null;
  /** The first copied segment takes exactly this CIDR (a template's subnet setting); the rest follow in its prefix. */
  firstCidr?: string | null;
  /** Extra segments (source names) a copied node gets a leg on, beyond its own (a parked root's carried ones). */
  extraLegs?: (name: string) => readonly string[];
  /** Copy the `conduits[]` entries whose both ends are copied segments (a template does; a duplicate never has). */
  conduits?: boolean;
}

function overlaps(a: string, b: string): boolean {
  const x = ipv4Range(a);
  const y = ipv4Range(b);
  return Boolean(x && y && x.start <= y.end && y.start <= x.end);
}

/**
 * The copy engine behind Duplicate subtree (§6.2) and a template's drop (canvas-add-panel §5.2):
 * the set's nodes, segments and links from `source` written into `doc` (whose model is `target`)
 * under fresh names, every copied segment on the next free `/24` of its prefix (or `firstCidr`),
 * each pinned single host on the next free address there; member overrides and node-level persona
 * bindings copy; taps never do. `source` may be `target` itself (a duplicate) or another document
 * (a template's expansion). Pure.
 */
export function copyInto(doc: WorkingDoc, target: DocModel, source: DocModel, set: CopySet, options: CopyOptions = {}): Omit<DuplicateResult, "root"> {
  const te = source.te;
  const rename = options.rename ?? ((n: string, taken: ReadonlySet<string>) => copyName(n, taken));
  const names: Record<string, string> = {};
  const takenNodes = new Set(target.te.nodes.map((n) => n.name));
  for (const n of [...set.devices, ...set.hosts]) {
    const nn = rename(n, takenNodes);
    names[n] = nn;
    takenNodes.add(nn);
  }
  const takenSegs = new Set(target.te.segments.map((s) => s.name));
  const inPlay = target.te.segments.map((s) => s.cidr);
  const cidrs: Record<string, string> = {};
  if (options.prefix && !/^\d{1,3}\.\d{1,3}$/.test(options.prefix)) throw new Error(`'${options.prefix}' is not a two-octet site prefix`);
  set.segments.forEach((s, i) => {
    const seg = te.segments.find((x) => x.name === s)!;
    const nn = rename(s, takenSegs);
    names[s] = nn;
    takenSegs.add(nn);
    let cidr: string | null;
    if (i === 0 && options.firstCidr) {
      if (!ipv4Range(options.firstCidr)) throw new Error(`'${options.firstCidr}' is not an IPv4 CIDR`);
      const clash = inPlay.find((c) => overlaps(c, options.firstCidr!));
      if (clash) throw new Error(`${options.firstCidr} overlaps ${clash}, already in the design`);
      cidr = options.firstCidr;
    } else if (inTransitPool(seg.cidr)) {
      // A copied router-to-router transit stays a transit: the next free /30 in the pool, never a /24.
      cidr = nextFreeTransit(inPlay);
      if (!cidr) throw new Error(`the transit pool is full; no /30 left for a copy of ${s}`);
    } else {
      const prefix = options.prefix || (options.firstCidr ? prefixOf(options.firstCidr) : null) || prefixOf(seg.cidr);
      cidr = prefix ? nextFreeSlash24(prefix, inPlay, { after: true }) : null;
      if (!cidr) throw new Error(`no free /24 left under ${prefix ?? seg.cidr} for a copy of ${s}`);
    }
    cidrs[nn] = cidr;
    inPlay.push(cidr);
  });
  const seg = (s: string) => names[s] ?? s;

  let text = doc.files[doc.teFile];
  if (text === undefined) throw new Error(`the document has no '${doc.teFile}' to edit`);
  for (const s of set.segments) {
    const src = te.segments.find((x) => x.name === s)!;
    const ncidr = cidrs[names[s]!]!;
    text = addSegment(text, { name: names[s]!, cidr: ncidr, zoneType: src.zoneType });
    // A VRRP group and a written gateway follow the copy, at the same host offset (D5): the members
    // keep their names -- copied ones take the copy's -- and "same uplinks" gives them their legs.
    if (src.gateway && !src.vrrp) {
      const gw = shiftAddress(src.gateway, src.cidr, ncidr);
      if (gw) text = setSegmentField(text, names[s]!, "gateway", gw);
    }
    if (src.vrrp) {
      const vip = shiftAddress(src.vrrp.vip, src.cidr, ncidr);
      const rn = (m: string) => names[m] ?? m;
      if (vip) text = setSegmentVrrp(text, names[s]!, { vip, members: src.vrrp.members.map(rn), vrid: null, priority: src.vrrp.priority ? Object.fromEntries(Object.entries(src.vrrp.priority).map(([k, v]) => [rn(k), v])) : null });
    }
  }
  const takenIps = new Map<string, Set<string>>();
  const allocate = (segment: string, count: number): string[] => {
    const cidr = cidrs[segment] ?? target.te.segments.find((x) => x.name === segment)?.cidr;
    if (!cidr) return [];
    const taken = takenIps.get(segment) ?? takenAddresses(target.te, segment);
    const a = allocateHostAddresses(cidr, count, taken);
    if (!a.ok) throw new Error(a.error);
    for (const ip of a.addresses) taken.add(ip);
    takenIps.set(segment, taken);
    return a.addresses;
  };
  for (const name of [...set.devices, ...set.hosts]) {
    const n = te.nodes.find((x) => x.name === name)!;
    // A leg on a segment outside the set is not copied: the copy never joins an original segment.
    const nets = n.nets.filter((l) => set.segments.includes(l.segment)).map((l) => ({ segment: seg(l.segment), ip: l.ip && n.countValue === 1 && !isDevice(n) ? allocate(seg(l.segment), 1)[0] ?? null : null }));
    for (const s of options.extraLegs?.(name) ?? []) if (!nets.some((l) => l.segment === seg(s))) nets.push({ segment: seg(s), ip: null });
    text = addNode(text, { name: names[name]!, kind: n.kind, role: n.role, image: n.image, count: n.count, nets, requires: n.requires, resources: n.resources, ...(n.otherKeys.includes("stp") ? { stp: "rstp" as const } : {}) });
    for (const m of n.members) if (m.role) text = setMemberRole(text, names[name]!, m.index, m.role);
  }
  for (const i of set.links) {
    const l = te.links[i]!;
    // A copied link carries only the copied segments; one that would point outside the set is dropped.
    const vlans = l.vlans.filter((v) => set.segments.includes(v)).map(seg);
    const native = l.native && set.segments.includes(l.native) ? seg(l.native) : null;
    if (!vlans.length && !native) continue;
    text = addLink(text, { a: { device: names[l.a.device]!, port: l.a.port }, b: { device: names[l.b.device]!, port: l.b.port }, mode: l.mode, native, vlans, state: l.state === "up" ? null : l.state });
  }
  if (options.conduits) for (const c of te.conduits) if (set.segments.includes(c.from) && set.segments.includes(c.to)) text = teAddConduit(text, seg(c.from), seg(c.to));
  let files: Files = { ...doc.files, [doc.teFile]: text };
  // Traffic: the copied groups' bindings (group and instance) copy under the new names; taps never do.
  if (source.tfc) {
    for (const name of set.hosts) {
      const n = te.nodes.find((x) => x.name === name)!;
      const group = source.tfc.assignments.find((a) => a.by === "node" && a.target === name);
      if (group) files = setPersona({ ...doc, files }, readDoc({ ...doc, files }), "node", names[name]!, { persona: group.persona, intensity: group.intensity, schedule: group.schedule });
      for (let i = 1; i <= n.countValue; i++) {
        const a = source.tfc.assignments.find((x) => x.by === "node" && x.target === instanceId(name, i));
        if (!a) continue;
        files = setPersona({ ...doc, files }, readDoc({ ...doc, files }), "node", instanceId(names[name]!, i), { persona: a.persona, intensity: a.intensity, schedule: a.schedule });
      }
    }
  }
  return { files, names, cidrs };
}

/** Copy `root`'s subtree, attached by a trunk to `attachTo` (a device) or parked when null. */
export function duplicateSubtree(doc: WorkingDoc, model: DocModel, root: string, attachTo: string | null, options: DuplicateOptions = {}): DuplicateResult {
  const te = model.te;
  const tree = subtreeOf(model, root);
  if (attachTo !== null) {
    const t = te.nodes.find((n) => n.name === attachTo);
    if (!t || !isDevice(t)) throw new Error(`'${attachTo}' is not a switch or a router; a subtree attaches to a device`);
    if (tree.devices.includes(attachTo)) throw new Error(`'${attachTo}' is inside the subtree being copied`);
  }
  // A PARKED copy (R3-2) keeps what its uplink carried as ports of its own on the copied segments,
  // so the attach tool can trunk exactly those later (the uplink itself is never copied).
  const upCarried = attachTo === null && tree.uplink ? [...(tree.uplink.native ? [tree.uplink.native] : []), ...tree.uplink.vlans].filter((s, i, xs) => tree.segments.includes(s) && xs.indexOf(s) === i) : [];
  // The bindings copy only when the bundle has a traffic profile to copy them into (as before).
  const source = model.tfcPath && doc.files[model.tfcPath] !== undefined ? model : { ...model, tfc: null };
  const rename = nextNumberedRename(model.te, root);
  const copied = copyInto(doc, model, source, tree, { prefix: options.prefix ?? null, extraLegs: (name) => (name === root ? upCarried : []), ...(rename ? { rename } : {}) });
  const { names, cidrs } = copied;
  const seg = (s: string) => names[s] ?? s;
  let text = copied.files[doc.teFile]!;
  const newRoot = names[root]!;
  if (attachTo !== null) {
    const up = tree.uplink;
    const carried = tree.segments.map(seg);
    // The new trunk carries the copied segments only, never an original one (that would hang the
    // original segment under the copy).
    const native = up?.native && tree.segments.includes(up.native) ? seg(up.native) : null;
    const vlans = up ? up.vlans.filter((s) => tree.segments.includes(s)).map(seg) : carried;
    const rootPort = up ? (up.a.device === root ? up.a.port : up.b.port) : freePort(readDocTe(text, doc), newRoot);
    text = addLink(text, { a: { device: attachTo, port: freePort(readDocTe(text, doc), attachTo) }, b: { device: newRoot, port: rootPort }, mode: "trunk", native, vlans: vlans.length || native ? vlans : carried });
  }
  let files: Files = { ...copied.files, [doc.teFile]: text };
  if (attachTo === null && options.sameUplinks) {
    const newRootNode = readDocTe(text, doc).nodes.find((n) => n.name === newRoot);
    for (const up of uplinksOf(model, root)) {
      const cur: WorkingDoc = { ...doc, files };
      const m = readDoc(cur);
      const u = m.te.nodes.find((n) => n.name === up);
      if (!u) continue;
      files = u.kind === "router" && newRootNode?.kind === "switch" ? gatewayOnSwitch(cur, m, up, newRoot) : attachDevices(cur, m, up, newRoot);
    }
  }
  return { files, names, root: newRoot, cidrs };
}

function readDocTe(text: string, doc: WorkingDoc): TeModel {
  return readDoc({ ...doc, files: { ...doc.files, [doc.teFile]: text } }).te;
}

/** What wiring router `router` to switch `sw` does (A5, 2026-11-21): the segments the switch carries,
 *  those the router still needs a leg on, and the links between the two already there. */
export function gatewayPlan(te: TeModel, router: string, sw: string): { carried: string[]; legs: string[]; links: TeLink[]; trunk: boolean } {
  const r = te.nodes.find((n) => n.name === router);
  const pairLink = (l: TeLink) => (l.a.device === router && l.b.device === sw) || (l.b.device === router && l.a.device === sw);
  const carried = carriedBy(te, sw).filter((s) => te.segments.some((x) => x.name === s));
  const legs = carried.filter((s) => !r?.nets.some((l) => l.segment === s));
  const links = te.links.filter(pairLink);
  return { carried, legs, links, trunk: vlanTrunkRouter(r) };
}

/** A router that takes several VLANs on one trunk (D13, in-guest 802.1Q): a VyOS router. A Debian
 *  router keeps one single-segment link per segment (the engine's NSW-060). */
export function vlanTrunkRouter(r: Pick<TeNode, "image" | "kind"> | undefined): boolean {
  return Boolean(r && r.kind === "router" && r.image.toLowerCase().startsWith("vyos"));
}

/** Whether the pair's links are already the gateway's wiring: one trunk carrying every carried segment
 *  (a VyOS router, D13), else one single-segment link per carried segment. */
export function wiredAsGateway(plan: ReturnType<typeof gatewayPlan>): boolean {
  if (plan.trunk) {
    const l = plan.links[0];
    return plan.links.length === 1 && !!l && l.mode === "trunk" && plan.carried.length === new Set([...(l.native ? [l.native] : []), ...l.vlans]).size && plan.carried.every((s) => l.vlans.includes(s) || l.native === s);
  }
  const single = (l: TeLink) => (l.mode === "access" ? l.vlans : l.native && l.vlans.every((v) => v === l.native) ? [l.native] : []);
  const got = plan.links.flatMap(single);
  return plan.links.length === plan.carried.length && plan.carried.every((s) => got.includes(s));
}

/**
 * Router (or L3 switch) -> switch (A5, 2026-11-21): the router becomes the GATEWAY of every segment
 * the switch carries -- a leg on each, pinned at the lowest free of `.1`..`.9` (`gatewayAddress`: the
 * first router `.1`, the second `.2`) -- wired by one single-segment link per segment (a trunk whose
 * native is that segment, as `insertSwitch` writes; the engine plugs it into the leg's NIC). It had
 * been one bare trunk carrying the switch's segments with no leg on any: the router was not the LAN's
 * gateway, and the engine refuses such a link to a VM (NSW-050: it carries a segment the router has
 * no leg on; NSW-060: a VM trunk carries one segment). Links already between the pair are replaced,
 * so wiring an old bare trunk again repairs it. One edit (the caller's one undo step).
 */
export function gatewayOnSwitch(doc: WorkingDoc, model: DocModel, router: string, sw: string): Files {
  const te = model.te;
  const r = te.nodes.find((n) => n.name === router);
  const s = te.nodes.find((n) => n.name === sw);
  if (r?.kind !== "router") throw new Error(`'${router}' is not a router`);
  if (s?.kind !== "switch") throw new Error(`'${sw}' is not a switch`);
  const plan = gatewayPlan(te, router, sw);
  if (!plan.carried.length) throw new Error(`'${sw}' carries no segment yet; drop a host on it or give it a segment first`);
  if (!plan.legs.length && wiredAsGateway(plan)) throw new Error(`'${router}' is already the gateway on ${plan.carried.join(", ")} through '${sw}'`);
  let text = doc.files[doc.teFile];
  if (text === undefined) throw new Error(`the document has no '${doc.teFile}' to edit`);
  // The pair's old links go first (last index first), so their ports are free again.
  for (const l of [...plan.links].sort((x, y) => y.index - x.index)) text = removeLink(text, l.index);
  let cur = readDocTe(text, doc);
  const nets: TeNet[] = [...r.nets];
  for (const seg of plan.legs) {
    nets.push({ segment: seg, ip: gatewayAddress({ segments: cur.segments, nodes: cur.nodes.map((n) => (n.name === router ? { ...n, nets } : n)) }, seg) });
  }
  if (plan.legs.length) text = setNodeNets(text, router, nets);
  // The LAN keeps a gateway with a second router on it (the engine gives two router legs and no
  // `gateway:` none) or, with a VRRP group, takes the router in (D5).
  for (const seg of plan.legs) text = joinGateway(text, router, seg);
  cur = readDocTe(text, doc);
  if (plan.trunk) {
    // D13 (round 6 item 6): a VyOS router takes ONE trunk carrying every segment, `native` empty
    // (set it in the Link panel); the engine gives it one NIC whose legs are VLAN subinterfaces.
    text = addLink(text, { a: { device: router, port: freePort(cur, router) }, b: { device: sw, port: freePort(cur, sw) }, mode: "trunk", native: null, vlans: plan.carried });
    return { ...doc.files, [doc.teFile]: text };
  }
  for (const seg of plan.carried) {
    text = addLink(text, { a: { device: router, port: freePort(cur, router) }, b: { device: sw, port: freePort(cur, sw) }, mode: "trunk", native: seg, vlans: [seg] });
    cur = readDocTe(text, doc);
  }
  return { ...doc.files, [doc.teFile]: text };
}

/** One `links[]` entry between a device and a device or a host (§6.4); a router and a switch make
 *  the router that switch's gateway instead (`gatewayOnSwitch`, A5). */
export function attachDevices(doc: WorkingDoc, model: DocModel, from: string, to: string): Files {
  const te = model.te;
  if (from === to) throw new Error("a link joins two different devices");
  const a = te.nodes.find((n) => n.name === from);
  const b = te.nodes.find((n) => n.name === to);
  if (!a || !b) throw new Error(`no node group named '${a ? to : from}'`);
  if (a.kind === "router" && b.kind === "switch") return gatewayOnSwitch(doc, model, a.name, b.name);
  if (b.kind === "router" && a.kind === "switch") return gatewayOnSwitch(doc, model, b.name, a.name);
  // The device end goes first; a host-to-host pair has no device to link through.
  const [dev, other] = isDevice(a) ? [a, b] : isDevice(b) ? [b, a] : [null, null];
  if (!dev || !other) throw new Error(`neither '${from}' nor '${to}' is a switch or a router; a link needs a device at one end`);
  if (te.links.some((l) => (l.a.device === dev.name && l.b.device === other.name) || (l.b.device === dev.name && l.a.device === other.name))) throw new Error(`'${dev.name}' and '${other.name}' are already linked`);
  if (isDevice(other)) {
    const depth = deviceDepths(te);
    const deeper = (depth.get(other.name) ?? Number.POSITIVE_INFINITY) >= (depth.get(dev.name) ?? Number.POSITIVE_INFINITY) ? other : dev;
    const vlans = carriedBy(te, deeper.name);
    if (!vlans.length) throw new Error(`'${deeper.name}' carries no segment yet; give it a link to a host or a segment first, then trunk it`);
    const text = addLink(doc.files[doc.teFile]!, { a: { device: dev.name, port: freePort(te, dev.name) }, b: { device: other.name, port: freePort(te, other.name) }, mode: "trunk", vlans });
    return { ...doc.files, [doc.teFile]: text };
  }
  if (other.countValue > 1) throw new Error(`'${other.name}' is a group of ${other.countValue}; a link names one device`);
  const segment = other.nets[0]?.segment;
  if (!segment) throw new Error(`'${other.name}' is on no segment; attach it to one first`);
  const text = addLink(doc.files[doc.teFile]!, { a: { device: dev.name, port: freePort(te, dev.name) }, b: { device: other.name, port: freePort(te, other.name) }, mode: "access", vlans: [segment] });
  return { ...doc.files, [doc.teFile]: text };
}

/**
 * The switches no router reaches (R3-2): a parked duplicate, or a switch just placed. Reached
 * means a chain of `up` links from a router, or a segment the switch has a port on (or a link of
 * its carries) that a router has a leg on -- and the chain may run through HOSTS: a host is
 * reached when one of its legs is on a reached segment or an `up` link joins it to a reached
 * node, and a reached host's legs are reached segments too. So a switch behind an L3 host pair
 * (corp-twin-native's 8325h VSX pair, linked only to the 9K01/9K02 VRRP hosts that sit on a
 * router leg) is attached, as the engine deploys it. A link end may name a group member
 * (`web01`), resolved to its group. A twin with no router parks nothing (there is nothing to
 * attach to). While any switch is parked the page holds the document locally: no API validate,
 * no working-copy sync, every exit blocked with the reason.
 */
export function parkedDevices(te: TeModel): string[] {
  const reached = reachedNodes(te, false);
  if (!reached) return [];
  // A switch reached only through a down or blocked link is standby, not parked (round 6 item 5).
  const standby = reachedNodes(te, true)!;
  return te.nodes.filter((n) => n.kind === "switch" && !reached.has(n.name) && !standby.has(n.name)).map((n) => n.name);
}

/** The switches reached only through a `down` or `blocked` link (round 6 item 5): IT's access switch
 *  that is down, a second uplink STP-blocked. Not parked -- no CV-PARK, no hold on the page -- but
 *  drawn dashed, and nothing deploys for them (a down or blocked link deploys nothing, §2.5); the
 *  design-health line names them. */
export function standbyDevices(te: TeModel): string[] {
  const reached = reachedNodes(te, false);
  if (!reached) return [];
  const all = reachedNodes(te, true)!;
  return te.nodes.filter((n) => n.kind === "switch" && !reached.has(n.name) && all.has(n.name)).map((n) => n.name);
}

/** The node names a router reaches (`parkedDevices`' walk); `anyState` lets down and blocked links
 *  join too. Null for a twin with no router (nothing to reach from). */
function reachedNodes(te: TeModel, anyState: boolean): Set<string> | null {
  const routers = te.nodes.filter((n) => n.kind === "router");
  if (!routers.length) return null;
  const reached = new Set(routers.map((r) => r.name));
  const routed = new Set(routers.flatMap((r) => r.nets.map((l) => l.segment)));
  // A down or blocked link deploys nothing (topology-layers §2.5): it carries no segment and joins nothing here either.
  const up = te.links.filter((l) => anyState || l.state === "up").map((l) => ({ a: nodeOfEnd(te, l.a.device)?.node.name ?? l.a.device, b: nodeOfEnd(te, l.b.device)?.node.name ?? l.b.device, segs: [...(l.native ? [l.native] : []), ...l.vlans] }));
  const segsOf = (n: TeNode): string[] => [...n.nets.map((l) => l.segment), ...(n.kind === "switch" ? up.filter((l) => l.a === n.name || l.b === n.name).flatMap((l) => l.segs) : [])];
  const candidates = te.nodes.filter((n) => n.kind !== "router");
  for (let changed = true; changed; ) {
    changed = false;
    for (const n of candidates) {
      if (reached.has(n.name)) continue;
      const linked = up.some((l) => (l.a === n.name && reached.has(l.b)) || (l.b === n.name && reached.has(l.a)));
      if (!linked && !segsOf(n).some((seg) => routed.has(seg))) continue;
      reached.add(n.name);
      if (n.kind !== "switch") for (const l of n.nets) routed.add(l.segment);
      changed = true;
    }
  }
  return reached;
}
