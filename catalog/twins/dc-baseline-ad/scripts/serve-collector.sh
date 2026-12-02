#!/bin/sh
# dc-baseline-ad -- mon01: the syslog + NTP collector.
#
#   rsyslog on 514/udp + 514/tcp, one file per sending host under
#   /var/log/remote/ (every Linux host in the twin forwards here).
#   chrony serving time to 10.200.0.0/16 (every Linux host syncs here); it
#   keeps its own upstream pool, and `local stratum 8` keeps serving if the
#   upstream is unreachable.
#
# Delivered as an `install: [{script: ...}]` action (OP-APP-030), in-guest as root.
#   serve-collector.sh                install (idempotent)
#   serve-collector.sh --healthcheck  exit 0 only when rsyslog + chrony listen
set -eu
umask 022

AXR_RESOLVER_IP=10.200.2.11

axr_pkg() {
    _missing=""
    for _p in "$@"; do
        dpkg-query -W -f='${Status}' "$_p" 2>/dev/null | grep -q '^install ok installed$' \
            || _missing="$_missing $_p"
    done
    if [ -n "$_missing" ]; then
        DEBIAN_FRONTEND=noninteractive apt-get update -qq
        # shellcheck disable=SC2086
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends $_missing
    fi
}
axr_unit() {
    systemctl enable "$1" >/dev/null 2>&1 || true
    systemctl restart "$1"
    sleep 1
    systemctl is-active --quiet "$1" || { systemctl status --no-pager --full "$1" >&2 || true
        echo "axr-serve: unit '$1' did not start" >&2; exit 1; }
}
axr_die() { echo "axr-serve: $*" >&2; exit 1; }

if [ "${1:-}" = "--healthcheck" ]; then
    _rc=0
    for _u in rsyslog chrony; do
        systemctl is-active --quiet "$_u" && echo "ok   unit $_u" || { echo "FAIL unit $_u"; _rc=1; }
    done
    ss -lnu | awk '{print $4}' | grep -q ':514$' && echo "ok   listener udp/514" || { echo "FAIL listener udp/514"; _rc=1; }
    ss -lnt | awk '{print $4}' | grep -q ':514$' && echo "ok   listener tcp/514" || { echo "FAIL listener tcp/514"; _rc=1; }
    ss -lnu | awk '{print $4}' | grep -q ':123$' && echo "ok   listener udp/123" || { echo "FAIL listener udp/123"; _rc=1; }
    exit "$_rc"
fi

axr_pkg rsyslog chrony

mkdir -p /var/log/remote
cat > /etc/rsyslog.d/10-axr-collector.conf <<'AXR_RSYS_EOF'
# dc-baseline-ad -- written by serve-collector.sh; do not hand-edit.
module(load="imudp")
module(load="imtcp")
template(name="AxrPerHost" type="string" string="/var/log/remote/%HOSTNAME%.log")
ruleset(name="axr-remote") {
    action(type="omfile" dynaFile="AxrPerHost")
    stop
}
input(type="imudp" port="514" ruleset="axr-remote")
input(type="imtcp" port="514" ruleset="axr-remote")
AXR_RSYS_EOF
cat > /etc/logrotate.d/axr-remote <<'AXR_LR_EOF'
/var/log/remote/*.log {
    daily
    rotate 3
    compress
    missingok
    notifempty
    postrotate
        /usr/lib/rsyslog/rsyslog-rotate
    endscript
}
AXR_LR_EOF
axr_unit rsyslog

mkdir -p /etc/chrony/conf.d
cat > /etc/chrony/conf.d/axr-server.conf <<'AXR_CHRONY_EOF'
# dc-baseline-ad -- written by serve-collector.sh; do not hand-edit.
allow 10.200.0.0/16
local stratum 8
AXR_CHRONY_EOF
axr_unit chrony

ss -lnu | awk '{print $4}' | grep -q ':514$' || axr_die "rsyslog is not listening on udp/514"
ss -lnu | awk '{print $4}' | grep -q ':123$' || axr_die "chrony is not serving udp/123"

if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
    systemctl disable --now systemd-resolved
fi
rm -f /etc/resolv.conf
# dns01 first; 1.1.1.1 as fallback because hosts are provisioned one at a time and
# dns01 may not be up yet (a later apt -- e.g. the default node-exporter install --
# otherwise hangs on name resolution; measured on the first deploy, 2026-12-02).
printf 'nameserver %s\nnameserver 1.1.1.1\noptions timeout:2 attempts:2\nsearch svc.axr.lab corp.axr.lab\n' "$AXR_RESOLVER_IP" > /etc/resolv.conf

echo "axr-serve: collector ready (syslog 514/udp+tcp -> /var/log/remote; NTP 123/udp for 10.200.0.0/16)"
