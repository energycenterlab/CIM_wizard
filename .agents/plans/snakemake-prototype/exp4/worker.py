"""Prototype worker pool: one warm parent (geopandas, shapely, pyarrow imported once), a forked child per job,
one server-wide budget (slots, MB) shared by every batch. Pause, live resize and per-job cancel come from the
control and jobs tables."""
import json, os, sys, time, multiprocessing as mp
import geopandas, shapely, pyarrow  # noqa: F401  loaded once, inherited by every forked child
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "plugins")]
import queue_db, steps  # noqa: E402


def child(spec):
    steps.run(spec)


def main():
    ctx = mp.get_context("fork")
    con = queue_db.connect()
    running, peak = {}, {"mem": 0, "slots": 0}
    while not os.path.exists(os.path.join(HERE, "STOP")):
        paused, slots, mem = con.execute("select paused, slots, mem_mb from control").fetchone()
        for jid, (proc, th, mm) in list(running.items()):
            if con.execute("select state from jobs where id=?", (jid,)).fetchone()[0] == "cancel":
                proc.kill(); proc.join()
                con.execute("update jobs set state='cancelled', finished=?, error='cancelled by the user' where id=?", (time.time(), jid))
                del running[jid]
            elif not proc.is_alive():
                proc.join()
                ok = proc.exitcode == 0
                con.execute("update jobs set state=?, finished=?, error=? where id=?",
                            ("done" if ok else "failed", time.time(), None if ok else f"exit code {proc.exitcode}", jid))
                del running[jid]
        con.execute("update jobs set state='cancelled', finished=?, error='cancelled before it started' where state='cancel'", (time.time(),))
        if not paused:
            used_s = sum(v[1] for v in running.values()); used_m = sum(v[2] for v in running.values())
            while True:
                # Postgres: UPDATE jobs SET state='running' WHERE id = (SELECT id ... FOR UPDATE SKIP LOCKED)
                row = con.execute("select id, spec, threads, mem_mb from jobs where state='ready' and threads<=? and mem_mb<=? "
                                  "order by priority desc, id limit 1", (slots - used_s, mem - used_m)).fetchone()
                if not row:
                    break
                jid, spec, th, mm = row
                if con.execute("update jobs set state='running', started=?, worker_pid=? where id=? and state='ready'",
                               (time.time(), os.getpid(), jid)).rowcount == 0:
                    continue
                proc = ctx.Process(target=child, args=(json.loads(spec),)); proc.start()
                running[jid] = (proc, th, mm); used_s += th; used_m += mm
                peak["slots"] = max(peak["slots"], used_s); peak["mem"] = max(peak["mem"], used_m)
        time.sleep(0.05)
    print(json.dumps({"peak_slots": peak["slots"], "peak_mem_mb": peak["mem"]}))


if __name__ == "__main__":
    main()
