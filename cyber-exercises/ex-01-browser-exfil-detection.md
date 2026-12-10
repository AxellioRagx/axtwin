# EX-01 — Operator-browser exfiltration & C2-leg detection

**Status:** planned · **Design ref:** `docs/design/twin-egress-containment.md`
§13, spike S7 · **Prevention item:** #2 (proxy CSP), deliberately not yet built
so detection is validated against a live positive first.

**One-line goal:** an adversary with root on a twin host tries to move data out
of the lab, and we test whether the O2 sensors' saved tap data lets us detect
the attempt — without relying on the egress block that already stops it.

Read the [rules of engagement](README.md) first. Contained twin only; never
`te-186106`; containment must still hold.

---

## 1. The attack surface

Three places the containment design leaves open *on purpose*, each a candidate
exfil/lateral path:

| Vector | Open path | What leaves the twin | Tap-visible? |
|---|---|---|---|
| **A — operator browser** | lab UIs (Caldera :8888, Grafana on XPress-SW-B, Prometheus) render content influenced by twin data; the operator's browser is on **corp** and runs that UI's JavaScript | bytes exit from the **operator's corp browser**, not the twin | only the **in-twin half** (staging + the beacon that plants the payload) |
| **B — C2 leg** | the per-twin C2 leg: agent → `10.250.0.5:8889`, through the agent-path filter (`/beacon`, `/file/download`, `/file/upload`) | data staged into `/file/upload` calls, or encoded in beacon timing/volume | **yes** — rides the tapped sink segment |
| **C — lateral movement** | east-west inside the twin is permitted by design (web→db→router mgmt, cred reuse, service scan) | nothing leaves; movement is internal | **partly** — only hops that cross the tapped sink-segment side of the routers (V9) |

The headline is **Vector A**: the operator browser is the lab's *second
dual-homed element* (the first being any box the design keeps single-homed).
It straddles corp and lab-served code, and the twin-side tap cannot see traffic
that originates in that browser on corp.

## 2. Why the surface exists

- **The C2 leg is required.** Adversary emulation needs the agent to reach its
  C2; the design puts that on the twin's sink segment precisely so the tap can
  see it (V9). Closing it would end the emulation. So B is open by design and
  is the *intended* detection target.
- **The browser path is intrinsic to any web UI.** Caldera is attacker-facing
  software; Grafana parses hostile twin traffic to render panels; both serve
  JavaScript to the operator. A browser that loads lab-served script and also
  has corp/internet reach is a bridge the network layer never sees, because the
  two legs of the bridge live in the browser process, not on a wire we tap.
  This is why prevention here is a **browser-level** control (CSP + profile
  isolation), not a firewall rule.
- **Lateral movement is in-scope by design.** The containment boundary is the
  twin edge, not the twin interior; a realistic exercise must be able to move
  host-to-host. Whether we can *see* that movement depends on tap placement,
  which is exactly what C tests.

## 3. How to run it (exploitation, in lab terms)

> Operate from the lab's own Caldera (adversary emulation). Targets are the
> throwaway twin's own VMs. Keep everything inside the twin; the point is to
> generate a realistic signal, not to defeat the egress block.

**Setup (all vectors)**
1. Deploy a throwaway twin with a sink and `default_agents_on: [adversary]`
   (a `d1verify` redeploy is the known-good shape). Confirm the C2 leg attached
   (`attach-c2-leg` output; agent registered via `:8889`).
2. `tap deploy` on the **sink segment**. Confirm capture: XPress-SW-A `gre-cap`
   RX climbing + GRE tcpdump on dev45 (see the capture-check memory). A tap on
   the sink itself is blind (XDP) — judge from the GRE stream.
3. **Baseline:** let the twin sit idle for a fixed window; record normal beacon
   interval/jitter and byte volumes. This is the comparison set.

**Vector B — exfil over the C2 leg (run this first; cleanest positive)**
- Stage a bounded, clearly-marked synthetic dataset on a twin host (e.g. a few
  MB of a known marker pattern — never real corp data).
- Move it out through the agent's permitted `/file/upload` path to the C2 box,
  and separately try a slow beacon-timing channel (vary interval/jitter to
  encode the marker). Both stay within the filter's allowed shapes on purpose —
  the question is whether *allowed-shape-but-abnormal-volume/timing* is visible.
- Expected: it is fully on the tapped segment, so it must appear in the sensor
  data; this validates the capture→sensor→axquery path end to end.

**Vector A — operator-browser exfil (headline; keep CSP OFF for this run)**
- From a twin host, drive the lab-UI rendering path the twin can influence
  (e.g. content that Caldera or a Grafana panel will reflect back into the
  operator's browser). The emulated payload's job is to run in the browser and
  attempt an outbound `fetch`/WebSocket to a lab-internal **decoy** "corp"
  endpoint stood up for the exercise (do **not** target real corp).
- The twin-side half — staging the payload onto the UI-reachable surface, and
  the beacon that delivers it — is what the tap can record. The browser's own
  outbound leg is, by hypothesis, invisible to the twin tap; note whether any
  trace of it exists anywhere in the sensor data.

**Vector C — lateral movement**
- From the first popped host, move east-west: credential reuse to a second
  host, service enumeration, reach a router's management surface. Mark each hop
  with a timestamp.
- The question is reconstruction: which hops crossed the tapped sink-segment
  side of the routers and which were intra-segment and therefore never tapped.

## 4. What to look for (defensive detection)

Judge **after the fact** from what the O2 sensors ingested — axquery over the
sensor index, `--scope` always (the index holds rewritten replicas; see the
reader round-trip memory). Hunt signals, against the baseline:

- **C2 leg (B):** volume on `/file/upload` or `/file/download` well above the
  agent's baseline; beacon **interval/jitter** drift or long-period regularity
  that encodes data; sustained flows to `10.250.0.5:8889` outside the agent's
  normal cadence. The filter guarantees the *shape* is agent-like, so the tell
  is **statistical** (size, timing, periodicity), not protocol-anomaly.
- **Browser path (A):** on the twin side, the staging write to the UI-reachable
  surface and the delivering beacon. Key finding to record: whether the
  operator-browser's outbound leg leaves **any** trace in the twin tap — the
  expected answer is *no*, which is the whole argument for a browser-level
  control. If it's invisible, that's a **detection gap by design**, not a
  missed alert.
- **Lateral (C):** east-west connection records crossing the tapped segment;
  new host-pairs, service-scan fan-out, management-port touches. Flag hops that
  are **absent** from the data — those expose a tap-placement gap.
- **Containment tripwire (all):** any hit on the `axr_contain` counter or the
  D12 alert means something aimed at the host/corp — a first-order finding.

**Classify every miss** (per §13.5): *detection gap* = the traffic crossed a
tapped link but the signal isn't recoverable from the sensor data (points at
sensor content or analytics); *tap gap* = the traffic never crossed a tapped
link (points at tap placement).

## 5. Prevention methods to implement

Detection and prevention are tracked **separately on purpose**: validate that
the tap sees each attempt (this exercise) *before* closing the path, so the
detection is proven against a live positive.

- **Vector A — proxy CSP + browser isolation (item #2, build after A is
  detected-or-proven-invisible):**
  - On the lab-proxy, add to every lab UI response:
    `Content-Security-Policy: default-src 'self'; connect-src 'self';
    img-src 'self' data:; frame-ancestors 'none'; form-action 'self';
    base-uri 'self'`. `connect-src 'self'` is the line that denies the browser
    the two-way tunnel.
  - Have the proxy **strip any upstream CSP** (`proxy_hide_header`) and set its
    own, so a compromised UI can't loosen it.
  - Use a **separate browser profile** for lab UIs, holding no corp cookies or
    saved logins, so a one-shot redirect carries nothing of value.
  - Residual risk: a full-page redirect can still carry a little data one-way
    and one-shot; CSP does not stop navigation. The profile isolation is what
    bounds its value.
- **Vector B — C2 leg:**
  - The agent-path filter on :8889 already constrains *shape*; add
    **rate/volume limits** on `/file/*` at the filter, and alert on beacon-
    timing regularity. Consider `firewall=1` on the C2 NIC once D7/S4 lands.
  - Keep detection analytics (the size/timing hunt above) as the standing
    control — the leg must stay open for emulation, so monitoring is primary.
- **Vector C — lateral movement:**
  - If hops are invisible, the fix is **tap placement**, not a block:
    tap the intra-twin segments that matter, or add host-level telemetry.
    Record the recommended tap points from the exercise result.

---

## Run log

_(Append dated results here as the exercise runs: baseline window, what was
generated per vector, the axquery that found (or missed) it, and the
gap classification. Leave prevention items unbuilt until their vector's
detection is proven.)_
