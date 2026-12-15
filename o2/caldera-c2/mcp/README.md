# caldera-mcp: MCP access to CALDERA, sandboxed on the orchestrator

An MCP (Model Context Protocol) server that lets a Claude Code session on
ragx-dev drive the lab CALDERA over tools (list/run operations, agents,
abilities, adversaries). It wraps the third-party
[`caldera-mcp`](https://pypi.org/project/caldera-mcp/) package and reaches
CALDERA through the lab proxy. Design context:
`docs/design/twin-egress-containment.md` §8.5; access model: the lab-proxy
README (`o2/lab-proxy/README.md`) §3.1.

## Why it runs here and not on the CALDERA box

The caldera-c2 box (VM 122) is the D5 **adversary-facing, sacrificial** host: no
default route, no DNS, no apt; the design assumes a twin can pop it and must gain
nothing. Putting an LLM-driven, **write-capable** CALDERA API *on* that box would
(a) re-introduce the API-tasking capability the `c2-filter` deliberately strips
from the twin path, on the very host treated as hostile, and (b) require a new
published proxy port — net-new corp↔lab boundary surface — for zero access gain.

ragx-dev already reaches CALDERA's API directly: its corp IP is **exempt** from
the proxy's TOTP sign-in and client cert (lab-proxy §3.1). So the MCP server runs
here, talks to `https://<proxy>:8888/api/v2` with the generated red API key, and
the contained box is untouched. The one thing this keeps off ragx-dev's
privileged surface — the untrusted third-party package — is handled by the
sandbox below.

## Install / update

From ragx-dev (needs sudo; corp internet for pip; `~/.axrange/lab-pki/caldera.env`
and `ca.crt` present — i.e. `o2/caldera-c2/apply.sh` has run):

```sh
o2/caldera-c2/mcp/setup-mcp.sh [proxy_corp_ip]     # default 10.80.72.15
```

Idempotent. It installs under `/opt/axr-caldera-mcp/`, (re)applies the egress
lock, and registers the server with Claude Code at user scope if `claude` is on
PATH. Pin a different package version with `CALDERA_MCP_VERSION=… setup-mcp.sh`.

## What gets installed

| Path (on ragx-dev) | Role |
|---|---|
| system user `axrcaldmcp` (uid system, `/usr/sbin/nologin`, no sudo) | confines the third-party package: no shell, powerless if compromised |
| `/opt/axr-caldera-mcp/` (`0750`, owned by `axrcaldmcp`) | install root; not readable by other non-root users |
| `venv/` | `caldera-mcp` + `fastmcp` + `requests` |
| `caldera-mcp.env` (`0600`) | `CALDERA_URL`, `CALDERA_API_KEY` (red), `REQUESTS_CA_BUNDLE` — the key lives **only** here, never in Claude's config |
| `ca.crt` | the private lab CA, so `requests` trusts the proxy cert |
| `guard.py` | fronts `caldera-mcp` and removes the destructive `delete_*` tools |
| `run.sh` (`0750`) | sources the env, execs the guarded server over stdio |
| `/etc/nftables/axr-caldmcp-egress.nft` + `axr-caldmcp-egress.service` | egress lock: uid `axrcaldmcp` may reach **only** `<proxy>:8888` |

Claude Code launches it as `sudo -u axrcaldmcp /opt/axr-caldera-mcp/run.sh`
(stdio). The MCP endpoint is never on the network.

## Tool surface (delete-guarded: read + run, no delete)

15 tools, all prefixed `caldera_`:

- **Read:** `health_check`, `list_agents`/`get_agent`,
  `list_operations`/`get_operation`/`get_operation_results`,
  `list_abilities`/`get_ability`, `list_adversaries`/`get_adversary`
- **Run / author:** `create_operation` (defaults to **paused**),
  `set_operation_state` (running/paused/stop), `create_ability`,
  `create_adversary`, `update_adversary`
- **Removed by `guard.py`:** `delete_operation`, `delete_ability`,
  `delete_adversary` (`caldera-mcp` has no per-tool toggle, hence the wrapper).
  Deleting, when genuinely needed, is an out-of-band API call as the service
  user, not an MCP tool.

`create_operation` creates in `paused` state so you can review scope before
resuming with `set_operation_state … running`.

## Confinement — what it does and does not protect

- **Does:** isolates the untrusted package (distinct no-shell uid), keeps the red
  API key out of Claude's config, and caps the package's network egress to the
  CALDERA port alone (verified: `<proxy>:8888` allowed, any other dest rejected).
- **Does not:** protect against the operator — rocky has `NOPASSWD: ALL`, so the
  `sudo -u` drop is isolation of *code*, not a privilege boundary against you.

## Maintenance

- **Update the package:** the egress lock blocks the service user from PyPI by
  design. Re-running `setup-mcp.sh` handles this (it drops the lock for the pip
  step and reapplies it); don't `pip install` by hand without stopping
  `axr-caldmcp-egress` first.
- **Rotate the red key:** rotating `caldera.env` (delete + re-run
  `o2/caldera-c2/apply.sh`) then re-run `setup-mcp.sh` to refresh the env file.
- **CA rotation:** `setup-mcp.sh` re-copies `ca.crt`; re-run after a CA change.

## Remove

```sh
claude mcp remove caldera -s user
sudo systemctl disable --now axr-caldmcp-egress.service
sudo rm -f /etc/nftables/axr-caldmcp-egress.nft /etc/systemd/system/axr-caldmcp-egress.service
sudo userdel -r axrcaldmcp          # also removes /opt/axr-caldera-mcp
```

## Troubleshooting

| Symptom | Look at | Usual cause |
|---|---|---|
| `claude mcp get caldera` not Connected | `sudo -u axrcaldmcp /opt/axr-caldera-mcp/run.sh` by hand | env file missing/0600 wrong; venv broken; re-run `setup-mcp.sh` |
| Tool calls fail with TLS error | `REQUESTS_CA_BUNDLE` in `caldera-mcp.env`, `ca.crt` present | CA rotated; re-run `setup-mcp.sh` |
| Tool calls 401/empty | red key in `caldera.env` current? | key rotated; re-run `setup-mcp.sh` |
| Reads work, nothing executes | `list_agents` → `alive`? | agents not beaconing; operation stays paused/queued |
| pip step hangs/fails on re-run | `systemctl status axr-caldmcp-egress` | lock not dropped for pip — `setup-mcp.sh` does this; don't pip by hand under the lock |
| Tools absent in a session | restart the session | Claude Code loads MCP servers at session start |
