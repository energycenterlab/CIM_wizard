"""The shared queue. A stand-in for cim_wizard_process.jobs in Postgres (there: FOR UPDATE SKIP LOCKED)."""
import os, sqlite3, threading

PATH = os.environ.get("CIMW_QUEUE", os.path.join(os.path.dirname(__file__), "..", "queue.sqlite"))


_local = threading.local()


def connect():
    """One connection per thread (Snakemake checks job status from its own thread)."""
    con = getattr(_local, "con", None)
    if con is None:
        con = sqlite3.connect(PATH, timeout=30, isolation_level=None)
        con.execute("pragma journal_mode=wal")
        _local.con = con
    return con


def init(slots, mem_mb):
    con = connect()
    con.executescript("""
    drop table if exists jobs; drop table if exists control; drop table if exists events;
    create table jobs (id integer primary key, batch text, rule text, spec text, outkey text, threads int, mem_mb int,
        priority int, state text, worker_pid int, error text, submitted real, started real, finished real);
    create table control (paused int, slots int, mem_mb int);
    create table events (t real, batch text, event text, rule text, jobid int, detail text);
    """)
    con.execute("insert into control values (0, ?, ?)", (slots, mem_mb))
