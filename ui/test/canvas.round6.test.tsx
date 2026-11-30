/**
 * Canvas round 6 (2026-11-30): the bugs found rebuilding the corp twin by hand. One block per item;
 * each reproduces the live failure first, then holds the fix.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { findByName } from "../src/features/edit-canvas/model/search";
import { DropPopover } from "../src/features/edit-canvas/add/DropPopover";

import { applyDeviceDrop } from "../src/features/edit-canvas/add/drop";
import { REHOME_MIN_DRAG, freeSpotNear, keyOnCanvas, rehomeOnRelease } from "../src/features/edit-canvas/Canvas";
import { addMissingLegs, attach, detach, readDoc, rehome, removeSegment, renameNode, renameSegment, routerLegsAdded, type WorkingDoc } from "../src/features/edit-canvas/edit/document";
import { insertSwitch } from "../src/features/edit-canvas/edit/switches";
import { applyIntent, connectIntent } from "../src/features/edit-canvas/edit/connect";
import { localFindings, resolveFinding, type CheckRecord } from "../src/features/edit-canvas/edit/check";
import { Checks } from "../src/features/edit-canvas/SidePanel";
import { parkedDevices, standbyDevices } from "../src/features/edit-canvas/edit/subtree";
import { healthHints } from "../src/features/edit-canvas/add/catalog";
import { documentGraph } from "../src/features/edit-canvas/edit/document";
import { placeTree } from "../src/features/edit-canvas/canvas/tree";
import { buildGraph } from "../src/features/edit-canvas/model/graph";
import { readTap } from "../src/features/edit-canvas/edit/tap";
import { readTfc } from "../src/features/edit-canvas/edit/tfc";
import { validateTe } from "../src/features/edit-canvas/edit/validate";

/** A router on three LANs; `users` holds three single hosts and a ×4 group, the shape of new-corp-v3's seg-10-80-16-0-20. */
const TE = `twin_config:
  id: r6
  segments:
    - { name: users, cidr: 10.80.16.0/24 }
    - { name: servers, cidr: 10.80.32.0/24 }
    - { name: lab, cidr: 10.80.48.0/24, vrrp: { vip: 10.80.48.1, members: [gw, gw2], priority: { gw: 200 } } }
  nodes:
    - name: gw
      kind: router
      image: vyos@v1
      nets:
        - { segment: users }
        - { segment: servers }
        - { segment: lab, ip: 10.80.48.2 }
    - name: gw2
      kind: router
      image: vyos@v1
      nets:
        - { segment: lab, ip: 10.80.48.3 }
    - { name: ws1, image: debian@v1, nets: [{ segment: users, ip: 10.80.16.10 }] }
    - { name: ws2, image: debian@v1, nets: [{ segment: users, ip: 10.80.16.11 }] }
    - { name: ws3, image: debian@v1, nets: [{ segment: users, ip: 10.80.16.12 }] }
    - { name: crowd, image: debian@v1, count: 4, net: users }
    - { name: db, image: debian@v1, net: servers }
`;

const TAP = `tap-plan:
  target: r6
  bindings:
  - selector:
      scope: segment
      target: users
    sensors: [s1]
  - selector: { scope: port, target: ws1, segment: users }
    sensors: [s1]
  - selector: { scope: boundary, target: [users, servers] }
    sensors: [s1]
`;

const TFC = `traffic-profile:
  target: r6
  assignments:
  - node: ws1
    persona: office
  emulated:
    - { group: ws1, count: 3 }
    - { group: inet, external: true, segment: users, role: web, count: 2 }
  lines:
    - { from: ws1, to: db, mix: web, rate_cps: 5 }
`;

const doc = (files: Record<string, string> = {}): WorkingDoc => ({ id: "r6", teFile: "te.yaml", files: { "te.yaml": TE, "tap/default.yaml": TAP, "tfc/default.yaml": TFC, ...files } });
const step = (d: WorkingDoc, fn: (d: WorkingDoc) => Record<string, string>): WorkingDoc => ({ ...d, files: fn(d) });
const errors = (d: WorkingDoc) => validateTe(readDoc(d).te).filter((f) => f.severity === "error");

/** Lines of `b` that differ from `a`, as [before, after] pairs (the files keep their line count on a rename). */
function changedLines(a: string, b: string): Array<[string, string]> {
  const x = a.split("\n");
  const y = b.split("\n");
  expect(y.length).toBe(x.length);
  return x.flatMap((l, i) => (l === y[i] ? [] : [[l, y[i]!] as [string, string]]));
}

describe("item 1: a rename rewrites every reference to the name, in one edit", () => {
  it("renaming an inserted switch keeps its router trunk and host links (the live CV-040 x10)", () => {
    let d = doc();
    const ins = insertSwitch(d, readDoc(d), "users");
    d = step(d, () => ins.files);
    expect(ins.name).toBe("sw-users");
    expect(errors(d)).toEqual([]);
    const before = d.files["te.yaml"]!;
    d = step(d, (x) => renameNode(x, readDoc(x), "sw-users", "telstar-switch"));
    const te = readDoc(d).te;
    expect(te.links.filter((l) => [l.a.device, l.b.device].includes("telstar-switch"))).toHaveLength(4); // trunk + 3 hosts
    expect(te.links.some((l) => [l.a.device, l.b.device].includes("sw-users"))).toBe(false);
    expect(errors(d)).toEqual([]);
    // The te diff is the name and nothing else.
    for (const [was, now] of changedLines(before, d.files["te.yaml"]!)) expect(now).toBe(was.replace("sw-users", "telstar-switch"));
  });

  it("rename once and back is the original text", () => {
    let d = doc();
    d = step(d, (x) => insertSwitch(x, readDoc(x), "users").files);
    const start = d.files;
    d = step(d, (x) => renameNode(x, readDoc(x), "sw-users", "telstar-switch"));
    d = step(d, (x) => renameNode(x, readDoc(x), "telstar-switch", "sw-users"));
    expect(d.files).toEqual(start);
  });

  it("a host rename follows into its tap port selector, its traffic binding, emulated group and lines", () => {
    let d = doc();
    d = step(d, (x) => insertSwitch(x, readDoc(x), "users").files);
    d = step(d, (x) => renameNode(x, readDoc(x), "ws1", "desk1"));
    const m = readDoc(d);
    expect(m.te.links.some((l) => l.b.device === "desk1")).toBe(true);
    expect(readTap(d.files["tap/default.yaml"]!).bindings[1]).toMatchObject({ scope: "port", targets: ["desk1"], segment: "users" });
    const tfc = readTfc(d.files["tfc/default.yaml"]!);
    expect(tfc.assignments[0]).toMatchObject({ by: "node", target: "desk1" });
    expect(tfc.emulated.map((e) => e.group)).toEqual(["desk1", "inet"]);
    expect(tfc.lines[0]).toMatchObject({ from: "desk1", to: "db" });
  });

  it("a router rename follows into a segment's VRRP members and priority", () => {
    let d = doc();
    d = step(d, (x) => renameNode(x, readDoc(x), "gw", "hq-mx"));
    const lab = readDoc(d).te.segments.find((s) => s.name === "lab")!;
    expect(lab.vrrp).toMatchObject({ members: ["hq-mx", "gw2"], priority: { "hq-mx": 200 } });
  });

  it("a link end naming one instance of a ×N group follows the group's rename", () => {
    const te = TE.replace("    - { name: db,", "    - { name: tor, kind: switch, role: l2-switch }\n    - { name: db,") + `  links:
    - a: { device: tor, port: P1 }
      b: { device: crowd02, port: eth0 }
      mode: access
      vlans: [users]
`;
    let d = doc({ "te.yaml": te });
    d = step(d, (x) => renameNode(x, readDoc(x), "crowd", "mob"));
    expect(readDoc(d).te.links[0]!.b.device).toBe("mob02");
  });

  it("refuses a name that is taken or not a name, changing nothing", () => {
    const d = doc();
    expect(() => renameNode(d, readDoc(d), "ws1", "ws2")).toThrow(/already exists/);
    expect(() => renameNode(d, readDoc(d), "ws1", "bad name")).toThrow(/not a name/);
  });

  it("a segment rename follows into link native / vlans, tap targets and an external group's segment", () => {
    let d = doc();
    d = step(d, (x) => insertSwitch(x, readDoc(x), "users").files);
    d = step(d, (x) => renameSegment(x, readDoc(x), "users", "corp-lan"));
    const m = readDoc(d);
    expect(m.te.links.every((l) => !l.vlans.includes("users") && l.native !== "users")).toBe(true);
    expect(m.te.links.find((l) => l.a.device === "gw")).toMatchObject({ native: "corp-lan", vlans: ["corp-lan"] });
    const taps = readTap(d.files["tap/default.yaml"]!).bindings;
    expect(taps.map((b) => [b.targets, b.segment])).toEqual([[["corp-lan"], null], [["ws1"], "corp-lan"], [["corp-lan", "servers"], null]]);
    expect(readTfc(d.files["tfc/default.yaml"]!).emulated[1]!.segment).toBe("corp-lan");
    expect(errors(d)).toEqual([]);
  });
});

describe("item 2: Remove segment touches only that segment's attachments", () => {
  it("a router on three segments keeps the other two legs, addresses and all", () => {
    let d = doc();
    d = step(d, (x) => removeSegment(x, readDoc(x), "servers"));
    const gw = readDoc(d).te.nodes.find((n) => n.name === "gw")!;
    expect(gw.nets).toEqual([{ segment: "users", ip: null }, { segment: "lab", ip: "10.80.48.2" }]);
  });

  it("a click on a router's drop line, released over another segment's box, re-homes nothing", () => {
    const d = { segment: "c3850-lan", down: { x: 400, y: 300 } };
    expect(rehomeOnRelease(d, { x: 400, y: 300 }, "eng-lan")).toBeNull();
    expect(rehomeOnRelease(d, { x: 403, y: 302 }, "eng-lan")).toBeNull();
    expect(rehomeOnRelease(d, { x: 400 + REHOME_MIN_DRAG, y: 300 }, "eng-lan")).toBe("eng-lan");
    expect(rehomeOnRelease(d, { x: 480, y: 300 }, "c3850-lan")).toBeNull();
    expect(rehomeOnRelease(d, { x: 480, y: 300 }, null)).toBeNull();
  });

  it("the live chain: a re-home is what moved the leg, and Remove segment then took it (the cause)", () => {
    // n9k-tor on two segments; a switch dropped on the pane gets eng-lan. The click re-homed
    // c3850-lan -> eng-lan (n9k-tor "on this segment", never attached); removing eng-lan left one leg.
    const te = `twin_config:
  id: chain
  segments:
    - { name: seg-34, cidr: 10.80.34.0/24 }
    - { name: c3850-lan, cidr: 10.80.97.0/24 }
  nodes:
    - name: n9k-tor
      kind: router
      image: vyos@v1
      nets:
        - { segment: seg-34 }
        - { segment: c3850-lan }
`;
    let d: WorkingDoc = { id: "chain", teFile: "te.yaml", files: { "te.yaml": te } };
    d = step(d, (x) => applyDeviceDrop(x, readDoc(x), { card: "switch", os: null, role: null, persona: null, count: 1, prefix: "eng-8325", target: { pane: true }, image: null }).files);
    d = step(d, (x) => attach(x, readDoc(x), "eng-8325", "seg-34"));
    d = step(d, (x) => detach(x, readDoc(x), "eng-8325", "eng-lan"));
    const clicked = step(d, (x) => rehome(x, readDoc(x), "n9k-tor", "c3850-lan", "eng-lan"));
    const lost = step(clicked, (x) => removeSegment(x, readDoc(x), "eng-lan"));
    expect(readDoc(lost).te.nodes.find((n) => n.name === "n9k-tor")!.nets.map((l) => l.segment)).toEqual(["seg-34"]);
    expect(lost.files["te.yaml"]).toMatch(/name: n9k-tor[\s\S]*?net: seg-34\n/);
    // Without the re-home (a click now re-homes nothing), the removal keeps both legs.
    const kept = step(d, (x) => removeSegment(x, readDoc(x), "eng-lan"));
    expect(readDoc(kept).te.nodes.find((n) => n.name === "n9k-tor")!.nets.map((l) => l.segment)).toEqual(["seg-34", "c3850-lan"]);
  });

  it("a drop under a router names the leg the router took (the other auto-attach)", () => {
    const d = doc();
    const before = readDoc(d).te;
    const r = applyDeviceDrop(d, readDoc(d), { card: "switch", os: null, role: null, persona: null, count: 1, prefix: "eng-8325", target: { router: "gw" }, image: null });
    expect(routerLegsAdded(before, readDoc({ ...d, files: r.files }).te)).toEqual([{ router: "gw", segment: "eng-lan" }]);
    const pane = applyDeviceDrop(d, readDoc(d), { card: "switch", os: null, role: null, persona: null, count: 1, prefix: "eng-8325", target: { pane: true }, image: null });
    expect(routerLegsAdded(before, readDoc({ ...d, files: pane.files }).te)).toEqual([]);
  });
});

describe("D12 / CV-049: a link carrying a segment its router end has no leg on", () => {
  const te = `twin_config:
  id: gap
  segments:
    - { name: seg-34, cidr: 10.80.34.0/24 }
    - { name: c3850-lan, cidr: 10.80.97.0/24 }
  nodes:
    - { name: n9k-tor, kind: router, image: vyos@v1, net: seg-34 }
    - { name: c3850, kind: switch, role: l2-switch, net: c3850-lan }
  links:
    - a: { device: n9k-tor, port: eth1 }
      b: { device: c3850, port: P2 }
      mode: trunk
      native: c3850-lan
      vlans: [c3850-lan]
`;
  const gap: WorkingDoc = { id: "gap", teFile: "te.yaml", files: { "te.yaml": te } };

  it("is a warning (the engine gives the leg at deploy) naming the router, the segment and the fix", () => {
    expect(errors(gap)).toEqual([]);
    const f = validateTe(readDoc(gap).te).filter((x) => x.rule_id === "CV-049");
    expect(f).toHaveLength(1);
    expect(f[0]!.severity).toBe("warning");
    expect(f[0]!.message).toBe("link 0: 'n9k-tor' carries 'c3850-lan' but declares no leg on it; the link gives it one at deploy (unpinned, on a later NIC): declare it (Add the missing legs) or take c3850-lan off the link");
    expect(f[0]!.location).toBe("twin_config.links[0]");
  });

  it("a down or blocked link deploys nothing and is not flagged", () => {
    const down = { ...gap, files: { "te.yaml": te.replace("      vlans: [c3850-lan]\n", "      vlans: [c3850-lan]\n      state: down\n") } };
    expect(validateTe(readDoc(down).te).filter((x) => x.rule_id === "CV-049")).toEqual([]);
  });

  it("the one-click fix gives the router the leg, one edit, and Check is clean", () => {
    const fixed = step(gap, (x) => addMissingLegs(x, readDoc(x)));
    expect(readDoc(fixed).te.nodes.find((n) => n.name === "n9k-tor")!.nets).toEqual([{ segment: "seg-34", ip: null }, { segment: "c3850-lan", ip: null }]);
    expect(validateTe(readDoc(fixed).te).filter((x) => x.rule_id === "CV-049")).toEqual([]);
  });
});

describe("item 3: a Switch dropped on a segment takes the typed name", () => {
  it("prefix core-sw: the node is core-sw and its trunk and host links name it", () => {
    const d = doc();
    const r = applyDeviceDrop(d, readDoc(d), { card: "switch", os: null, role: null, persona: null, count: 1, prefix: "core-sw", target: { segment: "users" }, image: null, switchType: "managed" });
    expect(r.names).toEqual(["core-sw"]);
    const te = readDoc({ ...d, files: r.files }).te;
    expect(te.nodes.find((n) => n.name === "core-sw")?.kind).toBe("switch");
    expect(r.files["te.yaml"]).toMatch(/name: core-sw\n(\s+\w+: .*\n)*?\s+stp: rstp/);
    expect(te.links.filter((l) => [l.a.device, l.b.device].includes("core-sw"))).toHaveLength(4);
    expect(te.nodes.some((n) => n.name === "sw-users")).toBe(false);
  });

  it("the popover's Name prefix shows sw-<segment> and commits what is typed", () => {
    const onCommit = vi.fn();
    const props = { item: { kind: "device" as const, id: "switch", label: "Switch", card: "switch" as const }, target: { segment: "users" }, te: readDoc(doc()).te, personas: [], profiles: [], sensors: [], at: { x: 0, y: 0 }, onCommit, onCancel: () => {} };
    const { unmount } = render(<DropPopover {...props} />);
    const field = screen.getByLabelText("Name prefix") as HTMLInputElement;
    expect(field.value).toBe("sw-users");
    fireEvent.change(field, { target: { value: "telstar-switch" } });
    fireEvent.click(screen.getByRole("button", { name: /^Add$/ }));
    expect(onCommit.mock.calls[0]![0].spec).toMatchObject({ prefix: "telstar-switch", target: { segment: "users" } });
    unmount();
  });
});

describe("item 4: a card click with nothing selected lands in free space near the view centre", () => {
  it("six clicks at the same centre give six spots, none overlapping each other or what is there", () => {
    const W = 120, H = 60;
    const boxes = [{ x: -60, y: -30, w: 120, h: 60 }, { x: 100, y: -200, w: 400, h: 80 }];
    const spots: Array<{ x: number; y: number }> = [];
    for (let i = 0; i < 6; i++) {
      const c = freeSpotNear(boxes, { x: 0, y: 0 }, W, H);
      spots.push(c);
      boxes.push({ x: c.x - W / 2, y: c.y - H / 2, w: W, h: H });
    }
    const overlap = (a: { x: number; y: number; w: number; h: number }, b: typeof a) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) expect(overlap(boxes[i]!, boxes[j]!)).toBe(false);
    expect(new Set(spots.map((p) => `${p.x},${p.y}`)).size).toBe(6);
    // Near the centre: within three rings.
    for (const p of spots) expect(Math.hypot(p.x, p.y)).toBeLessThan(3 * (W + 24) * 1.5);
  });

  it("a clear centre is used as it is", () => {
    expect(freeSpotNear([{ x: 500, y: 500, w: 10, h: 10 }], { x: 3.4, y: 7.6 }, 120, 60)).toEqual({ x: 3, y: 8 });
  });
});

describe("item 5: a switch reached only through a down or blocked link is standby, not parked", () => {
  const te = (state: string, extra = "") => `twin_config:
  id: it
  segments:
    - { name: core, cidr: 10.80.16.0/24 }
    - { name: hw-lan, cidr: 10.80.99.0/24 }
  nodes:
    - { name: hq-mx, kind: router, image: vyos@v1, net: core }
    - { name: telstar-switch, kind: switch, role: l2-switch, stp: rstp, net: core }
    - { name: hwlab2960s, kind: switch, role: l2-switch, stp: rstp, net: hw-lan }
    - { name: lone, kind: switch, role: l2-switch }
  links:
    - a: { device: hq-mx, port: eth1 }
      b: { device: telstar-switch, port: P1 }
      mode: trunk
      native: core
      vlans: [core]
    - a: { device: telstar-switch, port: P11 }
      b: { device: hwlab2960s, port: P1 }
      mode: trunk
      vlans: [hw-lan]
      state: ${state}
${extra}`;
  const model = (state: string, extra = "") => readDoc({ id: "it", teFile: "te.yaml", files: { "te.yaml": te(state, extra) } });

  it("the link set to down: no CV-PARK for hwlab2960s (only the unlinked switch stays parked), a hint names it", () => {
    const m = model("down");
    expect(parkedDevices(m.te)).toEqual(["lone"]);
    expect(standbyDevices(m.te)).toEqual(["hwlab2960s"]);
    const park = localFindings(m, parkedDevices(m.te), null).filter((f) => f.rule_id === "CV-PARK");
    expect(park.map((f) => f.message.split(" ")[0])).toEqual(["lone"]);
    expect(healthHints(m.te, [])).toContain("1 switch behind a down or blocked link (deploys nothing)");
  });

  it("blocked counts the same; up is an ordinary attached switch", () => {
    expect(standbyDevices(model("blocked").te)).toEqual(["hwlab2960s"]);
    expect(standbyDevices(model("up").te)).toEqual([]);
    expect(parkedDevices(model("up").te)).toEqual(["lone"]);
  });

  it("a switch with an up uplink and a second, STP-blocked one is simply attached", () => {
    const m = model("up", `    - a: { device: hq-mx, port: eth2 }
      b: { device: hwlab2960s, port: P2 }
      mode: trunk
      vlans: [hw-lan]
      state: blocked
`);
    expect(standbyDevices(m.te)).toEqual([]);
    expect(parkedDevices(m.te)).toEqual(["lone"]);
  });

  it("the standby switch is drawn dashed (its node says standby), not with the parked badge", () => {
    const m = model("down");
    const g = documentGraph(m, "it");
    const placed = placeTree(buildGraph(g.exportData, g.cast), {}, { extraLegs: g.extraLegs, uplinks: g.uplinks, tree: g.tree, parked: parkedDevices(m.te), standby: standbyDevices(m.te) });
    const hw = placed.nodes.find((n) => n.data.kind === "device" && n.data.name === "hwlab2960s")!;
    expect(hw.data).toMatchObject({ standby: true, parked: false });
  });
});

describe("item 7: a switch attaches to a small transit, address-less", () => {
  const te = `twin_config:
  id: tr
  segments:
    - { name: transit-1, cidr: 10.254.0.0/29 }
    - { name: p2p, cidr: 10.254.0.8/30 }
    - { name: lan, cidr: 10.80.1.0/24 }
  nodes:
    - { name: r1, kind: router, image: vyos@v1, nets: [{ segment: transit-1, ip: 10.254.0.1 }, { segment: p2p, ip: 10.254.0.9 }] }
    - { name: r2, kind: router, image: vyos@v1, nets: [{ segment: transit-1, ip: 10.254.0.2 }, { segment: p2p, ip: 10.254.0.10 }] }
    - { name: sw, kind: switch, role: l2-switch, net: lan }
`;
  const d0: WorkingDoc = { id: "tr", teFile: "te.yaml", files: { "te.yaml": te } };

  it("a /29 and a /30 that each hold two routers: both attaches succeed with no ip", () => {
    let d = step(d0, (x) => attach(x, readDoc(x), "sw", "transit-1"));
    d = step(d, (x) => attach(x, readDoc(x), "sw", "p2p"));
    expect(readDoc(d).te.nodes.find((n) => n.name === "sw")!.nets).toEqual([{ segment: "lan", ip: null }, { segment: "transit-1", ip: null }, { segment: "p2p", ip: null }]);
    expect(errors(d)).toEqual([]);
  });

  it("a host is still numbered from .10 (unchanged), so a /29 has no room for it", () => {
    const d = { ...d0, files: { "te.yaml": te + "    - { name: h, image: debian@v1, net: lan }\n" } };
    expect(() => attach(d, readDoc(d), "h", "transit-1")).toThrow(/room for 0 more hosts from \.10/);
  });
});

describe("item 8: Check rows resolve by identity, not by the index they were found at", () => {
  const links = ["P1", "P2", "P3", "P4", "P5"].map((p, i) => `    - a: { device: tor, port: ${p} }
      b: { device: h${i + 1}, port: eth0 }
      mode: access
      vlans: [lan]
`).join("");
  const te = `twin_config:
  id: rows
  segments:
    - { name: lan, cidr: 10.1.1.0/24 }
  nodes:
    - { name: gw, kind: router, image: vyos@v1, net: lan }
    - { name: tor, kind: switch, role: l2-switch, net: lan }
${[1, 2, 3, 4, 5].map((i) => `    - { name: h${i}, image: debian@v1, net: lan }`).join("\n")}
  links:
${links}`;
  const before: WorkingDoc = { id: "rows", teFile: "te.yaml", files: { "te.yaml": te } };
  const findings = [0, 1, 2, 3, 4].map((i) => ({ rule_id: "X-1", severity: "warning" as const, message: `link ${i}`, location: `twin_config.links[${i}]` }));
  // Row 1's object goes: link 0 (tor#P1 <> h1#eth0) is removed; every later link moves up one index.
  const after = step(before, (x) => ({ ...x.files, "te.yaml": x.files["te.yaml"]!.replace(links.split("    - a:")[1]!.replace(/^/, "    - a:"), "") }));

  it("row 3 still selects tor#P3 <> h3 (now index 1), and row 1 is gone", () => {
    const judged = readDoc(before);
    const now = readDoc(after);
    expect(now.te.links).toHaveLength(4);
    const r3 = resolveFinding(findings[2]!, now, judged);
    expect(r3).toEqual({ target: { kind: "link", index: 1 }, gone: false });
    expect(now.te.links[1]).toMatchObject({ a: { device: "tor", port: "P3" }, b: { device: "h3" } });
    expect(resolveFinding(findings[0]!, now, judged)).toEqual({ target: null, gone: true });
    // Unchanged files: the index is the identity.
    expect(resolveFinding(findings[2]!, judged, null).target).toEqual({ kind: "link", index: 2 });
  });

  it("the Checks tab greys the gone row and gives it no button; the others still click", () => {
    const check: CheckRecord = { files: before.files, result: { disposition: "PASS-WITH-WARNINGS", exit_code: 0, passes_run: [], errors: 0, warnings: 5, findings }, error: null };
    const onFinding = vi.fn();
    const { unmount } = render(<Checks model={readDoc(after)} judged={readDoc(before)} check={check} files={after.files} checking={false} onCheck={() => {}} onFinding={onFinding} changes={null} />);
    const rows = screen.getAllByTestId("finding");
    expect(rows[0]!.dataset["gone"]).toBe("true");
    expect(rows[0]!.querySelector("button")).toBeNull();
    expect(rows[2]!.dataset["target"]).toBe("link:1");
    fireEvent.click(rows[2]!.querySelector("button")!);
    expect(onFinding).toHaveBeenCalledWith(findings[2]);
    unmount();
  });
});

describe("item 9: Find matches switch names and pieces of node and segment names", () => {
  const cands = [
    { kind: "router" as const, name: "hq-mx" },
    { kind: "switch" as const, name: "sw-seg-10-80-16-0-20" },
    { kind: "host" as const, name: "corp-workstation-10-80-16-core" },
    { kind: "segment" as const, name: "seg-10-80-16-0-20" },
    { kind: "segment" as const, name: "seg-10-80-32-0" },
  ];
  it("a switch's full name", () => expect(findByName(cands, "sw-seg-10-80-16-0-20").hit).toEqual(cands[1]));
  it("an exact segment name beats a node that contains it", () => expect(findByName(cands, "seg-10-80-16-0-20").hit).toEqual(cands[3]));
  it("a piece of a name: nodes first, then segments, the note counting the matches", () => {
    const r = findByName(cands, "seg-10-80-16");
    expect(r.hit).toEqual(cands[1]);
    expect(r.note).toBe("switch sw-seg-10-80-16-0-20 (1 of 2 matches: sw-seg-10-80-16-0-20, seg-10-80-16-0-20)");
    expect(findByName(cands, "80-32").hit).toEqual(cands[4]);
    expect(findByName(cands, "HQ").hit).toEqual(cands[0]);
  });
  it("nothing matched says so", () => expect(findByName(cands, "zzz")).toEqual({ hit: null, note: 'no name, address, role or CIDR matched "zzz"' }));
});

describe("item 10: a key belongs to the canvas only when it is typed on the canvas", () => {
  it("in the shell yes; in a panel, a field, a button, a dialog or outside it no", () => {
    document.body.innerHTML = `<div id="shell"><div class="react-flow"><div id="pane"></div><div class="react-flow__panel"><div id="rail"></div></div></div><input id="field"><button id="btn"></button><div role="dialog"><span id="dlg"></span></div></div><div id="out"></div>`;
    const shell = document.getElementById("shell");
    const at = (id: string) => document.getElementById(id);
    expect(keyOnCanvas(shell, shell)).toBe(true);
    expect(keyOnCanvas(at("pane"), shell)).toBe(true);
    for (const id of ["rail", "field", "btn", "dlg", "out"]) expect(keyOnCanvas(at(id), shell)).toBe(false);
    expect(keyOnCanvas(document.body, shell)).toBe(false);
    document.body.innerHTML = "";
  });
});

describe("item 6 (D13): one Connect drag from a VyOS router writes one trunk carrying every shared segment", () => {
  const segs = ["s16", "s0", "s48", "s64", "s192"];
  const te = (image: string, links = "") => `twin_config:
  id: c6
  segments:
${segs.map((s, i) => `    - { name: ${s}, cidr: 10.80.${i * 16}.0/24 }`).join("\n")}
  nodes:
    - name: hq-mx
      kind: router
      image: ${image}
      nets:
${segs.map((s) => `        - { segment: ${s} }`).join("\n")}
    - name: telstar-switch
      kind: switch
      role: l2-switch
      nets:
${segs.map((s) => `        - { segment: ${s} }`).join("\n")}
${links}`;
  const drag = (d: WorkingDoc) => step(d, (x) => applyIntent(x, readDoc(x), connectIntent(readDoc(x).te, { kind: "router", name: "hq-mx" }, { kind: "switch", name: "telstar-switch" })));

  it("five shared segments: one link, five VLANs, native empty, Check clean; a second drag is refused", () => {
    const d = drag({ id: "c6", teFile: "te.yaml", files: { "te.yaml": te("vyos@2026.06") } });
    const m = readDoc(d);
    expect(m.te.links.map((l) => ({ a: `${l.a.device}#${l.a.port}`, b: `${l.b.device}#${l.b.port}`, mode: l.mode, native: l.native, vlans: l.vlans }))).toEqual([
      { a: "hq-mx#eth1", b: "telstar-switch#P1", mode: "trunk", native: null, vlans: segs },
    ]);
    expect(validateTe(m.te).filter((f) => f.severity === "error")).toEqual([]);
    expect(connectIntent(m.te, { kind: "router", name: "hq-mx" }, { kind: "switch", name: "telstar-switch" })).toMatchObject({ kind: "refused", reason: expect.stringContaining("two interfaces in one subnet") });
  });

  it("re-dragging over the five per-segment links of before replaces them with the one trunk (one edit)", () => {
    const old = `  links:
${segs.map((s, i) => `    - a: { device: hq-mx, port: eth${i + 2} }
      b: { device: telstar-switch, port: P${i + 1} }
      mode: trunk
      native: ${s}
      vlans: [${s}]
`).join("")}`;
    const d = drag({ id: "c6", teFile: "te.yaml", files: { "te.yaml": te("vyos@2026.06", old) } });
    expect(readDoc(d).te.links.map((l) => [l.native, l.vlans])).toEqual([[null, segs]]);
  });

  it("a Debian router keeps one link per segment (the engine's NSW-060)", () => {
    const d = drag({ id: "c6", teFile: "te.yaml", files: { "te.yaml": te("debian-12-cloud@v1") } });
    expect(readDoc(d).te.links.map((l) => l.vlans)).toEqual(segs.map((s) => [s]));
  });
});

