"""trafficgen app forms and server association by content (`trafficgen/SPEC.md`,
"Several templates on one port"; `trafficgen/l7.py`): an app's forms are loaded,
planned as one template each with a share of the app's rate, and templates of
a line that share a port carry the `l7_offsets` the generic profile turns into
`l7_map`. PSN-150 refuses a mix whose shared-port templates cannot be told
apart."""
from __future__ import annotations

import struct
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from axrange.o2control.traffic import parse_traffic_profile
from axrange.personas.schema import load_persona
from axrange.trafficgen import astf_profile
from axrange.trafficgen.apps import AppSchemaError, list_apps, load_app
from axrange.trafficgen.l7 import first_client_message, l7_offsets, pcap_first_client_payload
from axrange.trafficgen.plan import TrafficGenPlanError, plan_profile
from axrange.trafficgen.twin import TwinView
from axrange.validator.checks.personas import validate_persona

from tests.test_trafficgen_profile import _FakeApi

FIX = Path(__file__).parent / "fixtures" / "trafficgen" / "three-tier-dc-manual"

TWO_FORMS = """app:
  id: {id}
  label: "Probe"
  proto: syslog
  transport: udp
  port: 514
  source:
    forms:
      - {{ name: a, weight: 3, program: [ {{ send_text: "<34>A {{host}}" }} ] }}
      - {{ name: b, program: [ {{ send_text: "<165>1 B {{host}}" }} ] }}
  tunables:
    host: {{ default: "h1" }}
"""


def _write(root: Path, app_id: str, text: str) -> Path:
    d = root / app_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "app.yaml").write_text(text)
    return d / "app.yaml"


def _pcap(frames: list[bytes]) -> bytes:
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for f in frames:
        out += struct.pack("<IIII", 0, 0, len(f), len(f)) + f
    return out


def _tcp(src: str, dst: str, flags: int, payload: bytes = b"") -> bytes:
    ip_src, ip_dst = bytes(map(int, src.split("."))), bytes(map(int, dst.split(".")))
    tcp = struct.pack("!HHIIBBHHH", 40000, 443, 1, 0, 5 << 4, flags, 65535, 0, 0) + payload
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0, ip_src, ip_dst) + tcp
    return b"\x00" * 12 + b"\x08\x00" + ip


# --- trafficgen.l7 ------------------------------------------------------------
def test_offsets_are_the_fewest_that_tell_every_message_apart():
    assert l7_offsets([b"GET /a", b"GET /b"]) == [5]
    assert l7_offsets([b"\x11\x11q", b"\x22\x22q", b"\x33\x33q"]) == [0]
    assert l7_offsets([b"ab", b"ba", b"aa", b"bb"]) == [0, 1]
    assert l7_offsets([b"only"]) == []
    assert l7_offsets([b"same", b"same"]) is None
    assert l7_offsets([b"ab", b"abc"]) is None        # equal within the shortest message


def test_the_first_client_message_is_padded_and_skips_delays():
    assert first_client_message([{"delay_ms": 5}, {"send": "4142", "size": 5, "fill": "2e"}]) == b"AB..."
    assert first_client_message([{"reply": "3232"}, {"send": "41"}]) is None   # the server speaks first
    assert first_client_message([{"recv": 4}]) is None


def test_the_first_client_payload_of_a_capture(tmp_path):
    f = tmp_path / "one.pcap"
    f.write_bytes(_pcap([_tcp("192.0.2.1", "192.0.2.2", 0x02), _tcp("192.0.2.2", "192.0.2.1", 0x12),
                         _tcp("192.0.2.1", "192.0.2.2", 0x10), _tcp("192.0.2.1", "192.0.2.2", 0x18, b"\x16\x03\x01hello")]))
    assert pcap_first_client_payload(f) == b"\x16\x03\x01hello"
    f.write_bytes(_pcap([_tcp("192.0.2.1", "192.0.2.2", 0x02), _tcp("192.0.2.2", "192.0.2.1", 0x12),
                         _tcp("192.0.2.2", "192.0.2.1", 0x18, b"220 banner")]))
    assert pcap_first_client_payload(f) is None


# --- forms in app.yaml ----------------------------------------------------------
def test_forms_load_with_weights_and_a_single_source_is_one_form(tmp_path):
    a = load_app(_write(tmp_path, "probe", TWO_FORMS.format(id="probe")))
    assert a.source_kind == "forms" and [(f.name, f.weight, f.kind) for f in a.forms] == [("a", 3.0, "program"), ("b", 1.0, "program")]
    assert a.placeholders() == {"host"} and a.program == () and a.pcap is None
    single = list_apps()[0]["sql-query"]
    assert [(f.name, f.kind) for f in single.forms] == [("sql-query", "program")] and single.program


@pytest.mark.parametrize("edit,msg", [
    (lambda s: s.replace("name: b,", "name: a,"), "more than once"),
    (lambda s: s.replace("weight: 3", "weight: 0"), "weight"),
    (lambda s: s.replace("name: b,", "name: B!,"), "lowercase"),
    (lambda s: s.replace("name: b,", "name: b, colour: red,"), "unknown key"),
    (lambda s: s.replace('{ send_text: "<165>1 B {host}" }', '{ reply_text: "hi" }'), "client message"),
    (lambda s: s.replace("<165>1 B", "<34>A"), "same bytes"),
    (lambda s: s.replace("    forms:\n", "    pcap: x.pcap\n    forms:\n"), "exactly one of program / pcap / forms"),
])
def test_form_shape_errors_are_refused(tmp_path, edit, msg):
    with pytest.raises(AppSchemaError, match=msg):
        load_app(_write(tmp_path, "probe", edit(TWO_FORMS.format(id="probe"))))


# --- planning -----------------------------------------------------------------
def _persona(pid: str, apps: list[str], proto: str, port: int, transport: str):
    return load_persona({"persona": {
        "id": pid, "os_family": "linux", "drive": "trex-astf", "requires": ["db-tier"],
        "emits": [{"proto": proto, "ports": [port], "peer_role": "db-tier", "transport": transport}],
        "mix": [{"app": a, "weight": 1} for a in apps]}})


def _plan_with(apps: dict, persona):
    raw = YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text())
    tp = raw["traffic-profile"]
    tp["lines"] = [{"from": "rack1-web", "to": "rack3-db", "mix": persona.id, "rate_cps": 8}]
    return plan_profile(parse_traffic_profile(raw), TwinView.from_te_path(FIX / "te.yaml"),
                        personas={persona.id: persona}, apps=apps)


def test_forms_split_the_app_share_and_share_one_l7_association(tmp_path):
    app = load_app(_write(tmp_path, "probe", TWO_FORMS.format(id="probe")))
    plan = _plan_with({"probe": app}, _persona("m", ["probe"], "syslog", 514, "udp"))
    ts = plan.generators[0].document["lines"][0]["templates"]
    assert [(t["form"], t["share"], t["cps"]) for t in ts] == [("a", 0.75, 6.0), ("b", 0.25, 2.0)]
    assert {tuple(t["l7_offsets"]) for t in ts} == {(1,)}
    assert bytes.fromhex(ts[0]["program"][0]["send"]) == b"<34>A h1"


def test_a_server_first_template_on_a_shared_port_is_refused_at_plan(tmp_path):
    first = load_app(_write(tmp_path, "c1", TWO_FORMS.format(id="c1").replace(
        "    forms:\n      - { name: a, weight: 3, program: [ { send_text: \"<34>A {host}\" } ] }\n"
        "      - { name: b, program: [ { send_text: \"<165>1 B {host}\" } ] }\n",
        "    program: [ { reply_text: \"220 hello\" }, { send_text: \"HELO\" } ]\n")))
    other = load_app(_write(tmp_path, "c2", TWO_FORMS.format(id="c2")))
    with pytest.raises(TrafficGenPlanError, match="server message"):
        _plan_with({"c1": first, "c2": other}, _persona("m", ["c1", "c2"], "syslog", 514, "udp"))


def test_the_generic_profile_associates_shared_port_templates_by_content():
    doc = {"generator": "g", "lines": [{"id": "l", "clients": ["10.0.0.1", "10.0.0.9"], "servers": ["10.0.1.1", "10.0.1.1"],
           "templates": [{"app": "x", "transport": "udp", "port": 53, "cps": 1, "l7_offsets": [0, 1],
                          "program": [{"send": "1111"}, {"reply": "2222"}]},
                         {"app": "y", "transport": "udp", "port": 54, "cps": 1,
                          "program": [{"send": "3333"}]}]}]}
    prof = astf_profile.build(doc, "l", _FakeApi(), "/f")
    rules = [t.kw["server_template"].kw["assoc"].kw for t in prof.kw["templates"]]
    assert rules[0]["l7_map"] == {"offset": [0, 1]} and "l7_map" not in rules[1]
    # A one-way UDP program: the client sends, the server only counts the message.
    one_way = prof.kw["templates"][1]
    assert one_way.kw["client_template"].kw["program"].calls == [("send_msg", (b"\x33\x33",), {})]
    assert one_way.kw["server_template"].kw["program"].calls == [("recv_msg", (1,), {})]


# --- PSN-150 ---------------------------------------------------------------------
def test_psn_150_refuses_a_shared_port_mix_that_cannot_be_told_apart(tmp_path):
    good = load_app(_write(tmp_path, "c2", TWO_FORMS.format(id="c2")))
    banner = load_app(_write(tmp_path, "c1", TWO_FORMS.format(id="c1").replace(
        "    forms:\n      - { name: a, weight: 3, program: [ { send_text: \"<34>A {host}\" } ] }\n"
        "      - { name: b, program: [ { send_text: \"<165>1 B {host}\" } ] }\n",
        "    program: [ { reply_text: \"220 hello\" }, { send_text: \"HELO\" } ]\n")))
    apps = {"c1": banner, "c2": good}
    ok = validate_persona(_persona("m", ["c2"], "syslog", 514, "udp"), apps=apps)
    assert "PSN-150" not in [f.rule_id for f in ok]
    bad = validate_persona(_persona("m", ["c1", "c2"], "syslog", 514, "udp"), apps=apps)
    psn = [f for f in bad if f.rule_id == "PSN-150"]
    assert len(psn) == 1 and "c1" in psn[0].message and "server message" in psn[0].message


# --- replay files pushed at provision ---------------------------------------------
def test_replay_files_resolve_a_form_capture_and_refuse_a_changed_one(tmp_path):
    import hashlib

    from axrange.trafficgen.compose import ReplayFileError, replay_files

    d = tmp_path / "rp"
    (d / "captures").mkdir(parents=True)
    (d / "captures" / "one.pcap").write_bytes(_pcap([_tcp("192.0.2.1", "192.0.2.2", 0x02),
                                                       _tcp("192.0.2.1", "192.0.2.2", 0x18, b"AAAA")]))
    (d / "captures" / "two.pcap").write_bytes(_pcap([_tcp("192.0.2.1", "192.0.2.2", 0x02),
                                                       _tcp("192.0.2.1", "192.0.2.2", 0x18, b"BBBB")]))
    (d / "app.yaml").write_text("""app:
  id: rp
  label: "Replay"
  proto: tls
  transport: tcp
  port: 443
  source:
    forms:
      - { name: one, pcap: captures/one.pcap }
      - { name: two, pcap: captures/two.pcap }
""")
    app = load_app(d / "app.yaml")
    sha = hashlib.sha256((d / "captures" / "two.pcap").read_bytes()).hexdigest()
    got = replay_files([{"app": "rp", "form": "two", "name": "rp--two.pcap", "sha256": sha}], {"rp": app})
    assert got == {"rp--two.pcap": (d / "captures" / "two.pcap").read_bytes()}
    with pytest.raises(ReplayFileError, match="changed since the plan"):
        replay_files([{"app": "rp", "form": "one", "name": "rp--one.pcap", "sha256": sha}], {"rp": app})
    with pytest.raises(ReplayFileError, match="not installed"):
        replay_files([{"app": "rp", "form": "three", "name": "x", "sha256": sha}], {"rp": app})


# --- the 0.5 cps floor of a TRex template -------------------------------------------
def test_a_line_whose_smallest_template_is_under_half_a_cps_carries_a_power_of_two_scale(tmp_path):
    from axrange.trafficgen.plan import cps_scale

    assert cps_scale([{"cps": 0.5}, {"cps": 3.0}]) == 1
    assert cps_scale([{"cps": 0.3}, {"cps": 3.0}]) == 2
    assert cps_scale([{"cps": 1 / 600}]) == 512                       # one flow per 10 minutes
    app = load_app(_write(tmp_path, "probe", TWO_FORMS.format(id="probe")))
    raw = YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text())
    raw["traffic-profile"]["lines"] = [{"from": "rack1-web", "to": "rack3-db", "mix": "m", "rate_cps": 0.4}]
    plan = plan_profile(parse_traffic_profile(raw), TwinView.from_te_path(FIX / "te.yaml"),
                        personas={"m": _persona("m", ["probe"], "syslog", 514, "udp")}, apps={"probe": app})
    line = plan.generators[0].document["lines"][0]
    assert [t["cps"] for t in line["templates"]] == [0.3, 0.1] and line["cps_scale"] == 8
    prof = astf_profile.build(plan.generators[0].document, line["id"], _FakeApi(), "/f")
    built = [t.kw["client_template"].kw["cps"] for t in prof.kw["templates"]]
    assert built == [pytest.approx(2.4, rel=1e-5), pytest.approx(0.8, rel=1e-5)]   # every template >= 0.5
