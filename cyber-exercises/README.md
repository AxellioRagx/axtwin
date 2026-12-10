# Cyber exercises

Red-team **detection-validation** runbooks for the axrange containment lab.
Each exercise drives an adversary along a deliberately-open path inside a
contained twin and asks one question: **can we detect it from the network-tap
data saved in the O2 sensors?** The pass criterion is a detection in the
sensor record (queried with axquery, the way an analyst would), *not* a block.

These complement `docs/design/twin-egress-containment.md` (§13, spike S7),
which holds the design-level framing; the documents here are the operational
detail — attack surface, why it exists, how to run it, how to detect it, and
how to prevent it.

## Rules of engagement (apply to every exercise here)

- **Contained targets only.** Run against a throwaway twin (e.g. a `d1verify`
  redeploy), never the standing twin `te-186106` and never corp. The built
  containment (egress-containment §8.1/§8.4/§8.5) is what keeps the adversary
  in the twin; these exercises probe the *detection* surface inside that
  boundary, not the boundary itself.
- **Containment must still hold.** A detection exercise that reaches corp or
  the internet is a containment failure first — stop and file it as such.
- **Baseline before payload.** Capture a quiet twin so normal agent cadence is
  known; otherwise the exercise just rediscovers Caldera's own beacons.
- **Tear down after.** `te destroy` the throwaway twin and confirm the C2 leg
  was removed.
- **No secrets in these docs.** Caldera credentials/keys live only in
  `~/.axrange/lab-pki/caldera.env` on ragx-dev.

## Exercises

- [EX-01 — Operator-browser exfiltration & C2-leg detection](ex-01-browser-exfil-detection.md)
