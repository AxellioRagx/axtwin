"""`axrange contain status` (D12 Phase 1): pure gather/evaluate with a mocked
remote-command runner. Never touches a real host."""
from __future__ import annotations

import argparse
import json
import subprocess

from axrange.cli.main import cmd_contain_status
from axrange.o2control import contain_status as cs


def test_combined_cmd_runs_in_a_real_shell_and_all_sections_split():
    """Regression: COMBINED_CMD must emit EVERY delimiter when run by a real
    shell. Units end in `true`, so joining with a space makes the next unit's
    `echo` an argument to `true` and swallows all later delimiters, collapsing
    every section into the first. Run it through /bin/sh (nft/iptables absent on
    the test host is fine -- each sub-command ends `; true`/`2>/dev/null`) and
    assert split_sections recovers all six section names."""
    out = subprocess.run(["/bin/sh", "-c", cs.COMBINED_CMD],
                         capture_output=True, text=True).stdout
    sec = cs.split_sections(out)
    assert set(sec) == {n for n, _ in cs._SECTIONS}
    # And the swallow pattern must never appear in the composed command.
    assert "true echo" not in cs.COMBINED_CMD


def _drop_rule(chain, pk, by, meta="iifname"):
    return {"rule": {"family": "inet", "table": "axr_contain", "chain": chain,
                     "expr": [{"match": {"op": "==", "left": {"meta": {"key": meta}},
                                         "right": {"set": ["tev*"]}}},
                              {"counter": {"packets": pk, "bytes": by}},
                              {"drop": None}]}}


def nft_json(in_rules=((3, 300), (4, 400)), fwd_rules=((1, 100), (2, 200), (0, 0), (5, 50)),
             fwd_metas=None):
    items = [{"metainfo": {}}, {"table": {"name": "axr_contain"}},
             {"chain": {"name": "input"}}, {"chain": {"name": "forward"}},
             # an accept rule with a counter must NOT be summed
             {"rule": {"chain": "input", "expr": [{"counter": {"packets": 99, "bytes": 99}},
                                                   {"accept": None}]}}]
    items += [_drop_rule("input", *r, meta="iifname") for r in in_rules]
    # Forward guard needs BOTH an iifname and an oifname drop; alternate by default.
    metas = fwd_metas or ["iifname" if i % 2 == 0 else "oifname" for i in range(len(fwd_rules))]
    items += [_drop_rule("forward", *r, meta=m) for r, m in zip(fwd_rules, metas)]
    return json.dumps({"nftables": items})


NFT_TEXT = """table inet axr_contain {
  chain input {
    iifname "tem*" udp sport 68 counter packets 7 bytes 7 accept
    iifname { "tev*" } limit rate 6/minute log prefix "x" counter packets 3 bytes 300 drop
    iifname { "tev*" } counter packets 4 bytes 400 drop
  }
  chain forward {
    iifname { "tev*" } counter packets 1 bytes 10 drop
    oifname { "tev*" } counter packets 2 bytes 20 drop
  }
}
"""

CLEAN_VMS = """VMID=100
name: te-r1
net0: virtio=AA:BB,bridge=tebr_ab12,firewall=0
VMID=101
name: corp-dc
net0: virtio=AA:CC,bridge=vmbr0
"""
CLEAN_SYSCTL = "tebr_ab12 0 1\nvmbr0 1 0\nlo - -\n"


SUBNETS_CFG = """subnet: o2zbe2d1-10.255.251.0-24
\tvnet o2v7dc98
\tgateway 10.255.251.1

subnet: corpz-192.168.50.0-24
\tvnet vmbr0lan
\tgateway 192.168.50.1
"""


def make_run(*, nft=None, text="", vms=CLEAN_VMS, sysctl=CLEAN_SYSCTL, snat="",
             subnets=SUBNETS_CFG, calls=None):
    nft = nft_json() if nft is None else nft
    blob = "".join(f"===AXR:{n}===\n{b}\n" for n, b in (
        ("nft_json", nft), ("nft_text", text), ("vmconf", vms),
        ("sysctl", sysctl), ("nat", snat), ("subnets", subnets)))

    def run(cmd):
        assert cmd == cs.COMBINED_CMD, f"unexpected command {cmd!r}"
        if calls is not None:
            calls.append(cmd)
        return blob
    return run


def test_json_counters_summed_per_chain_drop_rules_only():
    st = cs.gather_status(make_run())
    assert st.drops["input"] == {"packets": 7, "bytes": 700}
    assert st.drops["forward"] == {"packets": 8, "bytes": 350}
    assert st.ok and not st.violations


def test_text_fallback_when_json_empty():
    st = cs.gather_status(make_run(nft="", text=NFT_TEXT))
    assert st.table_present
    assert st.drops["input"] == {"packets": 7, "bytes": 700}
    assert st.drops["forward"] == {"packets": 3, "bytes": 30}


def test_table_absent_is_not_ok():
    st = cs.gather_status(make_run(nft="", text=""))
    assert not st.table_present and not st.ok


def test_nonengine_bridge_flagged_only_for_axrange_vms():
    vms = CLEAN_VMS + "VMID=102\nname: te-leak\nnet0: virtio=AA:DD,bridge=vmbr0\n"
    st = cs.gather_status(make_run(vms=vms))
    assert [v.kind for v in st.violations] == ["nonengine_bridge"]
    assert "te-leak" in st.violations[0].subject


def test_window_leg_on_axprov_is_exempt():
    vms = CLEAN_VMS + "VMID=103\nname: exr-r1\nnet1: virtio=AA:EE,bridge=axprov0\n"
    st = cs.gather_status(make_run(vms=vms))
    assert st.ok
    # ...but axlab0 (lab fabric) is not exempt for a data-plane VM
    vms2 = CLEAN_VMS + "VMID=103\nname: exr-r1\nnet1: virtio=AA:EE,bridge=axlab0\n"
    assert cs.gather_status(make_run(vms=vms2)).count("nonengine_bridge") == 1


def test_pending_section_ignored_by_parser():
    nics = cs.parse_vm_nics("VMID=5\nname: te-x\nnet0: virtio=1,bridge=tebr_aa\n")
    assert nics == [("5", "te-x", "net0", "tebr_aa")]


def test_ipv6_flagged_but_forwarding_is_not():
    # per-bridge forwarding=1 is PVE's steady state -> NOT a violation; ipv6 IS.
    st = cs.gather_status(make_run(sysctl="tebr_ab12 1 0\n"))
    assert st.count("ipv6") == 1
    assert st.count("forward_guard") == 0  # nft FORWARD guard intact in the fixture
    assert not st.ok
    # forwarding=1 with ipv6 disabled and the guard intact -> clean.
    assert cs.gather_status(make_run(sysctl="tebr_ab12 1 1\n")).ok


def test_forward_guard_missing_flagged():
    # table present but FORWARD lacks an oifname drop -> guard violation.
    nft = nft_json(fwd_metas=["iifname", "iifname", "iifname", "iifname"])
    st = cs.gather_status(make_run(nft=nft))
    assert st.count("forward_guard") == 1 and not st.ok
    # no INPUT drop rule at all -> also flagged.
    assert cs.gather_status(make_run(nft=nft_json(in_rules=()))).count("forward_guard") == 1
    # text fallback path has both directions -> guard OK.
    assert cs.gather_status(make_run(nft="", text=NFT_TEXT)).count("forward_guard") == 0


ENG = "-A POSTROUTING -s 10.255.251.0/24 -o vmbr0 -j SNAT --to-source 1.2.3.4\n"


def test_single_remote_call():
    calls = []
    cs.gather_status(make_run(calls=calls))
    assert len(calls) == 1
    assert calls[0].count("; true") >= 6


def test_snat_engine_source_flagged():
    assert cs.gather_status(make_run(snat=ENG)).count("snat") == 1
    nft = '  ip saddr 10.255.251.0/24 oifname "vmbr0" masquerade\n'
    assert cs.gather_status(make_run(snat=nft)).count("snat") == 1
    host = "-A POSTROUTING -s 10.255.251.7/32 -j MASQUERADE\n"
    assert cs.gather_status(make_run(snat=host)).count("snat") == 1


def test_snat_nonengine_source_not_flagged():
    ok = "-A POSTROUTING -s 192.168.50.0/24 -o vmbr0 -j MASQUERADE\n"
    assert cs.gather_status(make_run(snat=ok)).count("snat") == 0
    nft = '  ip saddr 192.168.50.0/24 oifname "vmbr0" masquerade\n'
    assert cs.gather_status(make_run(snat=nft)).count("snat") == 0


def test_snat_match_all_masquerade_flagged():
    st = cs.gather_status(make_run(snat="-A POSTROUTING -o vmbr0 -j MASQUERADE\n"))
    assert st.count("snat") == 1
    # also with no subnets.cfg at all (safe default)
    assert cs.gather_status(make_run(snat=ENG, subnets="")).count("snat") == 0
    st = cs.gather_status(make_run(snat="-j MASQUERADE\n", subnets=""))
    assert st.count("snat") == 1


def test_parse_engine_cidrs():
    nets = cs.parse_engine_cidrs(SUBNETS_CFG)
    assert [str(n) for n in nets] == ["10.255.251.0/24"]


def test_unreachable_node():
    def boom(cmd):
        raise RuntimeError("ssh down")
    st = cs.gather_status(boom)
    assert not st.reachable and not st.ok
    assert "axrange_contain_up 0" in cs.render_prometheus(st)


def test_prometheus_format():
    st = cs.gather_status(make_run(snat=ENG))
    out = cs.render_prometheus(st)
    assert "# TYPE axrange_contain_up gauge" in out
    assert "axrange_contain_up 1" in out
    assert "# TYPE axrange_contain_drops_total counter" in out
    assert 'axrange_contain_drops_total{chain="input"} 7' in out
    assert 'axrange_contain_drops_total{chain="forward"} 8' in out
    assert 'axrange_contain_violations{kind="snat"} 1' in out
    assert 'axrange_contain_violations{kind="forward_guard"} 0' in out


def _args(fmt="human"):
    return argparse.Namespace(adapter_config=None, node=None, format=fmt)


def test_cli_exit_codes(capsys):
    assert cmd_contain_status(_args(), run=make_run()) == 0
    assert "clean" in capsys.readouterr().out
    assert cmd_contain_status(_args(), run=make_run(snat=ENG)) == 1
    assert "[VIOLATION] snat" in capsys.readouterr().out
    assert cmd_contain_status(_args("prometheus"), run=make_run()) == 0
    assert "axrange_contain_up 1" in capsys.readouterr().out
    # prometheus exits 0 even with violations
    assert cmd_contain_status(_args("prometheus"), run=make_run(snat=ENG)) == 0
    assert 'axrange_contain_violations{kind="snat"} 1' in capsys.readouterr().out


def test_summary_line():
    assert "drops in=7 fwd=8 pkts, 0 violation(s)" in cs.summary_line(cs.gather_status(make_run()))
