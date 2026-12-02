#!/bin/sh
# dc-baseline-ad -- dns01: the twin resolver (bind9).
#
#   svc.axr.lab ............ AUTHORITATIVE (the Linux side of the twin, below)
#   corp.axr.lab, _msdcs ... FORWARD ONLY -> dc01 (10.200.2.10, AD DS + DNS)
#   everything else ........ FORWARD ONLY -> public resolvers (uncontained twin;
#                            the routers masquerade to the lab LAN)
#
# dc01 forwards its own non-AD queries back here (prepare-dc.ps1); there is no
# loop because this host never forwards a non-AD name to dc01.
# DNSSEC validation is OFF: axr.lab is not a real delegation, so a validating
# resolver would mark the forwarded AD answers bogus.
#
# Delivered as an `install: [{script: ...}]` action (OP-APP-030), in-guest as root.
#   serve-resolver.sh                install (idempotent)
#   serve-resolver.sh --healthcheck  exit 0 only when bind answers both zones
set -eu
umask 022

AXR_ZONE=svc.axr.lab
AXR_DOMAIN=corp.axr.lab
AXR_DC_IP=10.200.2.10
AXR_SELF_IP=10.200.2.11
AXR_UPSTREAM="8.8.8.8; 1.1.1.1;"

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
    systemctl is-active --quiet named && echo "ok   unit named" || { echo "FAIL unit named"; _rc=1; }
    dig +short +time=2 +tries=1 @127.0.0.1 "web01.$AXR_ZONE" A | grep -q '^10\.' \
        && echo "ok   authoritative $AXR_ZONE" || { echo "FAIL authoritative $AXR_ZONE"; _rc=1; }
    dig +short +time=2 +tries=1 @127.0.0.1 "$AXR_DOMAIN" A | grep -q '[0-9]' \
        && echo "ok   forward $AXR_DOMAIN -> dc01" || { echo "FAIL forward $AXR_DOMAIN -> dc01 (is dc01 promoted?)"; _rc=1; }
    exit "$_rc"
fi

axr_pkg bind9 bind9-utils bind9-dnsutils

AXR_SERIAL="$(date -u +%Y%m%d)01"
cat > "/etc/bind/db.$AXR_ZONE" <<AXR_ZONE_EOF
\$TTL 300
@   IN SOA dns01.$AXR_ZONE. hostmaster.$AXR_ZONE. ( $AXR_SERIAL 3600 600 86400 300 )
    IN NS  dns01.$AXR_ZONE.
dns01     IN A     $AXR_SELF_IP
web01     IN A     10.200.0.11
web02     IN A     10.200.0.12
www       IN A     10.200.0.11
www       IN A     10.200.0.12
app       IN CNAME www
db01      IN A     10.200.1.10
files01   IN A     10.200.1.11
mon01     IN A     10.200.2.12
syslog    IN CNAME mon01
ntp       IN CNAME mon01
ops-ws01  IN A     10.200.3.11
ops-ws02  IN A     10.200.3.12
AXR_ZONE_EOF
named-checkzone "$AXR_ZONE" "/etc/bind/db.$AXR_ZONE" >/dev/null \
    || axr_die "zone file for $AXR_ZONE rejected by named-checkzone"

cat > /etc/bind/named.conf.options <<AXR_OPT_EOF
// dc-baseline-ad -- written by serve-resolver.sh; do not hand-edit.
options {
    directory "/var/cache/bind";
    listen-on { any; };
    listen-on-v6 { none; };
    allow-query { 127.0.0.1; 10.200.0.0/16; };
    allow-recursion { 127.0.0.1; 10.200.0.0/16; };
    recursion yes;
    forwarders { $AXR_UPSTREAM };
    forward only;
    dnssec-validation no;
    auth-nxdomain no;
};
AXR_OPT_EOF

cat > /etc/bind/named.conf.local <<AXR_LOCAL_EOF
// dc-baseline-ad -- written by serve-resolver.sh; do not hand-edit.
zone "$AXR_ZONE" { type master; file "/etc/bind/db.$AXR_ZONE"; };
zone "$AXR_DOMAIN" { type forward; forward only; forwarders { $AXR_DC_IP; }; };
zone "_msdcs.$AXR_DOMAIN" { type forward; forward only; forwarders { $AXR_DC_IP; }; };
AXR_LOCAL_EOF

named-checkconf || axr_die "named.conf rejected by named-checkconf"
_u=named; systemctl list-unit-files named.service >/dev/null 2>&1 || _u=bind9
axr_unit "$_u"

dig +short +time=2 +tries=2 @127.0.0.1 "web01.$AXR_ZONE" A | grep -q '^10\.200\.0\.11$' \
    || axr_die "bind is up but does not answer web01.$AXR_ZONE"

# This host resolves through itself from here on (after every apt pull).
if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
    systemctl disable --now systemd-resolved
fi
rm -f /etc/resolv.conf
printf 'nameserver 127.0.0.1\nsearch %s %s\n' "$AXR_ZONE" "$AXR_DOMAIN" > /etc/resolv.conf

echo "axr-serve: resolver ready ($AXR_ZONE authoritative; $AXR_DOMAIN -> $AXR_DC_IP; rest -> upstream)"
