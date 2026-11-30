#!/bin/bash
# The same batch (12 chunks x 3 steps, 20.4 s of work) on 3 slots: local executor vs the warm pool.
cd "$(dirname "$0")"; H=$PWD
export PYTHONPATH=$H/plugins CIMW_QUEUE=$H/queue.sqlite
PY=$H/../venv/bin/python; SMK=$H/../venv/bin/snakemake
T0=$(cat t0)
echo "== max concurrent jobs in the demo, before and after the resize at 7 s:"
$PY - <<PYEOF
import sys; sys.path.insert(0, "plugins"); import queue_db
rows = queue_db.connect().execute("select started-$T0, finished-$T0 from jobs where started is not null").fetchall()
for a, b in ((0, 7), (7, 99)):
    pts = sorted(t for s, f in rows for t in (s, f) if a <= t < b)
    print(f"  {a}-{b} s: max {max((sum(1 for s, f in rows if s <= t < f) for t in pts), default=0)} at once")
PYEOF
rm -rf cmp shared STOP queue.sqlite*; mkdir cmp
s=$(date +%s.%N); $SMK -s $H/Snakefile -d cmp -c3 -q --config nchunks=12 shared=$H/shared >/dev/null 2>&1; e=$(date +%s.%N)
echo "local executor (run: blocks), 3 cores: $(echo "$e - $s" | bc | cut -c1-5) s"
rm -rf cmp shared; mkdir cmp
$PY -c "import sys; sys.path.insert(0,'plugins'); import queue_db; queue_db.init(slots=3, mem_mb=3000)"
$PY worker.py > worker.log 2>&1 & W=$!; sleep 1.5
s=$(date +%s.%N); CIMW_BATCH=C $SMK -s $H/Snakefile -d cmp --executor cimw -j 100 -q --config nchunks=12 shared=$H/shared >/dev/null 2>&1; e=$(date +%s.%N)
echo "cimw executor (warm pool), 3 slots:   $(echo "$e - $s" | bc | cut -c1-5) s   (ideal 20.4/3 = 6.8 s)"
touch STOP; wait $W
