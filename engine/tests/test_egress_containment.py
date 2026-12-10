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


def test_router_wan_leg_is_refused_since_d1():
    """D1 removed the last exception: a router's old `__wan__` corp uplink is
    refused like any other leg on a host bridge."""
    backend, op, ctx, client = _attach("__wan__", "vmbr0")
    with pytest.raises(AdapterError) as ei:
        backend.op_attach_vm_to_vnet(op, op.inputs_resolved, ctx)
    assert ei.value.error_class == "containment-violation"
    assert not [c for c in client.calls if c[0] in ("POST", "PUT")]


def test_mgmt_leg_on_the_mgmt_vnet_is_allowed():
    from axrange.adapter_proxmox.naming import mgmt_vnet_id_for_plan

    backend, op, ctx, client = _attach("__mgmt__", mgmt_vnet_id_for_plan("p1"))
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


def test_net_170_warns_for_routers_in_a_sinkless_twin():
    res = _validate(TWIN)
    hits = [f for f in res.findings if f.rule_id == "NET-170"]
    assert len(hits) == 1
    assert "edge" in hits[0].message and "sink" in hits[0].message
    assert hits[0].severity.value == "warning"
    assert "NET-160" not in _ids(res)


@pytest.mark.parametrize("role", ["sink", "internet-sink", "internet-sink-4"])
def test_net_170_is_quiet_once_the_twin_has_a_sink(role):
    raw = copy.deepcopy(TWIN)
    raw["twin_config"]["nodes"].append(
        {"name": "sink", "role": role, "image": "debian-12-cloud@v1",
         "nets": [{"segment": "internet", "ip": "10.250.0.10"}]})
    assert "NET-170" not in _ids(_validate(raw))


# ---- D1 + D6: sink uplink and the VyOS management network (planner) ------------------

def _plan_twin(raw: dict):
    from axrange.ir.parser import parse_ir
    from axrange.manifest.loader import load_registry
    from axrange.planner import build_plan

    ir, _ = expand_twin_config_raw(copy.deepcopy(raw))
    buf = io.StringIO()
    YAML().dump(ir, buf)
    parsed = parse_ir(text=buf.getvalue())
    ctx = ClusterContext.single_node("px1", sensor_transport_ip="10.255.255.10")
    return build_plan(parsed.ir, load_registry(root=FIXTURES), ctx, raw_ir=parsed.raw)


def _with_sink(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    raw["twin_config"]["nodes"].append(
        {"name": "sink", "role": "internet-sink", "image": "debian-12-cloud@v1",
         "nets": [{"segment": "internet", "ip": "10.250.0.10"}]})
    return raw


def test_d1_no_op_lands_a_router_leg_on_a_host_bridge():
    plan = _plan_twin(_with_sink(TWIN))
    attaches = [o for o in plan.ops.values() if o.op_name == "attach-vm-to-vnet"]
    assert attaches
    assert not [o for o in attaches if o.scope.get("net") == "__wan__"]
    assert not [o for o in attaches if o.inputs_resolved.get("vnet_id") == "vmbr0"]


def test_d1_edge_router_defaults_to_the_sink_and_uses_it_for_dns():
    plan = _plan_twin(_with_sink(TWIN))
    cr = next(o for o in plan.ops.values()
              if o.op_name == "configure-router" and o.scope["host"] == "edge")
    assert {"to": "0.0.0.0/0", "via": "10.250.0.10"} in cr.inputs_resolved["static_routes"]
    assert cr.inputs_resolved["nameservers"] == ["10.250.0.10"]
    assert "wan_bridge" not in cr.inputs_resolved


def test_d1_sinkless_twin_plans_with_no_default_route():
    plan = _plan_twin(TWIN)
    cr = next(o for o in plan.ops.values() if o.op_name == "configure-router")
    assert not [r for r in cr.inputs_resolved.get("static_routes", []) if r["to"] == "0.0.0.0/0"]


def test_d6_vyos_router_gets_a_mgmt_leg_on_a_dhcp_mgmt_vnet():
    plan = _plan_twin(_with_sink(TWIN))
    ops = plan.ops.values()
    zone = next(o for o in ops if o.op_name == "create-sdn-zone" and o.scope == {"zone": "mgmt"})
    assert zone.inputs_resolved["role"] == "mgmt"
    sub = next(o for o in ops if o.op_name == "create-subnet" and o.scope == {"net": "__mgmt__"})
    assert sub.inputs_resolved["snat"] is False
    assert sub.inputs_resolved["cidr"].startswith("100.")
    assert sub.inputs_resolved["dhcp_range"]["start"].endswith(".10")
    leg = next(o for o in ops if o.op_name == "attach-vm-to-vnet"
               and o.scope == {"host": "edge", "net": "__mgmt__"})
    assert leg.inputs_resolved["nic_index"] == 0
    cr = next(o for o in ops if o.op_name == "configure-router")
    assert cr.inputs_from_outputs["mgmt_bridge"][1] == "vnet_id"
    apply_op = next(o for o in ops if o.op_name == "apply-sdn-config")
    assert "mgmt_zone_id" in apply_op.inputs_from_outputs


def test_d6_mgmt_leg_never_reaches_the_published_inventory(tmp_path):
    """The mgmt leg is the engine's way in, not twin topology: no tap scope or
    reader may see it, so the inventory never publishes it."""
    from axrange.planner import Executor, StateStore
    from axrange.planner.inventory import build_twin_inventory

    class _Fake:
        _vmid = 500000

        def run(self, op, resolved_inputs, ctx):
            if op.op_name == "clone-vm":
                self._vmid += 1
                return {"vmid": self._vmid}
            if op.op_name == "create-vnet":
                return {"vnet_id": "temabcde" if op.scope.get("net") == "__mgmt__" else "tev12345"}
            return {}

    plan = _plan_twin(_with_sink(TWIN))
    ctx = ClusterContext.single_node("px1", sensor_transport_ip="10.255.255.10")
    store = StateStore(str(tmp_path / "state.db"))
    try:
        store.create_deploy(
            deploy_id="d6-inv", scenario_id=plan.scenario_id,
            scenario_version=plan.scenario_version, scenario_schema_version=1,
            plan_id=plan.plan_id, ir_hash=plan.ir_hash, placement=plan.placement, tier="te",
        )
        fake = _Fake()
        ex = Executor(plan, store, fake, ctx, config_backend=fake, deploy_id="d6-inv",
                      sleep_fn=lambda _: None)
        ex.persist_plan()
        assert ex.run().succeeded
        inv = build_twin_inventory(store, "d6-inv")
    finally:
        store.close()
    edge = next(h for h in inv.hosts if h.host_id == "edge")
    assert sorted(n.net_id for n in edge.nets) == ["internet", "lan"]
    assert (edge.kind or "") == "router"


def _exec_twin_into_store(raw: dict, tmp_path, dep: str):
    """Plan `raw`, execute it into a real StateStore with a fake adapter, and
    return the (open) store -- the caller closes it. Records enough ops for
    `build_twin_inventory` and the topological containment reader."""
    from axrange.planner import Executor, StateStore

    class _Fake:
        _vmid = 600000

        def run(self, op, resolved_inputs, ctx):
            if op.op_name == "clone-vm":
                self._vmid += 1
                return {"vmid": self._vmid}
            if op.op_name == "create-vnet":
                return {"vnet_id": "tev" + (op.scope.get("net") or "x")[:5]}
            return {}

    plan = _plan_twin(raw)
    ctx = ClusterContext.single_node("px1", sensor_transport_ip="10.255.255.10")
    store = StateStore(str(tmp_path / "state.db"))
    store.create_deploy(
        deploy_id=dep, scenario_id=plan.scenario_id,
        scenario_version=plan.scenario_version, scenario_schema_version=1,
        plan_id=plan.plan_id, ir_hash=plan.ir_hash, placement=plan.placement, tier="te",
    )
    fake = _Fake()
    ex = Executor(plan, store, fake, ctx, config_backend=fake, deploy_id=dep,
                  sleep_fn=lambda _: None)
    ex.persist_plan()
    assert ex.run().succeeded
    return store


def test_d1_topological_containment_resolves_edge_and_verdict(tmp_path):
    """Post-D1 a contained twin carries NO `egress` op input (the planner nulls
    `measure`), so the shared containment reader must find the edge router and
    report contained from TOPOLOGY alone -- the bug the D13 window dry-run
    surfaced live (2026-12-10). `_resolve_router`/`egress_live`/the arm+tap
    gate all go through this path."""
    from axrange.o2control.containment import (
        _router_op_and_vmid, _topology, containment_verdict,
    )
    from axrange.planner.opview import op_fields

    store = _exec_twin_into_store(_with_sink(TWIN), tmp_path, "d1-top")
    try:
        crs = [op_fields(o) for o in store.ops_for_deploy("d1-top")
               if op_fields(o)[0] == "configure-router"]
        assert crs and all("egress" not in (ins or {}) for _n, _s, ins, _o in crs)

        edge, contained, any_router = _topology(store, "d1-top")
        assert edge is not None and edge.host_id == "edge" and contained and any_router

        cr, host, vmid = _router_op_and_vmid(store, "d1-top")
        assert host == "edge" and isinstance(vmid, int)

        verdict = containment_verdict(store, "d1-top")  # no ga: structural read
        assert verdict is not None and verdict.contained is True
    finally:
        store.close()


def test_d1_sinkless_single_router_twin_is_structurally_contained(tmp_path):
    """A routered twin with no sink still plans (no default route, nothing
    leaves) -- the lone router is its edge and the verdict is contained, with
    no guest read."""
    from axrange.o2control.containment import _topology, containment_verdict

    store = _exec_twin_into_store(TWIN, tmp_path, "d1-sinkless")
    try:
        edge, contained, any_router = _topology(store, "d1-sinkless")
        assert any_router and edge is not None and edge.host_id == "edge" and contained
        verdict = containment_verdict(store, "d1-sinkless")
        assert verdict is not None and verdict.contained is True
    finally:
        store.close()


def test_d6_mgmt_subnet_steps_past_a_twin_segment():
    from axrange.planner.uplink import mgmt_subnet

    first = mgmt_subnet("p-1", [])
    again = mgmt_subnet("p-1", [first["cidr"]])
    assert again["cidr"] != first["cidr"]
    assert mgmt_subnet("p-1", []) == first  # deterministic per plan


def test_d6_mgmt_names_are_te_shapes_and_engine_bridges():
    from axrange.adapter_proxmox import naming

    v, z = naming.mgmt_vnet_id_for_plan("p1"), naming.mgmt_zone_id_for_plan("p1")
    assert v.startswith("tem") and z.startswith("tez") and len(v) == len(z) == 8
    assert naming.is_te_vnet(v) and naming.is_te_zone(z) and naming.is_te(v) and naming.is_te(z)
    assert is_engine_bridge(v)
    assert naming.vnet_id_for_net("__mgmt__", plan_id="p1") == v
    assert not any(t(v) for name, t in naming.TIER_PREDICATES.items() if name != "te")


def test_host_table_opens_only_dhcp_and_only_on_mgmt_vnets():
    from axrange.adapter_proxmox.containment import render_host_containment_nft

    lines = render_host_containment_nft().splitlines()
    opens = [ln for ln in lines
             if ln.rstrip().endswith("accept") and "established" not in ln and "policy" not in ln]
    assert opens == ['    iifname { "tem*" } udp sport 68 udp dport 67 counter accept']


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


def test_provisioning_bridge_is_contained_but_not_an_engine_bridge():
    """D13 (§8.6): the provisioning fabric (`axprov*`, where the mirror sits and
    the window leg attaches) gets the host table and the sysctls like the lab
    fabric -- the host holds no IPv6 on it, drops input from it, forwards
    nothing into/out of it -- but it is NOT an engine bridge: a data-plane NIC
    lands there only as the sanctioned, hypervisor-gated window-leg exception."""
    from axrange.adapter_proxmox.containment import (
        PROV_IFACE_GLOBS, is_engine_bridge, render_host_containment_nft,
        render_host_containment_script)

    assert PROV_IFACE_GLOBS == ("axprov*",)
    assert '"axprov*"' in render_host_containment_nft()
    assert "/sys/class/net/axprov*" in render_host_containment_script()
    assert not is_engine_bridge("axprov0")
    # still no corp bridge named anywhere
    assert "vmbr" not in render_host_containment_nft()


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


# ---- D1/D6 adapter + renderer details ------------------------------------------------

def _op(name, scope, inputs):
    return OpInstance(
        op_id=f"p1:{name}", op_name=name, op_catalog_id="OP-NET", kind=OpKind.ACTION,
        scope=scope, idempotency_class=IdempotencyClass.INFRA, inputs_resolved=inputs,
    )


def _ctx(tier="te"):
    return ExecutionContext(plan_id="p1", deploy_id="d1",
                            cluster=ClusterContext(default_node="px1"), placement={}, tier=tier)


@pytest.mark.parametrize("node_state,err", [
    ("pkg=no\nsvc=inactive", "no dnsmasq"),
    ("pkg=yes\nsvc=active", "dnsmasq.service is running"),
])
def test_mgmt_zone_preflight_refuses_a_node_without_safe_dnsmasq(monkeypatch, node_state, err):
    import axrange.adapter_proxmox.ssh as ssh_mod

    monkeypatch.setattr(ssh_mod, "run_ssh", lambda cfg, cmd, **kw: node_state)
    client = _Rest()
    backend = RestBackend(AdapterConfig(), client=client)
    op = _op("create-sdn-zone", {"zone": "mgmt"}, {"role": "mgmt", "zone_type": "simple"})
    with pytest.raises(AdapterError, match=err) as ei:
        backend.op_create_sdn_zone(op, op.inputs_resolved, _ctx())
    assert ei.value.error_class == "node-prerequisite"
    assert not [c for c in client.calls if c[0] == "POST"]


def test_mgmt_zone_is_a_simple_dhcp_zone(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod
    from axrange.adapter_proxmox.naming import mgmt_zone_id_for_plan

    monkeypatch.setattr(ssh_mod, "run_ssh", lambda cfg, cmd, **kw: "pkg=yes\nsvc=inactive")
    client = _Rest()
    backend = RestBackend(AdapterConfig(), client=client)
    monkeypatch.setattr(backend, "_zone_exists", lambda z: False)
    op = _op("create-sdn-zone", {"zone": "mgmt"}, {"role": "mgmt", "zone_type": "simple"})
    out = backend.op_create_sdn_zone(op, op.inputs_resolved, _ctx())
    assert out["zone_id"] == mgmt_zone_id_for_plan("p1")
    posts = [c for c in client.calls if c[0] == "POST" and c[1] == "/cluster/sdn/zones"]
    assert posts and posts[0][2] == {"type": "simple", "zone": out["zone_id"],
                                     "dhcp": "dnsmasq", "ipam": "pve"}


def test_mgmt_subnet_carries_its_dhcp_range_and_refuses_a_held_cidr(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod
    from axrange.adapter_proxmox.naming import mgmt_vnet_id_for_plan

    vnet = mgmt_vnet_id_for_plan("p1")
    inputs = {"net_id": "__mgmt__", "cidr": "100.64.9.0/24", "gateway": "100.64.9.1",
              "dhcp_range": {"start": "100.64.9.10", "end": "100.64.9.250"}, "snat": False}

    monkeypatch.setattr(ssh_mod, "run_ssh", lambda cfg, cmd, **kw: "")
    client = _Rest()
    backend = RestBackend(AdapterConfig(), client=client)
    monkeypatch.setattr(backend, "_subnet_exists", lambda v, c: False)
    backend.op_create_subnet(_op("create-subnet", {"net": "__mgmt__"}, inputs), inputs, _ctx())
    body = next(c[2] for c in client.calls if c[0] == "POST" and c[1].endswith(f"{vnet}/subnets"))
    assert body["dhcp-range"] == "start-address=100.64.9.10,end-address=100.64.9.250"
    assert "snat" not in body

    monkeypatch.setattr(ssh_mod, "run_ssh",
                        lambda cfg, cmd, **kw: "57: temzzzzz    inet 100.64.9.1/24 scope global temzzzzz")
    client2 = _Rest()
    backend2 = RestBackend(AdapterConfig(), client=client2)
    monkeypatch.setattr(backend2, "_subnet_exists", lambda v, c: False)
    with pytest.raises(AdapterError) as ei:
        backend2.op_create_subnet(_op("create-subnet", {"net": "__mgmt__"}, inputs), inputs, _ctx())
    assert ei.value.error_class == "address-conflict"
    assert not [c for c in client2.calls if c[0] == "POST"]


def test_router_ssh_hops_through_the_node(monkeypatch):
    """D6: the mgmt leg is host-only, so guest SSH goes via the PVE host, with
    the operator key on the hop as well (a plain `-J` would drop `-i`)."""
    import subprocess

    import axrange.adapter_proxmox.ssh as ssh_mod

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(ssh_mod.subprocess, "run", fake_run)
    cfg = AdapterConfig(ovs_ssh_host="10.80.76.108", ovs_ssh_user="root", ovs_ssh_key="/k")
    ssh_mod.run_ssh_guest(cfg, "100.64.9.100", "vyos", "true")
    cmd = seen["cmd"]
    proxy = next(a for a in cmd if a.startswith("ProxyCommand="))
    assert "-W %h:%p root@10.80.76.108" in proxy and "-i /k" in proxy
    assert cmd[-2:] == ["vyos@100.64.9.100", "true"]


def test_guest_ssh_without_a_node_connects_directly(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    import axrange.adapter_proxmox.ssh as ssh_mod

    seen = {}
    monkeypatch.setattr(ssh_mod.subprocess, "run",
                        lambda cmd, **kw: seen.setdefault("cmd", cmd) and subprocess.CompletedProcess(cmd, 0, "", ""))
    ssh_mod.run_ssh_guest(SimpleNamespace(ovs_ssh_key=""), "10.0.0.5", "vyos", "true")
    assert not [a for a in seen["cmd"] if "ProxyCommand" in a]


@pytest.mark.parametrize("igp,lines", [
    ("ospf", ["set protocols ospf default-information originate"]),
    ("isis", ["set protocols isis default-information originate ipv4 level-2"]),
    ("both", ["set protocols ospf default-information originate",
              "set protocols isis default-information originate ipv4 level-2"]),
])
def test_edge_router_originates_its_sink_default_into_the_igp(igp, lines):
    from axrange.adapter_proxmox.fabric_render import render_routing

    on = render_routing({"igp": igp, "originate_default": True, "isis_net": "49.0001.0000.0000.0001.00"})
    off = render_routing({"igp": igp, "isis_net": "49.0001.0000.0000.0001.00"})
    for ln in lines:
        assert ln in on and ln not in off


# ---- D5: the dedicated CALDERA box's C2 leg ------------------------------------------

def _with_adversary(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    for n in raw["twin_config"]["nodes"]:
        if n["name"] == "web":
            n["default_agents_on"] = ["adversary"]
    return raw


def test_c2_leg_sits_on_the_sink_segment_past_taken_addresses():
    from types import SimpleNamespace as N

    from axrange.planner.uplink import c2_leg

    def node(id_, kind, role, legs):
        return N(id=id_, kind=kind, role=role, net=None,
                 nets=[N(net=s, ip=ip) for s, ip in legs])

    cidrs = {"internet": "10.250.0.0/24", "lan": "10.200.0.0/24"}
    nodes = [
        node("edge", "router", None, [("internet", "10.250.0.1"), ("lan", "10.200.0.1")]),
        node("sink", "host", "internet-sink", [("internet", "10.250.0.10")]),
    ]
    assert c2_leg(nodes, cidrs) == {"net_id": "internet", "c2_ip": "10.250.0.5",
                                     "prefix": 24, "gateway": "10.250.0.1"}
    nodes.append(node("squat", "host", None, [("internet", "10.250.0.5")]))
    assert c2_leg(nodes, cidrs)["c2_ip"] == "10.250.0.6"
    assert c2_leg([n for n in nodes if n.id != "sink"], cidrs) is None


def test_d5_plans_a_c2_leg_and_points_the_agents_at_it():
    plan = _plan_twin(_with_adversary(_with_sink(TWIN)))
    legs = [o for o in plan.ops.values() if o.op_name == "attach-c2-leg"]
    assert len(legs) == 1
    leg = legs[0]
    assert leg.scope == {"net": "internet"}
    assert leg.inputs_resolved["c2_ip"] == "10.250.0.5"
    assert leg.inputs_resolved["gateway"] == "10.250.0.1"
    assert leg.inputs_resolved["port"] == 8889  # the agent filter, never Caldera's 8888
    assert leg.inputs_from_outputs["vnet_id"][0].endswith("create-vnet[internet]")
    agents = [o for o in plan.ops.values() if o.op_name == "install-agent"
              and o.inputs_resolved.get("agent_kind") == "adversary"]
    assert agents and all(a.inputs_from_outputs.get("server") == (leg.op_id, "c2_url")
                          for a in agents)


@pytest.mark.parametrize("raw", [_with_sink(TWIN), _with_adversary(TWIN)],
                         ids=["no-adversary", "no-sink"])
def test_d5_no_c2_leg_without_adversary_agents_or_a_sink(raw):
    plan = _plan_twin(raw)
    assert not [o for o in plan.ops.values() if o.op_name == "attach-c2-leg"]
    for a in plan.ops.values():
        if a.op_name == "install-agent":
            assert "server" not in a.inputs_from_outputs


class _C2Rest(_Rest):
    def __init__(self, vm_cfg):
        super().__init__()
        self.vm_cfg = dict(vm_cfg)

    def request(self, method, path, *, params=None, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.endswith("/config"):
            return dict(self.vm_cfg)
        if method == "PUT" and path.endswith("/config"):
            for k, v in (body or {}).items():
                if k == "delete":
                    self.vm_cfg.pop(v, None)
                else:
                    self.vm_cfg[k] = v
        return {}


class _FakeGA:
    out = "AXR_C2_OK\n"
    scripts: list = []  # noqa: RUF012 -- shared on purpose: the tests read what ran

    def __init__(self, client, node, **kw):
        pass

    def wait_ready(self, vmid, timeout_s=0):
        pass

    def exec(self, vmid, argv, timeout_s=0):
        from axrange.adapter_proxmox.guest_agent import GuestExecResult

        _FakeGA.scripts.append((vmid, argv[-1]))
        return GuestExecResult(0, _FakeGA.out, "")


def _c2_op(vnet):
    inputs = {"vnet_id": vnet, "net_id": "internet", "c2_ip": "10.250.0.5",
              "prefix": 24, "gateway": "10.250.0.1", "port": 8889}
    return _op("attach-c2-leg", {"net": "internet"}, inputs), inputs


def test_c2_leg_without_a_box_attaches_nothing():
    client = _C2Rest({})
    backend = RestBackend(AdapterConfig(), client=client)
    op, inp = _c2_op(vnet_id_for_net("internet", plan_id="p1"))
    out = backend.op_attach_c2_leg(op, inp, _ctx())
    assert out["c2_url"] == "" and out["c2_vmid"] == 0
    assert client.calls == []


def test_c2_leg_hotplugs_a_nic_and_configures_the_box(monkeypatch):
    import axrange.adapter_proxmox.guest_agent as ga_mod

    monkeypatch.setattr(ga_mod, "GuestAgent", _FakeGA)
    _FakeGA.out, _FakeGA.scripts = "AXR_C2_OK\n", []
    vnet = vnet_id_for_net("internet", plan_id="p1")
    client = _C2Rest({"net0": "virtio=BC:24:11:3A:DD:C3,bridge=axlab0"})
    backend = RestBackend(AdapterConfig(caldera_c2_vmid=122), client=client)
    op, inp = _c2_op(vnet)
    out = backend.op_attach_c2_leg(op, inp, _ctx())
    assert out == {"c2_url": "http://10.250.0.5:8889", "c2_vmid": 122, "c2_nic": "net1",
                   "c2_iface": f"c2{vnet}", "c2_vnet": vnet}
    put = next(c for c in client.calls if c[0] == "PUT")
    assert put[1] == "/nodes/px1/qemu/122/config"
    assert f"bridge={vnet}" in put[2]["net1"]
    vmid, script = _FakeGA.scripts[-1]
    assert vmid == 122
    assert "set-name: c2" + vnet in script and "table: 101" in script
    assert "from: 10.250.0.5" in script and "via: 10.250.0.1" in script

    # Model C: a re-run reuses the NIC already on the twin's vnet.
    n_puts = len([c for c in client.calls if c[0] == "PUT"])
    assert backend.op_attach_c2_leg(op, inp, _ctx())["c2_nic"] == "net1"
    assert len([c for c in client.calls if c[0] == "PUT"]) == n_puts


def test_c2_leg_refuses_a_subnet_another_leg_holds(monkeypatch):
    import axrange.adapter_proxmox.guest_agent as ga_mod

    monkeypatch.setattr(ga_mod, "GuestAgent", _FakeGA)
    _FakeGA.out = "AXR_C2_CONFLICT c2tevaaaaa\n"
    client = _C2Rest({"net0": "virtio=BC:24:11:3A:DD:C3,bridge=axlab0"})
    backend = RestBackend(AdapterConfig(caldera_c2_vmid=122), client=client)
    op, inp = _c2_op(vnet_id_for_net("internet", plan_id="p1"))
    with pytest.raises(AdapterError) as ei:
        backend.op_attach_c2_leg(op, inp, _ctx())
    assert ei.value.error_class == "address-conflict"
    assert "c2tevaaaaa" in str(ei.value)


@pytest.mark.parametrize("vnet", ["vmbr0", "axlab0", "tem1b047"])
def test_c2_leg_only_lands_on_a_twin_vnet(vnet):
    client = _C2Rest({})
    backend = RestBackend(AdapterConfig(caldera_c2_vmid=122), client=client)
    op, inp = _c2_op(vnet)
    with pytest.raises(AdapterError) as ei:
        backend.op_attach_c2_leg(op, inp, _ctx())
    assert ei.value.error_class == "containment-violation"
    assert not [c for c in client.calls if c[0] == "PUT"]


def test_teardown_detaches_only_the_twins_leg(monkeypatch):
    import axrange.adapter_proxmox.guest_agent as ga_mod
    from axrange.adapter_proxmox.teardown import ProxmoxTeardown

    monkeypatch.setattr(ga_mod, "GuestAgent", _FakeGA)
    vnet = vnet_id_for_net("internet", plan_id="p1")
    client = _C2Rest({"net0": "virtio=AA,bridge=axlab0", "net1": f"virtio=BB,bridge={vnet}",
                      "net2": "virtio=CC,bridge=tevzzzzz"})
    td = ProxmoxTeardown(AdapterConfig(), client=client)
    assert td.detach_c2_leg("px1", 122, "net1", vnet) == "removed"
    assert "net1" not in client.vm_cfg and "net2" in client.vm_cfg and "net0" in client.vm_cfg
    # The slot now holds another twin's leg (or nothing): left alone.
    assert td.detach_c2_leg("px1", 122, "net2", vnet) == "absent"
    assert td.detach_c2_leg("px1", 122, "net1", vnet) == "absent"


def test_the_c2_box_is_protected_from_destroy(tmp_path):
    from axrange.adapter_proxmox.config import load_config

    conf = tmp_path / "adapter.conf"
    conf.write_text("PROXMOX_API_URL=https://x:8006\nDEFAULT_NODE=px1\nO2_CALDERA_C2_VMID=122\n")
    cfg = load_config(str(conf))
    assert cfg.caldera_c2_vmid == 122
    assert 122 in cfg.protected_external_vmids
