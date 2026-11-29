/**
 * An open site fold is an ordinary parent in the tree (2026-11-29), over new-corp-v3 (a cast twin
 * relocated into 10.78.0.0/16: router `gw` with the over-budget site 10.78 -- twelve segments, a
 * Fan-out of four and its own "+8 more" -- beside two sibling subtrees, the switch `internet-sink`
 * with its hosts and the router `gw-2` with its switch and hosts). Opened, the header sits centred
 * over its row; the subtree's full width is reserved, so no sibling's box (and none of its hosts)
 * lies in its column; every host stays under its own switch; the header's legs share one bus; a
 * frame lies behind the members; the closed layout is the one it always was; and the refit fits
 * the whole drawing only when it no longer fits the view.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { FOLD_FIT_MIN_ZOOM, foldRefitViewport } from "../src/features/edit-canvas/canvas/fit";
import { freeLayout } from "../src/features/edit-canvas/canvas/free";
import { ID, type CanvasNode } from "../src/features/edit-canvas/canvas/placement";
import { TREE_ID, foldFrameId, openFoldId, placeTree } from "../src/features/edit-canvas/canvas/tree";
import { documentGraph, readDoc } from "../src/features/edit-canvas/edit/document";
import { buildGraph } from "../src/features/edit-canvas/model/graph";

const TE = readFileSync(resolve(__dirname, "fixtures/new-corp-v3.te.yaml"), "utf8");
const SITE = "site:gw|10.78";
const TILE = openFoldId(SITE);

function place(expanded: string[] = [], fan?: number) {
  const g = documentGraph(readDoc({ id: "new-corp-v3", teFile: "te.yaml", files: { "te.yaml": TE } }), "new-corp-v3");
  return placeTree(buildGraph(g.exportData, g.cast), {}, { extraLegs: g.extraLegs, uplinks: g.uplinks, tree: g.tree, expanded, ...(fan ? { fan } : {}) });
}
type P = ReturnType<typeof place>;
type Span = { l: number; r: number; t: number; b: number };
const byId = (p: P) => new Map(p.nodes.map((n) => [n.id, n]));
const span = (n: CanvasNode): Span => ({ l: n.position.x, r: n.position.x + (n.width ?? 0), t: n.position.y, b: n.position.y + (n.height ?? 0) });
const union = (xs: Span[]): Span => ({ l: Math.min(...xs.map((s) => s.l)), r: Math.max(...xs.map((s) => s.r)), t: Math.min(...xs.map((s) => s.t)), b: Math.max(...xs.map((s) => s.b)) });
const overlaps = (a: Span, b: Span) => a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b;
const cx = (s: Span) => (s.l + s.r) / 2;
/** A switch's host row (its hosts, role bands and `+N`): the drawn boxes its access and fold edges reach. */
const hostRow = (p: P, parent: string) => p.edges.filter((e) => e.source === parent && (e.target.startsWith("host:") || e.target.startsWith("hostfold:") || e.id.startsWith("rungs:"))).map((e) => e.target);
/** A node and everything below it in the tree: an open tile's row, a switch's host row, recursively. */
function subtree(p: P, id: string): string[] {
  const kids = [...(p.rows?.[id] ?? []), ...hostRow(p, id)];
  return [id, ...kids.flatMap((k) => subtree(p, k))];
}

describe("new-corp-v3 with the 10.78 site open", () => {
  const p = place([SITE]);
  const at = byId(p);
  const row = p.rows?.[TILE] ?? [];
  const tile = at.get(TILE)!;

  it("opens to the Fan-out's four switches and its own Show 8 more, under a header with the closed words", () => {
    expect(p.overBudget).toBeNull();
    expect(row.filter((id) => id.startsWith(ID.segment(""))).length).toBe(4);
    expect(row.at(-1)).toBe(TREE_ID.rowOverflow(SITE));
    expect(tile.data).toMatchObject({ kind: "overflow", expanded: true, label: "10.78 · 12 segments", hosts: 46 });
    expect(at.get(TREE_ID.rowOverflow(SITE))!.data).toMatchObject({ kind: "overflow", hidden: 8, inFold: true });
  });

  it("centres the header over the extent of its children, on the rail's tier", () => {
    const kids = union(row.map((id) => span(at.get(id)!)));
    expect(cx(span(tile))).toBeCloseTo(cx(kids), 6);
    // On the rail beside internet-sink (one tier), its row one tier below.
    const sink = span(at.get(ID.segment("internet-sink"))!);
    expect(cx({ ...span(tile), l: span(tile).t, r: span(tile).b })).toBeCloseTo(cx({ ...sink, l: sink.t, r: sink.b }), 6);
    expect(kids.t).toBeGreaterThan(span(tile).b);
    // The carrier sits centred over its rail, so the gw -> header drop is an ordinary tree edge.
    const rail = union((p.rows?.[ID.router("gw")] ?? []).map((id) => span(at.get(id)!)));
    expect(cx(span(at.get(ID.router("gw"))!))).toBeCloseTo(cx(rail), 6);
  });

  it("routes every leg out of the header along ONE bus: one stem, one horizontal y, a drop each", () => {
    const legs = p.edges.filter((e) => e.source === TILE);
    expect(legs.map((e) => e.target).sort()).toEqual([...row].sort());
    const buses = new Set<number>();
    const stems = new Set<number>();
    for (const e of legs) {
      const pts = e.data!.route!.points;
      stems.add(Math.round(pts[0]!.x));
      const flat = pts.slice(1).filter((q, i) => Math.abs(q.y - pts[i]!.y) < 0.01 && Math.abs(q.x - pts[i]!.x) > 0.01);
      for (const q of flat) buses.add(Math.round(q.y * 100) / 100);
      expect(pts.at(-1)!.x).toBeCloseTo(cx(span(at.get(e.target)!)), 6);
    }
    expect(stems.size).toBe(1);
    expect(buses.size).toBe(1);
    // "+8 more" hangs off the same bus, and stays a leg of folded segments.
    const more = legs.find((e) => e.target === TREE_ID.rowOverflow(SITE))!;
    expect(more.data).toMatchObject({ kind: "leg", folded: 8 });
  });

  it("keeps every host under its own switch, inside that switch's column", () => {
    const hosts = p.nodes.filter((n) => n.data.kind === "host");
    expect(hosts.length).toBeGreaterThan(0);
    for (const h of hosts) {
      const parent = p.edges.find((e) => e.target === h.id && (e.id.startsWith("leg:") || e.type === "link"))!.source;
      const col = union(subtree(p, parent).map((id) => span(at.get(id)!)));
      const hs = span(h);
      expect(hs.l, h.id).toBeGreaterThanOrEqual(col.l - 0.01);
      expect(hs.r, h.id).toBeLessThanOrEqual(col.r + 0.01);
      // The row is centred under its switch.
      const rowSpan = union(hostRow(p, parent).map((id) => span(at.get(id)!)));
      expect(cx(rowSpan), h.id).toBeCloseTo(cx(span(at.get(parent)!)), 6);
    }
    // internet-sink's hosts are under internet-sink, not beneath the fold.
    const sink = span(at.get(ID.segment("internet-sink"))!);
    for (const id of hostRow(p, ID.segment("internet-sink"))) expect(Math.abs(cx(span(at.get(id)!)) - cx(sink))).toBeLessThan(sink.r - sink.l);
  });

  it("gives the fold and its siblings (internet-sink, gw-2) their own columns: no two subtrees overlap", () => {
    const fold = union(subtree(p, TILE).map((id) => span(at.get(id)!)));
    const sink = union(subtree(p, ID.segment("internet-sink")).map((id) => span(at.get(id)!)));
    const gw2 = union([ID.router("gw-2"), ...subtree(p, ID.segment("seg-10-80-34-0"))].map((id) => span(at.get(id)!)));
    const boxes = { fold, sink, gw2 };
    for (const [a, sa] of Object.entries(boxes)) for (const [b, sb] of Object.entries(boxes)) if (a < b) expect(overlaps(sa, sb), `${a} / ${b}`).toBe(false);
    // As columns, too: they share tiers, so their x intervals are disjoint.
    const xs = Object.values(boxes).sort((a, b) => a.l - b.l);
    for (let i = 1; i < xs.length; i++) expect(xs[i]!.l).toBeGreaterThan(xs[i - 1]!.r);
    // And no drawn box at all lies on another (the frame aside, which lies behind its members).
    const top = p.nodes.filter((n) => !n.parentId && n.type !== "foldframe");
    for (let i = 0; i < top.length; i++) for (let j = i + 1; j < top.length; j++) expect(overlaps(span(top[i]!), span(top[j]!)), `${top[i]!.id} / ${top[j]!.id}`).toBe(false);
  });

  it("draws one frame behind the header's row and their hosts, the header a tab on its top edge", () => {
    const frames = p.nodes.filter((n) => n.type === "foldframe");
    expect(frames.map((n) => n.id)).toEqual([foldFrameId(SITE)]);
    const f = frames[0]!;
    expect(f).toMatchObject({ zIndex: -1, selectable: false, draggable: false });
    expect(p.nodes[0]!.id).toBe(f.id);
    const fs = span(f);
    for (const id of subtree(p, TILE).filter((x) => x !== TILE)) {
      const s = span(at.get(id)!);
      expect(s.l >= fs.l && s.r <= fs.r && s.t >= fs.t && s.b <= fs.b, id).toBe(true);
    }
    const ts = span(tile);
    expect(fs.t).toBeCloseTo((ts.t + ts.b) / 2, 6);
    expect(ts.l >= fs.l && ts.r <= fs.r).toBe(true);
    // Siblings stay outside it.
    for (const id of [ID.segment("internet-sink"), ID.router("gw-2"), ...hostRow(p, ID.segment("internet-sink"))]) expect(overlaps(span(at.get(id)!), fs), id).toBe(false);
  });

  it("the free layout draws no frame", () => {
    expect(freeLayout(p).nodes.some((n) => n.type === "foldframe")).toBe(false);
  });
});

describe("new-corp-v3 closed", () => {
  it("draws the site fold as before: no frame, the closed tile's words", () => {
    const p = place();
    expect(p.nodes.some((n) => n.type === "foldframe")).toBe(false);
    const fold = p.nodes.find((n) => n.id === TREE_ID.siteFold("gw", "10.78"))!;
    expect(fold.data).toMatchObject({ kind: "overflow", expanded: false, label: "10.78 · 12 segments", hosts: 46 });
    expect((fold.data as { inFold?: boolean }).inFold).toBeUndefined();
  });
});

describe("the refit after a fold toggles", () => {
  const p = place([SITE]);
  const view = { width: 1400, height: 800 };
  it("leaves the view alone when the whole drawing still fits it", () => {
    expect(foldRefitViewport(p, SITE, { width: 4000, height: 2000 }, { x: 0, y: 0, zoom: 1 })).toBeNull();
  });
  it("fits the whole drawing, padded, when it no longer fits -- gw-2 included", () => {
    const v = foldRefitViewport(p, SITE, view, { x: 0, y: 0, zoom: 1 })!;
    expect(v).not.toBeNull();
    expect(v.zoom).toBeGreaterThanOrEqual(FOLD_FIT_MIN_ZOOM);
    const gw2 = p.nodes.find((n) => n.id === ID.router("gw-2"))!;
    const right = (gw2.position.x + (gw2.width ?? 0)) * v.zoom + v.x;
    expect(right).toBeLessThanOrEqual(view.width);
    const left = Math.min(...p.nodes.map((n) => n.position.x)) * v.zoom + v.x;
    expect(left).toBeGreaterThanOrEqual(0);
  });
  it("below 50 % it frames the router and the changed row instead, unless they are in view", () => {
    const small = { width: 600, height: 400 };
    const v = foldRefitViewport(p, SITE, small, { x: 5000, y: 5000, zoom: 1 })!;
    expect(v.zoom).toBe(FOLD_FIT_MIN_ZOOM);
  });
});
