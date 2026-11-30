/** Per-node agent toggles: `default_agents_off` / `default_agents_on` in the host panel. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { readDoc, setNodeAgent } from "../src/features/edit-canvas/edit/document";
import { readTe, setNodeListMember } from "../src/features/edit-canvas/edit/te";
import { host, panel, seeded } from "./helpers/canvasFixtures";
import { renderAt } from "./helpers/render";

afterEach(() => localStorage.clear());

const TE = `twin_config:
  id: ag
  segments:
    - { name: lan, cidr: 10.0.0.0/24 }
  nodes:
    - name: ws
      role: workstation
      image: ubuntu-desktop-22@v1
      net: lan
    - { name: web, role: web, image: ubuntu-server-22@v5, net: lan }
`;
const node = (t: string, n: string) => readTe(t).nodes.find((x) => x.name === n)!;

describe("agent list writer", () => {
  it("creates, extends, and removes the key; round-trips through readDoc", () => {
    for (const name of ["ws", "web"]) {
      let t = setNodeListMember(TE, name, "default_agents_off", "exporter", true);
      expect(node(t, name).defaultAgentsOff).toEqual(["exporter"]);
      t = setNodeListMember(t, name, "default_agents_off", "defense", true);
      t = setNodeListMember(t, name, "default_agents_on", "adversary", true);
      expect(node(t, name).defaultAgentsOff).toEqual(["exporter", "defense"]);
      expect(node(t, name).defaultAgentsOn).toEqual(["adversary"]);
      expect(node(t, name === "ws" ? "web" : "ws").defaultAgentsOff).toEqual([]);
      expect(node(t, name).otherKeys).toEqual([]);
      t = setNodeListMember(t, name, "default_agents_off", "exporter", false);
      t = setNodeListMember(t, name, "default_agents_off", "defense", false);
      t = setNodeListMember(t, name, "default_agents_on", "adversary", false);
      expect(t).toBe(TE);
    }
    const files = setNodeAgent({ id: "ag", teFile: "te.yaml", files: { "te.yaml": TE } }, "ws", "default_agents_on", "adversary", true);
    expect(readDoc({ id: "ag", teFile: "te.yaml", files }).te.nodes.find((n) => n.name === "ws")!.defaultAgentsOn).toEqual(["adversary"]);
  });
});

describe("agents in the host panel", () => {
  it("reflects defaults and toggling writes the YAML", async () => {
    const { api } = seeded();
    renderAt(api, "/twins/corp-auth/canvas");
    await screen.findAllByTestId("canvas-host");
    fireEvent.click(host("ws01"));
    const box = async (id: string) => within(await panel().findByTestId("node-panel")).getByTestId(`agent-${id}`) as HTMLInputElement;
    expect((await box("exporter")).checked).toBe(true);
    expect((await box("defense")).checked).toBe(true);
    expect((await box("sandcat")).checked).toBe(false);
    fireEvent.click(await box("exporter"));
    await waitFor(async () => expect((await box("exporter")).checked).toBe(false));
    fireEvent.click(await box("sandcat"));
    await waitFor(async () => expect((await box("sandcat")).checked).toBe(true));
    expect((await box("defense")).checked).toBe(true);
    fireEvent.click(await box("exporter"));
    await waitFor(async () => expect((await box("exporter")).checked).toBe(true));
  });
});
