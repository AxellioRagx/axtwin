#!/usr/bin/env bash
# Apply the caldera-c2 box config from the orchestrator (ragx-dev), through
# dev45's guest agent (the box admits SSH from the lab proxy only):
#   o2/caldera-c2/apply.sh [vmid]          (default 122)
# Idempotent: ships setup.sh, lockdown.sh and c2-filter.py to /opt/axr-c2,
# writes Caldera's local.yml from ~/.axrange/lab-pki/caldera.env (generated on
# first run, 0600, never in the repo), then runs setup.sh. Design:
# docs/design/twin-egress-containment.md §8.5.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=../lab-proxy/lab.env
. "$here/../lab-proxy/lab.env"
vmid=${1:-122}
pve=${AXR_PVE_SSH:-root@10.80.76.108}
sec=${AXR_LAB_PKI:-$HOME/.axrange/lab-pki}/caldera.env
if [ ! -s "$sec" ]; then
  ( umask 077
    gen() { python3 -c 'import secrets; print(secrets.token_urlsafe(18))'; }
    { for v in CALDERA_PW_ADMIN CALDERA_PW_RED CALDERA_PW_BLUE CALDERA_API_KEY_RED CALDERA_API_KEY_BLUE; do
        echo "$v=$(gen)"; done; } > "$sec" )
  echo "generated $sec"
fi
ssh_p() { ssh -o BatchMode=yes "$pve" "$@"; }
mac=$(ssh_p "qm config $vmid" | sed -n 's/^net0: [a-z0-9]*=\([^,]*\),.*/\1/p' | tr 'A-F' 'a-f')
[ -n "$mac" ] || { echo "no net0 MAC on vmid $vmid" >&2; exit 2; }
bundle=$(tar -C "$here" -czf - setup.sh lockdown.sh c2-filter.py | base64 -w0)
secrets_b64=$(base64 -w0 < "$sec")
remote="set -e; mkdir -p /opt/axr-c2; echo $bundle | base64 -d | tar -C /opt/axr-c2 -xzf -; \
umask 077; echo $secrets_b64 | base64 -d > /root/.axr-caldera.env; set -a; . /root/.axr-caldera.env; set +a; \
rm -f /root/.axr-caldera.env; sh /opt/axr-c2/lockdown.sh; \
C2_LAB_IP=$CALDERA_C2_IP C2_LAB_MAC=$mac PROXY_LAB_IP=$PROXY_LAB_IP sh /opt/axr-c2/setup.sh"
ssh_p "qm guest exec $vmid --timeout 600 -- sh -c $(printf %q "$remote")" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(d.get("out-data", ""), d.get("err-data", ""), sep="")
sys.exit(d.get("exitcode", 1))'
