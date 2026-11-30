"""Cast personas on real protocol clients (report "Twin Traffic Generation", 2026-11-29).

Shapes are new-corp's: a Windows DC that promotes `corp.axr.lab`, Windows workstations that join
it and dial the DC's Kerberos, LDAP, endpoint mapper and dynamic RPC ports, Linux hosts whose
emits mix real protocols with a raw high port.
"""
import pytest

from aximprint.synth.personas import (
    below_persona_floor, client_packages, command_knobs, domain_context, drive_for,
    engine_emits, engine_persona, is_directory_dial, windows_computer_name,
)

TWIN = {"twin_config": {
    "nodes": [
        {"name": "domain-controller-10-80-16-core", "role": "domain-controller",
         "image": "windows-server-2022@v1", "install": [{"role": "adds"}],
         "provides": [{"domain": "corp.axr.lab"}]},
        {"name": "corp-workstation-10-80-48-core", "role": "corp-workstation-10-80-48",
         "image": "win11-finance@v4", "joins": "corp.axr.lab"},
        {"name": "kiosk", "role": "kiosk", "image": "win11-finance@v4"},
    ],
    "identity": {"domain": "corp.axr.lab", "users": [
        {"id": "svc-sql", "groups": ["Domain Users"], "spn": "MSSQLSvc/x:1433"},
        {"id": "alice", "groups": ["Domain Users"], "ou": "Finance"},
        {"id": "bob-admin", "groups": ["Domain Admins"], "ou": "IT"},
    ]},
}}
DOMAIN = domain_context(TWIN)


def _e(proto, port, transport, peer):
    return {"proto": proto, "ports": [port], "transport": transport, "peer_role": peer,
            "direction": "EW", "optional": True, "cadence": "cyclic:600s", "volume": "low"}


def test_long_windows_names_stay_distinct_and_short_ones_are_unchanged():
    names = [windows_computer_name(f"corp-workstation-10-80-{n}-core") for n in (16, 48, 64)]
    assert len(set(names)) == 3 and all(len(n) <= 15 for n in names)
    assert names[0].startswith("corp-works-")
    assert windows_computer_name("member01") == "member01"
    assert windows_computer_name("db_srv.corp.lab") == "db-srv"


def test_the_computer_name_rule_agrees_with_axranges():
    render = pytest.importorskip("axrange.config_exec.render")
    for n in ("member01", "db_srv.corp.lab", "corp-workstation-10-80-48-core",
              "domain-controller-10-80-16-core", "a_very_long_hostname_indeed"):
        assert windows_computer_name(n) == render.windows_computer_name(n), n


def test_the_domain_context_names_the_dc_by_its_computer_name_and_a_plain_user():
    assert DOMAIN["realm"] == "corp.axr.lab"
    assert DOMAIN["dc_fqdn"] == (windows_computer_name("domain-controller-10-80-16-core")
                                 + ".corp.axr.lab").lower()
    assert DOMAIN["joined"] == {"corp-workstation-10-80-48"}
    assert DOMAIN["user"] == "alice"                      # not the SPN or admin account
    assert DOMAIN["bind_dn"] == "cn=alice,ou=Finance,dc=corp,dc=axr,dc=lab"
    assert domain_context({"twin_config": {"nodes": [TWIN["twin_config"]["nodes"][2]]}}) is None


def test_windows_runs_real_clients_only_on_a_domain_joined_node():
    emits = [_e("kerberos", 88, "tcp", "domain-controller")]
    assert drive_for("windows", emits, "corp-workstation-10-80-48", DOMAIN) == "command"
    assert drive_for("windows", emits, "corp-workstation-10-80-48-heavy", DOMAIN) == "command"
    assert drive_for("windows", emits, "kiosk", DOMAIN) == "scripted"
    assert drive_for("windows", emits, "corp-workstation-10-80-48", None) == "scripted"
    chatter = emits + [_e("ssdp", 1900, "udp", "multicast")]
    assert drive_for("linux", chatter) == "scripted"
    assert drive_for("linux", [_e("nbns", 137, "udp", "x")]) == "command"


def test_a_workstations_dc_dials_become_the_windows_rows_and_the_rest_ride_raw():
    emits = engine_emits("windows", [
        _e("kerberos", 88, "tcp", "domain-controller"),
        _e("ldap", 389, "tcp", "domain-controller"),
        _e("tcp", 135, "tcp", "domain-controller"),
        _e("tcp", 49669, "tcp", "domain-controller"),      # DCOM's second leg: same rpc row
        _e("dns", 53, "udp", "domain-controller"),
        _e("ntp", 123, "udp", "domain-controller"),
        _e("https", 443, "tcp", "internet-sink-4"),        # no name to give it: raw
        _e("tcp", 7680, "tcp", "corp-workstation-10-80-16"),
        _e("smb", 445, "tcp", "file-server"),              # the Windows smb row is the DC's
    ], DOMAIN)
    got = [(e["proto"], e["ports"], e.get("transport")) for e in emits]
    assert got == [("kerberos", [88], "tcp"), ("ldap", [389], "tcp"), ("rpc", [135], "tcp"),
                   ("dns", [53], "udp"), ("ntp", [123], "udp"), ("tcp", [443], "tcp"),
                   ("tcp", [7680], "tcp"), ("tcp", [445], "tcp")]


def test_linux_keeps_its_real_clients_beside_a_raw_port_and_no_kdc_means_no_kerberos():
    emits = engine_emits("linux", [
        _e("dns", 53, "udp", "dns-resolver"),
        _e("kerberos", 88, "tcp", "domain-controller"),
        _e("kerberos", 88, "tcp", "file-server"),
        _e("syslog", 514, "udp", "log-collector"),
        _e("tcp", 9997, "tcp", "web-tier"),
    ], DOMAIN)
    got = [(e["proto"], e.get("transport")) for e in emits]
    assert got == [("dns", "udp"), ("kerberos", None), ("tcp", "tcp"), ("udp", "udp"),
                   ("tcp", "tcp")]


def test_a_linux_client_of_the_dc_authenticates_as_the_twins_user():
    emits = [_e("smb", 445, "tcp", "domain-controller"), _e("kerberos", 88, "tcp",
                                                              "domain-controller")]
    k = command_knobs(emits, DOMAIN)
    assert k["auth_credential"] == "default" and k["auth_user"] == "alice"
    assert k["auth_realm"] == "CORP.AXR.LAB" and k["auth_domain"] == "corp"
    assert k["smb_share"] == "SYSVOL" and k["smb_file"] == "axr-probe.bin"
    assert k["kerberos_spn"] == f"host/{DOMAIN['dc_fqdn']}"
    assert not any("password" in key for key in k)       # a reference, never a secret
    plain = command_knobs([_e("smb", 445, "tcp", "file-server")], DOMAIN)
    assert plain["auth_credential"] == "none" and plain["smb_share"] == "share"
    assert command_knobs([_e("snmp", 161, "udp", "x")])["snmp_community_source"] == "public"


def test_a_windows_persona_names_the_dc_and_installs_no_debian_packages():
    doc = engine_persona({"persona": {
        "id": "cast-corp-workstation-10-80-48", "os_family": "windows", "drive": "scripted",
        "emits": [_e("kerberos", 88, "tcp", "domain-controller")], "requires": [],
        "knobs": {"intensity": 1.0, "schedule": "24x7", "seed_jitter": True}}},
        "corp-workstation-10-80-48", DOMAIN)
    p = doc["persona"]
    assert p["drive"] == "command"
    assert p["knobs"]["dc_name"] == DOMAIN["dc_fqdn"] and p["knobs"]["ad_domain"] == "corp.axr.lab"
    assert p["knobs"]["intensity"] == 1.0
    assert client_packages(doc) == ()


def test_directory_dials_to_the_dc_survive_the_persona_floor():
    """new-corp: workstation Kerberos/LDAP to the DC at ~5/hour fell under the floor, the twin
    sent no 88/tcp and the DC was rediscovered as a file server."""
    rate = 5 / 3600
    assert below_persona_floor(rate)
    assert is_directory_dial("domain-controller", 88, "tcp", DOMAIN)
    assert is_directory_dial("domain-controller", 49669, "tcp", DOMAIN)
    assert is_directory_dial("domain-controller", 123, "udp", DOMAIN)
    assert not is_directory_dial("domain-controller", 443, "tcp", DOMAIN)
    assert not is_directory_dial("file-server", 445, "tcp", DOMAIN)
    assert not is_directory_dial("domain-controller", 88, "tcp", None)


def test_resolver_to_resolver_dns_survives_the_floor():
    from aximprint.synth.personas import is_resolver_chain

    assert is_resolver_chain("dns-resolver-10-20-192", "dns-resolver-10-16", 53)
    assert is_resolver_chain("dns-resolver-10-20-192-light", "dns-resolver-10-16", 53)
    assert not is_resolver_chain("dns-resolver-10-20-192", "dns-resolver-10-20-192", 53)
    assert not is_resolver_chain("corp-workstation", "dns-resolver-10-16", 53)
    assert not is_resolver_chain("dns-resolver-10-20-192", "web-tier", 53)


def test_a_windows_command_persona_carries_no_ping():
    assert engine_emits("windows", [{"proto": "icmp", "peer_role": "domain-controller"}],
                        DOMAIN) == []
