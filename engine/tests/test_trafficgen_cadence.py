"""trafficgen T16 (design doc §14.3; `SPEC.md` "Rate and cadence"): a line's
`per_host_every` and `schedule`, TGN-080 and TGN-040 at the peak, the line
controller's schedule factor, and the two in-flow steps (a jittered delay, a
bounded `repeat`) with the implicit UDP keepalive."""
from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from axrange.o2control.traffic import TrafficPlanError, parse_traffic_profile
from axrange.personas.drivers import trex_astf
from axrange.personas.registry import PERSONAS
from axrange.trafficgen import astf_profile, guest_tg
from axrange.trafficgen.apps import AppSchemaError, list_apps, load_app, render_steps
from axrange.trafficgen.l7 import first_client_message
from axrange.trafficgen.plan import default_max_concurrent, plan_profile, program_seconds
from axrange.trafficgen.tfc import LinesError, update_line_rate
from axrange.trafficgen.twin import TwinView
from axrange.trafficgen.validate import check_lines, estimate_mbps

from tests.test_trafficgen_driver import DOC, LINE, _desire, vm  # noqa: F401 -- vm is a fixture
from tests.test_trafficgen_profile import _FakeApi

FIX = Path(__file__).parent / "fixtures" / "trafficgen" / "three-tier-dc-manual"
GOLDEN = FIX / "expected-plan.json"
WEB = 1


@pytest.fixture(scope="module")
def twin():
    return TwinView.from_te_path(FIX / "te.yaml")


def _spec(mutate=None):
    raw = copy.deepcopy(YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text()))
    if mutate:
        mutate(raw["traffic-profile"])
    return parse_traffic_profile(raw)


def _web(**kv):
    def m(tp):
        ln = tp["lines"][WEB]
        if "per_host_every" in kv:
            ln.pop("rate_cps")
        ln.update(kv)
    return m


def _codes(spec, twin):
    return [f.rule_id for f in check_lines(spec, twin, PERSONAS, list_apps()[0], generator_image="trex-astf@v1")]


# --- per_host_every -------------------------------------------------------------
def test_per_host_every_is_the_emulated_count_over_the_interval():
    ln = _spec(_web(per_host_every="2m")).lines[WEB]           # 200 internet users
    assert ln.rate_cps == pytest.approx(200 / 120) and ln.per_host_every_s == 120
    assert _spec(_web(per_host_every=90)).lines[WEB].rate_cps == pytest.approx(200 / 90)


@pytest.mark.parametrize("mutate,msg", [
    (lambda tp: tp["lines"][WEB].update(per_host_every="2m"), "exactly one of rate_cps or per_host_every"),
    (lambda tp: tp["lines"][WEB].pop("rate_cps"), "exactly one of rate_cps or per_host_every"),
    (_web(per_host_every="soon"), "is not a duration"),
    (_web(per_host_every="0s"), "per_host_every must be > 0"),
    (lambda tp: (tp["lines"][WEB].pop("rate_cps"),
                 tp["lines"][WEB].update(per_host_every="1m", **{"from": "rack3-db-x"})), "needs 'rack3-db-x' in emulated"),
])
def test_per_host_every_errors(mutate, msg):
    with pytest.raises(TrafficPlanError, match=msg):
        _spec(mutate)


def test_a_per_host_every_line_plans_like_the_same_rate(twin):
    a = json.loads(plan_profile(_spec(_web(per_host_every="2m")), twin).to_json())
    b = json.loads(plan_profile(_spec(_web(rate_cps=200 / 120)), twin).to_json())
    assert a == b


# --- schedule -------------------------------------------------------------------
def test_each_schedule_form_parses_to_canonical_steps():
    ln = _spec(_web(schedule=[{"at": "5m", "mult": 2}, {"every": "10m", "mult": [1, 0.5]},
                              {"daily": "14:00", "mult": 3}])).lines[WEB]
    assert list(ln.schedule) == [{"kind": "offset", "at_s": 300, "mult": 2.0},
                                 {"kind": "cycle", "every_s": 600, "mults": [1.0, 0.5]},
                                 {"kind": "daily", "at_s": 50400, "mult": 3.0}]
    di = _spec(_web(schedule=[{"diurnal": {"peak": 1.5, "trough": 0.2, "step": "6h"}}])).lines[WEB]
    assert [s["kind"] for s in di.schedule] == ["daily"] * 4


@pytest.mark.parametrize("sched,msg", [([{"at": "5m"}], "needs mult"), ([{"at": "5m", "every": "1m", "mult": 1}], "exactly one of"),
                                        ({"at": "5m"}, "must be a list"), ([{"daily": "25:00", "mult": 1}], "UTC HH:MM")])
def test_schedule_errors(sched, msg):
    with pytest.raises(TrafficPlanError, match=msg):
        _spec(_web(schedule=sched))


def test_the_document_carries_a_schedule_only_when_set(twin):
    assert plan_profile(_spec(), twin).to_json() + "\n" == GOLDEN.read_text()
    plan = plan_profile(_spec(_web(schedule=[{"every": "1m", "mult": [1, 0.25]}])), twin)
    web = plan.generators[1].document["lines"][0]
    assert web["schedule"] == [{"kind": "cycle", "every_s": 60, "mults": [1.0, 0.25]}]
    assert "schedule" not in plan.generators[0].document["lines"][0]


# --- the validator: TGN-040 at the peak, TGN-080 the floor -------------------------
def test_tgn_040_counts_a_line_at_its_schedule_peak(twin):
    assert "TGN-040" not in _codes(_spec(), twin)                               # 50 of 100 cps
    assert "TGN-040" in _codes(_spec(_web(schedule=[{"at": "1h", "mult": 3}])), twin)   # 20 + 90
    apps = list_apps()[0]
    base = estimate_mbps(_spec().lines, PERSONAS, apps)
    assert estimate_mbps(_spec(_web(schedule=[{"at": "1h", "mult": 2}])).lines, PERSONAS, apps) > base * 1.5


def test_tgn_080_the_lowest_rate(twin):
    ok = _spec(_web(rate_cps=1, schedule=[{"every": "1m", "mult": [1, 1 / 600]}]))
    assert "TGN-080" not in _codes(ok, twin)                                     # exactly one per 600 s
    low = _spec(_web(rate_cps=1, schedule=[{"every": "1m", "mult": [1, 0.001, 0]}]))   # 0 pauses: not the lowest
    f = [x for x in check_lines(low, twin, PERSONAS, list_apps()[0], generator_image="trex-astf@v1") if x.rule_id == "TGN-080"]
    assert [x.message for x in f] == ["lines[1]: lowest rate 0.001 cps (one flow per 1000 s) is under one per 600 s"]
    assert "TGN-080" in _codes(_spec(_web(per_host_every="2d")), twin)          # 200 users / 2 days: 0.0012 cps
    assert "TGN-080" not in _codes(_spec(_web(per_host_every="1d")), twin)      # 0.0023 cps


def test_update_line_rate_checks_the_budget_at_each_lines_peak(monkeypatch):
    from types import SimpleNamespace

    from axrange.trafficgen import tfc

    doc = json.loads(json.dumps(DOC))
    other = json.loads(json.dumps(doc["lines"][0]))
    other.update(id="sched", rate_cps=20, schedule=[{"kind": "offset", "at_s": 60, "mult": 3.0}])
    doc["lines"].append(other)
    gens = {"gen": {"lines": [LINE, "sched"], "document": doc, "mults": {}, "vmid": 1, "start_op_id": "s"}}
    monkeypatch.setattr(tfc, "_generator_rows", lambda store, d: gens)
    store = SimpleNamespace(merge_op_outputs=lambda *a: None)
    with pytest.raises(LinesError, match="over budget"):
        update_line_rate(store, "tfc-1", LINE, 45, run_update=lambda *a: None)    # 45 + 20 x 3 = 105 > 100
    assert update_line_rate(store, "tfc-1", LINE, 35, run_update=lambda *a: None)["rate_cps"] == 35


# --- the line controller ------------------------------------------------------------
def test_mult_at_is_the_per_vm_drivers_copy():
    assert inspect.getsource(guest_tg.mult_at) == inspect.getsource(trex_astf.mult_at)


def _sched_doc(vm, sched):
    doc = json.loads(json.dumps(DOC))
    doc["lines"][0]["schedule"] = sched
    (vm.root / "generator.json").write_text(json.dumps(doc))


def test_the_schedule_factor_reaches_trex_and_zero_pauses(vm):  # noqa: F811
    _sched_doc(vm, [{"kind": "cycle", "every_s": 60, "mults": [1.0, 0.25, 0.0]}])
    _desire(vm, {LINE: {"state": "running", "mult": 2.0}})
    st = vm.ctl.step(now=1000)
    assert st["lines"][LINE]["schedule_factor"] == 1.0 and vm.client.running[LINE] == pytest.approx(2.0)
    st = vm.ctl.step(now=1061)
    assert st["lines"][LINE]["schedule_factor"] == 0.25 and ("update", LINE, pytest.approx(0.5)) in vm.client.calls
    st = vm.ctl.step(now=1121)
    assert st["lines"][LINE]["paused"] == "schedule" and LINE not in vm.client.running and LINE in vm.client.profiles
    vm.ctl.step(now=1181)                                                     # the cycle wraps to 1
    assert vm.client.running[LINE] == pytest.approx(2.0)


def test_the_phase_survives_a_controller_restart_and_resets_on_a_new_schedule(vm):  # noqa: F811
    sched = [{"kind": "offset", "at_s": 100, "mult": 0.5}]
    _sched_doc(vm, sched)
    _desire(vm, {LINE: {"state": "running", "mult": 1.0}})
    vm.ctl.step(now=0)
    from types import SimpleNamespace
    ctl2 = guest_tg.Controller(SimpleNamespace(ASTFClient=lambda server: vm.client, ASTFProfile=SimpleNamespace(
        load=lambda path, tunables: ("profile",))), ensure_ns=lambda doc: (True, []))
    assert ctl2.step(now=150)["lines"][LINE]["schedule_factor"] == 0.5          # t0 = 0 kept
    _sched_doc(vm, [{"kind": "offset", "at_s": 100, "mult": 0.25}])             # a new schedule: t0 = 200
    assert ctl2.step(now=200)["lines"][LINE]["schedule_factor"] == 1.0
    assert ctl2.step(now=301)["lines"][LINE]["schedule_factor"] == 0.25


def test_a_new_controller_or_profile_changes_the_code_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(guest_tg, "PROFILE", str(tmp_path / "astf_profile.py"))
    (tmp_path / "astf_profile.py").write_text("a")
    one = guest_tg.code_sha()
    (tmp_path / "astf_profile.py").write_text("b")
    assert guest_tg.code_sha() != one


# --- in-flow cadence: the steps --------------------------------------------------
APP = """app:
  id: probe
  label: "Probe"
  proto: {proto}
  transport: {transport}
  port: 7000
  real_server_ok: false
  source:
    program:
{steps}
  tunables:
    think_ms:  {{ default: 1000, min: 0, max: 60000 }}
    jitter_ms: {{ default: 500, min: 0, max: 60000 }}
    rounds:    {{ default: 3, min: 1, max: 100 }}
"""
LOOP = """      - { send_text: "HELLO\\r\\n" }
      - repeat:
          times: "{rounds}"
          steps:
            - { send: "51" }
            - { reply: "52" }
            - { delay_ms: { ms: "{think_ms}", jitter: "{jitter_ms}" } }"""


def _app(tmp_path, steps=LOOP, transport="tcp"):
    d = tmp_path / "probe"
    d.mkdir(exist_ok=True)
    (d / "app.yaml").write_text(APP.format(proto="x", transport=transport, steps=steps))
    return load_app(d / "app.yaml")


def test_a_jittered_delay_and_a_repeat_render(tmp_path):
    a = _app(tmp_path)
    steps = render_steps(a.program, a.default_values())
    assert steps[1] == {"repeat": 3, "steps": [{"send": "51"}, {"reply": "52"}, {"delay_ms": [1000, 1500]}]}
    one = render_steps(a.program, {**a.default_values(), "rounds": 1, "jitter_ms": 0})
    assert one[1:] == [{"send": "51"}, {"reply": "52"}, {"delay_ms": 1000}]   # n = 1 inline, jitter 0 a plain delay
    assert program_seconds(steps) == pytest.approx(4.5)
    assert first_client_message([steps[1]]) == b"Q"                           # a leading repeat's first message


def test_the_generic_profile_maps_the_steps_to_the_release_calls(tmp_path):
    a = _app(tmp_path)
    pc, ps = astf_profile._program_pair(_FakeApi(), render_steps(a.program, a.default_values()), "tcp")
    names = [c[0] for c in pc.calls]
    assert names == ["send", "set_var", "set_label", "send", "recv", "delay_rand", "jmp_nz"]
    assert pc.calls[1][1] == ("r0", 3) and pc.calls[5][1] == (1000000, 1500000)
    assert [c[0] for c in ps.calls] == ["recv", "set_var", "set_label", "recv", "send", "jmp_nz"]
    assert ps.calls[-1][1] == ("r0", "r0:")
    # v3.08 waits for a running total of received bytes; the last receive before the loop
    # and the last in its body reset it, so every pass waits for its own bytes.
    assert pc.calls[4][2] == {"clear": True} and ps.calls[0][2] == {"clear": True} and ps.calls[3][2] == {"clear": True}


def _targets(calls):
    """The receive watermarks the release computes (`trex_astf_profile.py` recv: total += n;
    a clear resets it), in program order."""
    total, out = 0, []
    for name, a, kw in calls:
        if name in ("recv", "recv_msg"):
            total += a[0]
            out.append(total)
            if kw.get("clear"):
                total = 0
    return out


def test_every_pass_of_a_loop_waits_for_its_own_bytes(tmp_path):
    a = _app(tmp_path)
    pc, ps = astf_profile._program_pair(_FakeApi(), render_steps(a.program, a.default_values()), "tcp")
    assert _targets(ps.calls) == [7, 1]        # HELLO\r\n, then 1 byte per pass (not 8, met after pass 1)
    assert _targets(pc.calls) == [1]           # 1 reply byte per pass
    after = LOOP + '\n      - { send: "5a5a" }\n      - { reply: "59" }'
    a2 = _app(tmp_path, after)
    pc, ps = astf_profile._program_pair(_FakeApi(), render_steps(a2.program, a2.default_values()), "tcp")
    assert _targets(ps.calls) == [7, 1, 2] and _targets(pc.calls) == [1, 1]   # after the loop: from zero


def test_a_programs_without_a_loop_keeps_its_receives_unmarked(tmp_path):
    dns = list_apps()[0]["sql-query"]
    pc, ps = astf_profile._program_pair(_FakeApi(), render_steps(dns.program, dns.default_values()), "tcp")
    assert all(not c[2] for p in (pc, ps) for c in p.calls if c[0] == "recv")


def test_a_udp_program_with_delays_gets_a_keepalive(tmp_path):
    udp = LOOP.replace('send_text: "HELLO\\r\\n"', 'send: "48"')
    a = _app(tmp_path, udp, transport="udp")
    pc, ps = astf_profile._program_pair(_FakeApi(), render_steps(a.program, a.default_values()), "udp")
    assert pc.calls[0] == ("set_keepalive_msg", (6500,), {}) and ps.calls[0] == ("set_keepalive_msg", (6500,), {})
    back = udp.replace('            - { send: "51" }\n            - { reply: "52" }\n', '            - { send: "51" }\n            - { reply: "52" }\n            - { delay_ms: 4000 }\n')
    a3 = _app(tmp_path, back, transport="udp")
    pc, _ = astf_profile._program_pair(_FakeApi(), render_steps(a3.program, a3.default_values()), "udp")
    assert pc.calls[0] == ("set_keepalive_msg", (4000 + 1500 + 5000,), {})   # back-to-back delays add up
    dns = list_apps()[0]["dns-lookup"]
    pc, _ = astf_profile._program_pair(_FakeApi(), render_steps(dns.forms[0].program, dns.default_values()), "udp")
    assert all(c[0] != "set_keepalive_msg" for c in pc.calls)                  # no delay: unchanged


@pytest.mark.parametrize("steps,msg", [
    (LOOP + '\n      - repeat: { times: 2, steps: [ { send: "51" } ] }', "one repeat per program"),
    ('      - repeat: { times: 2, steps: [ { repeat: { times: 2, steps: [ { send: "51" } ] } } ] }', "cannot hold another repeat"),
    ('      - repeat: { times: 0, steps: [ { send: "51" } ] }', "times must be 1..10000"),
    ('      - repeat: { times: 2 }', "steps must be a non-empty list"),
    ('      - { delay_ms: { ms: 5, spread: 2 } }\n      - { send: "51" }', "delay_ms must be a number"),
])
def test_step_errors(tmp_path, steps, msg):
    with pytest.raises(AppSchemaError, match=msg):
        _app(tmp_path, steps)


def test_the_estimate_and_the_concurrency_default_follow_the_loop(tmp_path):
    from axrange.trafficgen.validate import form_bytes

    a = _app(tmp_path)
    assert form_bytes(a, a.forms[0]) == len(b"HELLO\r\n") + 3 * 2
    t = {"program": render_steps(a.program, {**a.default_values(), "rounds": 10})}
    assert default_max_concurrent(30, [t]) == round(30 * 2 * 15)            # D = 10 x 1.5 s
    assert default_max_concurrent(30, [t], peak=3.0) == round(30 * 3 * 2 * 15)   # at the schedule's peak
    for app in list_apps()[0].values():                                       # today: rate x 10 for every app
        for f in app.forms:
            if f.kind == "program":
                assert program_seconds(render_steps(f.program, app.default_values())) < 5


def test_the_adopting_apps_take_a_jitter(twin):
    raw = YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text())
    raw["traffic-profile"]["lines"][0]["tunables"] = {"sql-query": {"think_jitter_ms": 30}}
    plan = plan_profile(parse_traffic_profile(raw), twin)
    prog = plan.generators[0].document["lines"][0]["templates"][0]["program"]
    assert {"delay_ms": [20, 50]} in prog
    for app_id in ("http-session", "rest-api-call", "sql-query"):
        assert list_apps()[0][app_id].tunables["think_jitter_ms"].default == 0


def test_a_leading_repeat_of_delays_only_is_not_server_first():
    assert first_client_message([{"repeat": 2, "steps": [{"delay_ms": 5}]}, {"send": "41"}]) == b"A"


def test_provision_waits_for_stats_written_after_the_restart(tmp_path, monkeypatch):
    for name, rel in (("STATS", "stats.json"), ("DOC", "doc.json")):
        monkeypatch.setattr(guest_tg, name, str(tmp_path / rel))
    (tmp_path / "doc.json").write_text("{}")
    monkeypatch.setattr(guest_tg, "time", type("T", (), {"time": staticmethod(lambda: 100.0),
                                                         "sleep": staticmethod(lambda s: None)}))
    old = {"namespaces_ok": True, "trex_connected": True, "doc_sha": guest_tg.doc_sha(), "at": 99.0}
    guest_tg.write_json(guest_tg.STATS, old)
    clock = iter([100.0, 100.0, 200.0])                  # the deadline passes on the third read
    monkeypatch.setattr(guest_tg, "time", type("T", (), {"time": staticmethod(lambda: next(clock)),
                                                         "sleep": staticmethod(lambda s: None)}))
    with pytest.raises(SystemExit, match="not ready"):
        guest_tg.wait_ready(since=100.0, timeout=50)
    guest_tg.write_json(guest_tg.STATS, {**old, "at": 101.0})
    monkeypatch.setattr(guest_tg, "time", type("T", (), {"time": staticmethod(lambda: 100.0),
                                                         "sleep": staticmethod(lambda s: None)}))
    assert guest_tg.wait_ready(since=100.0, timeout=50)["at"] == 101.0


def test_a_cap_survives_a_schedule_step(vm):  # noqa: F811
    _sched_doc(vm, [{"kind": "cycle", "every_s": 60, "mults": [1.0, 0.5]}])
    _desire(vm, {LINE: {"state": "running", "mult": 1.0}})
    vm.ctl.step(now=0)
    vm.client.open_flows = 10_000                          # over max_concurrent: capped
    vm.ctl.step(now=2)
    capped = vm.client.running[LINE]
    assert capped == pytest.approx(0.8)
    vm.ctl.step(now=61)                                    # factor 0.5: the cap scales, it is not forgotten
    assert vm.client.running[LINE] <= capped * 0.5 + 1e-9


def test_the_schedule_clock_starts_when_the_line_runs_and_gone_lines_are_pruned(vm):  # noqa: F811
    _sched_doc(vm, [{"kind": "offset", "at_s": 100, "mult": 0.5}])
    _desire(vm, {LINE: {"state": "loaded", "mult": 1.0}})
    vm.ctl.step(now=0)
    assert LINE not in (guest_tg.read_json(guest_tg.t0_path(), {}) or {})
    _desire(vm, {LINE: {"state": "running", "mult": 1.0}})
    vm.ctl.step(now=50)
    assert guest_tg.read_json(guest_tg.t0_path())[LINE][0] == 50
    guest_tg.write_json(guest_tg.t0_path(), {**guest_tg.read_json(guest_tg.t0_path()), "gone": [1, "x"]})
    vm.ctl.step(now=60)
    assert set(guest_tg.read_json(guest_tg.t0_path())) == {LINE}


def test_the_default_concurrency_follows_the_schedule_peak(twin):
    plan = plan_profile(_spec(_web(schedule=[{"at": "10m", "mult": 2.5}, {"every": "1m", "mult": [1, 0.5]}])), twin)
    assert plan.generators[1].document["lines"][0]["max_concurrent"] == round(30 * 2.5 * 10)
    assert plan.generators[0].document["lines"][0]["max_concurrent"] == 200                 # unscheduled: unchanged
    explicit = plan_profile(_spec(_web(schedule=[{"at": "10m", "mult": 2.5}], max_concurrent=7)), twin)
    assert explicit.generators[1].document["lines"][0]["max_concurrent"] == 7
