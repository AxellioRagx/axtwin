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
BATCH = ["smtp-send", "syslog-msg", "snmp-poll", "ntp-sync", "dns-lookup", "http-session", "ldap-search", "tls-session"]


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


# --- 5. dns-lookup (forms) ------------------------------------------------------------
def _dns_name(m: bytes, i: int) -> tuple[str, int]:
    labels = []
    while m[i]:
        if m[i] & 0xC0 == 0xC0:
            return ".".join(labels + [_dns_name(m, struct.unpack(">H", m[i:i + 2])[0] & 0x3FFF)[0]]), i + 2
        labels.append(m[i + 1:i + 1 + m[i]].decode())
        i += 1 + m[i]
    return ".".join(labels), i + 1


def test_dns_forms_cover_each_qtype_and_nxdomain_with_one_id_each():
    ts = _templates("dns-lookup")
    assert len(ts) == 7 and {tuple(t["l7_offsets"]) for t in ts} == {(0,)}
    seen = set()
    for t in ts:
        (_, q), (_, r) = _messages(t)
        qid, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", q[:12])
        assert (flags, qd, an, ns, ar) == (0x0100, 1, 0, 0, 0)
        qname, i = _dns_name(q, 12)
        qtype = struct.unpack(">H", q[i:i + 2])[0]
        assert i + 4 == len(q) and r[:2] == q[:2] and r[12:len(q)] == q[12:]   # the answer echoes the question
        rflags, _, ran, rns, _ = struct.unpack(">HHHHH", r[2:12])
        if rflags & 0xF == 3:                                                  # NXDOMAIN: no answer, the SOA
            assert (ran, rns, rflags) == (0, 1, 0x8183)
            _, j = _dns_name(r, len(q))
            assert struct.unpack(">H", r[j:j + 2])[0] == 6
            seen.add(("NXDOMAIN", qname))
        else:
            assert (ran, rns, rflags) == (1, 0, 0x8180)
            assert r[len(q):len(q) + 2] == b"\xc0\x0c" and struct.unpack(">H", r[len(q) + 2:len(q) + 4])[0] == qtype
            seen.add(({1: "A", 12: "PTR", 28: "AAAA", 33: "SRV"}[qtype], qname))
    assert {k for k, _ in seen} == {"A", "AAAA", "PTR", "SRV", "NXDOMAIN"}
    assert len({n for k, n in seen if k == "A"}) == 3
    assert len({t["program"][0]["send"][:4] for t in ts}) == 7                 # one transaction id per form


# --- 6. http-session ----------------------------------------------------------------
def test_http_session_is_six_requests_on_one_keep_alive_connection_with_exact_lengths():
    (t,) = _templates("http-session")
    msgs = _messages(t)
    reqs = [m for d, m in msgs if d == "send"]
    lines = [r.split(b"\r\n")[0] for r in reqs]
    assert lines == [b"GET / HTTP/1.1", b"GET /static/css/site.css HTTP/1.1", b"GET /static/js/app.js HTTP/1.1",
                     b"POST /login HTTP/1.1", b"GET /portal/ HTTP/1.1", b"GET /downloads/q4-report.pdf HTTP/1.1"]
    assert all(b"Connection: keep-alive" in r for r in reqs[:-1]) and b"Connection: close" in reqs[-1]
    head, _, body = reqs[3].partition(b"\r\n\r\n")
    assert int(re.search(rb"Content-Length: (\d+)", head).group(1)) == len(body)      # the literal form body
    # Responses: each header's Content-Length is the byte count the server then sends.
    replies = [m for d, m in msgs if d == "reply"]
    i, sizes = 0, []
    while i < len(replies):
        head = replies[i]
        n = int(re.search(rb"Content-Length: (\d+)", head).group(1))
        body = replies[i + 1] if n else b""
        assert len(body) == n
        sizes.append((head.split(b"\r\n")[0], n))
        i += 2 if n else 1
    assert sizes == [(b"HTTP/1.1 200 OK", 12288), (b"HTTP/1.1 200 OK", 6144), (b"HTTP/1.1 200 OK", 24576),
                     (b"HTTP/1.1 302 Found", 0), (b"HTTP/1.1 200 OK", 12288), (b"HTTP/1.1 200 OK", 262144)]
    assert replies[-1].startswith(b"%PDF-1.7")


def test_http_session_and_http_browse_share_port_80_by_their_first_bytes():
    ts = _templates("http-browse", "http-session")
    assert [t["l7_offsets"] for t in ts] == [[5], [5]]                    # "GET /i" vs "GET / "


# --- 7. ldap-search -------------------------------------------------------------------
def test_ldap_is_bind_search_unbind_in_ber_with_matching_message_ids():
    (t,) = _templates("ldap-search")
    msgs = _messages(t)
    assert [d for d, _ in msgs] == ["send", "reply", "send", "reply", "send"]
    ops = []
    for d, m in msgs:
        for tag, body in _ber(m):                                       # a reply may hold several messages
            assert tag == 0x30
            (_, mid), (op, opbody) = _ber(body)
            ops.append((d, int.from_bytes(mid, "big"), op, opbody))
    assert [(d, mid, op) for d, mid, op, _ in ops] == [
        ("send", 1, 0x60), ("reply", 1, 0x61), ("send", 2, 0x63), ("reply", 2, 0x64), ("reply", 2, 0x65), ("send", 3, 0x42)]
    version, dn, (auth_tag, _) = _ber(ops[0][3])
    assert version == (0x02, b"\x03") and dn[1].startswith(b"CN=svc-portal,") and auth_tag == 0x80   # simple bind
    for _, _, op, body in ops:
        if op in (0x61, 0x65):
            assert _ber(body)[0] == (0x0A, b"\x00")                    # success
    base, scope, *_rest = _ber(ops[2][3])
    assert base == (0x04, b"DC=corp,DC=example") and scope == (0x0A, b"\x02")   # wholeSubtree
    assert ops[-1][3] == b""                                            # UnbindRequest is NULL


# --- 8. tls-session (corpus) --------------------------------------------------------------
def _client_hello(payload: bytes) -> tuple[str, set[int]]:
    """(SNI, supported_versions) of a TLS ClientHello record."""
    assert payload[0] == 0x16 and payload[5] == 0x01
    i = 5 + 4 + 2 + 32
    i += 1 + payload[i]                                              # session id
    i += 2 + struct.unpack(">H", payload[i:i + 2])[0]                # cipher suites
    i += 1 + payload[i]                                              # compression methods
    end = i + 2 + struct.unpack(">H", payload[i:i + 2])[0]
    i += 2
    sni, versions = "", set()
    while i < end:
        etype, elen = struct.unpack(">HH", payload[i:i + 4])
        body = payload[i + 4:i + 4 + elen]
        if etype == 0:
            sni = body[5:5 + struct.unpack(">H", body[3:5])[0]].decode()
        elif etype == 0x2B:
            versions = {struct.unpack(">H", body[1 + k:3 + k])[0] for k in range(0, body[0], 2)}
        i += 4 + elen
    return sni, versions


def test_the_tls_corpus_is_one_tls12_and_one_tls13_flow_per_listed_sni():
    from axrange.trafficgen.l7 import pcap_first_client_payload

    app = APPS["tls-session"]
    snis = [ln.split()[0] for ln in (app.path.parent / "snis.txt").read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]
    assert len(snis) >= 4 and all(n.endswith(".example") for n in snis)          # reserved names only
    assert [f.name for f in app.forms] == [f"{n}--{v}" for n in snis for v in ("tls12", "tls13")]
    for f in app.forms:
        raw = f.pcap.read_bytes()
        assert f.pcap.parent.name == "captures" and len(raw) < 64 * 1024
        sni, versions = _client_hello(pcap_first_client_payload(f.pcap))
        assert sni == f.name.split("--")[0]
        assert (0x0304 in versions) == f.name.endswith("tls13")
        if f.name.endswith("tls12"):
            assert b"axrange lab CA" in raw                                     # the certificate is the lab CA's
    ts = _templates("tls-session")
    assert len(ts) == 8 and len({tuple(t["l7_offsets"]) for t in ts}) == 1 and all(t["l7_offsets"] for t in ts)
