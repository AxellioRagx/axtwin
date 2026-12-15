# caldera-c2: the dedicated CALDERA box (twin-egress-containment D5)

The adversary-facing CALDERA server, on its own VM, so a twin that compromises
it gains nothing: no orchestrator or PVE credentials, no route to the
hypervisor, corp, or the rest of lab-mgmt. Design:
`docs/design/twin-egress-containment.md` (R6, R9, D5, §8.5).

MCP access to this CALDERA (for Claude Code on ragx-dev) is **not** installed on
this box — it runs sandboxed on the orchestrator and reaches CALDERA through the
proxy. See `mcp/README.md`.

| | |
|---|---|
| VM | dev45 vmid **122** `caldera-c2` (2 vCPU, 4 GiB), a clone of o2-host (121) |
| lab-mgmt leg | `eth0` `10.255.240.11/24` on `axlab0`; no default route, no DNS |
| UI | `https://10.80.72.15:8888` (lab proxy, TOTP sign-in); the box admits `:8888` and `:22` from the proxy only |
| logins | `red`, `admin`, `blue` with generated passwords, API keys likewise: `~/.axrange/lab-pki/caldera.env` on ragx-dev (0600). Caldera runs `--environment local` (its `conf/local.yml`), never `--insecure` |
| twin legs | one `c2<vnet>` NIC per twin with adversary agents, on its sink segment, added and removed by the engine (`attach-c2-leg`, teardown) |
| agent filter | `:8889` on `c2*` only (`c2-filter.py`, container `axr-c2-filter`, as nobody, read-only): passes `POST /beacon`, `GET`/`POST /file/download`, `POST /file/upload` to Caldera on loopback, strips cookies and the `KEY` header, answers anything else 404. Caldera's own `:8888` (UI, API and contact on one port) is never reachable from a twin |
| forwarding | `ip_forward=0`; Docker runs with `iptables:false`, no bridge; Caldera uses host networking |
| outbound | replies only (nftables `output` rejects anything new) |

The engine finds the box through `O2_CALDERA_C2_VMID=122` in `adapter.conf`,
which also protects it from every destroy.

## Apply changes (idempotent)

From ragx-dev: `o2/caldera-c2/apply.sh` (default vmid 122). It ships `setup.sh`,
`lockdown.sh` and `c2-filter.py` to `/opt/axr-c2` through dev45's guest agent,
writes Caldera's `local.yml` from `~/.axrange/lab-pki/caldera.env` (generated on
the first run; delete it and re-run to rotate), and runs `setup.sh`. The
secrets pass through dev45's and the box's process list for the length of the
call.

## Rebuild

From the orchestrator, as root on dev45 (`ssh root@10.80.76.108`):

1. Full-clone o2-host with the lab link down, so it can't collide with
   o2-host's address before its own netplan exists:

   ```sh
   qm clone 121 122 --full --name caldera-c2
   qm set 122 --net0 "$(qm config 122 | sed -n 's/^net0: //p'),link_down=1" \
       --memory 4096 --cores 2 --ipconfig0 ip=10.255.240.11/24
   qm start 122
   ```

2. From ragx-dev, run `o2/caldera-c2/apply.sh 122`. It takes the clone's
   `net0` MAC and the addresses from `o2/lab-proxy/lab.env`. `setup.sh` removes everything that isn't Caldera (Prometheus, the o2 compose tree,
   `observability.conf` with its `AXRANGE_API_TOKEN`), installs
   `axr-c2.service` and the firewall, and keeps Caldera's data and conf volumes.

3. Reboot, clear `link_down`, and check: `eth0` holds the address, no default
   route, `sysctl net.ipv4.ip_forward` = 0, `axr-caldera` is up.

4. Point the proxy at it: `CALDERA_C2_IP` in `o2/lab-proxy/lab.env`, then
   `o2/lab-proxy/provision.sh 10.80.72.15`.

## Retired on o2-host (2026-12-09)

o2-host's `axr-caldera` container is stopped with restart `no`, and
`/opt/axr-o2/services.env` lists only `prometheus`. To roll back, put
`caldera` back in that list, `docker update --restart=unless-stopped
axr-caldera && docker start axr-caldera` on o2-host, and set the proxy's
`CALDERA_C2_IP` back to `10.255.240.10` (its firewall rule then needs
`8888` on the o2-host line again).
