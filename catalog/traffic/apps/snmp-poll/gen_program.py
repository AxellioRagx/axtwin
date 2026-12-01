#!/usr/bin/env python3
"""Print the `source.program` steps of snmp-poll/app.yaml: one SNMPv2c GetRequest for
sysDescr.0 (1.3.6.1.2.1.1.1.0) with community COMMUNITY, and the agent's GetResponse
carrying SYSDESCR. BER, UDP. The request id, community and answer are fixed bytes:
every flow asks the same question. Re-run after editing; paste the output under
`source: program:`."""
COMMUNITY, SYSDESCR, REQID = "corp-ro", "Linux sw-access-01 6.1.0-28-amd64 #1 SMP PREEMPT_DYNAMIC Debian 6.1.119-1 x86_64", 0x1A2B3C4D


def tlv(tag, body):
    n = len(body)
    ln = bytes([n]) if n < 0x80 else (b"\x81" + bytes([n]) if n < 0x100 else b"\x82" + n.to_bytes(2, "big"))
    return bytes([tag]) + ln + body


def integer(v):
    b = v.to_bytes((v.bit_length() + 8) // 8 or 1, "big", signed=True)
    return tlv(0x02, b)


def oid(dotted):
    parts = [int(x) for x in dotted.split(".")]
    out = bytes([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        enc = [p & 0x7F]
        p >>= 7
        while p:
            enc.insert(0, 0x80 | (p & 0x7F))
            p >>= 7
        out += bytes(enc)
    return tlv(0x06, out)


def message(pdu_tag, value):
    varbind = tlv(0x30, oid("1.3.6.1.2.1.1.1.0") + value)
    pdu = tlv(pdu_tag, integer(REQID) + integer(0) + integer(0) + tlv(0x30, varbind))
    return tlv(0x30, integer(1) + tlv(0x04, COMMUNITY.encode()) + pdu)   # version 1 = v2c


get = message(0xA0, tlv(0x05, b""))                       # GetRequest, value NULL
resp = message(0xA2, tlv(0x04, SYSDESCR.encode()))        # GetResponse, OCTET STRING
print(f'      - {{ send: "{get.hex()}" }}\n      - {{ reply: "{resp.hex()}" }}')
