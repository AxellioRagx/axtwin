#!/bin/sh
# dc-baseline-ad -- ops-ws01/ops-ws02: the Linux admin workstations.
#
# Adapted from twins/svc-engines/scripts/prepare-engine-client.sh (no browser,
# no RDP client here). It makes the `drive: command` personas work:
#   - /etc/krb5.conf for CORP.AXR.LAB with the KDC pinned to dc01 by NAME
#     (an SPN is a name; a KDC named by IP yields tickets that match nothing);
#   - a census of every client binary the personas run, fail-loud;
#   - the twin baseline (syslog + NTP to mon01, DNS through dns01) LAST.
#
# ops-ws01 additionally gets a Sandcat agent from the te tier
# (`default_agents_on: [adversary]`); nothing here is Sandcat-specific.
#
# Delivered as an `install: [{script: ...}]` action (OP-APP-030), in-guest as root.
#   prepare-client.sh                configure + census (idempotent)
#   prepare-client.sh --healthcheck  exit 0 only when every tool is present
set -eu
umask 022

AXR_REALM=CORP.AXR.LAB
AXR_DOMAIN=corp.axr.lab
AXR_DC_NAME=dc01.corp.axr.lab

AXR_TOOLS="dig:dnsutils curl:curl kinit:krb5-user kvno:krb5-user \
ldapsearch:ldap-utils smbclient:smbclient rpcclient:smbclient \
ssh:openssh-client sshpass:sshpass snmpget:snmp ping:iputils-ping"
# ldapsearch -Y GSSAPI dlopens this; ldap-utils does not depend on it.
AXR_MECHS="/usr/lib/*/sasl2/libgssapiv2.so:libsasl2-modules-gssapi-mit"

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
axr_die() { echo "axr-client: $*" >&2; exit 1; }

axr_census() {
    _missing=""
    for _pair in $AXR_TOOLS; do
        _bin="${_pair%%:*}"; _pkg="${_pair##*:}"
        if command -v "$_bin" >/dev/null 2>&1; then echo "ok   $_bin ($_pkg)" >&2
        else echo "FAIL $_bin -- install $_pkg" >&2; _missing="$_missing $_bin"; fi
    done
    for _pair in $AXR_MECHS; do
        _glob="${_pair%%:*}"; _pkg="${_pair##*:}"
        # shellcheck disable=SC2086
        set -- $_glob
        if [ -e "$1" ]; then echo "ok   $1 ($_pkg)" >&2
        else echo "FAIL $_glob -- install $_pkg" >&2; _missing="$_missing $_glob"; fi
    done
    echo "$_missing"
}

if [ "${1:-}" = "--healthcheck" ]; then
    _miss="$(axr_census)"
    [ -z "$(echo "$_miss" | tr -d ' ')" ] || { echo "FAIL missing tools:$_miss"; exit 1; }
    echo "ok   every client tool present"; exit 0
fi

# krb5-user asks debconf for a default realm; preseed it so the install never blocks.
echo "krb5-config krb5-config/default_realm string $AXR_REALM" | debconf-set-selections
axr_pkg dnsutils curl krb5-user ldap-utils libsasl2-modules libsasl2-modules-gssapi-mit \
    smbclient openssh-client sshpass snmp iputils-ping

cat > /etc/krb5.conf <<AXR_KRB5_EOF
# dc-baseline-ad -- written by prepare-client.sh; do not hand-edit.
[libdefaults]
  default_realm = $AXR_REALM
  dns_lookup_realm = false
  dns_lookup_kdc = false
  rdns = false
  ticket_lifetime = 24h
  forwardable = true

[realms]
  $AXR_REALM = {
    kdc = $AXR_DC_NAME
    admin_server = $AXR_DC_NAME
  }

[domain_realm]
  .$AXR_DOMAIN = $AXR_REALM
  $AXR_DOMAIN = $AXR_REALM
AXR_KRB5_EOF

AXR_MISSING="$(axr_census)"
[ -z "$(echo "$AXR_MISSING" | tr -d ' ')" ] \
    || axr_die "missing client tools:$AXR_MISSING -- the personas that use them would fail at arm time"

# --- baseline: real syslog + NTP to mon01, then resolve through dns01 -------
# Every Linux host in this twin ships its syslog to mon01 (auth over TCP, the
# rest over UDP -- a common split) and takes time from mon01's chrony. These
# are real daemons producing real protocol on the wire. DNS is repointed LAST,
# after every apt pull (dns01 forwards external names upstream, so a later
# apt still works -- this twin is uncontained).
AXR_MON_IP=10.200.2.12
AXR_RESOLVER_IP=10.200.2.11
axr_baseline() {
    axr_pkg rsyslog chrony
    cat > /etc/rsyslog.d/90-axr-forward.conf <<AXR_RSYS_EOF
# dc-baseline-ad -- written by the serve script; do not hand-edit.
authpriv.*                       @@$AXR_MON_IP:514
*.info;mail.none;authpriv.none   @$AXR_MON_IP:514
AXR_RSYS_EOF
    axr_unit rsyslog
    sed -i 's/^\(pool .*\)$/# \1  (axr: time comes from mon01)/' /etc/chrony/chrony.conf
    mkdir -p /etc/chrony/sources.d
    echo "server $AXR_MON_IP iburst minpoll 6 maxpoll 8" > /etc/chrony/sources.d/axr-mon01.sources
    axr_unit chrony
    if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
        systemctl disable --now systemd-resolved
    fi
    rm -f /etc/resolv.conf
    # dns01 first; 1.1.1.1 as fallback because hosts are provisioned one at a time and
    # dns01 may not be up yet (a later apt -- e.g. the default node-exporter install --
    # otherwise hangs on name resolution; measured on the first deploy, 2026-12-02).
    printf 'nameserver %s\nnameserver 1.1.1.1\noptions timeout:2 attempts:2\nsearch svc.axr.lab corp.axr.lab\n' "$AXR_RESOLVER_IP" > /etc/resolv.conf
}

axr_baseline

# Report the name chain without failing on it: dns01 and dc01 are other hosts
# whose own provisioning may not have finished yet.
for _n in "www.svc.axr.lab" "$AXR_DC_NAME" "deb.debian.org"; do
    if dig +short +time=2 +tries=1 "$_n" A 2>/dev/null | grep -q '[0-9]'; then
        echo "axr-client: resolves $_n"
    else
        echo "axr-client: NOTE $_n does not resolve yet (dns01/dc01 may still be provisioning)"
    fi
done
echo "axr-client: workstation ready -- realm $AXR_REALM (kdc $AXR_DC_NAME)"
