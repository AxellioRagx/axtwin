"""Locality evidence from application-layer content (2026-11-25).

**Why a second locality channel.** `segments.locality` reads the sensor's own inside/outside flag,
and failing that the address SHAPE (RFC1918 => inside). axquery sends no flag, so every axquery
capture is classified by shape alone, which is wrong both ways: a site's remote or lab subnets
are private but not part of it, and a twin's emulated internet (the cast's sink) is private too.
The path does not settle it either -- from a tap behind a distribution router the server farm and
the internet arrive through the same gateway MAC, so the egress may never be visible.

What the endpoints SAY is vantage-independent: a Kerberos realm, an LDAP base DN, a DHCP domain
or relay, the SNI and issuer of a certificate, an authoritative DNS answer. This module turns one
flow's decoded content (`FlowEvent.hints`) into per-address hint rows; `ir/locality.py` weighs
them, with the DNS name bindings and the on-link evidence, into a verdict per address.

Pure: rows in, rows out, no I/O. The per-window accumulation lives in `windows.py`, persisted as
the belief store's `locality_hints` table.
"""
from __future__ import annotations

import ipaddress
from typing import Iterator

#: The closed vocabulary of `FlowEvent.hints` keys a plugin may fill (absent = not said).
HINT_FIELDS = (
    "sni", "http_host", "cert_issuer", "cert_subject", "self_signed",
    "realm", "ad_domain", "ldap_base_dn",
    "dhcp_domain", "dhcp_router", "dhcp_dns", "dhcp_relay",
    "dns_query", "dns_aa",
)

#: L7 labels (axquery `flow.proto`, Zeek `service`) of protocols that do not cross the internet in
#: practice: directory, authentication and file-sharing traffic of a Windows estate, and NetBIOS.
#: A flow carrying one puts BOTH endpoints inside. Lower-case, compared after lower-casing.
INTERNAL_ONLY_SERVICES = frozenset({
    "krb", "krb_tcp", "kerberos", "ldap", "cldap", "ldap_udp", "smb", "smb2", "cifs",
    "netbios", "netbios-ns", "netbios-dgm", "netbios-ssn", "nbns", "nbss", "nbdgm",
    "dce_rpc", "dcerpc", "msrpc", "rpc", "ntlm", "gssapi",
})

#: Hint names a row may carry (`locality_hints.hint`). `ir/locality.py` owns their weights.
HINTS = (
    "internal-protocol",   # endpoint of an INTERNAL_ONLY_SERVICES flow
    "site-domain",         # responder spoke for the site's directory domain (detail = domain)
    "name",                # a name this address SERVES (detail = name): SNI, HTTP Host, cert CN
    "cert-issuer",         # issuer CN of the certificate the responder presented (detail)
    "self-signed",         # the responder's certificate was self-signed
    "dns-authoritative",   # responder answered authoritatively for (detail = query name)
    "dhcp-router",         # a DHCP server named this address a client's default gateway
    "dhcp-resolver",       # ... a client's DNS server
    "dhcp-relay",          # ... relayed a lease for a client (giaddr): a ROUTED internal subnet
)


def _addr(value: str) -> str:
    """The value as a canonical IP string, or `''` when it is not one."""
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return ""


def host_name(value: str) -> str:
    """A server name as compared: lower-case, no trailing dot, no `:port`, `''` for an IP
    literal or anything without a letter in it (a name nobody resolves says nothing)."""
    v = str(value or "").strip().lower().rstrip(".")
    if v.startswith("[") and "]" in v:          # [v6]:port
        return ""
    if v.count(":") == 1:
        v = v.split(":", 1)[0]
    if not v or _addr(v) or not any(c.isalpha() for c in v):
        return ""
    return v


def domain_from_base_dn(dn: str) -> str:
    """`CN=x,OU=y,DC=Axellio,DC=dom` -> `axellio.dom`; `''` when the DN carries no DC parts."""
    parts = [p.split("=", 1)[1].strip() for p in str(dn or "").split(",")
             if p.strip().lower().startswith("dc=") and "=" in p]
    return ".".join(parts).lower()


def flow_hints(ev) -> Iterator[tuple[str, str, str]]:
    """`(address, hint, detail)` rows for one `FlowEvent`. The responder (`dst_ip`) is the side
    that serves a name or presents a certificate; DHCP options name third addresses."""
    src, dst = ev.src_ip, ev.dst_ip
    if (ev.service or "").lower() in INTERNAL_ONLY_SERVICES:
        yield src, "internal-protocol", ""
        yield dst, "internal-protocol", ""
    h = ev.hints or {}
    if not h:
        return
    for key in ("realm", "ad_domain", "dhcp_domain"):
        d = host_name(h.get(key, ""))
        if d:
            yield dst, "site-domain", d
    d = domain_from_base_dn(h.get("ldap_base_dn", ""))
    if d:
        yield dst, "site-domain", d
    for key in ("sni", "http_host", "cert_subject"):
        n = host_name(h.get(key, ""))
        if n and not n.startswith("*."):
            yield dst, "name", n
        elif n:
            yield dst, "name", n[2:]            # a wildcard names its zone
    issuer = str(h.get("cert_issuer") or "").strip()
    if issuer:
        yield dst, "cert-issuer", issuer
    if h.get("self_signed") in (True, 1, "1", "true", "True"):
        yield dst, "self-signed", ""
    if h.get("dns_aa") in (True, 1, "1", "true", "True"):
        q = host_name(h.get("dns_query", ""))
        if q:
            yield dst, "dns-authoritative", q
    for key, hint in (("dhcp_router", "dhcp-router"), ("dhcp_dns", "dhcp-resolver"),
                      ("dhcp_relay", "dhcp-relay")):
        for raw in str(h.get(key) or "").replace(";", ",").split(","):
            a = _addr(raw)
            if a and a not in ("0.0.0.0", "::"):
                yield a, hint, ""
