#!/bin/sh
# caldera-c2 (twin-egress-containment D5): turn a clone of o2-host into the
# dedicated, adversary-facing CALDERA box. Run ON the box as root (e.g. via the
# guest agent, see README.md), with its lab-mgmt NIC still link_down:
#   C2_LAB_IP=10.255.240.11 C2_LAB_MAC=bc:24:11:3a:dd:c3 PROXY_LAB_IP=10.255.240.1 sh setup.sh
# Idempotent. Twin legs (c2* interfaces) are added later by `attach-c2-leg`.
# Needs c2-filter.py beside it (copied to /opt/axr-c2/) and Caldera's
# conf/local.yml already in the conf volume (lockdown.sh): Caldera runs without
# --insecure, so it reads local.yml, not the stock default.yml.
set -e
: "${C2_LAB_IP:?}" "${C2_LAB_MAC:?}" "${PROXY_LAB_IP:?}"
cd /
# 1. Nothing but Caldera; no orchestrator credential (R9).
systemctl disable --now axr-o2.service >/dev/null 2>&1 || true
docker rm -f axr-prometheus axr-caldera >/dev/null 2>&1 || true
docker image rm prom/prometheus:v3.1.0 busybox:latest >/dev/null 2>&1 || true
for v in $(docker volume ls -q | grep -v '_caldera-'); do docker volume rm "$v" >/dev/null 2>&1 || true; done
rm -f /etc/systemd/system/axr-o2.service
rm -rf /opt/axr-o2
mkdir -p /opt/axr-c2
here=$(cd "$(dirname "$0")" && pwd)
[ "$here/c2-filter.py" = /opt/axr-c2/c2-filter.py ] || install -m 0644 "$here/c2-filter.py" /opt/axr-c2/c2-filter.py
[ -s /var/lib/docker/volumes/axrange-observability_caldera-conf/_data/local.yml ] || {
  echo "no conf/local.yml in the caldera-conf volume: run lockdown.sh first" >&2; exit 2; }
cat > /opt/axr-c2/docker-compose.yml <<'Y'
# caldera-c2 (twin-egress-containment D5). Host networking: the box keeps
# ip_forward=0 and /etc/axr-host-fw.nft filters per interface: Caldera's 8888
# (UI + API + contact) from the lab proxy only; the twin legs reach only the
# agent filter on 8889, which passes the contact paths to 127.0.0.1:8888.
name: axr-c2
services:
  caldera:
    image: axrange/caldera:5.3.0
    container_name: axr-caldera
    restart: unless-stopped
    network_mode: host
    # Explicit: an empty command would fall back to the image's CMD, --insecure
    # (stock default.yml credentials). `local` reads conf/local.yml.
    command: ["--environment", "local"]
    volumes:
      - caldera-data:/usr/src/app/data
      - caldera-conf:/usr/src/app/conf
  c2-filter:
    image: axrange/caldera:5.3.0
    container_name: axr-c2-filter
    restart: unless-stopped
    network_mode: host
    entrypoint: ["python3", "/filter/c2-filter.py"]
    command: []
    user: "65534:65534"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    volumes:
      - /opt/axr-c2/c2-filter.py:/filter/c2-filter.py:ro
volumes:
  caldera-data: { external: true, name: axrange-observability_caldera-data }
  caldera-conf: { external: true, name: axrange-observability_caldera-conf }
Y
cat > /etc/systemd/system/axr-c2.service <<'U'
[Unit]
Description=Caldera C2 (twin-egress-containment D5)
Requires=docker.service
After=docker.service axr-host-fw.service
[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/axr-c2
ExecStart=/usr/bin/docker compose up -d
ExecStop=/usr/bin/docker compose stop
[Install]
WantedBy=multi-user.target
U
# 2. No forwarding, no Docker NAT, no IPv6.
cat > /etc/docker/daemon.json <<'J'
{ "iptables": false, "ip6tables": false, "ip-forward": false, "bridge": "none" }
J
cat > /etc/sysctl.d/99-axr-c2.conf <<'C'
net.ipv4.ip_forward = 0
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
net.ipv4.conf.all.rp_filter = 1
C
sysctl -q --system >/dev/null
# 3. lab-mgmt leg: this clone's MAC, its own address.
cat > /etc/netplan/60-axr-lab.yaml <<N
# lab-mgmt (twin-egress-containment D3/D5): static, NO default route, no DNS.
network:
  version: 2
  ethernets:
    eth0:
      match: {macaddress: "$C2_LAB_MAC"}
      set-name: eth0
      dhcp4: false
      dhcp6: false
      accept-ra: false
      link-local: []
      addresses: [$C2_LAB_IP/24]
N
chmod 600 /etc/netplan/60-axr-lab.yaml
# 4. Default deny both ways. C2 legs are named c2* (netplan set-name).
cat > /etc/axr-host-fw.nft <<F
#!/usr/sbin/nft -f
# caldera-c2 firewall (twin-egress-containment D5). In: SSH + Caldera (8888)
# from the lab proxy ($PROXY_LAB_IP) on eth0; on the twin legs (c2*) only the
# agent filter (8889). Out: replies only. Forward: nothing.
table inet axr_host
delete table inet axr_host
table inet axr_host {
  set c2_tcp { type inet_service; elements = { 8889 } }
  chain input {
    type filter hook input priority filter; policy drop;
    iif "lo" accept
    ct state established,related accept
    ct state invalid drop
    iifname "eth0" ip saddr $PROXY_LAB_IP tcp dport { 22, 8888 } accept
    iifname "eth0" ip saddr $PROXY_LAB_IP icmp type echo-request accept
    iifname "c2*" tcp dport @c2_tcp accept
    iifname "c2*" icmp type echo-request accept
    counter log prefix "axr-c2-in-drop " limit rate 6/minute drop
  }
  chain forward {
    type filter hook forward priority filter; policy drop;
  }
  chain output {
    type filter hook output priority filter; policy drop;
    oif "lo" accept
    ct state established,related accept
    counter log prefix "axr-c2-out-drop " limit rate 6/minute
    reject with icmpx admin-prohibited
  }
}
F
hostnamectl set-hostname caldera-c2
systemctl daemon-reload
systemctl enable axr-c2.service >/dev/null 2>&1
systemctl restart docker
nft -f /etc/axr-host-fw.nft
docker network prune -f >/dev/null 2>&1 || true
netplan apply
systemctl restart axr-c2.service
echo C2_SETUP_OK
