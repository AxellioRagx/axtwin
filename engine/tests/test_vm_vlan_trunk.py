"""D13 (in-guest 802.1Q, `docs/design/canvas-add-panel.md` §8, Authority: user,
2026-11-30): one authored trunk link between a VyOS router and a native switch
carries several networks; the router gets ONE NIC whose legs are VyOS `vif`
subinterfaces. Proxmox only (the `vm-vlan-trunk` capability); everything else
keeps NSW-060."""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from ruamel.yaml import YAML

from axrange.adapter_proxmox.fabric_render import render_lan_address
from axrange.ir.parser import parse_ir
from axrange.planner import build_plan
from axrange.planner.cluster import ClusterContext
from axrange.switchmodel import NATIVE_SWITCH_CAP, VM_TRUNK_CAP, resolve_switches
from axrange.twinconfig.expand import expand_twin_config_raw

PROXMOX = frozenset({NATIVE_SWITCH_CAP, VM_TRUNK_CAP})
LIBVIRT_OVS = frozenset({NATIVE_SWITCH_CAP})
FIXTURES = Path(__file__).parent / "fixtures"


def _cfg(**over) -> dict:
    """hq-mx (VyOS) trunked to telstar (native) carrying two LANs; one host on each."""
    tc = {
        "id": "unit-trunk",
        "segments": [
            {"name": "users", "cidr": "10.80.16.0/24", "zone_type": "vlan"},
            {"name": "voice", "cidr": "10.80.32.0/24", "zone_type": "vlan"},
        ],
        "nodes": [
            {"name": "hq-mx", "kind": "router", "image": "vyos@1.5",
             "nets": [{"segment": "users"}, {"segment": "voice"}]},
            {"name": "telstar", "kind": "switch", "role": "l2-switch"},
            {"name": "u1", "image": "debian-12-cloud@v1", "requires": ["linux"],
             "nets": [{"segment": "users", "ip": "10.80.16.10"}]},
            {"name": "v1", "image": "debian-12-cloud@v1", "requires": ["linux"],
             "nets": [{"segment": "voice", "ip": "10.80.32.10"}]},
        ],
        "links": [
            {"a": {"device": "hq-mx", "port": "eth1"}, "b": {"device": "telstar", "port": "P1"},
             "mode": "trunk", "vlans": ["users", "voice"]},
            {"a": {"device": "telstar", "port": "P2"}, "b": {"device": "u1", "port": "eth0"},
             "mode": "access", "vlans": ["users"]},
            {"a": {"device": "telstar", "port": "P3"}, "b": {"device": "v1", "port": "eth0"},
             "mode": "access", "vlans": ["voice"]},
        ],
    }
    tc.update(copy.deepcopy(over))
    return {"twin_config": tc}


def _ir(cfg: dict):
    ir_dict, _ = expand_twin_config_raw(cfg)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ir.yaml"
        with p.open("w") as f:
            YAML(typ="safe").dump(ir_dict, f)
        return parse_ir(path=str(p))


def _model(cfg: dict, caps=PROXMOX):
    return resolve_switches(_ir(cfg).ir, caps)


def _plan(cfg: dict, caps=PROXMOX):
    from axrange.manifest.loader import load_registry
    parsed = _ir(cfg)
    return build_plan(parsed.ir, load_registry(root=FIXTURES), ClusterContext.single_node("px1", platform_caps=caps), raw_ir=parsed.raw)


def _ops(plan, name):
    return {op.op_id.split(":", 1)[1]: op for op in plan.ops.values() if op.op_name == name}


def test_a_trunk_to_a_vyos_router_is_one_port_carrying_both_legs():
    m = _model(_cfg())
    assert m.errors() == []
    p = m.leg_port[("hq-mx", "users")]
    assert p is m.leg_port[("hq-mx", "voice")] is m.trunk_leg[("hq-mx", "voice")]
    assert (p.switch, p.port, p.mode, p.trunk_nets) == ("telstar", "P1", "trunk", ("users", "voice"))


def test_libvirt_and_a_non_vyos_router_keep_nsw_060():
    assert "NSW-060" in [x.rule_id for x in _model(_cfg(), LIBVIRT_OVS).problems]
    deb = _cfg()
    deb["twin_config"]["nodes"][0]["image"] = "debian-12-cloud@v1"
    errs = [x for x in _model(deb).problems if x.rule_id == "NSW-060"]
    assert errs and "only a VyOS router takes a VLAN trunk" in errs[0].message


def test_a_second_link_carrying_the_same_networks_is_refused():
    cfg = _cfg()
    cfg["twin_config"]["links"].append({"a": {"device": "hq-mx", "port": "eth2"}, "b": {"device": "telstar", "port": "P9"},
                                        "mode": "trunk", "vlans": ["users", "voice"]})
    errs = [x for x in _model(cfg).errors() if x.rule_id == "NSW-050"]
    assert errs and "two interfaces in one subnet" in errs[0].message


def test_the_plan_gives_the_router_one_trunk_nic_and_vif_interfaces():
    plan = _plan(_cfg())
    attach = _ops(plan, "attach-vm-to-switch-port")
    router = {k: v for k, v in attach.items() if "hq-mx" in k}
    assert list(router) == ["attach-vm-to-switch-port[hq-mx@users]"]
    inp = router["attach-vm-to-switch-port[hq-mx@users]"].inputs_resolved
    m = _model(_cfg())
    tags = [m.vlan_tag["users"], m.vlan_tag["voice"]]
    assert inp["nic_index"] == 1 and inp["mode"] == "trunk" and inp["vlan_tag"] is None
    assert inp["trunk_tags"] == tags
    assert [t["net_id"] for t in inp["trunk_nets"]] == ["users", "voice"]
    cr = _ops(plan, "configure-router")["configure-router[hq-mx]"].inputs_resolved
    assert [x["eth"] for x in cr["lan_ifaces"]] == [f"eth1.{tags[0]}", f"eth1.{tags[1]}"]


def test_a_native_rides_untagged_on_the_base_interface():
    cfg = _cfg()
    cfg["twin_config"]["links"][0]["native"] = "users"
    plan = _plan(cfg)
    m = _model(cfg)
    inp = _ops(plan, "attach-vm-to-switch-port")["attach-vm-to-switch-port[hq-mx@users]"].inputs_resolved
    assert inp["vlan_tag"] == m.vlan_tag["users"] and inp["trunk_tags"] == [m.vlan_tag["voice"]]
    cr = _ops(plan, "configure-router")["configure-router[hq-mx]"].inputs_resolved
    assert [x["eth"] for x in cr["lan_ifaces"]] == ["eth1", f"eth1.{m.vlan_tag['voice']}"]


def test_a_leg_outside_the_trunk_keeps_its_own_nic_after_it():
    cfg = _cfg()
    tc = cfg["twin_config"]
    tc["segments"].append({"name": "dmz", "cidr": "10.80.48.0/24", "zone_type": "vlan"})
    tc["nodes"][0]["nets"].append({"segment": "dmz"})
    plan = _plan(cfg)
    cr = _ops(plan, "configure-router")["configure-router[hq-mx]"].inputs_resolved
    assert [x["eth"] for x in cr["lan_ifaces"]][-1] == "eth2"
    dmz = _ops(plan, "attach-vm-to-vnet")["attach-vm-to-vnet[hq-mx@dmz]"].inputs_resolved
    assert dmz["nic_index"] == 2


def test_a_plan_without_a_trunk_is_unchanged():
    cfg = _cfg()
    tc = cfg["twin_config"]
    tc["links"][0] = {"a": {"device": "hq-mx", "port": "eth1"}, "b": {"device": "telstar", "port": "P1"},
                      "mode": "trunk", "native": "users", "vlans": ["users"]}
    tc["links"].insert(1, {"a": {"device": "hq-mx", "port": "eth2"}, "b": {"device": "telstar", "port": "P4"},
                           "mode": "trunk", "native": "voice", "vlans": ["voice"]})
    plan = _plan(cfg)
    attach = _ops(plan, "attach-vm-to-switch-port")
    for net, nic in (("users", 1), ("voice", 2)):
        inp = attach[f"attach-vm-to-switch-port[hq-mx@{net}]"].inputs_resolved
        assert inp["nic_index"] == nic and "trunk_tags" not in inp and "trunk_nets" not in inp
    cr = _ops(plan, "configure-router")["configure-router[hq-mx]"].inputs_resolved
    assert [x["eth"] for x in cr["lan_ifaces"]] == ["eth1", "eth2"]


def test_vyos_address_lines():
    assert render_lan_address("eth1", "10.0.0.1/24") == "set interfaces ethernet eth1 address '10.0.0.1/24'"
    assert render_lan_address("eth1.12", "10.0.0.1/24") == "set interfaces ethernet eth1 vif 12 address '10.0.0.1/24'"


def test_the_proxmox_nic_string_carries_the_trunk(monkeypatch):
    from axrange.adapter_proxmox import rest

    seen: dict = {}

    class _Client:
        def request(self, method, path, body=None):
            seen["body"] = body

    class _Ctx:
        plan_id = "p"
        cluster = type("C", (), {"default_node": "px1"})()

    class _Op:
        scope = {"host": "hq-mx", "net": "users"}

    self = type("A", (), {"client": _Client()})()
    out = rest.RestBackend.op_attach_vm_to_switch_port(self, _Op(), {"vmid": 101, "nic_index": 1, "bridge_name": "axs1", "vlan_tag": None, "trunk_tags": [2, 3]}, _Ctx())
    assert out["ovs_port"] == "tap101i1"
    spec = seen["body"]["net1"]
    assert ",trunks=2;3," in spec and ",tag=" not in spec and spec.endswith("firewall=0")
    rest.RestBackend.op_attach_vm_to_switch_port(self, _Op(), {"vmid": 101, "nic_index": 1, "bridge_name": "axs1", "vlan_tag": 2, "trunk_tags": [3]}, _Ctx())
    assert ",trunks=3,tag=2," in seen["body"]["net1"]


def test_a_tap_on_a_trunked_leg_mirrors_only_its_vlan():
    from axrange.o2control.spans import resolve_sessions
    from axrange.planner.inventory import HostNet, SwitchPortInfo

    port = SwitchPortInfo(port="P1", mode="trunk", vlans=["users", "voice"], far={"kind": "router", "device": "hq-mx", "leg": 0}, ovs_port="tap101i1")
    sw = type("S", (), {"name": "telstar", "bridge": "axs1", "ports": [port], "vlans": {"users": 2, "voice": 3}})()
    host = type("H", (), {"host_id": "hq-mx", "vmid": 101, "nets": [HostNet(net_id="users", nic_index=1, switch="telstar", port="P1"), HostNet(net_id="voice", nic_index=1, switch="telstar", port="P1")]})()
    twin = type("T", (), {"switches": [sw], "hosts": [host]})()
    _sdn, sessions = resolve_sessions([], {("hq-mx", "voice", 1): {"s1": "rx"}}, twin, validate_sensor=lambda b, s: None)
    assert [(s.vlans, s.vlan_tags, dict(s.src)) for s in sessions] == [(("voice",), (3,), {"tap101i1": "P1"})]


def test_the_inventory_lists_both_trunked_legs_on_the_one_nic(tmp_path):
    from axrange.planner import Executor, StateStore
    from axrange.planner.inventory import build_twin_inventory
    import importlib.util
    spec = importlib.util.spec_from_file_location("_nsw_tests", Path(__file__).parent / "test_native_switches.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _FakeAdapter = mod._FakeAdapter

    plan = _plan(_cfg())
    store = StateStore(str(tmp_path / "inv.db"))
    store.create_deploy(deploy_id="d1", scenario_id=plan.scenario_id, scenario_version=1,
                        scenario_schema_version=4, plan_id=plan.plan_id, ir_hash=plan.ir_hash,
                        placement=plan.placement, tier="te")
    adapter = _FakeAdapter()
    ex = Executor(plan, store, adapter, ClusterContext.single_node("px1", platform_caps=PROXMOX), config_backend=adapter,
                  deploy_id="d1", sleep_fn=lambda _: None)
    ex.persist_plan()
    assert ex.run().succeeded
    try:
        inv = build_twin_inventory(store, "d1")
    finally:
        store.close()
    legs = [(n.net_id, n.nic_index, n.switch, n.port) for n in next(h for h in inv.hosts if h.host_id == "hq-mx").nets if not n.external]
    assert legs == [("users", 1, "telstar", "P1"), ("voice", 1, "telstar", "P1")]
    p1 = next(p for p in inv.switches[0].ports if p.port == "P1")
    assert p1.mode == "trunk" and p1.vlans == ["users", "voice"] and p1.ovs_port


def test_access_facts_list_every_trunked_leg_address(tmp_path):
    """Live on dev45 (2026-11-30) the access record listed gw's office address only."""
    from axrange.planner.access import te_info_from_ops

    plan = _plan(_cfg())
    rows = []
    for op in plan.ops.values():
        if op.op_name in ("attach-vm-to-switch-port", "attach-vm-to-vnet") and op.scope.get("host") == "hq-mx":
            rows.append(type("R", (), {"op_name": op.op_name, "scope_json": __import__("json").dumps(op.scope),
                                       "inputs_resolved_json": __import__("json").dumps(op.inputs_resolved),
                                       "outputs_json": "{}", "status": "completed"})())
    info = te_info_from_ops(rows, scenario_id="unit-trunk", plan_id=plan.plan_id)
    assert set(next(h for h in info.hosts if h.host_id == "hq-mx").ips) == {"users", "voice"}
