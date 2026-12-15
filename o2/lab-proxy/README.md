# lab-proxy: reaching the contained lab (SSH, web, authenticator codes)

The operator guide to the containment lab on dev45: what is contained and why,
how to reach the lab hosts over SSH and their web UIs through the proxy, how to
enrol an authenticator app on a phone (QR code or manual key) for the SSH and
web verification codes, and how to administer users. The design, decisions and
live records are in `docs/design/twin-egress-containment.md` (D3 §8.3, D1+D6
§8.4, D5 §8.5). The CALDERA box has its own README: `o2/caldera-c2/README.md`.

**No secrets in this file.** Seeds, passwords, keys and certificates live only
in `~/.axrange/lab-pki/` on ragx-dev (0700). Commands below read them from
there; never paste their values into a ticket, chat, doc or commit.

---

## 1. Containment in one page

Three networks, and one default-deny, logged chokepoint per boundary:

```
 corp (vmbr0) ── ragx-dev 10.80.72.52 (orchestrator) ── operator laptops
        │
   lab-proxy  VM 130   corp 10.80.72.15  |  lab 10.255.240.1     ← the ONLY corp↔lab path
        │   (nginx web front + TOTP sign-in, SSH jump, chrony; ip_forward=0)
 lab-mgmt = axlab0, 10.255.240.0/24  (host-internal: no physical port, no host IP, no default route)
   .10 o2-host (VM 121, Prometheus) · .11 caldera-c2 (VM 122) · .40 XPress-SW-B (103) · .43 XPress-SW-A (104)
        │
   caldera-c2 ── one C2 leg per armed twin, on its sink segment, agent filter :8889 only  ← the ONLY twin↔lab path
        │
 twin data plane (tev*/tesw_*) ── routers ── default route → the twin's own internet sink
        └── one-way GRE capture → XPress sensor capture legs
```

| Boundary | What crosses it | Enforced by |
|---|---|---|
| corp ↔ lab-mgmt | web (4 ports) and SSH jump, authenticated | lab-proxy nftables + nginx + sshd (D3) |
| twin ↔ lab-mgmt | Sandcat beacons to caldera-c2 `:8889`, plus one-way capture | C2 leg, `c2-filter.py`, box nftables (D5) |
| twin ↔ corp | nothing | no uplink (routers default to the sink, D1); VyOS managed over a host-only vnet (D6); host table `axr_contain` |

Consequences that bite:

- **Lab hosts have no default route, no DNS and no apt** by design. Time comes
  from the proxy's chrony. Package updates need an explicit temporary relay,
  never a route.
- **Twins install nothing at deploy time** unless the package set is baked into
  the image (D9). Twin routers default to the sink, so "the internet" is the
  sink.
- **Never put a lab VM NIC back on `vmbr0`.** XPress-SW-A's snapshot
  `snap_20260722_autofs` still has `net0` on `vmbr0`: re-bridge after any rollback.
- Still for sign-off: D4 and D7–D12 (design §8.2).

---

## 2. What you need

| To use | You need |
|---|---|
| any web UI | network reach to `10.80.72.15` (corp), a **web user** on the proxy with an authenticator enrolled (§4), then the backend's own login |
| SSH to a lab host | reach to `10.80.72.15:22`, your **public key in the jump account**, the **jump account's authenticator code** (§4), and an account on the target host |
| scripts/API clients | the `ops` lab-CA client certificate, or running on ragx-dev (its IP is exempt from the sign-in) |

Two different codes, two different seeds:

- **Web:** one seed **per person** (`axr-lab-user add <name>`). Codes come from
  `axr-lab-auth`.
- **SSH:** one seed for the **shared `jump` account** (PAM
  `google-authenticator`). Everyone with jump access enrols the same seed.
  Rotating it means everyone re-enrols (§6.4).

---

## 3. Published endpoints

| URL | Backend | Backend login after the sign-in |
|---|---|---|
| `https://10.80.72.15:8443/` | XPress-SW-B (reader) UI, and `/axquery` API | XPress UI login; axquery API key |
| `https://10.80.72.15:8444/` | XPress-SW-A (capture) UI | XPress UI login |
| `https://10.80.72.15:8888/` | CALDERA UI/API (caldera-c2) | Caldera user (`red`/`admin`/`blue`, passwords in `~/.axrange/lab-pki/caldera.env`) |
| `https://10.80.72.15:9090/` | Prometheus (o2-host) | none: the sign-in is its only gate |
| `ssh -J jump@10.80.72.15 …` | `:22` on .10, .11, .40, .43 only | the target host's own account |

Nothing else is published. XPress Cockpit (SW-A `:9090`) is dropped by design.

### 3.1 From ragx-dev (the orchestrator): the sign-in is bypassed

ragx-dev's corp IP (`10.80.72.52`, `ORCHESTRATOR_IP` in `lab.env`) is exempt from
both the TOTP sign-in and the client certificate (the nginx `$axr_lab_allow`
map). So from ragx-dev you hit each port directly and only the **backend's own**
login applies — no authenticator code. SSH still needs the jump code, but
ragx-dev's key is enrolled in the jump account, so it is key-only from here.

| Component (VM) | lab-mgmt | From ragx-dev | Backend | Login from ragx-dev |
|---|---|---|---|---|
| XPress-SW-B reader — UI + `/axquery` | `.40` (103) | `https://10.80.72.15:8443/` | `https://.40:443` | XPress UI login; axquery API key |
| XPress-SW-A capture — UI | `.43` (104) | `https://10.80.72.15:8444/` | `https://.43:443` | XPress UI login |
| caldera-c2 — CALDERA UI/API | `.11` (122) | `https://10.80.72.15:8888/` | `http://.11:8888` | Caldera user (`~/.axrange/lab-pki/caldera.env`) |
| o2-host — Prometheus | `.10` (121) | `https://10.80.72.15:9090/` | `http://.10:9090` | none (exempt here) |
| SSH to any of the four | `.10/.11/.40/.43` | `ssh -J jump@10.80.72.15 <user>@<addr>` | `:22` | jump TOTP + key; key-only from ragx-dev |

Not reachable through the proxy, by design: XPress Cockpit (SW-A `:9090`);
**lab-mirror** (VM 105, on `axprov0` 10.255.244.0/24 + mgmt `.12`) — reach its
mgmt leg over the SSH jump only; and **dev45's own host API/SSH**
(`10.80.76.108:8006` / `:22`) — reached **directly over corp**, never through
the proxy (the D11 corp-reachable management plane). Verified live 2026-12-15:
all four web ports answer and the four VMs run.

---

## 4. Set up the authenticator on your phone

Codes are standard **RFC 6238 TOTP: SHA-1, 6 digits, 30-second period**, so any
authenticator works: Google Authenticator, Microsoft Authenticator ("Add
account → Other account"), Aegis, FreeOTP, 2FAS, 1Password, Bitwarden or Authy.
Make one entry for the web and, if you use SSH, a second one for the jump.

### 4.1 Get your seed (the admin does this, §6)

The admin creates your web user. The seed is printed once and kept in
`~/.axrange/lab-pki/web-<name>.totp`. The jump seed is
`~/.axrange/lab-pki/jump.totp`.

### 4.2 Show it as a QR code (on ragx-dev)

`qrencode` is installed on ragx-dev. This renders the QR in the terminal;
nothing is written to disk:

```sh
# Web sign-in entry for user <name>
name=<name>
seed=$(head -1 ~/.axrange/lab-pki/web-$name.totp | tr -d ' \n')
qrencode -t ANSIUTF8 \
  "otpauth://totp/axrange-lab:$name?secret=$seed&issuer=axrange-lab-web&algorithm=SHA1&digits=6&period=30"
unset seed; clear     # when the phone has it

# SSH jump entry (shared)
seed=$(head -1 ~/.axrange/lab-pki/jump.totp | tr -d ' \n')
qrencode -t ANSIUTF8 \
  "otpauth://totp/axrange-lab:jump?secret=$seed&issuer=axrange-lab-ssh&algorithm=SHA1&digits=6&period=30"
unset seed; clear
```

The two `issuer` values (`axrange-lab-web`, `axrange-lab-ssh`) keep the two
entries apart in the app. If the terminal QR will not scan (font, colours, a
dark theme), make it bigger with `-m 2` or use `-t UTF8`.

### 4.3 Scan it

1. Open the app, tap **+** / **Add account** and choose **Scan a QR code**.
2. Point the camera at the terminal. The entry appears as
   `axrange-lab-web (<name>)` or `axrange-lab-ssh (jump)`.
3. Check it right away (§5.1 or §5.2): one good sign-in proves the enrolment.
4. Then `clear` the terminal. Anyone who saw the QR has the seed.

### 4.4 Manual entry (no camera, or a desktop authenticator)

Choose **Enter a setup key** (sometimes **Enter key manually**) and set:

| Field | Value |
|---|---|
| Account | `axrange-lab-web` / `<name>` (or `axrange-lab-ssh` / `jump`) |
| Key | the base32 seed from the `.totp` file (spaces are fine) |
| Type | Time-based |
| Digits / period / algorithm | 6 / 30 s / SHA-1 (the defaults) |

### 4.5 Handing a seed to someone not on ragx-dev

Show the QR in person, or over a screen share that is not recorded, and clear
it afterwards. Do not email, chat or photograph a seed. If one leaks, rotate it
(§6.3, §6.4).

**Clock:** codes depend on the phone's clock. Keep automatic time on. The
sign-in accepts the previous and next 30-second step; anything further off
fails, and the log names it (`clock-skew(+90s)`, §7).

---

## 5. Use it

### 5.1 Web

1. Browse to any published port, e.g. `https://10.80.72.15:8443/`.
2. **Certificate warning:** the proxy's certificate is issued by the private
   `axrange lab-mgmt CA` (SAN `IP:10.80.72.15`, `DNS:lab-proxy`). Either accept
   the warning per site, or import `~/.axrange/lab-pki/ca.crt` (the public
   certificate only, **never** `ca.key`) as a trusted authority. Importing it
   lets this CA vouch for any site in that browser, so prefer a dedicated
   browser profile for lab work.
3. You land on **axrange lab sign-in**. Enter your user name and the 6-digit
   code from the `axrange-lab-web` entry. A pasted `123 456` with a space is fine.
4. You are sent back to the page you asked for. Then use the backend's own
   login (§3).

One sign-in lasts **12 hours** and covers **every port**: the cookie is scoped
to the host, and browsers ignore the port. Sign out at
`https://10.80.72.15:8443/axr-auth/logout`. Each code works **once**: to sign in
again within the same 30 s, wait for the next code. Five failures in five
minutes, per user or per address, locks sign-in for a few minutes.

### 5.2 SSH through the jump

The jump account has **no shell**. It forwards TCP to `:22` on the four lab
hosts, nothing else, so you always pass it with `-J` (ProxyJump):

```sh
ssh -J jump@10.80.72.15 fxadmin@10.255.240.43     # XPress-SW-A
```

From anywhere other than ragx-dev, the jump asks for your key, then
`Verification code:` (from the `axrange-lab-ssh` entry). The final hop
authenticates end to end with the target host. The jump never sees that
account's key.

**`~/.ssh/config` for an operator laptop** (OpenSSH on Linux or macOS):

```sshconfig
Host axlab-jump
    HostName 10.80.72.15
    User jump
    IdentityFile ~/.ssh/id_ed25519
    # One code, then reuse the connection: every later hop rides the master.
    ControlMaster auto
    ControlPath ~/.ssh/cm-%C
    ControlPersist 30m

Host xpress-sw-a
    HostName 10.255.240.43
    User fxadmin
    ProxyJump axlab-jump
Host xpress-sw-b
    HostName 10.255.240.40
    User fxadmin
    ProxyJump axlab-jump
```

Then `ssh xpress-sw-a`, `scp file xpress-sw-b:`, or a tunnel. The multiplexed
master was checked from ragx-dev on 2026-12-10: the second hop reused it. That
matters because the jump refuses a reused code (`-d`) and allows three logins
per 30 s, so without it, several hops in a row mean waiting for fresh codes.
`ssh -O exit axlab-jump` closes it. Windows' built-in OpenSSH has no
`ControlMaster`: there, expect one code per connection.

**Accounts on the lab hosts:** XPress-SW-A and SW-B take `fxadmin` (key auth;
verified 2026-12-10). o2-host (.10) and caldera-c2 (.11) are reachable on
`:22` through the jump, but ragx-dev's key has no verified login on them.
Administer those two through dev45's guest agent (`qm guest exec 121|122 …`,
as root on dev45). caldera-c2 is configured only via `o2/caldera-c2/apply.sh`.

**ragx-dev (the orchestrator)** is key-only on the jump, with no code, so the
engine and scripts run unattended. `axadmin@10.80.72.15` (sudo on the proxy) is
reachable only from ragx-dev, key-only.

### 5.3 Scripts and API clients

API clients without a session get a plain `401`, never the sign-in page. Use the
lab-CA client certificate:

```sh
P=~/.axrange/lab-pki
curl --cacert $P/ca.crt --cert $P/ops.crt --key $P/ops.key \
     https://10.80.72.15:8443/axquery/api/info    # then axquery's own API key
```

`ops.p12` (its password in `ops.p12.password`) is the same certificate packaged
for a browser or keychain. It expires 2027-12-03. On ragx-dev the cert is not
needed: its source IP is exempt.

---

## 6. Administer (from ragx-dev)

### 6.1 Web users

```sh
ssh axadmin@10.80.72.15 sudo axr-lab-user list
ssh axadmin@10.80.72.15 sudo axr-lab-user add <name> \
  | (umask 077; cat > ~/.axrange/lab-pki/web-<name>.totp)
ssh axadmin@10.80.72.15 sudo axr-lab-user del <name>
```

`add` prints the new seed once and refuses an existing name. Then enrol it
(§4.2). `del` takes effect at that user's next request, ending any open session.
Users live in `/etc/axr-lab-proxy/users.json` on the proxy, which
`provision.sh` never overwrites.

### 6.2 SSH operators (jump access)

The jump's `authorized_keys` is rebuilt by `provision.sh` from ragx-dev's key
plus `authorized_keys.operators`. To add an operator's public key:

```sh
ssh axadmin@10.80.72.15 'sudo tee -a /home/jump/.ssh/authorized_keys.operators >/dev/null' < alice.pub
o2/lab-proxy/provision.sh 10.80.72.15
```

To remove one, delete their line from that file and re-run `provision.sh`.
Then give them the jump seed (§4.2, §4.5) and an account on the target host
they need.

### 6.3 Rotate a web user's seed

`del`, then `add` (§6.1), and re-enrol. The old phone entry stops working at
once.

### 6.4 Rotate the shared jump seed

Do this when someone leaves or the seed may have leaked. Everyone re-enrols.

```sh
ssh axadmin@10.80.72.15 sudo rm /home/jump/.google_authenticator
rm ~/.axrange/lab-pki/jump.totp
o2/lab-proxy/provision.sh 10.80.72.15    # generates a new seed, fetches it to jump.totp
```

### 6.5 Re-provision the proxy

`o2/lab-proxy/provision.sh 10.80.72.15` is idempotent. It renders the templates
here from `lab.env` and validates each one (`nginx -t`, `sshd -t`, `nft -c`)
before activating it. It keeps users, the session key and an existing jump
seed. Files:

| File | Role |
|---|---|
| `lab.env` | lab addressing and the orchestrator IP (rendered into everything) |
| `nginx-lab.conf`, `snippets-*.conf` | one server per published port, the `auth_request` gate, session-cookie stripping, the XPress UI port rewrite |
| `axr_lab_auth.py`, `axr-lab-auth.service` | the TOTP sign-in service (`127.0.0.1:9180`, sandboxed user `axrauth`) and `axr-lab-user` |
| `sshd-lab.conf` | `jump` (forward-only, `PermitOpen` the four `:22`s; key+TOTP, key-only from ragx-dev) and `axadmin` |
| `nftables-lab.nft` | default deny on both legs; corp in 22/8443/8444/8888/9090; lab out only to each backend's ports |
| `chrony-lab.conf`, `sysctl-lab.conf` | time for the lab; no forwarding, no IPv6 on the lab leg |
| `test_axr_lab_auth.py` | unit tests for the sign-in service |

Rebuilding the whole proxy VM, and rolling back the lab move, are in design
§8.3 ("Rollback"). If SSH to the proxy breaks, the guest agent on VM 130 is the
break-glass path (also on 121 and 122; XPress has guest-exec disabled).

---

## 7. Troubleshooting

| Symptom | Look at | Usual cause |
|---|---|---|
| "Invalid user or code." | `ssh axadmin@10.80.72.15 sudo journalctl -u axr-lab-auth -n 30`: each failure logs `reason=` | `clock-skew(±Ns)`: fix the phone clock. `replay`: the code was already used; wait for the next. `no-match`: wrong entry or seed; re-enrol. `unknown-user`: check `axr-lab-user list`. |
| "Too many attempts." | same log | 5 failures in 5 min for that user or address; wait |
| The sign-in loops back to the form | the browser blocks cookies for `10.80.72.15` | allow cookies for the host; the cookie is `Secure`, so use `https://` |
| An XPress UI loads but its API calls go to `:443` | nginx `sub_filter` | an XPress UI update changed the patterns; see the comment in `snippets-axr-lab-xpress-ui.conf` |
| Caldera rejects the login or its requests after the sign-in | the `$axr_backend_cookie` map in `nginx-lab.conf` | the session cookie must be stripped without leaving a leading `; `, which aiohttp rejects (fixed 2026-12-09) |
| SSH: `Permission denied (publickey)` at the jump | your key in `authorized_keys.operators`? `provision.sh` re-run since? | §6.2 |
| SSH: the code is refused | `sudo journalctl -u ssh -n 30` on the proxy | reused code (`-d`), clock, or 3 logins per 30 s; use `ControlMaster` |
| SSH: `channel open failed: administratively prohibited` | target IP and port | the jump forwards only to `:22` on .10/.11/.40/.43 |
| Anything blocked unexpectedly | `sudo journalctl -k \| grep axr-proxy-` on the proxy | an nftables drop (`axr-proxy-in`/`-out`/`-fwd`) |

Audit trail: `/var/log/nginx/axr-lab-access.log` on the proxy records each
request's port, signed-in user (or client-cert DN), status and backend. The sshd
log (`LogLevel VERBOSE`) records the key fingerprint behind each jump.
