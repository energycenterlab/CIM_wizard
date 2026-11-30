#!/bin/bash
# Two batches share one warm worker pool: pause, live resize, cancel one job, resume the batch.
cd "$(dirname "$0")"; H=$PWD
export PYTHONPATH=$H/plugins CIMW_QUEUE=$H/queue.sqlite
PY=$H/../venv/bin/python; SMK=$H/../venv/bin/snakemake
rm -rf batchA batchB shared STOP queue.sqlite* worker.log; mkdir -p batchA batchB
$PY -c "import sys; sys.path.insert(0,'plugins'); import queue_db; queue_db.init(slots=3, mem_mb=1500)"
sql(){ $PY -c "import sys; sys.path.insert(0,'plugins'); import queue_db; c=queue_db.connect(); r=c.execute(sys.argv[1]).fetchall(); print(r)" "$1"; }
$PY worker.py > worker.log 2>&1 & W=$!
T0=$(date +%s.%N); echo "$T0" > t0
run(){ CIMW_BATCH=$1 $SMK -s $H/Snakefile -d batch$1 --executor cimw -j 100 --logger cimw --keep-going --config nchunks=$2 shared=$H/shared > batch$1.log 2>&1; echo "batch $1 exit $? at $(echo "$(date +%s.%N) - $T0" | bc | cut -c1-5)s"; }
run A 12 & A=$!
sleep 1.5; run B 6 & B=$!
sleep 1.5; sql "update control set paused=1"; echo "paused at 3 s"; sleep 3; sql "update control set paused=0"; echo "resumed at 6 s"
sleep 1; sql "update control set slots=6, mem_mb=3000"; echo "resized to 6 slots, 3000 MB at 7 s"
for i in $(seq 1 100); do n=$($PY -c "import sys; sys.path.insert(0,'plugins'); import queue_db; c=queue_db.connect(); print(c.execute(\"update jobs set state='cancel' where batch='B' and rule='write' and spec like '%k03%' and state in ('ready','running')\").rowcount)"); [ "$n" = "1" ] && { echo "cancelled batch B write k03"; break; }; sleep 0.1; done
wait $A $B
echo "== resume batch B (dry-run):"; (cd batchB && CIMW_BATCH=B $SMK -s $H/Snakefile -n --config nchunks=6 shared=$H/shared 2>&1 | grep -E "^(write|volume|height|all|total) ")
touch STOP; wait $W; echo "worker: $(cat worker.log)"
echo "== jobs rows per batch and rule:"; sql "select batch, rule, count(*) from jobs group by 1,2"
echo "== states:"; sql "select state, count(*) from jobs group by 1"
echo "== jobs started while paused (3-6 s):"; sql "select count(*) from jobs where started - $T0 between 3.05 and 6"
echo "== overhead per job in the pool (run time minus work), ms:"; sql "select rule, round(avg((finished-started) - case rule when 'height' then 1.0 when 'volume' then 0.5 else 0.2 end)*1000) from jobs where state='done' group by 1"
echo "== logger events:"; sql "select batch, event, count(*) from events group by 1,2"
