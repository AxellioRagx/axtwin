#!/usr/bin/env bash
# Provision (or re-provision) the lab-mgmt proxy from the orchestrator (ragx-dev).
#   o2/lab-proxy/provision.sh <proxy-corp-ip>
# Idempotent. Renders the templates here from lab.env, pushes them, validates each
# (nginx -t, sshd -t, nft -c) before anything is activated. Secrets never enter the repo:
# the PKI and the generated passwords/TOTP seed live in ~/.axrange/lab-pki (0700).
# Design: docs/design/twin-egress-containment.md (D3).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
proxy=${1:?usage: provision.sh <proxy-corp-ip>}
pki=${AXR_LAB_PKI:-$HOME/.axrange/lab-pki}
# shellcheck source=lab.env
. "$here/lab.env"
for f in ca.crt proxy.crt proxy.key; do [ -f "$pki/$f" ] || { echo "missing $pki/$f" >&2; exit 2; }; done

work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
orch_re=${ORCHESTRATOR_IP//./\\.}
render() {
  sed -e "s|@LAB_NET@|$LAB_NET|g" -e "s|@PROXY_LAB_IP@|$PROXY_LAB_IP|g" \
      -e "s|@O2_HOST_IP@|$O2_HOST_IP|g" -e "s|@XPRESS_B_IP@|$XPRESS_B_IP|g" \
      -e "s|@XPRESS_A_IP@|$XPRESS_A_IP|g" -e "s|@ORCHESTRATOR_IP@|$ORCHESTRATOR_IP|g" \
      -e "s|@ORCHESTRATOR_RE@|$orch_re|g" "$here/$1" > "$work/$1"
  if grep -q '@[A-Z_]*@' "$work/$1"; then echo "unrendered token in $1" >&2; exit 2; fi
}
for f in nginx-lab.conf nftables-lab.nft sshd-lab.conf chrony-lab.conf sysctl-lab.conf; do render "$f"; done
cp "$pki/ca.crt" "$pki/proxy.crt" "$pki/proxy.key" "$work/"

# Prometheus basic-auth password (the backend has no login of its own).
if [ ! -f "$pki/prometheus.password" ]; then
  (umask 077; openssl rand -base64 18 | tr -d '/+=' > "$pki/prometheus.password")
fi
cp "$pki/prometheus.password" "$work/"
cp "$HOME/.ssh/id_ed25519.pub" "$work/jump.pub"

ssh_p() { ssh -o BatchMode=yes "axadmin@$proxy" "$@"; }
tar -C "$work" -cf - . | ssh_p 'rm -rf /tmp/axr-lab && mkdir -m 700 /tmp/axr-lab && tar -C /tmp/axr-lab -xf -'

ssh_p 'sudo bash -s' <<'REMOTE'
set -euo pipefail
s=/tmp/axr-lab
install -d -m 0750 -o root -g www-data /etc/axr-lab-proxy
install -m 0644 $s/ca.crt $s/proxy.crt /etc/axr-lab-proxy/
install -m 0640 -g www-data $s/proxy.key /etc/axr-lab-proxy/proxy.key
htpasswd -iBc /etc/axr-lab-proxy/prometheus.htpasswd ops < $s/prometheus.password 2>/dev/null
chgrp www-data /etc/axr-lab-proxy/prometheus.htpasswd; chmod 0640 /etc/axr-lab-proxy/prometheus.htpasswd

# sysctl first: no forwarding, no IPv6 on the lab leg.
install -m 0644 $s/sysctl-lab.conf /etc/sysctl.d/90-axr-lab.conf
sysctl -q --system

# nftables: validate, then load and persist.
nft -c -f $s/nftables-lab.nft
install -m 0755 $s/nftables-lab.nft /etc/nftables.conf
systemctl enable -q nftables
nft -f /etc/nftables.conf

# chrony serves the lab.
install -m 0644 $s/chrony-lab.conf /etc/chrony/conf.d/axr-lab.conf
systemctl restart chrony

# nginx: only our site.
rm -f /etc/nginx/sites-enabled/default
install -m 0644 $s/nginx-lab.conf /etc/nginx/conf.d/axr-lab.conf
nginx -t -q
systemctl reload-or-restart nginx

# jump account: no shell, ragx-dev key, TOTP seed generated once.
id jump >/dev/null 2>&1 || useradd -m -s /usr/sbin/nologin jump
install -d -m 0700 -o jump -g jump /home/jump/.ssh
install -m 0600 -o jump -g jump $s/jump.pub /home/jump/.ssh/authorized_keys.orchestrator
touch /home/jump/.ssh/authorized_keys.operators
chown jump:jump /home/jump/.ssh/authorized_keys.operators; chmod 0600 /home/jump/.ssh/authorized_keys.operators
cat /home/jump/.ssh/authorized_keys.orchestrator /home/jump/.ssh/authorized_keys.operators \
  > /home/jump/.ssh/authorized_keys
chown jump:jump /home/jump/.ssh/authorized_keys; chmod 0600 /home/jump/.ssh/authorized_keys
if [ ! -f /home/jump/.google_authenticator ]; then
  su -s /bin/sh jump -c 'google-authenticator -t -d -f -r 3 -R 30 -w 3 -Q NONE -q -s /home/jump/.google_authenticator'
fi
# PAM for sshd: TOTP instead of a password prompt.
if ! grep -q pam_google_authenticator /etc/pam.d/sshd; then
  sed -i 's/^@include common-auth/#@include common-auth  # axr-lab: TOTP replaces passwords/' /etc/pam.d/sshd
  sed -i '1i auth required pam_google_authenticator.so' /etc/pam.d/sshd
fi
install -m 0644 $s/sshd-lab.conf /etc/ssh/sshd_config.d/10-axr-lab.conf
sshd -t
systemctl reload ssh; sleep 2
rm -rf $s
echo AXR_LAB_PROXY_OK
REMOTE

# The TOTP seed goes to the operator's PKI dir, never the repo.
# Fetched to a temp file and kept only if non-empty: a failed fetch must never leave an
# empty seed behind that later runs then skip (2026-12-08: the first run hit the sshd
# reload race, and the operator enrolled an empty secret).
if [ ! -s "$pki/jump.totp" ]; then
  (umask 077; ssh_p 'sudo head -1 /home/jump/.google_authenticator' > "$pki/jump.totp.tmp") \
    && [ -s "$pki/jump.totp.tmp" ] && mv -f "$pki/jump.totp.tmp" "$pki/jump.totp" \
    || { rm -f "$pki/jump.totp.tmp"; echo "could not fetch the jump TOTP seed; re-run" >&2; exit 3; }
fi
echo "provisioned $proxy; secrets in $pki (prometheus.password, jump.totp, ops.p12[.password])"
