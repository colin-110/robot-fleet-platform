#!/bin/sh
# Waits until a freshly started stack serves the API and its simulated robots
# are reporting, so the end-to-end tests start against a live fleet.
#
#   sh e2e/wait-for-stack.sh [base url]
set -eu
BASE=${1:-https://localhost}

for _ in $(seq 90); do
  token=$(curl -sk -H 'Content-Type: application/json' \
    -d '{"username":"demo","password":"fleetops-demo"}' "$BASE/api/v1/auth/login" \
    | python3 -c "import json,sys; print(json.load(sys.stdin).get('access_token', ''))" 2>/dev/null || true)
  if [ -n "$token" ]; then
    robots=$(curl -sk -H "Authorization: Bearer $token" "$BASE/api/v1/robots/status" \
      | python3 -c "import json,sys; print(len(json.load(sys.stdin)))" 2>/dev/null || echo 0)
    if [ "$robots" -gt 0 ]; then
      echo "Stack ready: $robots robots reporting"
      exit 0
    fi
  fi
  sleep 2
done
echo "Stack not ready after 3 minutes" >&2
exit 1
