"""Prototype logger plugin: Snakemake's own events (job started, finished, error, progress) go into the
events table that the UI reads, instead of being parsed from the log."""
import os, sys, time
from logging import LogRecord
from snakemake_interface_logger_plugins.base import LogHandlerBase

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import queue_db  # noqa: E402


class LogHandler(LogHandlerBase):
    def __post_init__(self):
        self.con = queue_db.connect()
        self.batch = os.environ.get("CIMW_BATCH", "batch")

    def emit(self, record: LogRecord) -> None:
        ev = getattr(record, "event", None)
        if ev is None:
            return
        ev = str(ev)
        if ev not in ("job_info", "job_started", "job_finished", "job_error", "progress", "error"):
            return
        jobid = getattr(record, "jobid", None) or getattr(record, "job_ids", None)
        detail = ""
        if ev == "progress":
            detail = f"{getattr(record, 'done', '?')}/{getattr(record, 'total', '?')}"
        elif ev == "job_info":
            detail = str(getattr(record, "wildcards", ""))
        queue_db.connect().execute("insert into events values (?,?,?,?,?,?)",
                         (time.time(), self.batch, ev, getattr(record, "rule_name", None), str(jobid) if jobid is not None else None, detail))

    @property
    def writes_to_stream(self): return False
    @property
    def writes_to_file(self): return False
    @property
    def has_filter(self): return True
    @property
    def has_formatter(self): return True
    @property
    def needs_rulegraph(self): return False
