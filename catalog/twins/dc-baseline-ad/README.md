# dc-baseline-ad

A three-tier datacenter twin built to produce a realistic baseline of traffic, with a
real Active Directory domain, and one host prepared as the Caldera foothold.
Modelled on `twins/three-tier-dc-manual` (same fabric). **Not deployed yet**: it
validates and plans, and the personas render offline; nothing has run on dev45.

## Roster

Fabric: `core-1`/`core-2` (uplinks on `internet`) and `agg-1`/`agg-2`, VyOS, OSPF area 0,
four dual-homed racks behind the agg pair. All host IPs are pinned.

| host | rack / segment | image | what it runs |
|---|---|---|---|
| `web01` `.0.11`, `web02` `.0.12` | rack1-lan 10.200.0.0/24 | debian-12 | nginx 80/443 (self-signed, h2), app worker making MySQL calls to db01, nginx access log shipped to mon01 |
| `db01` `.1.10` | rack2-lan 10.200.1.0/24 | debian-12 | MariaDB on 0.0.0.0:3306, `shop` schema (seeded), app account for rack1 |
| `files01` `.1.11` | rack2-lan | debian-12 | Samba (`pub` guest share ~1 GiB, `corp` authenticated), snmpd (public), ssh account `axr` |
| `dc01` `.2.10` | rack3-lan 10.200.2.0/24 | windows-server-2022 | AD DS + DNS, domain `corp.axr.lab`, users `alice`, `bob-admin`; forwards to dns01 |
| `dns01` `.2.11` | rack3-lan | debian-12 | bind9: `svc.axr.lab` authoritative, `corp.axr.lab` forwarded to dc01, all other names sent upstream |
| `mon01` `.2.12` | rack3-lan | debian-12 | rsyslog collector 514/udp+tcp, chrony server |
| `ops-ws01` `.3.11` | users-lan 10.200.3.0/24 | debian-12 | admin workstation, **Sandcat agent** (group `red`), real clients |
| `ops-ws02` `.3.12` | users-lan | debian-12 | admin workstation, real clients |
| `ws-win01` `.3.21` | users-lan | win11-finance (the 2022 template on dev45) | domain-joined, RDP on, Windows real-client persona |

Plus 4 TRex generator VMs planned by the tfc tier. Total about 26 vCPU and 45 GiB,
not counting the four VyOS routers.

## Traffic: three layers

1. **Real servers and real background traffic** (te tier, serve scripts): web to DB MySQL
   from the app worker; every Linux host ships syslog to mon01 (auth over TCP, the rest
   over UDP) and syncs NTP from it; AD's own member traffic.
2. **Real protocol clients on real VMs** (tfc `assignments`, `drive: command`):
   - `dcb-ops-client` (ops-ws*): curl https/http to the web tier, dig at dns01, ssh as
     `axr` to files01, snmpget, ping.
   - `dcb-ad-client` (ops-ws*): kinit + kvno (`cifs/dc01`), ldapsearch -Y GSSAPI, smbclient
     SYSVOL, rpcclient srvinfo, all as `alice`.
   - `dcb-file-client` (ops-ws*): anonymous SMB3 read of a 256 MiB file every 15 min.
   - `dcb-win-user` (ws-win01): klist, gpupdate, net use SYSVOL, DCOM/WMI, w32tm,
     Resolve-DnsName, Invoke-WebRequest to `www`/`web01`/`web02.svc.axr.lab`. Business hours.
3. **Emulated volume on TRex ASTF** (tfc `emulated` + `lines`), all routed across the fabric:

| line | mix | rate | shape |
|---|---|---|---|
| internet-users (200) → web-farm (rack1) | web-browse | 1 page / user / 15 s | diurnal, peak 15:00 UTC, trough 25 % |
| app-servers (rack1) → db-pool (rack2) | sql-oltp | 18 cps | diurnal, trough 30 % |
| app-servers → api-servers (rack2) | api-east-west | 6 cps | think 150 ms ± 600 ms |
| emp-ws (60, users) → dns-pool (rack3) | name-resolution | 12 cps | 07:00 to 19:00 full, otherwise 20 % |
| emp-ws → dc-pool (rack3) | directory-lookup | 4 cps | same |
| emp-ws → mail-relay (rack3) | mail | 1 / user / 10 min | same, nights 10 % |
| infra-hosts (25, rack2) → collector-pool (rack3) | infra-telemetry | 10 cps | ×2 burst every 5th minute |

Capture (`tap/default.yaml`): internet, rack1/2/3 and users-lan go to XPress-SW-A.

## Caldera

`ops-ws01` carries `default_agents_on: [adversary]`. At deploy time the te tier downloads
Sandcat from `O2_CALDERA_URL` (adapter.conf, now `http://10.80.72.157:8888`), installs it
as `axr-sandcat.service` and it beacons in group `red`. The twin keeps the routers'
LAN-to-WAN masquerade (no `egress:` block), which is how it reaches Caldera. A failed
download is a warning, not a failed op, so check the agent in Caldera after the deploy.
What the foothold can see: krb5 config for CORP.AXR.LAB, ssh/smb/snmp clients, and
password ssh to files01. Operations are run by hand from the Caldera console.

## Deploy (from the repo root, dev45)

```sh
axrange te deploy --config dc-baseline-ad --images /home/rocky/axr-product/deploy-dev45
axrange tap deploy catalog/twins/dc-baseline-ad/tap/default.yaml --target dc-baseline-ad
axrange tfc deploy catalog/twins/dc-baseline-ad/tfc/default.yaml --target dc-baseline-ad --images /home/rocky/axr-product/deploy-dev45
axrange te destroy <deploy-id> --allow-destroy        # cascades tfc -> tap -> te
```

## Known risks (first run)

- The AD client personas and their scripts are adapted from `twins/svc-engines`, which
  was never deployed. The Windows command table and Linux `command` clients have run live
  in the new-corp-v3 cast.
- Linux Kerberos names the KDC `dc01.corp.axr.lab`, resolved via dns01 to dc01. If dc01's
  promotion is slow, the AD personas fail until it finishes (failures are counted, and
  each persona keeps retrying on its schedule).
- `serve-web.sh` falls back to `listen 443 ssl http2` on nginx 1.22 (Debian 12).
- The app's DB password (`axr-shop-app`) is a lab literal shared by serve-web.sh and
  serve-db.sh. Persona credentials come only from adapter.conf's `DEFAULT_PASSWORD`
  (unset, so the built-in lab default, which serve-files.sh duplicates for `axr`).
