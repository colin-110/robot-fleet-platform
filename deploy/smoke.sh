#!/bin/sh
# Checks a deployment from the outside, the way a visitor reaches it, and fails
# on the first thing that is wrong. remote.sh runs it after every deployment.
#
#   sh deploy/smoke.sh [host] [dashboard origin]
#
# Needs curl, openssl and python3 on the machine running it.
set -eu

HOST=${1:-52-3-21-149.sslip.io}
DASHBOARD=${2:-https://robot-fleet-platform.vercel.app}
BASE="https://$HOST"
DEMO_USER=${DEMO_USER:-demo}
DEMO_PASSWORD=${DEMO_PASSWORD:-fleetops-demo}
PASSED=0

pass() { PASSED=$((PASSED + 1)); echo "ok   $1"; }
fail() { echo "FAIL $1" >&2; exit 1; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

# 1. HTTPS with a certificate a browser trusts (no -k anywhere below).
code=$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/") || fail "HTTPS: certificate not trusted or host unreachable"
[ "$code" = 200 ] || fail "dashboard: HTTP $code"
pass "dashboard served over HTTPS with a trusted certificate"

days=$(echo | openssl s_client -connect "$HOST:443" -servername "$HOST" 2>/dev/null \
  | openssl x509 -noout -enddate | cut -d= -f2 \
  | python3 -c "import sys,datetime as dt; t=dt.datetime.strptime(sys.stdin.read().strip(), '%b %d %H:%M:%S %Y %Z'); print((t-dt.datetime.now(dt.UTC).replace(tzinfo=None)).days)")
[ "$days" -ge 14 ] || fail "certificate expires in $days days; renewal is not working"
pass "certificate valid for $days more days"

# 2. Plain HTTP only redirects.
code=$(curl -sS -o /dev/null -w '%{http_code}' "http://$HOST/")
[ "$code" = 301 ] || fail "HTTP should redirect to HTTPS, got $code"
pass "HTTP redirects to HTTPS"

# 3. Browser security headers.
headers=$(curl -sSI "$BASE/" | tr 'A-Z' 'a-z')
for h in content-security-policy strict-transport-security x-content-type-options \
  x-frame-options referrer-policy permissions-policy; do
  echo "$headers" | grep -q "^$h:" || fail "missing header $h"
done
pass "all 6 security headers present"

# 4. The API is up and requires sign-in.
login=$(curl -sS "$BASE/api/v1/auth/config" | json "d['login_required']")
[ "$login" = True ] || fail "API should require sign-in"
code=$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/api/v1/robots/status")
[ "$code" = 401 ] || fail "fleet data without sign-in: HTTP $code, expected 401"
pass "API refuses fleet data without sign-in"

code=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  -d "{\"username\":\"$DEMO_USER\",\"password\":\"wrong-password\"}" "$BASE/api/v1/auth/login")
[ "$code" = 401 ] || fail "wrong password: HTTP $code, expected 401"
pass "wrong password refused"

# 5. The demo account signs in and the robots are reporting.
token=$(curl -sS -H 'Content-Type: application/json' \
  -d "{\"username\":\"$DEMO_USER\",\"password\":\"$DEMO_PASSWORD\"}" \
  "$BASE/api/v1/auth/login" | json "d['access_token']") || fail "demo sign-in"
pass "demo account signs in"

status=$(curl -sS -H "Authorization: Bearer $token" "$BASE/api/v1/robots/status")
robots=$(echo "$status" | json "len(d)")
[ "$robots" -ge 1 ] || fail "no robots"
fresh=$(echo "$status" | json "sum(1 for r in d if r.get('status') not in ('OFFLINE', 'DEAD'))")
[ "$fresh" -ge 1 ] || fail "none of the $robots robots is reporting"
pass "$robots robots, $fresh reporting"

# 6. Only the API's own ports are open to the internet.
for port in 22 1883 5432 8000 8883; do
  if python3 -c "import socket,sys; s=socket.socket(); s.settimeout(3); sys.exit(0 if s.connect_ex(('$HOST', $port)) else 1)"; then
    :
  else
    fail "port $port is open"
  fi
done
pass "ports 22, 1883, 5432, 8000 and 8883 closed"

# 7. The dashboard on its own address may call the API, and others may not.
if [ -n "$DASHBOARD" ]; then
  code=$(curl -sS -o /dev/null -w '%{http_code}' "$DASHBOARD/")
  [ "$code" = 200 ] || fail "$DASHBOARD: HTTP $code"
  allowed=$(curl -sS -o /dev/null -D - -X OPTIONS -H "Origin: $DASHBOARD" \
    -H 'Access-Control-Request-Method: GET' "$BASE/api/v1/robots/status" \
    | tr 'A-Z' 'a-z' | grep -c "^access-control-allow-origin: $DASHBOARD" || true)
  [ "$allowed" -ge 1 ] || fail "API does not allow $DASHBOARD"
  others=$(curl -sS -o /dev/null -D - -X OPTIONS -H 'Origin: https://evil.example.com' \
    -H 'Access-Control-Request-Method: GET' "$BASE/api/v1/robots/status" \
    | tr 'A-Z' 'a-z' | grep -c '^access-control-allow-origin' || true)
  [ "$others" -eq 0 ] || fail "API allows any origin"
  pass "$DASHBOARD is served and only it may call the API"
fi

echo "smoke test passed: $PASSED checks on $HOST"
