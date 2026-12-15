"""D13 `te window provision --from-twin`: the FULL install set (packages, then
the Linux serve-*.sh scripts offline over QGA) under the open window. Unit tests
with mocks only -- no Proxmox, no QGA."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from axrange.adapter_proxmox.config import AdapterConfig
from axrange.adapter_proxmox.rest import RestBackend
from axrange.cli import main as climain
from axrange.cli.main import _build_parser as build_parser
from axrange.o2control.window import HostProvisionSpec, run_provisioning_window
from axrange.planner import StateStore
from axrange.planner.executor import AdapterError

sys.path.insert(0, str(Path(__file__).parent))
from test_cli_window import TWIN, _FakeBackend, _patch_key, _row  # noqa: E402
from test_window_xor import (  # noqa: E402
    _FakeStore, _FakeWindowBackend, _add_twin_with_router, _patch_key as _px_patch_key,
)

FIXTURES = Path(__file__).parent / "fixtures"


# ---- run_provisioning_window: scripts after packages ------------------------
class _ScriptBackend(_FakeWindowBackend):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.scripts = []
        self.fail_script = False

    def install_packages(self, **kw):
        self.calls.append(("pkgs", kw["vmid"]))
        return super().install_packages(**kw)

    def run_guest_script(self, **kw):
        self.calls.append(("script", kw["vmid"], kw["name"]))
        self.scripts.append(kw)
        if self.fail_script:
            raise AdapterError("script boom", error_class="script-failed")
        return "ran"


def test_scripts_run_after_packages_per_host(monkeypatch):
    _px_patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _ScriptBackend()
    spec = HostProvisionSpec(
        packages=["bind9"], scripts=[{"name": "dns-serve.sh", "content": "#!/bin/sh\n"}],
    )
    res = run_provisioning_window(
        st, TWIN_X, backend=be, node="dev45", host_packages={7001: spec, 7002: ["nginx"]},
    )
    assert be.calls == [("pkgs", 7001), ("script", 7001, "dns-serve.sh"), ("pkgs", 7002)]
    assert res.hosts[0].scripts_run == ["dns-serve.sh"] and res.hosts[1].scripts_run == []
    assert res.to_dict()["hosts"][0]["scripts_run"] == ["dns-serve.sh"]
    assert len(be.detached) == 1


TWIN_X = "corp-hq-trex-f513b88d"


def test_failing_script_still_closes_window_and_propagates(monkeypatch):
    _px_patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _ScriptBackend()
    be.fail_script = True
    spec = HostProvisionSpec(packages=[], scripts=[{"name": "s.sh", "content": "x"}])
    with pytest.raises(AdapterError):
        run_provisioning_window(
            st, TWIN_X, backend=be, node="dev45", host_packages={7001: spec},
        )
    assert len(be.detached) == 1
    assert {k["vmid"] for k in be.sources_removed} == {7001}


def test_bare_list_is_packages_only(monkeypatch):
    _px_patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()  # has NO run_guest_script: a bare list must never call it
    res = run_provisioning_window(
        st, TWIN_X, backend=be, node="dev45", host_packages={7001: ["bind9"]},
    )
    assert be.packages_installed[0]["packages"] == ["bind9"]
    assert res.hosts[0].scripts_run == []


# ---- RestBackend.run_guest_script -------------------------------------------
def _fake_ga(monkeypatch, exit_code, out=""):
    import axrange.adapter_proxmox.guest_agent as ga_mod
    from axrange.adapter_proxmox.guest_agent import GuestExecResult

    rec = {"writes": [], "execs": []}

    class _GA:
        def __init__(self, client, node, **kw): pass
        def wait_ready(self, vmid, *, timeout_s=300): pass

        def write_file(self, vmid, path, content, mode="0644"):
            rec["writes"].append((vmid, path, content, mode))

        def exec(self, vmid, argv, *, timeout_s=300):
            rec["execs"].append(argv)
            if argv[0] == "mkdir":
                return GuestExecResult(0, "", "")
            return GuestExecResult(exit_code, out, "")

    monkeypatch.setattr(ga_mod, "GuestAgent", _GA)
    return rec


def test_run_guest_script_writes_0755_and_execs(monkeypatch):
    rec = _fake_ga(monkeypatch, 0)
    be = RestBackend(AdapterConfig(), client=object())
    assert be.run_guest_script(node="n", vmid=7, name="web/serve.sh", content="#!/bin/sh\n") == "ran"
    (vmid, path, content, mode), = rec["writes"]
    assert (vmid, mode, content) == (7, "0755", "#!/bin/sh\n")
    assert path.endswith("/web-serve.sh")
    assert rec["execs"][-1] == [path]


@pytest.mark.parametrize("code,hint", [(1, False), (126, True), (127, True)])
def test_run_guest_script_nonzero_raises(monkeypatch, code, hint):
    _fake_ga(monkeypatch, code, "oops")
    be = RestBackend(AdapterConfig(), client=object())
    with pytest.raises(AdapterError) as ei:
        be.run_guest_script(node="n", vmid=7, name="s.sh", content="x")
    assert ("shebang" in str(ei.value)) is hint
    assert f"exited {code}" in str(ei.value)


# ---- CLI --from-twin ---------------------------------------------------------
_SCEN = """\
scenario_schema_version: 1
scenario:
  id: ft-demo
  version: 1
layers:
  infra:
    networks:
      - {id: corp, cidr: 10.10.0.0/24, vlan: 10, gateway: 10.10.0.1}
    nodes:
      - id: h-a
        kind: host
        nets: [{net: corp, ip: 10.10.0.10}]
        image: debian-12-cloud@v1
        requires: [linux]
        resources: {cpu: 1, ram: 1Gi, disk: 10Gi}
      - id: h-w
        kind: host
        nets: [{net: corp, ip: 10.10.0.11}]
        image: windows-server-2022@v1
        requires: [windows]
        resources: {cpu: 2, ram: 4Gi, disk: 40Gi}
  apps:
    - id: web
      install:
        - {pkg: nginx}
        - {script: ./serve-web.sh}
    - id: win
      install:
        - {script: ./setup.ps1}
  activity: []
bindings:
  - {app: web, host: h-a}
  - {app: win, host: h-w}
"""


def _fixture_dir(tmp_path):
    d = tmp_path / "twin"
    d.mkdir()
    (d / "te.yaml").write_text(_SCEN)
    (d / "serve-web.sh").write_text("#!/bin/sh\necho serving\n")
    (d / "setup.ps1").write_text("Write-Host hi\n")
    return d


def _seed_hosts(db):
    store = StateStore(str(db))
    try:
        store.create_deploy(
            deploy_id=TWIN, scenario_id="ft-demo", scenario_version=1,
            scenario_schema_version=1, plan_id=TWIN, ir_hash="h", placement={},
        )
        store.insert_ops(TWIN, [
            _row(TWIN, "c-edge", "clone-vm", {"host": "edge"}, outputs={"vmid": 4242}),
            _row(TWIN, "op-cr", "configure-router", {"host": "edge"},
                 inputs={"egress": {"phase": "measure"}},
                 outputs={"configured": True, "egress_phase": "measure"}),
            _row(TWIN, "c-a", "clone-vm", {"host": "h-a"}, outputs={"vmid": 7001}),
            _row(TWIN, "c-w", "clone-vm", {"host": "h-w"}, outputs={"vmid": 7002}),
        ])
    finally:
        store.close()


@pytest.fixture
def planner(monkeypatch):
    """Real validate + build_plan; only the adapter-config load is replaced."""
    import axrange.api.service as svc
    from axrange.ir.parser import parse_ir
    from axrange.planner import build_plan
    from axrange.planner.cluster import ClusterContext
    from axrange.planner.entry import PlanBuildResult

    def _bp(scenario_path, manifests, *, adapter_config, target_node=None, tier="te",
            scenario_dir=None):
        parsed = parse_ir(path=str(scenario_path))
        plan = build_plan(parsed.ir, manifests, ClusterContext.single_node("dev45"),
                          raw_ir=parsed.raw, scenario_dir=scenario_dir)
        return PlanBuildResult(plan=plan, cfg=None, ctx=None, ir=parsed.ir, raw=parsed.raw)

    monkeypatch.setattr(svc, "build_plan_and_ctx", _bp)


def _from_twin_args(db, te_yaml, *extra):
    return build_parser().parse_args([
        "te", "window", "provision", TWIN, "--from-twin", str(te_yaml),
        "--images", str(FIXTURES), "--db", str(db), "--node", "dev45", *extra,
    ])


def test_from_twin_plans_linux_pkgs_and_script_and_skips_windows(tmp_path, planner):
    d = _fixture_dir(tmp_path)
    plan = climain._plan_twin_te_yaml(
        None, TWIN, _from_twin_args(tmp_path / "x.db", d / "te.yaml"),
    )
    specs = climain._twin_install_specs(plan)
    assert set(specs) == {"h-a"}  # the Windows host (.ps1) is skipped
    assert specs["h-a"].packages == ["nginx"]
    assert [s["name"] for s in specs["h-a"].scripts] == ["web-serve-web.sh"]
    assert "echo serving" in specs["h-a"].scripts[0]["content"]


def test_from_twin_dry_run_opens_no_window(tmp_path, capsys, monkeypatch, planner):
    d = _fixture_dir(tmp_path)
    db = tmp_path / "state.db"
    _seed_hosts(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    rc = climain.cmd_te_window(_from_twin_args(db, d / "te.yaml", "--dry-run"), backend=be)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert be.attached == [] and be.packages_installed == []
    assert "vmid 7001: nginx; scripts: web-serve-web.sh" in out
    assert "7002" not in out


def test_from_twin_provisions_packages_then_script(tmp_path, capsys, monkeypatch, planner):
    d = _fixture_dir(tmp_path)
    db = tmp_path / "state.db"
    _seed_hosts(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    calls = []
    be.run_guest_script = lambda **kw: calls.append(("script", kw["vmid"], kw["name"])) or "ran"
    orig = be.install_packages
    be.install_packages = lambda **kw: calls.append(("pkgs", kw["vmid"])) or orig(**kw)
    rc = climain.cmd_te_window(_from_twin_args(db, d / "te.yaml", "--json"), backend=be)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert calls == [("pkgs", 7001), ("script", 7001, "web-serve-web.sh")]
    assert len(be.attached) == 1 and len(be.detached) == 1
    assert json.loads(out)["hosts"][0]["scripts_run"] == ["web-serve-web.sh"]


def test_from_twin_missing_file_is_status_2(tmp_path, capsys, monkeypatch):
    db = tmp_path / "state.db"
    _seed_hosts(db)
    rc = climain.cmd_te_window(
        _from_twin_args(db, tmp_path / "nope.yaml"), backend=_FakeBackend(),
    )
    assert rc == 2


def test_from_twin_twin_config_root_cleans_up_temp_file(tmp_path, planner, monkeypatch):
    """A te.yaml with a `twin_config:` root goes through the expand/temp-IR
    branch; that temp file must be removed (no `from-twin-*.yaml` leak)."""
    import glob
    import tempfile

    from ruamel.yaml import YAML
    import axrange.twinconfig.expand as expand_mod

    d = _fixture_dir(tmp_path)
    tc = d / "tc.yaml"  # parent is `d`, so ./serve-web.sh resolves
    tc.write_text("twin_config:\n  id: ft-demo\n")
    # `_plan_twin_te_yaml` imports expand_twin_config_raw from this module at call
    # time, so patching it here routes the call through the expand/temp-IR branch.
    # Return the plain IR the `planner` fixture already builds+validates, so only
    # the branch taken (temp file written then cleaned) differs.
    scen_ir = YAML(typ="safe").load(_SCEN)
    monkeypatch.setattr(expand_mod, "expand_twin_config_raw",
                        lambda raw, warnings: (scen_ir, {}))

    pat = str(Path(tempfile.gettempdir()) / "from-twin-*.yaml")
    before = set(glob.glob(pat))
    plan = climain._plan_twin_te_yaml(None, TWIN, _from_twin_args(tmp_path / "x.db", tc))
    assert set(glob.glob(pat)) == before  # no leaked temp file
    assert set(climain._twin_install_specs(plan)) == {"h-a"}
