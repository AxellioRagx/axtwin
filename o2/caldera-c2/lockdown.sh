#!/bin/sh
# caldera-c2: write Caldera's conf/local.yml with operator-chosen users and API
# keys (twin-egress-containment D5). Run ON the box as root; secrets come from
# the environment (apply.sh sources ~/.axrange/lab-pki/caldera.env for it):
#   CALDERA_PW_ADMIN CALDERA_PW_RED CALDERA_PW_BLUE CALDERA_API_KEY_RED CALDERA_API_KEY_BLUE
# Keeps the existing encryption_key/crypt_salt (from local.yml if present, else
# default.yml), so the stored run history stays readable. The unused contacts'
# secrets (SSH tunnel, FTP) are replaced with random ones; the box firewall
# drops those ports anyway. Caldera reads local.yml only without --insecure.
set -e
: "${CALDERA_PW_ADMIN:?}" "${CALDERA_PW_RED:?}" "${CALDERA_PW_BLUE:?}"
: "${CALDERA_API_KEY_RED:?}" "${CALDERA_API_KEY_BLUE:?}"
docker run --rm --network none --entrypoint python3 \
  -e CALDERA_PW_ADMIN -e CALDERA_PW_RED -e CALDERA_PW_BLUE \
  -e CALDERA_API_KEY_RED -e CALDERA_API_KEY_BLUE \
  -v axrange-observability_caldera-conf:/conf axrange/caldera:5.3.0 -c '
import os, secrets, yaml
src = "/conf/local.yml" if os.path.exists("/conf/local.yml") else "/conf/default.yml"
d = yaml.safe_load(open(src))
e = os.environ
d["users"] = {"red": {"admin": e["CALDERA_PW_ADMIN"], "red": e["CALDERA_PW_RED"]},
              "blue": {"blue": e["CALDERA_PW_BLUE"]}}
d["api_key_red"] = e["CALDERA_API_KEY_RED"]
d["api_key_blue"] = e["CALDERA_API_KEY_BLUE"]
d["app.contact.tunnel.ssh.user_password"] = secrets.token_urlsafe(24)
d["app.contact.ftp.pword"] = secrets.token_urlsafe(24)
tmp = "/conf/local.yml.new"
with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
    yaml.safe_dump(d, f, default_flow_style=False, sort_keys=False)
os.replace(tmp, "/conf/local.yml")
print("CALDERA_LOCKDOWN_OK from", os.path.basename(src))
'
