#!/bin/bash
# build_corpus.sh -- rebuild the tls-session corpus beside this file: TLS 1.2 and TLS 1.3
# sessions per SNI in snis.txt (its third column: captures per version, default 1), each a
# single flow in captures/<sni>--tls12.pcap / --tls13.pcap (then --tls12--2.pcap, ...),
# then print the `source: forms:` block for app.yaml. Every capture is a new session, so
# repeated captures of one SNI differ in their handshake randoms (design doc §14.3 T17a).
#
# Run as root on a lab Linux box with openssl, curl, tcpdump and iproute2 (the trex-astf
# generator image has all four). A real client (curl) talks to a real server (openssl
# s_server) across a veth pair between two private network namespaces (192.0.2.1 ->
# 192.0.2.2, MTU 1500, offloads off so the capture holds wire-sized segments). The
# certificates come from a lab CA made here and thrown away with every key; no
# certificate, chain or key from any other capture is ever used.
#
#   sudo ./build_corpus.sh            # writes captures/, prints the forms block
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$HERE/captures
SNIS=$HERE/snis.txt
W=$(mktemp -d)
NC=axr-tls-c NS=axr-tls-s
SRV_PID= DUMP_PID=

cleanup() {
  [ -n "$DUMP_PID" ] && kill "$DUMP_PID" 2>/dev/null || true
  [ -n "$SRV_PID" ] && kill "$SRV_PID" 2>/dev/null || true
  ip netns del $NC 2>/dev/null || true
  ip netns del $NS 2>/dev/null || true
  rm -rf "$W"
}
trap cleanup EXIT

[ "$(id -u)" = 0 ] || { echo "run as root (network namespaces, tcpdump)" >&2; exit 2; }
for t in openssl curl tcpdump ip; do command -v $t >/dev/null || { echo "missing: $t" >&2; exit 2; }; done

# Two namespaces joined by one veth pair: the client is 192.0.2.1, the server 192.0.2.2.
ip netns add $NC
ip netns add $NS
ip link add $NC-0 type veth peer name $NS-0
ip link set $NC-0 netns $NC
ip link set $NS-0 netns $NS
for n in $NC $NS; do
  ip -n $n link set lo up
  ip -n $n link set $n-0 mtu 1500 up
  ip netns exec $n ethtool -K $n-0 tso off gso off gro off >/dev/null 2>&1 || true
done
ip -n $NC addr add 192.0.2.1/24 dev $NC-0
ip -n $NS addr add 192.0.2.2/24 dev $NS-0

# The lab CA (RSA 2048, 10 years); its key never leaves $W.
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout "$W/ca.key" -out "$W/ca.pem" \
  -subj "/O=axrange lab/CN=axrange lab CA" 2>/dev/null

mkdir -p "$OUT" "$W/www"
rm -f "$OUT"/*.pcap
FORMS=""
while read -r SNI KB N _; do
  case "$SNI" in ''|'#'*) continue ;; esac
  KB=${KB:-16}
  N=${N:-1}
  # A server certificate for the SNI, signed by the lab CA.
  printf "subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n" "$SNI" > "$W/ext.cnf"
  openssl req -newkey rsa:2048 -nodes -keyout "$W/srv.key" -out "$W/srv.csr" \
    -subj "/O=axrange lab/CN=$SNI" 2>/dev/null
  openssl x509 -req -in "$W/srv.csr" -CA "$W/ca.pem" -CAkey "$W/ca.key" -CAcreateserial \
    -days 825 -extfile "$W/ext.cnf" -out "$W/srv.pem" 2>/dev/null
  # The page: KB kilobytes of plausible HTML.
  { printf '<!DOCTYPE html>\n<html><head><title>%s</title></head><body>\n' "$SNI"
    i=0; while [ $i -lt $((KB * 1024 / 48)) ]; do printf '<p>Lorem ipsum dolor sit amet, consectetur.</p>\n'; i=$((i + 1)); done
    printf '</body></html>\n'; } > "$W/www/index.html"
  for V in 1.2 1.3; do for K in $(seq 1 "$N"); do
    TAG=tls${V/./}
    if [ "$K" -gt 1 ]; then TAG=$TAG--$K; fi
    PCAP="$OUT/$SNI--$TAG.pcap"
    (cd "$W/www" && exec ip netns exec $NS openssl s_server -quiet -naccept 1 -accept 443 \
        -cert "$W/srv.pem" -key "$W/srv.key" -cert_chain "$W/ca.pem" -WWW) &
    SRV_PID=$!
    for _ in $(seq 1 50); do ip netns exec $NS ss -Hltn 'sport = :443' | grep -q . && break; sleep 0.1; done
    ip netns exec $NC tcpdump -i $NC-0 -s 0 -U -w "$PCAP" 'tcp port 443' 2>"$W/dump.err" &
    DUMP_PID=$!
    for _ in $(seq 1 100); do grep -q "listening on" "$W/dump.err" && break; sleep 0.1; done
    grep -q "listening on" "$W/dump.err" || { echo "tcpdump did not start: $(cat "$W/dump.err")" >&2; exit 1; }
    ip netns exec $NC curl -sS -o /dev/null --resolve "$SNI:443:192.0.2.2" --cacert "$W/ca.pem" \
      --tlsv$V --tls-max $V "https://$SNI/index.html"
    sleep 1
    kill "$DUMP_PID"; wait "$DUMP_PID" 2>/dev/null || true; DUMP_PID=
    kill "$SRV_PID" 2>/dev/null || true; wait "$SRV_PID" 2>/dev/null || true; SRV_PID=
    FORMS="$FORMS      - { name: $SNI--$TAG, pcap: captures/$SNI--$TAG.pcap }\n"
  done; done
done < "$SNIS"

printf "  source:\n    forms:\n%b" "$FORMS"
