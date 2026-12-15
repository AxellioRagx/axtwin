#!/usr/bin/env bash
# Install the CALDERA MCP server, sandboxed, ON THE ORCHESTRATOR (ragx-dev):
#   o2/caldera-c2/mcp/setup-mcp.sh [proxy_corp_ip]     (default 10.80.72.15)
#
# This does NOT touch the caldera-c2 box. It stands up the third-party
# `caldera-mcp` package under a confined system user that reaches CALDERA through
# the lab proxy (ragx-dev is sign-in-exempt, lab-proxy README §3.1), exposes a
# delete-guarded tool surface over stdio for Claude Code, and locks the service
# user's egress to the proxy's CALDERA port only. Design rationale (why here and
# not on the box): docs/design/twin-egress-containment.md §8.5 and README.md
# beside this script.
#
# Idempotent. Requires: run as a user with sudo; internet (corp-side, for pip);
# ~/.axrange/lab-pki/caldera.env (CALDERA_API_KEY_RED) and ca.crt present.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
proxy_ip=${1:-10.80.72.15}
svc=axrcaldmcp
home_dir=/opt/axr-caldera-mcp
pki=${AXR_LAB_PKI:-$HOME/.axrange/lab-pki}
caldera_env=$pki/caldera.env
ca_src=$pki/ca.crt
mcp_version=${CALDERA_MCP_VERSION:-0.1.2}
nft_file=/etc/nftables/axr-caldmcp-egress.nft

[ -s "$caldera_env" ] || { echo "missing $caldera_env (run o2/caldera-c2/apply.sh first)" >&2; exit 2; }
[ -s "$ca_src" ]      || { echo "missing $ca_src" >&2; exit 2; }
command -v python3 >/dev/null || { echo "python3 required" >&2; exit 2; }

echo ">> confined service user $svc"
id "$svc" >/dev/null 2>&1 || sudo useradd --system --home-dir "$home_dir" --create-home --shell /usr/sbin/nologin "$svc"
sudo install -d -m 0750 -o "$svc" -g "$svc" "$home_dir"

# Egress lock, if already present, blocks pip. Drop it for the install, reapply below.
sudo nft delete table inet axr_caldmcp_egress 2>/dev/null || true

echo ">> venv + caldera-mcp==$mcp_version"
sudo -u "$svc" bash -s "$mcp_version" <<'EOS'
set -e
ver=$1
cd /opt/axr-caldera-mcp
[ -d venv ] || python3 -m venv venv
. venv/bin/activate
python -m pip install -q --upgrade pip
python -m pip install -q "caldera-mcp==${ver}"
EOS

echo ">> private CA for TLS trust"
sudo install -m 0644 -o "$svc" -g "$svc" "$ca_src" "$home_dir/ca.crt"

echo ">> isolated env file (red API key via stdin, never argv/logs)"
rk=$(grep -E '^CALDERA_API_KEY_RED=' "$caldera_env" | cut -d= -f2- | tr -d "\"' \n")
printf 'CALDERA_URL=https://%s:8888\nCALDERA_API_KEY=%s\nREQUESTS_CA_BUNDLE=%s/ca.crt\n' \
  "$proxy_ip" "$rk" "$home_dir" | sudo -u "$svc" tee "$home_dir/caldera-mcp.env" >/dev/null
unset rk
sudo chown "$svc:$svc" "$home_dir/caldera-mcp.env"; sudo chmod 600 "$home_dir/caldera-mcp.env"

echo ">> guard.py + launcher"
sudo install -m 0640 -o "$svc" -g "$svc" "$here/guard.py" "$home_dir/guard.py"
sudo -u "$svc" tee "$home_dir/run.sh" >/dev/null <<'SH'
#!/usr/bin/env bash
# caldera-mcp launcher (confined user axrcaldmcp). stdio for Claude Code.
# Serves the delete-guarded surface (read + run, no delete).
set -euo pipefail
cd /opt/axr-caldera-mcp
set -a; . /opt/axr-caldera-mcp/caldera-mcp.env; set +a
exec /opt/axr-caldera-mcp/venv/bin/python guard.py
SH
sudo chown "$svc:$svc" "$home_dir/run.sh"; sudo chmod 750 "$home_dir/run.sh"

echo ">> egress lock: $svc may reach only $proxy_ip:8888"
sudo install -d -m 0755 /etc/nftables
sudo tee "$nft_file" >/dev/null <<NFT
#!/usr/sbin/nft -f
# Confine egress of the caldera-mcp service user ($svc) to the lab proxy CALDERA
# port only. Skuid-scoped: all other users/traffic untouched. Idempotent
# (declare-delete-recreate). Rendered by o2/caldera-c2/mcp/setup-mcp.sh.
# Remove: nft delete table inet axr_caldmcp_egress
table inet axr_caldmcp_egress
delete table inet axr_caldmcp_egress
table inet axr_caldmcp_egress {
  chain out {
    type filter hook output priority 0; policy accept;
    meta skuid != "$svc" accept
    oif "lo" accept
    ip daddr $proxy_ip tcp dport 8888 accept
    counter log prefix "axr-caldmcp-egress-drop " limit rate 6/minute reject with icmpx admin-prohibited
  }
}
NFT
sudo tee /etc/systemd/system/axr-caldmcp-egress.service >/dev/null <<U
[Unit]
Description=Egress confinement for caldera-mcp service user ($svc)
After=network-pre.target
Before=network.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $nft_file
ExecStop=/usr/sbin/nft delete table inet axr_caldmcp_egress
[Install]
WantedBy=multi-user.target
U
sudo systemctl daemon-reload
sudo systemctl enable --now axr-caldmcp-egress.service >/dev/null

echo ">> register with Claude Code (user scope), if available and not present"
if command -v claude >/dev/null; then
  if claude mcp get caldera >/dev/null 2>&1; then
    echo "   already registered (claude mcp get caldera)"
  else
    claude mcp add --scope user caldera -- sudo -u "$svc" "$home_dir/run.sh"
  fi
else
  echo "   'claude' not on PATH; register manually:"
  echo "   claude mcp add --scope user caldera -- sudo -u $svc $home_dir/run.sh"
fi

echo "OK: CALDERA MCP installed. Health: claude mcp get caldera"
