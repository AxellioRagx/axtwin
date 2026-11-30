"""`cli._write_serve_scripts` — where the two populations meet, and must not blur.

The observed hosts' declared set comes from the listen census and cannot be widened here; the
internet sink's is built here because nothing ever observed a synthetic node. Everything in this
file is about keeping those two rules apart, because merging them is exactly how the echo
responder ended up binding what personas *dialled* rather than what hosts *answered*
(`axrange/docs/WORK_ORDER_protocol_faithful_services.md` §2, §7.4).
"""
from aximprint import cli
from aximprint.synth.services import COMPILER_SINK_PORTS


def _out(nodes, segments=(("s1", "10.0.0.0/24"),)):
    return {"twin_config": {"twin_config": {
                "nodes": list(nodes),
                "segments": [{"name": n, "cidr": c} for n, c in segments]}},
            "provenance": {"fields": {}}, "caveats": []}


def _persona(peer_role, ports, transport="tcp"):
    return {"persona": {"emits": [
        {"peer_role": peer_role, "transport": transport, "ports": list(ports)}]}}


_EMPTY_PIT = {"ir_entity": [], "ir_identity": []}


def _nodes(out):
    return {n["name"]: n for n in out["twin_config"]["twin_config"]["nodes"]}


def test_an_observed_host_gets_a_script_and_the_pkg_actions_its_recipes_need(tmp_path):
    out = _out([{"name": "web-a", "role": "web-tier", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 443, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    node = _nodes(out)["web-a"]
    assert node["install"] == [{"pkg": "nginx"}, {"pkg": "openssl"},
                               {"script": "scripts/serve-web-a.sh"}]
    assert (tmp_path / "scripts" / "serve-web-a.sh").is_file()


def test_a_persona_dial_can_never_widen_an_OBSERVED_hosts_declared_set(tmp_path):
    """The defect this whole build removes, asserted directly: personas dial 443 at a host
    observed answering only on 80, and the host still serves only 80."""
    out = _out([{"name": "web-a", "role": "web-tier", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 80, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path,
                             {"p": _persona("web-tier", [80, 443])})
    assert _nodes(out)["web-a"]["listen"] == [{"port": 80, "proto": "tcp"}]
    script = (tmp_path / "scripts" / "serve-web-a.sh").read_text()
    assert "listen 80 default_server;" in script
    assert "443 ssl" not in script


def test_an_unanswered_dial_is_REPORTED_rather_than_silently_served(tmp_path):
    """§2's cross-check. A fabricated listener in the artifact being measured is worse than a
    known gap in it."""
    out = _out([{"name": "web-a", "role": "web-tier", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 80, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path,
                             {"p": _persona("web-tier", [80, 443])})
    hits = [c for c in out["caveats"] if "personas dial" in c and "web-tier" in c]
    assert len(hits) == 1 and "443/tcp" in hits[0]


def test_a_fully_answered_dial_set_produces_no_cross_check_noise(tmp_path):
    out = _out([{"name": "web-a", "role": "web-tier", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 80, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {"p": _persona("web-tier", [80])})
    assert not [c for c in out["caveats"] if "personas dial" in c]


def test_the_sink_takes_its_set_from_the_dial_set_plus_its_real_services(tmp_path):
    """§7.4. The sink is the ONE population whose declared set is a compiler choice, because
    nothing observed it — and the choice is derived from what it stands in for.

    This fixture's PIT carries no external entities at all, so `sink_real_services` takes its
    documented FALLBACK (`COMPILER_SINK_PORTS`); the derivation itself is exercised in
    `tests/test_synth_services.py`. What is under test here is the WIRING — that the sink's set
    is the union, that it is published as `compiler`, and that a port with no recipe still falls
    to the echo."""
    out = _out([{"name": "internet-sink-1", "role": "internet-sink-1",
                 "image": "debian-12-cloud@v1", "net": "s1"}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path,
                             {"p": _persona("internet-sink-1", [8883])})
    listen = {(e["port"], e["proto"]) for e in _nodes(out)["internet-sink-1"]["listen"]}
    assert listen == {(8883, "tcp")} | set(COMPILER_SINK_PORTS)
    row = out["provenance"]["fields"]["twin_config.nodes[0].listen"]
    assert row["evidence_class"] == "compiler"
    script = (tmp_path / "scripts" / "serve-internet-sink-1.sh").read_text()
    # The two real services, and the echo for the one this project has no server for.
    assert "--- nginx" in script and "--- chrony" in script
    assert "responder.py 8883/tcp" in script


def test_the_sink_never_overrides_a_set_something_already_declared(tmp_path):
    out = _out([{"name": "internet-sink-1", "role": "internet-sink-1",
                 "image": "debian-12-cloud@v1", "net": "s1",
                 "listen": [{"port": 80, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path,
                             {"p": _persona("internet-sink-1", [8883])})
    assert _nodes(out)["internet-sink-1"]["listen"] == [{"port": 80, "proto": "tcp"}]


def test_the_echo_ports_are_published_as_a_compiler_choice(tmp_path):
    """D8(a): the echo is kept, and it is REPORTED as a compiler choice rather than passing for
    an observation."""
    out = _out([{"name": "h", "role": "log-shipper", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 57086, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    row = out["provenance"]["fields"]["twin_config.nodes[0].install.echo"]
    assert row["evidence_class"] == "compiler" and row["ports"] == ["57086/tcp"]


def test_a_windows_host_gets_a_powershell_serve_script(tmp_path):
    """Report "Twin Traffic Generation" gap 2: new-corp's workstations were dialled on 3389/7680
    and answered nothing. A Windows node now gets `serve-<node>.ps1`: RDP on, the native firewall
    group for SMB, and an echo responder on a port no Windows service answers -- and it fails
    loud unless each one it owns is listening."""
    out = _out([{"name": "ws", "role": "corp-workstation", "image": "win11-finance@v4",
                 "net": "s1", "listen": [{"port": 3389, "proto": "tcp"},
                                         {"port": 445, "proto": "tcp"},
                                         {"port": 7680, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    assert _nodes(out)["ws"]["install"] == [{"script": "scripts/serve-ws.ps1"}]
    ps = (tmp_path / "scripts" / "serve-ws.ps1").read_text()
    assert "fDenyTSConnections" in ps and "UserAuthentication" in ps
    assert "@FirewallAPI.dll,-28502" in ps                   # SMB: native, firewall only
    assert "-LocalPort 7680" in ps and "-Spec 7680/tcp" in ps
    assert "LocalPort 445 " not in ps                        # never an echo on a native port
    assert "throw ('axr-serve: not listening" in ps
    assert "<<" not in ps and "#!/" not in ps                # nothing POSIX
    assert ps.isascii()


def test_a_dc_serve_script_leaves_the_adds_ports_to_the_promotion_and_seeds_sysvol(tmp_path):
    out = _out([{"name": "axdc01", "role": "domain-controller",
                 "image": "windows-server-2022@v1", "net": "s1",
                 "install": [{"role": "adds"}],
                 "listen": [{"port": 88, "proto": "tcp"}, {"port": 445, "proto": "tcp"},
                            {"port": 49667, "proto": "tcp"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    assert _nodes(out)["axdc01"]["install"] == [{"role": "adds"},
                                                {"script": "scripts/serve-axdc01.ps1"}]
    ps = (tmp_path / "scripts" / "serve-axdc01.ps1").read_text()
    assert "SYSVOL" in ps and "axr-probe.bin" in ps
    assert "LocalPort 88 " not in ps and "-28502" not in ps
    # a dynamic RPC port belongs to lsass, never to an echo
    assert "-LocalPort 49667" not in ps and "-Spec" not in ps


def test_a_re_cast_replaces_the_install_actions_rather_than_stacking_them(tmp_path):
    """An installed folder carrying both spellings must never install both. The old
    `responder-*.sh` action is filtered alongside the new one."""
    out = _out([{"name": "web-a", "role": "web-tier", "image": "debian-12-cloud@v1",
                 "net": "s1", "listen": [{"port": 443, "proto": "tcp"}],
                 "install": [{"pkg": "nginx"},
                             {"script": "scripts/responder-web-tier.sh"},
                             {"script": "scripts/serve-web-a.sh"}]}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    install = _nodes(out)["web-a"]["install"]
    assert [a for a in install if a.get("script")] == [{"script": "scripts/serve-web-a.sh"}]
    assert install.count({"pkg": "nginx"}) == 1, "an existing pkg action must not be duplicated"


def test_a_host_declaring_nothing_gets_no_script_at_all(tmp_path):
    out = _out([{"name": "quiet", "role": "generic-endpoint", "image": "debian-12-cloud@v1",
                 "net": "s1"}])
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    assert not (tmp_path / "scripts").exists()
    assert "install" not in _nodes(out)["quiet"]


def test_a_dhcp_scope_that_cannot_be_derived_is_reported_and_falls_to_the_echo(tmp_path):
    out = _out([{"name": "h", "role": "dns-resolver", "image": "debian-12-cloud@v1",
                 "net": "tiny", "listen": [{"port": 67, "proto": "udp"}]}],
               segments=(("tiny", "10.0.0.0/30"),))
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    assert any("no DHCP server" in c for c in out["caveats"])
    assert "responder.py 67/udp" in (tmp_path / "scripts" / "serve-h.sh").read_text()


# -- a role with no synthesized persona loses its assignment, and says so -----------------


def _profile(*assignments):
    return {"target": "pit-x", "assignments": list(assignments)}


def test_a_role_with_no_synthesized_persona_is_dropped_not_left_naming_the_catalog():
    """CorpAPCN 2026-10-28 (one hour, `disc-7b100b4e`): the collector at 10.20.194.240 was
    observed speaking NTP and nothing else, so `synthesize_personas` emitted nothing for its
    role and the profile went to the installer still naming the CATALOG `monitoring-collector`
    -- which the installer refused as a persona with no file, after the whole ingest had run.
    The cast must settle this itself: the role is in the twin and silent, and the caveat says
    why and what the remedy is."""
    prof = _profile({"role": "monitoring-collector", "persona": "monitoring-collector",
                     "seed": 1},
                    {"role": "web-tier", "persona": "cast-web-tier", "seed": 2},
                    {"node": "web-10-0-0", "persona": "cast-web-tier-local",
                     "schedule": "24x7"})
    caveats = []
    dropped = cli._drop_unsynthesized_roles(
        prof, {"cast-web-tier": {}, "cast-web-tier-local": {}}, caveats)
    assert dropped == ["monitoring-collector"]
    assert [a.get("role") or a.get("node") for a in prof["assignments"]] == \
        ["web-tier", "web-10-0-0"], "every other assignment is untouched, in order"
    assert len(caveats) == 1
    assert "['monitoring-collector']" in caveats[0] and "capture longer" in caveats[0]
    assert "catalog persona (['monitoring-collector'])" in caveats[0]


def test_a_profile_whose_every_persona_was_synthesized_is_left_alone():
    prof = _profile({"role": "web-tier", "persona": "cast-web-tier", "seed": 2})
    caveats = []
    assert cli._drop_unsynthesized_roles(prof, {"cast-web-tier": {}}, caveats) == []
    assert prof["assignments"] == [{"role": "web-tier", "persona": "cast-web-tier", "seed": 2}]
    assert caveats == []


def test_idle_nodes_are_quieted_but_never_a_persona_host_or_an_ntp_server(tmp_path):
    """Report "Twin Traffic Generation" gap 7: unroled VMs sent NTP, Windows VMs sent SSDP."""
    nodes = [{"name": "idle", "role": "unroled-endpoint-10-1", "image": "ubuntu-server-22@v5"},
             {"name": "busy", "role": "web-tier", "image": "ubuntu-server-22@v5"},
             {"name": "ntp", "role": "time-server", "image": "ubuntu-server-22@v5",
              "listen": [{"port": 123, "proto": "udp"}]},
             {"name": "ws", "role": "corp-workstation", "image": "win11-finance@v4"}]
    caveats = []
    cli._quiet_idle_nodes(nodes, [{"role": "web-tier", "persona": "cast-web-tier"},
                                  {"role": "corp-workstation", "persona": "cast-ws"}],
                          tmp_path, caveats)
    by = {n["name"]: n.get("install") for n in nodes}
    assert by["idle"] == [{"script": "scripts/quiet-os.sh"}]
    assert by["ws"] == [{"script": "scripts/quiet-os.ps1"}]
    assert by["busy"] is None and by["ntp"] is None
    assert "systemd-timesyncd" in (tmp_path / "scripts/quiet-os.sh").read_text()
    assert "mask chrony" not in (tmp_path / "scripts/quiet-os.sh").read_text()
    assert "SSDPSRV" in (tmp_path / "scripts/quiet-os.ps1").read_text()


def test_a_quieted_node_that_also_serves_keeps_one_script_action(tmp_path):
    """new-corp-v3 redeploy, 2026-11-30: `dns-resolver-10-16-core` carried quiet-os.sh AND its
    serve script, and the planner refused the deploy ("the config slice supports one script:
    per app"). The quiet commands are folded into the serve script instead."""
    nodes = [{"name": "dns", "role": "dns-resolver", "image": "ubuntu-server-22@v5", "net": "s1",
              "listen": [{"port": 53, "proto": "udp"}]},
             {"name": "ws", "role": "corp-workstation", "image": "win11-finance@v4", "net": "s1",
              "listen": [{"port": 3389, "proto": "tcp"}]},
             {"name": "idle", "role": "unroled-endpoint", "image": "ubuntu-server-22@v5"}]
    cli._quiet_idle_nodes(nodes, [], tmp_path, [])
    out = _out(nodes)
    cli._write_serve_scripts(out, _EMPTY_PIT, tmp_path, {})
    for name, node in _nodes(out).items():
        scripts = [a["script"] for a in node.get("install") or [] if "script" in a]
        assert len(scripts) == 1, (name, scripts)
    assert _nodes(out)["idle"]["install"] == [{"script": "scripts/quiet-os.sh"}]
    sh = (tmp_path / "scripts/serve-dns.sh").read_text()
    assert "mask systemd-timesyncd" in sh and sh.index("set -eu") < sh.index("timesyncd")
    assert sh.count("set -eu") == 1
    ps = (tmp_path / "scripts/serve-ws.ps1").read_text()
    assert "SSDPSRV" in ps and ps.count("$ErrorActionPreference") == 1
    assert "\n" not in ps.replace("\r\n", "") or "\r\n" not in ps   # one line-ending style
