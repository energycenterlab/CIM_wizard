#!/bin/bash
# Run one Energy ADE workspace in the FME container, detached-friendly, with a memory/disk monitor.
# Usage (from ~/cim/cim-database/fme-form-docker):
#   nohup setsid tools/run_ws.sh <run_name> <workspace.fmw in work/workspaces> <gml in work/data> >/dev/null 2>&1 &
# Writes work/logs/<run_name>.{out,log,mem}; .out ends with "exit <rc> elapsed <s>s".
# Disk watchdog: the root disk is shared with the database containers, and FME pages features to work/tmp when its
# heap nears the container cap. If free space on / drops below MIN_FREE_GB (default 8), the run is killed.
set -u
cd "$(dirname "$0")/.."
name=$1; ws=$2; gml=$3
min_free=${MIN_FREE_GB:-8}
log=work/logs/$name
rm -f "$log.done"
(
  while [ ! -e "$log.done" ]; do
    s=$(docker stats --no-stream --format '{{.MemUsage}} cpu={{.CPUPerc}}' "fme_$name" 2>/dev/null)
    free=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
    echo "$(date -Is) ${s:-no-container} free=${free}G tmp=$(du -sh work/tmp 2>/dev/null | cut -f1)" >> "$log.mem"
    if [ "${free:-0}" -lt "$min_free" ] && [ -n "$s" ]; then
      echo "$(date -Is) WATCHDOG: free ${free}G < ${min_free}G, killing fme_$name" | tee -a "$log.mem" >> "$log.out"
      docker kill "fme_$name" >/dev/null 2>&1
    fi
    sleep 30
  done
) &
start=$(date +%s)
echo "$(date -Is) start $ws $gml" > "$log.out"
docker compose run --rm -T --name "fme_$name" fme "/work/workspaces/$ws" \
  --CityGML_file "/work/data/$gml" --Energy_ADE_xsd_file /work/data/Energy_ADE_3.0_beta7.xsd --citydb_schema citydb >> "$log.out" 2>&1
rc=$?
cp -p "work/workspaces/${ws%.fmw}.log" "$log.log" 2>/dev/null
echo "$(date -Is) exit $rc elapsed $(( $(date +%s) - start ))s" >> "$log.out"
touch "$log.done"
