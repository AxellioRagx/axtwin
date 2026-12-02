"""trafficgen T17a (design doc §14.3; `SPEC.md` "Byte templates"): the parts of
a `send_bytes` / `reply_bytes` step, per-variant draws, and app variants."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from axrange.trafficgen.apps import AppSchemaError, expand_variants, list_apps, load_app
from axrange.trafficgen.draws import check_draw, draw_value
from axrange.trafficgen.parts import PartError, check_parts, render_parts

from tests.test_api_edit_model import _client, env  # noqa: F401 -- env is a fixture


# --- parts --------------------------------------------------------------------
def test_scalar_parts_render():
    vals = {"n": 0x1234, "ip": "192.0.2.7", "name": "intranet", "h": "c0ffee", "who": "j.doe"}
    parts = [{"hex": "00"}, {"text": "hi {who}"}, {"u8": 7}, {"u16": "{n}"}, {"u32": 1}, {"u16le": "{n}"},
             {"u24le": 3}, {"u32le": 2}, {"ipv4": "{ip}"}, {"ipv6": "2001:db8::1"},
             {"dns_name": "{name}.corp.example"}, {"hex": "{h}"}]
    assert render_parts(parts, vals).hex() == (
        "00" + b"hi j.doe".hex() + "07" + "1234" + "00000001" + "3412" + "030000" + "02000000" + "c0000207"
        + "20010db8000000000000000000000001" + "08696e7472616e657404636f7270076578616d706c6500" + "c0ffee")
    assert check_parts(parts, "p") == {"who", "n", "ip", "name", "h"}


def test_ber_wraps_its_parts_with_a_definite_length():
    assert render_parts([{"ber": "04", "parts": [{"text": "corp-ro"}]}], {}).hex() == "0407" + b"corp-ro".hex()
    long = render_parts([{"ber": "30", "parts": [{"hex": "00" * 200}]}], {})
    assert long[:3].hex() == "3081c8"
    assert render_parts([{"ber": "30", "parts": [{"hex": "00" * 300}]}], {})[:4].hex() == "3082012c"
    with pytest.raises(PartError, match="over 65535"):
        render_parts([{"ber": "30", "parts": [{"hex": "00" * 65536}]}], {})


@pytest.mark.parametrize("how,n,want", [("u8", 5, "05"), ("u16", 5, "0005"), ("u24le", 5, "050000"),
                                        ("u32", 5, "00000005"), ("lenenc", 5, "05"), ("lenenc", 300, "fc2c01"),
                                        ("ber", 5, "05"), ("ber", 200, "81c8"), ("dec", 97, "3937")])
def test_len_encodes_a_groups_length(how, n, want):
    parts = [{"len": "body", "as": how}, {"group": "body", "parts": [{"hex": "aa" * n}]}]
    assert render_parts(parts, {}).hex() == want + "aa" * n


def test_len_may_point_into_a_nested_group_and_groups_nest():
    # a MySQL packet: u24le length, sequence, then a lenenc string inside the payload
    parts = [{"len": "p", "as": "u24le"}, {"u8": 1},
             {"group": "p", "parts": [{"hex": "03"}, {"len": "s", "as": "lenenc"}, {"group": "s", "parts": [{"text": "def"}]}]}]
    assert render_parts(parts, {}).hex() == "050000" + "01" + "03" + "03" + b"def".hex()


@pytest.mark.parametrize("parts,msg", [
    ([], "non-empty list"),
    ([{"hex": "0"}], "hex must be non-empty hex"),
    ([{"u8": 256}], "does not fit u8"),
    ([{"u16": -1}], "does not fit u16"),
    ([{"u8": True}], "must be an integer"),
    ([{"ipv4": "300.1.1.1"}], "is not an ipv4 address"),
    ([{"dns_name": "x" * 64 + ".example"}], "1..63 bytes"),
    ([{"dns_name": ".".join(["abcdefgh"] * 30)}], "at most 255"),
    ([{"ber": "zz", "parts": [{"hex": "00"}]}], "hex tag"),
    ([{"ber": "30"}], "non-empty parts list"),
    ([{"group": "a", "parts": [{"hex": "00"}]}, {"group": "a", "parts": [{"hex": "00"}]}], "appears twice"),
    ([{"len": "nope", "as": "u8"}], "not in this step"),
    ([{"len": "a", "as": "u64"}, {"group": "a", "parts": [{"hex": "00"}]}], "as must be one of"),
    ([{"hex": "00", "text": "x"}], "exactly one of"),
    ([{"text": "x", "parts": []}], "unknown key"),
])
def test_part_shape_errors(parts, msg):
    with pytest.raises(PartError, match=re.escape(msg)):
        check_parts(parts, "p")


def test_a_group_holding_its_own_length_is_refused():
    with pytest.raises(PartError, match="its own length"):
        render_parts([{"group": "a", "parts": [{"len": "a", "as": "u8"}]}], {})


@pytest.mark.parametrize("vals,msg", [({"n": 70000}, "does not fit u16"), ({"n": "x"}, "needs an integer"),
                                      ({}, "no value for {n}")])
def test_placeholder_values_are_checked_when_rendered(vals, msg):
    with pytest.raises(PartError, match=re.escape(msg)):
        render_parts([{"u16": "{n}"}], vals)


# --- draws --------------------------------------------------------------------
def test_draws_are_pinned_values():
    """Stability: these values are what every host and Python version draws."""
    key = ("line", "dns-lookup", "a-intranet", 1, "txid", 0)
    assert draw_value({"int": [0, 65535]}, key) == draw_value({"int": [0, 65535]}, key)
    got = (draw_value({"int": [0, 65535]}, key), draw_value({"int": [4096, 65536], "dist": "log"}, key),
           draw_value({"text": 8, "chars": "alnum"}, key), draw_value({"hex": 4}, key))
    assert got == (33538, 13855, "K7htvADL", "4162ce99")


def test_draws_stay_in_range_and_vary_with_the_key():
    vals = {draw_value({"int": [10, 20]}, ("l", "a", "f", i, "t", 0)) for i in range(200)}
    assert vals == set(range(10, 21))
    logs = [draw_value({"int": [1, 1 << 20], "dist": "log"}, ("l", "a", "f", i, "t", 0)) for i in range(400)]
    assert all(1 <= x <= 1 << 20 for x in logs) and sum(x < 1024 for x in logs) > 100   # small sizes are common
    assert set(draw_value({"text": 64, "chars": "digits"}, ("k",))) <= set("0123456789")


@pytest.mark.parametrize("draw,kw,msg", [
    ({"int": [0, 70000]}, {"default": 1, "lo": 0, "hi": 65535}, "inside the tunable's"),
    ({"int": [5, 1]}, {"default": 1}, "lo <= hi"),
    ({"int": [0, 9], "dist": "log"}, {"default": 1}, "lo >= 1"),
    ({"int": [0, 9]}, {"default": "x"}, "integer default"),
    ({"text": 300, "chars": "hex"}, {"default": "x"}, "length 1..256"),
    ({"text": 3, "chars": "emoji"}, {"default": "x"}, "chars must be one of"),
    ({"hex": 4}, {"default": 1}, "text default"),
    ({"int": [0, 1], "hex": 2}, {"default": 1}, "exactly one of"),
    ({"int": [0, 1]}, {"default": 1, "choices": (1, 2)}, "choices tunable"),
    ({"int": [0, 1]}, {"default": 1, "is_list": True}, "list tunable"),
])
def test_draw_errors(draw, kw, msg):
    args = {"default": 1, "lo": None, "hi": None, "choices": (), "is_list": False, **kw}
    assert msg in (check_draw(draw, **args) or "")


# --- variants -----------------------------------------------------------------
APP = """app:
  id: probe
  label: "Probe"
  proto: dns
  transport: udp
  port: 53
  real_server_ok: false
  variants: {variants}
  source:
    program:
      - send_bytes: [ {{ u16: "{{txid}}" }}, {{ hex: "0100" }}, {{ dns_name: "{{qname}}" }} ]
      - reply_bytes: [ {{ u16: "{{txid}}" }}, {{ hex: "8180" }}, {{ len: body, as: u16 }}, {{ group: body, parts: [ {{ ipv4: "{{answer}}" }} ] }} ]
  tunables:
    txid:   {{ default: 23100, min: 0, max: 65535{draw} }}
    qname:  {{ default: intranet.corp.example }}
    answer: {{ default: 203.0.113.10 }}
"""


def _write(root: Path, text: str) -> Path:
    d = root / "probe"
    d.mkdir(parents=True, exist_ok=True)
    (d / "app.yaml").write_text(text)
    return d / "app.yaml"


def _probe(tmp_path, variants=1, draw=", draw: { int: [0, 65535] }"):
    return load_app(_write(tmp_path, APP.format(variants=variants, draw=draw)))


def test_a_byte_template_app_loads_and_variant_0_is_the_defaults(tmp_path):
    a = _probe(tmp_path, variants=4)
    assert a.variants == 4 and a.tunables["txid"].draw == {"int": [0, 65535]}
    exp = expand_variants(a, a.forms[0], a.values(), line_id="l1")
    assert len(exp) == 4 and [f for _, f in exp] == [0.25] * 4
    assert exp[0][0]["txid"] == 23100 and len({v["txid"] for v, _ in exp}) == 4
    assert expand_variants(a, a.forms[0], a.values(), line_id="l1") == exp        # deterministic
    assert expand_variants(a, a.forms[0], a.values(), line_id="l2")[1][0]["txid"] != exp[1][0]["txid"]


def test_a_pinned_tunable_is_not_drawn(tmp_path):
    a = _probe(tmp_path, variants=3)
    exp = expand_variants(a, a.forms[0], a.values(), line_id="l1", pinned=frozenset({"txid"}))
    assert {v["txid"] for v, _ in exp} == {23100}


@pytest.mark.parametrize("variants,draw,msg", [
    (33, ", draw: { int: [0, 65535] }", "variants must be an integer 1..32"),
    (1, ", draw: { int: [0, 70000] }", "inside the tunable's"),
])
def test_variant_and_draw_load_errors(tmp_path, variants, draw, msg):
    with pytest.raises(AppSchemaError, match=re.escape(msg)):
        _probe(tmp_path, variants, draw)


def test_a_tunable_in_an_integer_part_must_be_bounded_inside_its_width(tmp_path):
    text = APP.format(variants=1, draw="").replace("txid:   { default: 23100, min: 0, max: 65535 }", "txid:   { default: 23100 }")
    with pytest.raises(AppSchemaError, match=r"txid fills a u16 part, so it needs min/max inside 0..65535"):
        load_app(_write(tmp_path, text))


def test_a_program_that_does_not_render_at_its_defaults_is_refused(tmp_path):
    text = APP.format(variants=1, draw="").replace("answer: { default: 203.0.113.10 }", "answer: { default: not-an-ip }")
    with pytest.raises(AppSchemaError, match="does not render at its defaults"):
        load_app(_write(tmp_path, text))


def test_a_server_first_app_takes_no_variants(tmp_path):
    text = APP.format(variants=2, draw="").replace("      - send_bytes:", '      - reply: "00"\n      - send_bytes:')
    with pytest.raises(AppSchemaError, match="opens with a server message"):
        load_app(_write(tmp_path, text))


def _plan_with(apps):
    from ruamel.yaml import YAML

    from axrange.o2control.traffic import parse_traffic_profile
    from axrange.trafficgen.plan import plan_profile
    from axrange.trafficgen.twin import TwinView

    fix = Path(__file__).parent / "fixtures" / "trafficgen" / "three-tier-dc-manual"
    raw = YAML(typ="safe").load((fix / "tfc" / "batch1.yaml").read_text())
    return plan_profile(parse_traffic_profile(raw), TwinView.from_te_path(fix / "te.yaml"), apps=apps)


def test_variants_plan_as_templates_that_open_differently():
    apps = dict(list_apps()[0])
    apps["snmp-poll"] = replace(apps["snmp-poll"], variants=4)
    plan = _plan_with(apps)
    ts = [t for g in plan.generators for ln in g.document["lines"] for t in ln["templates"] if t["app"] == "snmp-poll"]
    assert [t["variant"] for t in ts] == [0, 1, 2, 3]
    firsts = {t["program"][0]["send"] for t in ts}
    assert len(firsts) == 4 and all(t["l7_offsets"] for t in ts)


def test_variants_with_nothing_drawn_in_the_first_message_are_refused():
    from axrange.trafficgen.plan import TrafficGenPlanError

    apps = dict(list_apps()[0])
    a = apps["ldap-search"]
    apps["ldap-search"] = replace(a, variants=2)
    with pytest.raises(TrafficGenPlanError, match="first message holds no list or drawn value"):
        _plan_with(apps)


def test_a_collision_is_redrawn(monkeypatch):
    """Force every first draw to collide with variant 0: the re-draw (attempt 1) separates them."""
    from axrange.trafficgen import apps as A

    real = A.draw_value
    monkeypatch.setattr(A, "draw_value", lambda d, key: 0x1A2B3C4D if key[-1] == 0 else real(d, key))
    apps = dict(list_apps()[0])
    apps["snmp-poll"] = replace(apps["snmp-poll"], variants=2)
    ts = [t for g in _plan_with(apps).generators for ln in g.document["lines"] for t in ln["templates"]
          if t["app"] == "snmp-poll"]
    assert len({t["program"][0]["send"] for t in ts}) == 2


def test_the_api_serves_draws_and_variants(env, tmp_path, monkeypatch):  # noqa: F811
    _probe(tmp_path, variants=3)
    monkeypatch.setenv("AXRANGE_TRAFFIC_APPS_DIR", str(tmp_path))
    settings, _ = env
    c, _, _ = _client(settings)
    j = c.get("/api/traffic-apps/probe").json()
    assert j["variants"] == 3
    assert j["tunables"]["txid"] == {"type": "int", "label": "Txid", "default": 23100, "min": 0, "max": 65535,
                                     "draw": {"int": [0, 65535]}}


def test_app_variants_need_a_first_message_that_varies(tmp_path):
    with pytest.raises(AppSchemaError, match="nothing in probe/probe's first client message is drawn or listed"):
        _probe(tmp_path, variants=2, draw="")
