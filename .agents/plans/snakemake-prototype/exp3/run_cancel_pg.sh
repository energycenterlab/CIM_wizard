#!/bin/bash
# Cancel by signalling the whole process group, as the supervisor would.
cd "$(dirname "$0")"
SMK="$(cd .. && pwd)/venv/bin/snakemake"; SH="$PWD/shared"
rm -rf "$SH/chain" a/.snakemake
(cd a && exec setsid "$SMK" -s ../Snakefile -c4 > ../3b.log 2>&1) & P1=$!
sleep 2; PG=$(ps -o pgid= -p $P1 | tr -d ' '); kill -INT -- -$PG; sleep 1
echo "sleep jobs alive 1 s after a group SIGINT: $(pgrep -c -x sleep)"; wait $P1; echo "snakemake exit $?"; sleep 6
echo "outputs left: $(ls $SH/chain 2>/dev/null | wc -l)"
(cd a && "$SMK" -s ../Snakefile -c4 -n 2>&1 | grep -E "^total|incomplete" | head -2)
