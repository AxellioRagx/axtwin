"""trafficgen T14 (design doc §14.3; `SPEC.md` "Override layers"): a tunable's
value is the app's default, then the mix entry's `tunables`, then the line's
`tunables[app]`; the validator checks every layer (PSN-160, TGN-110..130);
a re-apply leaves unchanged running lines alone (T14-R)."""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from axrange.o2control.traffic import TrafficPlanError, parse_traffic_profile
from axrange.personas.registry import PERSONAS
from axrange.personas.schema import PersonaSchemaError, load_persona
from axrange.trafficgen import guest_tg
from axrange.trafficgen.apps import ListValue, Tunable, list_apps, resolve_values, resolve_variants
from axrange.trafficgen.plan import plan_profile
from axrange.trafficgen.twin import TwinView
from axrange.trafficgen.validate import check_lines, estimate_mbps

from tests import test_api_trafficgen as T
from tests.test_api_edit_model import _client, env  # noqa: F401 -- env is a fixture
from tests.test_api_trafficgen import tg_env  # noqa: F401 -- a fixture
from tests.test_trafficgen_driver import DOC, LINE, _desire, vm  # noqa: F401 -- vm is a fixture

FIX = Path(__file__).parent / "fixtures" / "trafficgen" / "three-tier-dc-manual"
GOLDEN = FIX / "expected-plan.json"
WEB = 1                                       # the gate profile's web-browse line


@pytest.fixture(scope="module")
def twin():
    return TwinView.from_te_path(FIX / "te.yaml")


@pytest.fixture(scope="module")
def apps():
    return list_apps()[0]


def _raw():
    return YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text())


def _spec(mutate=None):
    raw = copy.deepcopy(_raw())
    if mutate:
        mutate(raw["traffic-profile"])
    return parse_traffic_profile(raw)


def _set(idx, **kv):
    def m(tp):
        tp["lines"][idx].update(kv)
    return m


def _findings(spec, twin, apps, personas=None):
    return [f for f in check_lines(spec, twin, personas or PERSONAS, apps, generator_image="trex-astf@v1")
            if f.rule_id in ("PSN-160", "TGN-110", "TGN-120", "TGN-130")]


def _web(plan):
    return plan.generators[1].document["lines"][0]


# --- the tfc line and the mix entry: shape ---------------------------------------
def test_a_line_reads_tunables_and_variants():
    ln = _spec(_set(WEB, tunables={"http-browse": {"page_title": "Customer Portal"}, "http-session": {}},
                    variants={"tls-session": 1})).lines[WEB]
    assert ln.tunables == {"http-browse": {"page_title": "Customer Portal"}}   # an empty map is dropped
    assert ln.variants == {"tls-session": 1}
    assert _spec().lines[WEB].tunables == {} and _spec().lines[WEB].variants == {}


@pytest.mark.parametrize("kv,msg", [
    ({"tunables": ["x"]}, "tunables must be a mapping"),
    ({"tunables": {"http-browse": "x"}}, "tunables.http-browse must be a mapping"),
    ({"tunables": {"http-browse": {"path": {"a": 1}}}}, "must be a scalar or a list"),
    ({"tunables": {"http-browse": {"path": [{"value": "/a", "share": 2}]}}}, "item 0 must be a scalar or {value, weight}"),
    ({"variants": {"http-browse": "2"}}, "variants.http-browse must be an integer"),
    ({"variants": [2]}, "variants must be a mapping"),
])
def test_line_shape_errors(kv, msg):
    with pytest.raises(TrafficPlanError, match=msg.replace("{", r"\{").replace("}", r"\}")):
        _spec(_set(WEB, **kv))


def _mix(**entry):
    return {"persona": {"id": "web-custom", "os_family": "linux", "drive": "trex-astf",
                        "emits": [{"proto": "http", "ports": [80], "peer_role": "web-tier"},
                                  {"proto": "tls", "ports": [443], "peer_role": "web-tier"}],
                        "mix": [{"app": "http-browse", "weight": 7, **entry}, {"app": "http-session", "weight": 1},
                                {"app": "tls-session", "weight": 3}]}}


def test_a_mix_entry_reads_tunables_and_variants():
    p = load_persona(_mix(tunables={"page_title": "Staff Intranet"}, variants=1))
    assert p.entry("http-browse").tunables == {"page_title": "Staff Intranet"} and p.entry("http-browse").variants == 1
    assert p.entry("tls-session").tunables == {} and p.entry("nope") is None


@pytest.mark.parametrize("entry,msg", [({"tunables": ["x"]}, "tunables must be a mapping"),
                                       ({"tunables": {"path": {"a": 1}}}, "must be a scalar or a list"),
                                       ({"variants": "2"}, "variants must be an integer")])
def test_mix_entry_shape_errors(entry, msg):
    with pytest.raises(PersonaSchemaError, match=msg):
        load_persona(_mix(**entry))


# --- resolution, one test per layer ---------------------------------------------
def test_the_default_layer_alone(apps):
    a = apps["http-browse"]
    vals, pinned = resolve_values(a)
    assert vals["page_title"] == "Intranet" and pinned == frozenset()


def test_the_mix_layer_overrides_the_default(apps):
    e = load_persona(_mix(tunables={"page_title": "Staff Intranet"})).entry("http-browse")
    vals, pinned = resolve_values(apps["http-browse"], e)
    assert vals["page_title"] == "Staff Intranet" and pinned == {"page_title"}


def test_the_line_layer_overrides_the_mix(apps):
    e = load_persona(_mix(tunables={"page_title": "Staff Intranet", "resp_bytes": 4096})).entry("http-browse")
    ln = _spec(_set(WEB, tunables={"http-browse": {"page_title": "Customer Portal"}})).lines[WEB]
    vals, pinned = resolve_values(apps["http-browse"], e, ln, {"server_name": "web", "server_ip": "1.2.3.4",
                                                                "client_ip": "1.2.3.5"})
    assert (vals["page_title"], vals["resp_bytes"], vals["server_name"]) == ("Customer Portal", 4096, "web")
    assert pinned == {"page_title", "resp_bytes"}


def test_a_list_set_on_a_line_replaces_the_list_whole(apps):
    a = apps["http-browse"]
    a = replace(a, tunables={**a.tunables, "path": Tunable(name="path", default=("/a", "/b"), item_type="text",
                                                            weights=(3.0, 1.0), max_items=16)})
    ln = _spec(_set(WEB, tunables={"http-browse": {"path": ["/x", "/y", "/z"]}})).lines[WEB]
    assert resolve_values(a, None, ln)[0]["path"] == ListValue(("/x", "/y", "/z"))      # weights gone too


def test_variants_resolve_line_then_mix_then_app(apps):
    a = replace(apps["snmp-poll"], variants=2)
    e = load_persona(_mix(variants=3)).entry("http-browse")
    ln = _spec(_set(WEB, variants={"snmp-poll": 5})).lines[WEB]
    assert (resolve_variants(a), resolve_variants(a, e), resolve_variants(a, e, ln)) == (2, 3, 5)


# --- the validator ----------------------------------------------------------------
def test_the_gate_profile_has_no_layer_findings(twin, apps):
    assert _findings(_spec(), twin, apps) == []


def test_tgn_110_an_app_not_in_the_mix(twin, apps):
    f = _findings(_spec(_set(WEB, tunables={"sql-query": {"user": "x"}}, variants={"dns-lookup": 2})), twin, apps)
    assert [x.message for x in f] == [
        "lines[1].tunables: app 'sql-query' is not in mix 'web-browse' (its apps: http-browse, http-session, tls-session)",
        "lines[1].variants: app 'dns-lookup' is not in mix 'web-browse' (its apps: http-browse, http-session, tls-session)"]


def test_tgn_120_a_name_the_app_does_not_declare(twin, apps):
    f = _findings(_spec(_set(WEB, tunables={"http-browse": {"colour": "red", "server_ip": "1.2.3.4"},
                                            "tls-session": {"x": 1}})), twin, apps)
    msgs = [x.message for x in f]
    assert msgs[0].startswith("lines[1].tunables.http-browse: 'colour' is not a tunable of http-browse (it declares: accept, ")
    assert msgs[1] == "lines[1].tunables.http-browse: 'server_ip' is not a tunable of http-browse ('server_ip' is filled from the line's peer)"
    assert msgs[2] == "lines[1].tunables.tls-session: 'x' is not a tunable of tls-session (it declares none)"


@pytest.mark.parametrize("app,name,value,detail", [
    ("http-browse", "resp_bytes", 2000000, "2000000 is above max 1048576"),
    ("http-browse", "resp_bytes", 64, "64 is below min 128"),
    ("http-browse", "resp_bytes", 1.5, "1.5 is not an integer"),
    ("http-browse", "resp_bytes", True, "true is not an integer"),
    ("http-browse", "page_title", 7, "7 is not text"),
    ("http-browse", "server_banner", "nginx\r\nX-Evil: 1", '"nginx\\r\\nX-Evil: 1" has a control character (\'\\r\' at 5)'),
    ("http-browse", "page_title", "x" * 300, '"' + "x" * 300 + '" is 300 characters (at most 256)'),
    ("http-browse", "path", ["/a", "/b"], '["/a", "/b"] is a list; this tunable takes one value'),
])
def test_tgn_130_a_value_outside_its_declaration(twin, apps, app, name, value, detail):
    f = _findings(_spec(_set(WEB, tunables={app: {name: value}})), twin, apps)
    assert [x.message for x in f] == [f"lines[1].tunables.{app}.{name}: {detail}"]


def _with_list(apps, app_id="http-browse", name="path", weights=(), max_items=2):
    a = apps[app_id]
    t = a.tunables[name]
    return {**apps, app_id: replace(a, tunables={**a.tunables, name: Tunable(
        name=name, default=(t.default,), item_type="text", weights=tuple(weights), max_items=max_items)})}


@pytest.mark.parametrize("value,detail", [
    (["/a", "/b", "/c"], '["/a", "/b", "/c"] has 3 items (max_items 2)'),
    ([{"value": "/a", "weight": -1}], '[{"value": "/a", "weight": -1}] item 0: weight -1 is not > 0'),
    ("/a", '"/a" is one value; this tunable is a list of text'),
    ([], "[] is an empty list"),
])
def test_tgn_130_list_values(twin, apps, value, detail):
    f = _findings(_spec(_set(WEB, tunables={"http-browse": {"path": value}})), twin, _with_list(apps))
    assert [x.message for x in f] == [f"lines[1].tunables.http-browse.path: {detail}"]


def test_tgn_130_two_weighted_lists_once_layered(twin, apps):
    many = _with_list(_with_list(apps), name="page_title")
    f = _findings(_spec(_set(WEB, tunables={"http-browse": {"path": [{"value": "/a", "weight": 2}],
                                                            "page_title": [{"value": "T", "weight": 1}]}})), twin, many)
    assert [x.message for x in f] == ["lines[1].tunables.http-browse: two lists carry weights (page_title, path); one may"]


def test_tgn_130_variants(twin, apps):
    spec = _spec(lambda tp: tp["lines"][0].update(variants={"sql-query": 2}))
    f = _findings(spec, twin, apps)
    assert [x.message for x in f] == ["lines[0].variants.sql-query: 2 asks for variants, but sql-query opens with a "
                                      "server message (PSN-150)"]
    f = _findings(_spec(_set(WEB, variants={"http-browse": 40})), twin, apps)
    assert [x.message for x in f] == ["lines[1].variants.http-browse: 40 is outside 1..32"]
    f = _findings(_spec(_set(WEB, variants={"http-browse": 4, "tls-session": 2})), twin, apps)
    assert [x.message for x in f] == [
        "lines[1].variants.http-browse: 4 asks for variants, but nothing in http-browse/http-browse's first client "
        "message is drawn or listed, so its variants would open alike (PSN-150)",
        "lines[1].variants.tls-session: 2 asks for variants, but tls-session replays captures, which cannot vary"]


def test_tgn_130_variants_with_their_draw_pinned_by_the_line(twin, apps):
    raw = YAML(typ="safe").load((FIX / "tfc" / "batch1.yaml").read_text())
    infra = next(ln for ln in raw["traffic-profile"]["lines"] if ln["mix"] == "infra-telemetry")
    infra["variants"] = {"snmp-poll": 3}
    spec = parse_traffic_profile(raw)
    i = next(k for k, ln in enumerate(spec.lines) if ln.mix == "infra-telemetry")
    assert _findings(spec, twin, apps) == []                                     # the request id is drawn
    infra["tunables"] = {"snmp-poll": {"request_id": 305419896}}
    f = _findings(parse_traffic_profile(raw), twin, apps)
    assert [x.message for x in f] == [f"lines[{i}].variants.snmp-poll: 3 asks for variants, but nothing in "
                                      "snmp-poll/snmp-poll's first client message is drawn or listed, so its "
                                      "variants would open alike (PSN-150)"]


def test_tgn_130_values_that_render_no_valid_message(twin, apps):
    """A byte template's address: text passes the value check, the render does not."""
    raw = _raw()
    tp = raw["traffic-profile"]
    tp["emulated"] += [{"group": "dns-clients", "external": True, "segment": "rack1-lan", "role": "corp-workstation", "count": 2},
                       {"group": "dns-resolvers", "external": True, "segment": "rack3-lan", "role": "dns-resolver", "count": 1}]
    tp["lines"].append({"from": "dns-clients", "to": "dns-resolvers", "mix": "name-resolution", "rate_cps": 2,
                        "tunables": {"dns-lookup": {"intranet_ip": "intranet"}}})
    f = _findings(parse_traffic_profile(raw), twin, apps)
    assert len(f) == 1 and f[0].rule_id == "TGN-130"
    assert f[0].message.startswith("lines[2].tunables.dns-lookup: these values render no valid message (a-intranet: ")
    assert "'intranet' is not an ipv4 address" in f[0].message


@pytest.mark.parametrize("entry,why", [
    ({"tunables": {"colour": "red"}}, "'colour' is not a tunable of http-browse (it declares: "),
    ({"tunables": {"resp_bytes": 1}}, "tunables.resp_bytes: 1 is below min 128"),
    ({"variants": 0}, "variants: 0 is outside 1..32"),
])
def test_psn_160_a_mix_entrys_values(twin, apps, entry, why):
    p = load_persona(_mix(**entry))
    f = _findings(_spec(_set(WEB, mix="web-custom")), twin, apps, personas={**PERSONAS, "web-custom": p})
    assert len(f) == 1 and f[0].message.startswith(f"Persona 'web-custom' mix[0] app 'http-browse': {why}")


def test_psn_160_a_mix_naming_an_app_twice(apps):
    from axrange.validator.checks.personas import mix_value_findings

    raw = _mix()
    raw["persona"]["mix"].append({"app": "http-browse", "weight": 1})
    assert [f.message for f in mix_value_findings(load_persona(raw), apps)] == [
        "Persona 'web-custom' mix[3] app 'http-browse': names the app a second time (a line keys its values by app id)"]


def test_psn_150_reads_the_mix_values(apps):
    """PSN-150 renders each app's first message with the mix's own values: a mix
    that sets http-browse's request to http-session's (path, headers) makes the
    two open alike on port 80."""
    from axrange.validator.checks.personas import _shared_port_findings

    hb, hs = apps["http-browse"].tunables, apps["http-session"].tunables
    same = {"accept": hs["accept"].default, "accept_language": hs["accept_language"].default}
    p = load_persona(_mix(tunables={"path": "/", **same}))
    assert _shared_port_findings(p.id, p.mix, apps) == []      # header order still differs: told apart
    p = load_persona(_mix(tunables={"path": "/x", **same}))
    from axrange.trafficgen.apps import form_first_message, resolve_values, variant_values
    a = apps["http-browse"]
    first = form_first_message(a, a.forms[0], variant_values(a, a.forms[0], resolve_values(a, p.mix[0])[0], 0))
    assert first.startswith(b"GET /x HTTP/1.1") and hb["path"].default == "/index.html"


# --- the planner ------------------------------------------------------------------
def test_empty_maps_plan_byte_identically(twin):
    spec = _spec(_set(WEB, tunables={"http-browse": {}}, variants={}))
    assert plan_profile(spec, twin).to_json() + "\n" == GOLDEN.read_text()


def test_an_override_changes_only_its_own_line(twin):
    base = json.loads(plan_profile(_spec(), twin).to_json())
    spec = _spec(_set(WEB, tunables={"http-browse": {"page_title": "Customer Portal", "server_banner": "Apache/2.4.62"}}))
    got = json.loads(plan_profile(spec, twin).to_json())
    assert got["generators"][0] == base["generators"][0]                    # the sql line's generator: untouched
    ts = got["generators"][1]["document"]["lines"][0]["templates"]
    b_ts = base["generators"][1]["document"]["lines"][0]["templates"]
    assert ts[1:] == b_ts[1:]                                              # http-session and TLS: untouched
    reply = b"".join(bytes.fromhex(s.get("reply", "")) for s in ts[0]["program"])
    assert b"Server: Apache/2.4.62" in reply and b"<title>Customer Portal</title>" in reply


def test_the_mix_layer_reaches_the_plan(twin):
    p = load_persona(_mix(tunables={"page_title": "Staff Intranet"}))
    spec = _spec(_set(WEB, mix="web-custom"))
    plan = plan_profile(spec, twin, personas={**PERSONAS, "web-custom": p})
    reply = b"".join(bytes.fromhex(s.get("reply", "")) for s in _web(plan)["templates"][0]["program"])
    assert b"<title>Staff Intranet</title>" in reply


def test_tgn_040_sees_a_resolved_size(twin, apps):
    base = estimate_mbps(_spec().lines, PERSONAS, apps)
    big = estimate_mbps(_spec(_set(WEB, tunables={"http-browse": {"resp_bytes": 1048576}})).lines, PERSONAS, apps)
    assert big > base * 5


def test_line_variants_draw_and_a_line_value_pins(twin):
    raw = YAML(typ="safe").load((FIX / "tfc" / "batch1.yaml").read_text())
    infra = next(ln for ln in raw["traffic-profile"]["lines"] if ln["mix"] == "infra-telemetry")
    infra["variants"] = {"snmp-poll": 3}
    plan = plan_profile(parse_traffic_profile(raw), twin)
    ts = [t for g in plan.generators for ln in g.document["lines"] for t in ln["templates"] if t["app"] == "snmp-poll"]
    assert [t["variant"] for t in ts] == [0, 1, 2] and len({t["program"][0]["send"] for t in ts}) == 3
    infra["tunables"] = {"snmp-poll": {"request_id": 305419896}}            # pinned: the draw no longer varies it
    with pytest.raises(Exception, match="first message holds no list or drawn value"):
        plan_profile(parse_traffic_profile(raw), twin)


# --- the API ----------------------------------------------------------------------
def test_post_tfc_with_and_without_tunables(tg_env, monkeypatch):  # noqa: F811
    settings, _ = tg_env
    seen = {}

    def fake_apply(**kw):
        seen.update(kw)
        from axrange.o2control.traffic import TrafficPlanStatus
        return TrafficPlanStatus(deploy_id="tfc-x-1", twin="x", status="completed", assignments=[])

    monkeypatch.setattr("axrange.o2control.traffic.apply_traffic_profile", fake_apply)
    monkeypatch.setattr(T.service, "_load_manifests", lambda root: "MANIFESTS")
    c, _, _ = T._client(settings)
    line = {"from": "internet-users", "to": "rack1-web", "mix": "web-browse", "rate_cps": 30}
    body = {"target": "three-tier-dc-manual-0123abcd", "budget": {"cps": 100, "mbps": 60},
            "emulated": [{"group": "rack1-web", "count": 4},
                         {"group": "internet-users", "external": True, "segment": "internet",
                          "role": "internet-user", "count": 200}],
            "lines": [{**line, "tunables": {"http-browse": {"page_title": "Customer Portal"}},
                       "variants": {"http-browse": 1}}, {**line, "id": "plain"}]}
    r = c.post("/api/tfc", json=body, headers=T.AUTH)
    assert r.status_code == 200, r.text
    a, b = seen["spec"].lines
    assert a.tunables == {"http-browse": {"page_title": "Customer Portal"}} and a.variants == {"http-browse": 1}
    assert b.tunables == {} and b.variants == {}


def test_get_personas_carries_the_mix_layer(env):  # noqa: F811
    settings, _ = env
    c, _, _ = _client(settings)
    wb = {p["id"]: p for p in c.get("/api/personas").json()["personas"]}["web-browse"]
    assert wb["mix"][0]["tunables"] == {} and wb["mix"][0]["variants"] is None


# --- T14-R: a re-apply leaves unchanged running lines alone ------------------------
def test_a_reapply_reloads_only_the_changed_line(vm, capsys):  # noqa: F811
    doc = json.loads(json.dumps(DOC))
    other = json.loads(json.dumps(doc["lines"][0]))
    other["id"] = "second"
    doc["lines"].append(other)
    (vm.root / "generator.json").write_text(json.dumps(doc))
    _desire(vm, {LINE: {"state": "running", "mult": 1.0}, "second": {"state": "running", "mult": 1.0}})
    vm.ctl.step(now=0)
    n = len(vm.client.calls)
    # the re-apply: provision pushes a document with one line changed, then load and start
    doc["lines"][1]["templates"][0]["program"][0]["send"] += "00"
    (vm.root / "generator.json").write_text(json.dumps(doc))
    vm.ctl.step(now=2)
    guest_tg.main(["desire", "--state", "loaded", "--keep-running", "--timeout", "5"])   # load-traffic-profile
    vm.ctl.step(now=4)
    guest_tg.main(["desire", "--state", "running", "--timeout", "5"])                    # start-traffic
    vm.ctl.step(now=6)
    calls = [c for c in vm.client.calls[n:] if c[0] in ("load", "start", "stop")]
    assert calls == [("stop", "second", True), ("load", "second"), ("start", "second", 1.0, 1)]


def test_keep_running_leaves_running_lines_in_the_desired_state(vm, monkeypatch):  # noqa: F811
    _desire(vm, {LINE: {"state": "running", "mult": 2.0}})
    monkeypatch.setattr(guest_tg, "time", type("T", (), {"time": staticmethod(lambda: 0.0), "sleep": staticmethod(lambda s: None)}))
    guest_tg.write_json(guest_tg.STATS, {"applied_generation": 99, "doc_sha": guest_tg.doc_sha(), "lines": {}})
    guest_tg.main(["desire", "--state", "loaded", "--keep-running", "--timeout", "5"])
    assert guest_tg.read_json(guest_tg.DESIRED)["lines"][LINE] == {"state": "running", "mult": 2.0}
    guest_tg.main(["desire", "--state", "loaded", "--timeout", "5"])
    assert guest_tg.read_json(guest_tg.DESIRED)["lines"][LINE] == {"state": "loaded", "mult": 2.0}
