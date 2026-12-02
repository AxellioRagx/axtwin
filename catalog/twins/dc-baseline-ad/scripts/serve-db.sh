#!/bin/sh
# dc-baseline-ad -- db01: MariaDB for the web/app tier.
#
# Debian's MariaDB binds 127.0.0.1 only (measured on three-tier-dc-manual:
# every remote client was refused), so this binds the wildcard, creates the
# `shop` schema with seed rows, and grants the app account to rack1-lan only.
# TLS stays off so the sensor can read the MySQL protocol.
#
# Delivered as an `install: [{script: ...}]` action (OP-APP-030), in-guest as root.
#   serve-db.sh                install (idempotent)
#   serve-db.sh --healthcheck  exit 0 only when mariadb listens on 0.0.0.0:3306
set -eu
umask 022

AXR_DB_NAME=shop
AXR_DB_USER=app
AXR_DB_PASS='axr-shop-app'      # must match serve-web.sh
AXR_APP_NET='10.200.0.%'        # rack1-lan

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
    for _u in mariadb rsyslog chrony; do
        systemctl is-active --quiet "$_u" && echo "ok   unit $_u" || { echo "FAIL unit $_u"; _rc=1; }
    done
    ss -lnt | awk '{print $4}' | grep -Eq '^(0\.0\.0\.0|\*|\[::\]):3306$' \
        && echo "ok   listener tcp/3306 (wildcard)" || { echo "FAIL listener tcp/3306 not on the wildcard"; _rc=1; }
    exit "$_rc"
fi

axr_pkg mariadb-server mariadb-client

cat > /etc/mysql/mariadb.conf.d/90-axr.cnf <<'AXR_CNF_EOF'
# dc-baseline-ad -- written by serve-db.sh; do not hand-edit.
[mysqld]
bind-address = 0.0.0.0
skip-name-resolve = 1
max_connections = 300
general_log = 0
AXR_CNF_EOF
axr_unit mariadb

mysql -u root <<AXR_SQL_EOF
CREATE DATABASE IF NOT EXISTS $AXR_DB_NAME;
CREATE USER IF NOT EXISTS '$AXR_DB_USER'@'$AXR_APP_NET' IDENTIFIED BY '$AXR_DB_PASS';
ALTER USER '$AXR_DB_USER'@'$AXR_APP_NET' IDENTIFIED BY '$AXR_DB_PASS';
GRANT SELECT, INSERT, UPDATE ON $AXR_DB_NAME.* TO '$AXR_DB_USER'@'$AXR_APP_NET';
FLUSH PRIVILEGES;
USE $AXR_DB_NAME;
CREATE TABLE IF NOT EXISTS customers (id INT PRIMARY KEY, name VARCHAR(64), email VARCHAR(96));
CREATE TABLE IF NOT EXISTS products (sku VARCHAR(16) PRIMARY KEY, title VARCHAR(96), price DECIMAL(8,2));
CREATE TABLE IF NOT EXISTS orders (id INT AUTO_INCREMENT PRIMARY KEY, customer_id INT, total DECIMAL(10,2),
    status VARCHAR(16), created TIMESTAMP DEFAULT CURRENT_TIMESTAMP, KEY (customer_id), KEY (status));
AXR_SQL_EOF

# Seed once: 500 customers, 120 products, 2000 orders.
if [ "$(mysql -u root -N -B -e "SELECT COUNT(*) FROM $AXR_DB_NAME.customers")" = "0" ]; then
    {
        echo "USE $AXR_DB_NAME;"
        i=1; while [ $i -le 500 ]; do
            echo "INSERT INTO customers VALUES($i,'customer-$i','customer$i@corp.axr.lab');"; i=$((i+1)); done
        i=1; while [ $i -le 120 ]; do
            echo "INSERT INTO products VALUES('SKU-$i','Product $i',$(( (i*37) % 300 + 5 )).99);"; i=$((i+1)); done
        i=1; while [ $i -le 2000 ]; do
            echo "INSERT INTO orders(customer_id,total,status) VALUES($(( (i*7) % 500 + 1 )),$(( (i*13) % 400 + 10 )).50,'shipped');"
            i=$((i+1)); done
    } | mysql -u root || axr_die "seeding $AXR_DB_NAME failed"
fi

ss -lnt | awk '{print $4}' | grep -Eq '^(0\.0\.0\.0|\*|\[::\]):3306$' \
    || axr_die "mariadb is not listening on the wildcard :3306 (check 90-axr.cnf)"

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
echo "axr-serve: db ready ($AXR_DB_NAME on 0.0.0.0:3306, app account for $AXR_APP_NET)"
