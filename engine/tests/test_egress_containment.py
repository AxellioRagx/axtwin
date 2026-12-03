"""Twin egress containment, the built half (docs/design/twin-egress-containment.md §7.1).

- the NAT dedupe that makes the SDN apply idempotent (R3);
- the adapter refusing a data-plane NIC on a non-engine bridge (R2);
- an o2 surface's transport never SNATs (R3, the o2 fabric leak);
- NET-160 refuses `egress: true`; NET-170 names every router's corp uplink.
"""
from __future__ import annotations

import copy
import io
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from axrange.adapter_proxmox.config import AdapterConfig
from axrange.adapter_proxmox.containment import duplicate_nat_deletions, is_engine_bridge
from axrange.adapter_proxmox.naming import (
    switch_bridge_for,
    vnet_id_for_net,
)
from axrange.adapter_proxmox.rest import RestBackend
from axrange.planner.cluster import ClusterContext
from axrange.planner.dag import IdempotencyClass, OpInstance, OpKind
from axrange.planner.executor import AdapterError, ExecutionContext
from axrange.twinconfig.expand import expand_twin_config_raw

FIXTURES = Path(__file__).parent / "fixtures"

SNAT = "-A POSTROUTING -s 10.255.251.0/24 -o vmbr0 -j SNAT --to-source 10.80.76.108"


# ---- NAT dedupe (idempotent SDN apply) ------------------------------------------

def test_stacked_snat_leaves_one_copy():
    rules = "-P POSTROUTING ACCEPT\n" + "\n".join([SNAT] * 246) + "\n"
    dels = duplicate_nat_deletions(rules)
    assert len(dels) == 245
    assert dels[0] == ["POSTROUTING", "-s", "10.255.251.0/24", "-o", "vmbr0",
                       "-j", "SNAT", "--to-source", "10.80.76.108"]


def test_no_duplicates_no_deletions():
    other = "-A POSTROUTING -s 10.9.0.0/24 -o vmbr0 -j MASQUERADE"
    assert duplicate_nat_deletions(f"-P POSTROUTING ACCEPT\n{SNAT}\n{other}\n") == []


def test_non_nat_duplicates_are_left_alone():
    acc = "-A POSTROUTING -o lo -j ACCEPT"
    assert duplicate_nat_deletions(f"{acc}\n{acc}\n") == []


def test_mixed_duplicates_each_keep_one():
    masq = "-A POSTROUTING -s 10.9.0.0/24 -o vmbr0 -j MASQUERADE"
    dels = duplicate_nat_deletions("\n".join([SNAT, masq, SNAT, masq, masq]))
    assert len(dels) == 3
    assert sum(1 for d in dels if "MASQUERADE" in d) == 2


# ---- which bridges are engine-owned -------------------------------------------------

@pytest.mark.parametrize("name", [
    vnet_id_for_net("lan", plan_id="p1"), "tebr_186106", "tesw_bc20abfa",
    "o2v7dc98", "tfcv1a2b", "exrv1a2b",
])
def test_engine_bridges(name):
    assert is_engine_bridge(name)


@pytest.mark.parametrize("name", ["vmbr0", "vmbr1", "", "eth0", "nic1", "tevXYZ"])
def test_host_bridges_are_not_engine_bridges(name):
    assert not is_engine_bridge(name)


# ---- adapter guard: attach-vm-to-vnet (R2) ------------------------------------------

class _Rest:
    def __init__(self):
        self.calls = []

    def request(self, method, path, *, params=None, body=None):
        self.calls.append((method, path, body))
        return {}

    def wait_task(self, *a, **k):
        return None


def _attach(net, vnet_id, tier="te"):
    op = OpInstance(
        op_id=f"p1:attach-vm-to-vnet[{net}]", op_name="attach-vm-to-vnet",
        op_catalog_id="OP-NET", kind=OpKind.ACTION,
        scope={"host": "web01", "net": net}, idempotency_class=IdempotencyClass.INFRA,
        inputs_resolved={"vmid": 101, "net_id": net, "vnet_id": vnet_id, "nic_index": 0},
    )
    ctx = ExecutionContext(plan_id="p1", deploy_id="d1",
                           cluster=ClusterContext(default_node="px1"), placement={}, tier=tier)
    client = _Rest()
    return RestBackend(AdapterConfig(), client=client), op, ctx, client


def test_data_plane_nic_on_corp_bridge_is_refused():
    backend, op, ctx, client = _attach("rack1-lan", "vmbr0")
    with pytest.raises(AdapterError) as ei:
        backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)
    assert ei.value.error_class == "containment-violation"
    assert not [c for c in client.calls if c[0] in ("POST", "PUT")]


def test_tfc_nic_on_corp_bridge_is_refused():
    backend, op, ctx, _ = _attach("gen", "vmbr0", tier="tfc")
    with pytest.raises(AdapterError):
        backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)


def test_engine_vnet_is_attached():
    vnet = vnet_id_for_net("rack1-lan", plan_id="p1")
    backend, op, ctx, client = _attach("rack1-lan", vnet)
    backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)
    assert any(c[0] in ("POST", "PUT") for c in client.calls)


def test_router_wan_leg_still_allowed_pending_d1():
    backend, op, ctx, client = _attach("__wan__", "vmbr0")
    backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)
    assert any(c[0] in ("POST", "PUT") for c in client.calls)


def test_o2_tier_is_management_plane_and_exempt():
    backend, op, ctx, _ = _attach("mgmt", "vmbr0", tier="o2")
    backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)


# ---- planner + o2 compose: a transport never SNATs (R3) ------------------------------

def test_o2_transport_override_defaults_to_no_egress():
    from axrange.o2control.compose import compose_surface_ir
    from axrange.o2control.manifest import SurfaceManifest

    m = SurfaceManifest(surface_id="o2-x",
                        transport={"cidr": "10.255.251.0/24", "gateway": "10.255.251.1"})
    net = compose_surface_ir(m)["layers"]["infra"]["networks"][0]
    assert net["transport"] is True
    assert net["egress"] is False


def test_transport_net_never_emits_snat_even_if_egress_is_set():
    from axrange.manifest.loader import load_registry
    from axrange.o2control.compose import compose_surface_ir
    from axrange.o2control.manifest import SurfaceManifest, SurfaceSensorSpec
    from axrange.ir.parser import parse_ir
    from axrange.planner import build_plan

    m = SurfaceManifest(
        surface_id="o2-x",
        transport={"cidr": "10.255.251.0/24", "gateway": "10.255.251.1", "egress": True},
        sensors=[SurfaceSensorSpec(id="s1", type="tcpdump-sensor", primary=True)],
    )
    buf = io.StringIO()
    YAML(typ="safe").dump(compose_surface_ir(m), buf)
    parsed = parse_ir(text=buf.getvalue())
    plan = build_plan(parsed.ir, load_registry(root=FIXTURES),
                      ClusterContext.single_node("px1"), raw_ir=parsed.raw, tier="o2")
    subnets = [op for op in plan.ops.values() if op.op_name == "create-subnet"]
    assert subnets, "the transport still gets its host gateway"
    assert all(op.inputs_resolved.get("snat") is False for op in subnets)
    assert all(op.inputs_resolved.get("gateway") == "10.255.251.1" for op in subnets)


# ---- validator: NET-160 / NET-170 ---------------------------------------------------

TWIN = {
    "twin_config": {
        "id": "contain",
        "segments": [
            {"name": "internet", "cidr": "10.250.0.0/24", "zone_type": "vlan"},
            {"name": "lan", "cidr": "10.200.0.0/24", "zone_type": "vlan", "gateway": "10.200.0.1"},
        ],
        "nodes": [
            {"name": "edge", "kind": "router", "role": "l3-switch", "image": "vyos@1.5",
             "nets": [{"segment": "internet", "ip": "10.250.0.1"},
                      {"segment": "lan", "ip": "10.200.0.1"}]},
            {"name": "web", "image": "debian-12-cloud@v1", "net": "lan"},
        ],
    }
}


def _validate(raw: dict, egress_on: str | None = None):
    from axrange.manifest.loader import load_registry
    from axrange.validator.engine import validate_full

    ir, _ = expand_twin_config_raw(copy.deepcopy(raw))
    if egress_on:  # twin_config cannot spell it; the IR (and old configs) can
        for net in ir["layers"]["infra"]["networks"]:
            if net["id"] == egress_on:
                net["egress"] = True
    buf = io.StringIO()
    YAML(typ="safe").dump(ir, buf)
    return validate_full(None, text=buf.getvalue(), manifests=load_registry(root=FIXTURES))


def _ids(result):
    return [f.rule_id for f in result.findings]


def test_net_170_names_every_router_corp_uplink():
    res = _validate(TWIN)
    hits = [f for f in res.findings if f.rule_id == "NET-170"]
    assert len(hits) == 1
    assert "edge" in hits[0].message and "vmbr0" in hits[0].message
    assert "NET-160" not in _ids(res)


def test_net_160_refuses_egress_true():
    res = _validate(TWIN, egress_on="lan")
    hits = [f for f in res.findings if f.rule_id == "NET-160"]
    assert len(hits) == 1
    assert "lan" in hits[0].message


# ---- host containment table (R3/R12) ------------------------------------------------

def test_host_containment_nft_is_dual_stack_and_replaces_itself():
    from axrange.adapter_proxmox.containment import render_host_containment_nft

    nft = render_host_containment_nft()
    lines = nft.splitlines()
    # add -> delete -> define: one atomic replace, never stacked rules
    assert lines[0] == "table inet axr_contain"
    assert lines[1] == "delete table inet axr_contain"
    assert "hook input" in nft and "hook forward" in nft
    for glob in ('"tev*"', '"tesw_*"', '"tebr_*"', '"o2v*"', '"tfcv*"', '"exrv*"'):
        assert glob in nft
    assert "established,related accept" in nft  # GRE/ICMP replies to the host survive
    assert "vmbr" not in nft  # the corp bridge is never named, so never filtered


def test_host_containment_script_kills_ipv6_and_forwarding():
    from axrange.adapter_proxmox.containment import render_host_containment_script

    sh = render_host_containment_script()
    assert "disable_ipv6=1" in sh and "forwarding=0" in sh
    assert "echo AXR_CONTAIN_OK" in sh  # printed by the installed script it runs
    assert sh.rstrip().endswith("/bin/bash /usr/local/sbin/axr-contain.sh")


def test_host_containment_survives_a_reboot():
    """dev45 2026-12-03: the outage reboot dropped the runtime table. The
    script installs itself plus a boot unit ordered after networking."""
    from axrange.adapter_proxmox.containment import render_host_containment_script

    sh = render_host_containment_script()
    assert "/etc/systemd/system/axr-contain.service" in sh
    assert "After=networking.service" in sh and "WantedBy=multi-user.target" in sh
    assert "systemctl enable -q axr-contain.service" in sh
    # the body is installed atomically (tmp + mv) before it runs
    assert sh.index("mv -f /usr/local/sbin/axr-contain.sh.tmp") < sh.index("systemctl enable")


def test_lab_mgmt_bridge_is_contained_but_not_an_engine_bridge():
    """D3: lab-mgmt (`axlab*`) gets the host table and the sysctls, but a
    data-plane NIC may never land on it, so it stays off the engine allowlist."""
    from axrange.adapter_proxmox.containment import (
        is_engine_bridge, render_host_containment_nft, render_host_containment_script)

    assert '"axlab*"' in render_host_containment_nft()
    assert "/sys/class/net/axlab*" in render_host_containment_script()
    assert not is_engine_bridge("axlab0")


def test_apply_fails_closed_when_containment_does_not_install(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod

    monkeypatch.setattr(ssh_mod, "run_ssh", lambda cfg, cmd, **kw: "")
    backend = RestBackend(AdapterConfig(), client=_Rest())
    op = OpInstance(
        op_id="p1:apply-sdn-config", op_name="apply-sdn-config", op_catalog_id="OP-NET",
        kind=OpKind.ACTION, scope={"scenario": "demo"},
        idempotency_class=IdempotencyClass.INFRA, inputs_resolved={},
    )
    ctx = ExecutionContext(plan_id="p1", deploy_id="d1",
                           cluster=ClusterContext(default_node="px1"), placement={})
    with pytest.raises(AdapterError) as ei:
        backend.op_apply_sdn_config(op, op.inputs_resolved, ctx)
    assert ei.value.error_class == "containment-violation"
