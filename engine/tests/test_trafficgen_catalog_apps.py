"""The traffic apps of the first library batch (2026-12-01, `trafficgen/SPEC.md`):
each converts into mirrored client/server ASTF programs (the generic profile
with a fake TRex API; the release itself is exercised by `astf-sim --full` and
Zeek, SPEC "Acceptance"), plans deterministically on the `three-tier-dc-manual`
fixture, and has the protocol shape a sensor parses."""
from __future__ import annotations

import re
import struct

import pytest
from ruamel.yaml import YAML

from axrange.o2control.traffic import parse_traffic_profile
from axrange.personas.schema import load_persona
from axrange.trafficgen import astf_profile
from axrange.trafficgen.apps import list_apps
from axrange.trafficgen.plan import plan_profile
from axrange.trafficgen.twin import TwinView

from tests.test_trafficgen_forms import FIX
from tests.test_trafficgen_profile import _FakeApi

APPS = list_apps()[0]
BATCH = ["smtp-send", "syslog-msg", "snmp-poll", "ntp-sync"]


def _plan(*app_ids: str, rate: float = 10.0):
    """One line rack1-web -> rack3-db playing an ad-hoc mix of `app_ids`."""
    emits = sorted({(APPS[a].proto, APPS[a].port, APPS[a].transport) for a in app_ids})
    persona = load_persona({"persona": {
        "id": "probe-mix", "os_family": "linux", "drive": "trex-astf", "requires": ["x"],
        "emits": [{"proto": p, "ports": [n], "peer_role": "x", "transport": t} for p, n, t in emits],
        "mix": [{"app": a, "weight": 1} for a in app_ids]}})
    raw = YAML(typ="safe").load((FIX / "tfc" / "default.yaml").read_text())
    tp = raw["traffic-profile"]
    tp["budget"] = {"cps": 1000, "mbps": 1000}
    tp["lines"] = [{"id": "probe", "from": "rack1-web", "to": "rack3-db", "mix": "probe-mix", "rate_cps": rate}]
    return plan_profile(parse_traffic_profile(raw), TwinView.from_te_path(FIX / "te.yaml"),
                        personas={"probe-mix": persona}, apps=APPS)


def _templates(*app_ids: str) -> list[dict]:
    return _plan(*app_ids).generators[0].document["lines"][0]["templates"]


def _ber(data: bytes) -> list[tuple[int, bytes]]:
    """One level of BER TLVs (definite lengths): [(tag, value)], whole input consumed."""
    out, i = [], 0
    while i < len(data):
        tag, n = data[i], data[i + 1]
        i += 2
        if n & 0x80:
            k = n & 0x7F
            n, i = int.from_bytes(data[i:i + k], "big"), i + k
        out.append((tag, data[i:i + n]))
        i += n
    assert i == len(data)
    return out


def _messages(t: dict) -> list[tuple[str, bytes]]:
    """A rendered program's messages in order, padded as TRex sends them."""
    out = []
    for st in t["program"]:
        for k in ("send", "reply"):
            if k in st:
                data = bytes.fromhex(st[k])
                if int(st.get("size") or 0) > len(data):
                    fill = bytes.fromhex(st["fill"])
                    data = (data + fill * (st["size"] // len(fill) + 1))[:st["size"]]
                out.append((k, data))
    return out


@pytest.mark.parametrize("app_id", BATCH)
def test_the_app_converts_to_mirrored_programs_and_plans_deterministically(app_id):
    first, again = _plan(app_id), _plan(app_id)
    assert first.to_json() == again.to_json()
    doc = first.generators[0].document
    templates = doc["lines"][0]["templates"]
    prof = astf_profile.build(doc, "probe", _FakeApi(), "/files")
    built = prof.kw.get("templates", []) + prof.kw.get("cap_list", [])
    assert len(built) == len(templates) and sum(t["share"] for t in templates) == pytest.approx(1.0)
    for t, b in zip([t for t in templates if "program" in t], prof.kw.get("templates", [])):
        pc = b.kw["client_template"].kw["program"].calls
        ps = b.kw["server_template"].kw["program"].calls
        if t["transport"] == "tcp":
            sent_c = sum(kw.get("size") or len(a[0]) for n, a, kw in pc if n == "send")
            sent_s = sum(kw.get("size") or len(a[0]) for n, a, kw in ps if n == "send")
            assert sent_c == sum(a[0] for n, a, _ in ps if n == "recv")   # the server reads what the client sends
            assert sent_s == sum(a[0] for n, a, _ in pc if n == "recv")
        else:
            assert sum(n == "send_msg" for n, _, _ in pc) == sum(n == "recv_msg" for n, _, _ in ps)
            assert sum(n == "send_msg" for n, _, _ in ps) == sum(n == "recv_msg" for n, _, _ in pc)


# --- 1. smtp-send ---------------------------------------------------------------
def test_smtp_is_one_plain_transaction_with_the_body_padded():
    (t,) = _templates("smtp-send")
    msgs = _messages(t)
    assert msgs[0][0] == "reply" and msgs[0][1].startswith(b"220 rack3-db.corp.example ESMTP")
    sent = [m.split(b"\r\n")[0] for d, m in msgs if d == "send"]
    assert sent[:4] == [b"EHLO ws-0142.corp.example", b"MAIL FROM:<j.doe@corp.example>",
                        b"RCPT TO:<it-reports@corp.example>", b"DATA"]
    assert sent[-1] == b"QUIT" and [m for d, m in msgs if d == "send"][-2] == b"\r\n.\r\n"
    body = [m for d, m in msgs if d == "send"][4]
    assert len(body) == 4096 and b"\r\n.\r\n" not in body and b"Subject: Weekly status\r\n" in body
    assert b"STARTTLS" not in msgs[2][1]                  # cleartext: a sensor sees the envelope
    replies = [m[:3] for d, m in msgs if d == "reply"]
    assert replies == [b"220", b"250", b"250", b"250", b"354", b"250", b"221"]
    assert all(re.fullmatch(rb"[^\r\n]*(\r\n[^\r\n]*)*\r\n", m) for d, m in msgs if d == "reply")


# --- 2. syslog-msg ----------------------------------------------------------------
def test_syslog_is_one_way_in_two_forms_told_apart_by_their_first_bytes():
    ts = _templates("syslog-msg")
    assert [(t["form"], t["share"]) for t in ts] == [("rfc3164", pytest.approx(2 / 3, abs=1e-6)),
                                                    ("rfc5424", pytest.approx(1 / 3, abs=1e-6))]
    assert {tuple(t["l7_offsets"]) for t in ts} == {(1,)}
    for t in ts:
        assert [d for d, _ in _messages(t)] == ["send"]               # one datagram, no reply
    m3164, m5424 = (_messages(t)[0][1] for t in ts)
    assert re.match(rb"<78>[A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d web01 CRON\[\d+\]: ", m3164)
    assert re.match(rb'<134>1 \d{4}-\d\d-\d\dT[\d:.]+Z web01 app-server 1287 AUDIT \[audit@32473 user="svc-deploy" ', m5424)
    assert max(len(m3164), len(m5424)) < 480                          # one datagram, under the RFC 3164 cap


# --- 3. snmp-poll -------------------------------------------------------------------
def test_snmp_is_a_v2c_get_of_sysdescr_and_its_response():
    (t,) = _templates("snmp-poll")
    (dq, q), (dr, r) = _messages(t)
    assert (dq, dr) == ("send", "reply")
    parsed = []
    for m, pdu_tag in ((q, 0xA0), (r, 0xA2)):
        ((tag, body),) = _ber(m)
        version, community, (ptag, pdu) = _ber(body)
        assert tag == 0x30 and version == (0x02, b"\x01") and community == (0x04, b"corp-ro") and ptag == pdu_tag
        reqid, err, idx, (_, vbl) = _ber(pdu)
        assert err == idx == (0x02, b"\x00")
        ((_, vb),) = _ber(vbl)
        name, value = _ber(vb)
        assert name == (0x06, bytes.fromhex("2b06010201010100"))                    # 1.3.6.1.2.1.1.1.0
        parsed.append((reqid, value))
    assert parsed[0][0] == parsed[1][0]                                               # the answer matches the ask
    assert parsed[0][1] == (0x05, b"") and parsed[1][1][0] == 0x04 and parsed[1][1][1].startswith(b"Linux ")


# --- 4. ntp-sync ----------------------------------------------------------------------
def test_ntp_is_a_v4_client_request_and_a_server_reply_that_echoes_it():
    (t,) = _templates("ntp-sync")
    (dq, q), (dr, r) = _messages(t)
    assert (dq, dr, len(q), len(r)) == ("send", "reply", 48, 48)
    assert (q[0] >> 6, (q[0] >> 3) & 7, q[0] & 7) == (0, 4, 3)          # LI 0, v4, client
    assert (r[0] >> 6, (r[0] >> 3) & 7, r[0] & 7, r[1]) == (0, 4, 4, 2)  # LI 0, v4, server, stratum 2
    assert r[24:32] == q[40:48]                                          # origin = the request's transmit
    ref, recv, xmit = (struct.unpack(">Q", r[o:o + 8])[0] for o in (16, 32, 40))
    assert ref < recv < xmit and struct.unpack(">Q", q[40:48])[0] < recv
