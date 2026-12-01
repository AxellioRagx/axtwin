#!/usr/bin/env python3
"""Print the `source.program` steps of ldap-search/app.yaml: an LDAPv3 session in BER over
TCP -- a simple bind as a service account, one subtree search for a user by
sAMAccountName (cn, mail, memberOf, userPrincipalName), one entry and the done message,
then unbind (the client closes). Names, password and answers are fixed bytes: every flow
asks the same question. Re-run after editing; paste the output under `source: program:`."""
BIND_DN, PASSWORD = "CN=svc-portal,OU=Service Accounts,DC=corp,DC=example", "S3rvice!2026"
BASE, ACCOUNT = "DC=corp,DC=example", "j.doe"
ATTRS = ["cn", "mail", "memberOf", "userPrincipalName"]
ENTRY_DN = "CN=John Doe,OU=Staff,DC=corp,DC=example"
ENTRY = [("cn", ["John Doe"]), ("mail", ["j.doe@corp.example"]),
         ("memberOf", ["CN=Portal Users,OU=Groups,DC=corp,DC=example", "CN=VPN Users,OU=Groups,DC=corp,DC=example"]),
         ("userPrincipalName", ["j.doe@corp.example"])]


def tlv(tag, body):
    n = len(body)
    ln = bytes([n]) if n < 0x80 else (b"\x81" + bytes([n]) if n < 0x100 else b"\x82" + n.to_bytes(2, "big"))
    return bytes([tag]) + ln + body


def integer(v, tag=0x02):
    return tlv(tag, v.to_bytes((v.bit_length() + 8) // 8 or 1, "big", signed=True))


def octets(s, tag=0x04):
    return tlv(tag, s.encode())


def msg(mid, op):
    return tlv(0x30, integer(mid) + op)


def result(tag, code=0):
    return tlv(tag, integer(code, 0x0A) + octets("") + octets(""))   # resultCode, matchedDN, diagnosticMessage


bind = msg(1, tlv(0x60, integer(3) + octets(BIND_DN) + octets(PASSWORD, 0x80)))      # simple [0]
bind_ok = msg(1, result(0x61))
flt = tlv(0xA0, tlv(0xA3, octets("objectClass") + octets("user"))                     # and [0] of equalityMatch [3]
          + tlv(0xA3, octets("sAMAccountName") + octets(ACCOUNT)))
search = msg(2, tlv(0x63, octets(BASE) + integer(2, 0x0A) + integer(0, 0x0A) + integer(0) + integer(30)
                    + tlv(0x01, b"\x00") + flt + tlv(0x30, b"".join(octets(a) for a in ATTRS))))
entry = msg(2, tlv(0x64, octets(ENTRY_DN) + tlv(0x30, b"".join(
    tlv(0x30, octets(k) + tlv(0x31, b"".join(octets(v) for v in vals))) for k, vals in ENTRY))))
done = msg(2, result(0x65))
unbind = msg(3, tlv(0x42, b""))
for k, v in (("send", bind), ("reply", bind_ok), ("send", search), ("reply", entry + done), ("send", unbind)):
    print(f'      - {{ {k}: "{v.hex()}" }}')
