#!/bin/sh
# dc-baseline-ad -- web01/web02: the web/app tier.
#
#   nginx on 80 + 443 (self-signed cert named <host>.svc.axr.lab, plus
#   www.svc.axr.lab in the SAN -- dns01 round-robins www over both hosts).
#   axr-app: a small app worker that talks REAL MySQL to db01 (login, SELECT,
#   INSERT, UPDATE) at a jittered human-ish cadence -- the web->db east-west
#   flow a real three-tier app produces. Plaintext (MariaDB on Debian has no
#   TLS configured), so the sensor reads the queries.
#   nginx's access log is shipped to mon01 by rsyslog (imfile), so every real
#   HTTP hit also becomes a real syslog line on the wire.
#
# Delivered as an `install: [{script: ...}]` action (OP-APP-030), in-guest as root.
#   serve-web.sh                install (idempotent)
#   serve-web.sh --healthcheck  exit 0 only when nginx and axr-app are up
set -eu
umask 022

AXR_DB_IP=10.200.1.10
AXR_DB_NAME=shop
AXR_DB_USER=app
# App-tier DB credential: lab-only, internal to this twin, and the same literal
# serve-db.sh grants. It is application config, not a persona credential.
AXR_DB_PASS='axr-shop-app'
AXR_HOST="$(hostname -s)"
AXR_VHOST="$AXR_HOST.svc.axr.lab"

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
    for _u in nginx axr-app rsyslog chrony; do
        systemctl is-active --quiet "$_u" && echo "ok   unit $_u" || { echo "FAIL unit $_u"; _rc=1; }
    done
    for _p in 80 443; do
        ss -lnt | awk '{print $4}' | grep -q ":$_p\$" && echo "ok   listener tcp/$_p" \
            || { echo "FAIL listener tcp/$_p"; _rc=1; }
    done
    exit "$_rc"
fi

axr_pkg nginx openssl mariadb-client

# --- nginx ---------------------------------------------------------------
if [ ! -f /etc/ssl/axr/serve.crt ]; then
    mkdir -p /etc/ssl/axr
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -keyout /etc/ssl/axr/serve.key -out /etc/ssl/axr/serve.crt \
        -subj "/CN=$AXR_VHOST" \
        -addext "subjectAltName=DNS:$AXR_VHOST,DNS:www.svc.axr.lab,DNS:app.svc.axr.lab" >/dev/null 2>&1 \
        || axr_die "certificate generation failed"
    chmod 600 /etc/ssl/axr/serve.key
fi

# A few pages and assets so a browse is more than one 200 of one size.
mkdir -p /var/www/html/static /var/www/html/catalog /var/www/html/account
cat > /var/www/html/index.html <<AXR_EOF
<!doctype html><html><head><title>Shop portal</title>
<link rel="stylesheet" href="/static/site.css"><script src="/static/app.js"></script></head>
<body><h1>Shop portal ($AXR_HOST)</h1><a href="/catalog/">Catalog</a> <a href="/account/">Account</a>
<p>Synthetic content for the dc-baseline-ad twin.</p></body></html>
AXR_EOF
head -c 18000 /dev/zero | tr '\0' ' ' | sed 's/^/body{font-family:sans-serif}/' > /var/www/html/static/site.css
head -c 64000 /dev/zero | tr '\0' ' ' | sed 's/^/function axr(){return 1}/' > /var/www/html/static/app.js
head -c 250000 /dev/urandom > /var/www/html/static/hero.jpg
for _p in catalog account; do
    printf '<!doctype html><title>%s</title><h1>%s</h1><img src="/static/hero.jpg">\n' "$_p" "$_p" \
        > "/var/www/html/$_p/index.html"
done
echo '{"status":"ok"}' > /var/www/html/health

rm -f /etc/nginx/sites-enabled/default
cat > /etc/nginx/sites-available/axr-serve <<AXR_NGINX_EOF
server {
    listen 80 default_server;
    server_name $AXR_VHOST www.svc.axr.lab app.svc.axr.lab;
    root /var/www/html;
    location / { try_files \$uri \$uri/ /index.html; }
}
server {
    listen 443 ssl default_server;
    http2 on;
    server_name $AXR_VHOST www.svc.axr.lab app.svc.axr.lab;
    ssl_certificate     /etc/ssl/axr/serve.crt;
    ssl_certificate_key /etc/ssl/axr/serve.key;
    root /var/www/html;
    location / { try_files \$uri \$uri/ /index.html; }
}
AXR_NGINX_EOF
ln -sfn /etc/nginx/sites-available/axr-serve /etc/nginx/sites-enabled/axr-serve
if ! nginx -t >/dev/null 2>&1; then
    # nginx < 1.25.1 (Debian 12 ships 1.22) has no `http2 on;` -- use the
    # listen-parameter spelling instead.
    sed -i -e '/http2 on;/d' -e 's/listen 443 ssl default_server;/listen 443 ssl http2 default_server;/' \
        /etc/nginx/sites-available/axr-serve
fi
nginx -t
axr_unit nginx

# --- the app worker: real MySQL to db01 ----------------------------------
install -d -m 0750 /etc/axr-app
cat > /etc/axr-app/my.cnf <<AXR_MY_EOF
[client]
host=$AXR_DB_IP
user=$AXR_DB_USER
password=$AXR_DB_PASS
database=$AXR_DB_NAME
connect-timeout=5
ssl=0
AXR_MY_EOF
chmod 0600 /etc/axr-app/my.cnf

cat > /usr/local/bin/axr-app <<'AXR_APP_EOF'
#!/bin/bash
# dc-baseline-ad app worker: one short MySQL session per "request", like a
# PHP/Python app without a pool. Cadence 2-12 s with jitter; quieter at night.
CNF=/etc/axr-app/my.cnf
q() { mysql --defaults-extra-file="$CNF" -N -B -e "$1" >/dev/null 2>&1; }
while true; do
    c=$(( (RANDOM % 500) + 1 ))
    case $(( RANDOM % 10 )) in
        0|1|2|3) q "SELECT id,name,email FROM customers WHERE id=$c" ;;
        4|5)     q "SELECT o.id,o.total,o.status FROM orders o WHERE o.customer_id=$c ORDER BY o.created DESC LIMIT 10" ;;
        6)       q "SELECT p.sku,p.title,p.price FROM products p ORDER BY RAND() LIMIT 12" ;;
        7)       q "INSERT INTO orders(customer_id,total,status) VALUES($c,$(( RANDOM % 400 )).$(( RANDOM % 100 )),'new')" ;;
        8)       q "UPDATE orders SET status='shipped' WHERE status='new' AND customer_id=$c LIMIT 1" ;;
        9)       q "SELECT status,COUNT(*) FROM orders GROUP BY status" ;;
    esac
    h=$(date -u +%H)
    if [ "$h" -ge 1 ] && [ "$h" -lt 7 ]; then base=12; else base=2; fi
    sleep $(( base + RANDOM % 10 ))
done
AXR_APP_EOF
chmod 0755 /usr/local/bin/axr-app

cat > /etc/systemd/system/axr-app.service <<AXR_UNIT_EOF
[Unit]
Description=dc-baseline-ad app worker (MySQL to db01)
After=network-online.target
[Service]
ExecStart=/usr/local/bin/axr-app
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
AXR_UNIT_EOF
systemctl daemon-reload
axr_unit axr-app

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
# nginx access log -> mon01 (in addition to the forward rule above).
cat > /etc/rsyslog.d/80-axr-nginx.conf <<'AXR_IMF_EOF'
module(load="imfile")
input(type="imfile" File="/var/log/nginx/access.log" Tag="nginx-access:" Facility="local6" Severity="info")
local6.* @10.200.2.12:514
& stop
AXR_IMF_EOF
axr_unit rsyslog

echo "axr-serve: web tier ready ($AXR_VHOST on 80/443; app worker -> mysql://$AXR_DB_IP/$AXR_DB_NAME)"
