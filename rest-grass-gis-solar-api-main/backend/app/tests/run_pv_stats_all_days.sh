#!/usr/bin/env bash
set -euo pipefail

ACTINIA="http://localhost:8088"
USERPASS="actinia-gdi:actinia-gdi"
OWNER="actinia-gdi"

LOCATION="admin_epsg4326"
BASE_MAPSET="session_699"


DAYS=(17 47 75 105 135 162 198 228 258 288 318 344)

# This python script must generate: pc_pv_day_<DAY>.json
PC_BUILDER="build_pc_pv_day.py"

poll_status () {
  local rid="$1"
  while true; do
    local resp
    resp=$(curl -sS -u "$USERPASS" -H "accept: application/json" \
      "$ACTINIA/api/v3/resources/$OWNER/$rid")

    local status
    status=$(printf '%s' "$resp" | python -c "import sys,json; d=json.load(sys.stdin); print(d.get('status',''))" 2>/dev/null || true)

    if [[ -z "$status" ]]; then
      echo "❌ Could not parse status JSON for rid=$rid"
      echo "---- response (first 500 chars) ----"
      echo "$resp" | head -c 500; echo
      echo "$resp" > "bad_status_${rid}.txt"
      return 1
    fi

    echo "  status: $status"

    if [[ "$status" == "finished" ]]; then
      return 0
    fi

    if [[ "$status" == "error" ]]; then
      echo "❌ ERROR for resource: $rid"
      echo "$resp" > "error_${rid}.json"
      return 1
    fi

    sleep 2
  done
}

for day in "${DAYS[@]}"; do
  MAPSET="${BASE_MAPSET}_day_${day}"

  echo "▶ Day $day → mapset $MAPSET"

  # create mapset
  curl -s -u "$USERPASS" -X POST \
    "$ACTINIA/api/v3/locations/$LOCATION/mapsets/$MAPSET" > /dev/null || true

  python "$PC_BUILDER" --day "$day" --src-mapset "$BASE_MAPSET"


  RESP=$(curl -sS -u "$USERPASS" -H "Content-Type: application/json" \
    -X POST "$ACTINIA/api/v3/locations/$LOCATION/mapsets/$MAPSET/processing_async" \
    --data-binary "@pc_pv_day_${day}.json")


  # Debug (helps when Actinia returns non-JSON)
  echo "  submit response (first 300 chars):"
  echo "$RESP" | head -c 300; echo

  RID=$(printf '%s' "$RESP" | python -c "import sys,json; print(json.load(sys.stdin)['resource_id'])" 2>/dev/null || true)

  if [[ -z "$RID" ]]; then
    echo "❌ Could not extract resource_id for day=$day"
    echo "$RESP" > "submit_failed_day_${day}.txt"
    exit 1
  fi

  echo "  resource_id: $RID"

  # 3) Poll until done
  poll_status "$RID"

  echo "✅ Day $day finished"
done

echo "✅ All days finished."
