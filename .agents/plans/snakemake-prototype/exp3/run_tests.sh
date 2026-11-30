#!/bin/bash
# Locks across runs and cancellation by signal.
cd "$(dirname "$0")"
SMK="$(cd .. && pwd)/venv/bin/snakemake"
SH="$PWD/shared"
clean() { rm -rf "$SH/chain" a/.snakemake b/.snakemake; }
clean
echo "== 1. two runs in the same folder"
(cd a && exec "$SMK" -s ../Snakefile -c4 -q > ../1a.log 2>&1) & P1=$!
sleep 2
(cd a && "$SMK" -s ../Snakefile -c4 -q > ../1b.log 2>&1); echo "second run exit code $?"; grep -i -m2 -E "lock" 1b.log
wait $P1; clean
echo "== 2. two batches in different folders writing the same chain files"
(cd a && exec "$SMK" -s ../Snakefile -c4 -q > ../2a.log 2>&1) & P1=$!
sleep 1
(cd b && "$SMK" -s ../Snakefile -c4 -q > ../2b.log 2>&1); echo "run b exit $?"; wait $P1; echo "run a exit $?"
echo "lock messages: $(cat 2a.log 2b.log | grep -ci lock)"; echo "chain/0.json written by: $(cat $SH/chain/0.json)"
clean
echo "== 3. SIGINT to Snakemake while 4 jobs run"
(cd a && exec "$SMK" -s ../Snakefile -c4 > ../3.log 2>&1) & P1=$!
sleep 2; kill -INT $P1; sleep 1; echo "sleep jobs still alive 1 s later: $(pgrep -c -x sleep)"; wait $P1; echo "snakemake exit $?"
grep -i -E "terminat|incomplete|remov|cancel|keyboard" 3.log | head -4; echo "outputs left: $(ls $SH/chain 2>/dev/null | wc -l)"
echo "== 4. rerun after the cancel"; (cd a && "$SMK" -s ../Snakefile -c4 -n 2>&1 | grep -E "^total|incomplete|Nothing" | head -3)
