#!/usr/bin/env python3
"""Print the `source: forms:` block of dns-lookup/app.yaml: DNS questions and their answers,
wire format, UDP, one form each (FORMS below: name, weight, transaction id, qname, qtype,
answer). Every form has its own transaction id, so the generator's server tells the forms
apart by the first byte of the query (l7_map). Names, ids and answers are fixed bytes:
every flow of a form asks the same question. Re-run after editing; paste the output over
`source:`."""
import ipaddress
import struct

SOA = ("corp.example", "ns1.corp.example", "hostmaster.corp.example", 2026120101, 3600, 900, 604800, 300)
FORMS = [  # name, weight, id, qname, qtype, answer (None: NXDOMAIN)
    ("a-intranet", 3, 0x5A3C, "intranet.corp.example", "A", "203.0.113.10"),
    ("a-mail", 2, 0x6B4D, "mail.corp.example", "A", "203.0.113.25"),
    ("a-files", 2, 0x7C5E, "files.corp.example", "A", "203.0.113.40"),
    ("aaaa-intranet", 1, 0x8D6F, "intranet.corp.example", "AAAA", "2001:db8:113::10"),
    ("ptr-intranet", 1, 0x9E70, "10.113.0.203.in-addr.arpa", "PTR", "intranet.corp.example"),
    ("srv-ldap", 1, 0xAF81, "_ldap._tcp.dc._msdcs.corp.example", "SRV", (0, 100, 389, "dc01.corp.example")),
    ("nx-wpad", 1, 0xB092, "wpad.corp.example", "A", None),
]
TYPES = {"A": 1, "PTR": 12, "SOA": 6, "AAAA": 28, "SRV": 33}
TTL = 300


def name(n):
    return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\x00"


def rdata(qtype, ans):
    if qtype == "A":
        return ipaddress.IPv4Address(ans).packed
    if qtype == "AAAA":
        return ipaddress.IPv6Address(ans).packed
    if qtype == "PTR":
        return name(ans)
    if qtype == "SRV":
        prio, weight, port, target = ans
        return struct.pack(">HHH", prio, weight, port) + name(target)
    raise ValueError(qtype)


def rr(owner, qtype, data, ttl=TTL):
    return owner + struct.pack(">HHIH", TYPES[qtype], 1, ttl, len(data)) + data


out = ["  source:", "    forms:"]
for fname, weight, qid, qname, qtype, ans in FORMS:
    question = name(qname) + struct.pack(">HH", TYPES[qtype], 1)
    query = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + question
    if ans is None:   # NXDOMAIN with the zone's SOA in the authority section
        zone, mname, rname, *nums = SOA
        soa = rr(name(zone), "SOA", name(mname) + name(rname) + struct.pack(">IIIII", *nums), ttl=nums[-1])
        resp = struct.pack(">HHHHHH", qid, 0x8183, 1, 0, 1, 0) + question + soa
    else:
        resp = struct.pack(">HHHHHH", qid, 0x8180, 1, 1, 0, 0) + question + rr(b"\xc0\x0c", qtype, rdata(qtype, ans))
    out += [f"      - name: {fname}", f"        weight: {weight}", "        program:",
            f'          - {{ send: "{query.hex()}" }}', f'          - {{ reply: "{resp.hex()}" }}']
print("\n".join(out))
