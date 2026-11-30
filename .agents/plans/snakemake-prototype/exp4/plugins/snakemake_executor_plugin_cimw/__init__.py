"""Prototype executor plugin: Snakemake keeps the DAG, resume and rerun logic; each ready job goes
into the shared queue, and cim_wizard_2's warm worker pool runs it within one server-wide budget."""
import json, os, sys, time
from typing import List, Generator

from snakemake_interface_executor_plugins.executors.base import SubmittedJobInfo
from snakemake_interface_executor_plugins.executors.remote import RemoteExecutor
from snakemake_interface_executor_plugins.settings import CommonSettings
from snakemake_interface_executor_plugins.jobs import JobExecutorInterface

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import queue_db  # noqa: E402

common_settings = CommonSettings(
    non_local_exec=True,
    implies_no_shared_fs=False,
    job_deploy_sources=False,
    pass_default_storage_provider_args=False,
    pass_default_resources_args=False,
    pass_envvar_declarations_to_cmd=False,
    auto_deploy_default_storage_provider=False,
    init_seconds_before_status_checks=0,
)


class Executor(RemoteExecutor):
    def __post_init__(self):
        self.batch = os.environ.get("CIMW_BATCH", "batch")
        self.con = queue_db.connect()
        self.next_seconds_between_status_checks = 0.2

    def run_job(self, job: JobExecutorInterface):
        p = json.loads(job.properties())
        spec = {k: p[k] for k in ("rule", "wildcards", "params", "threads")}
        spec["output"] = [os.path.abspath(o) for o in job.output]
        outkey = "|".join(sorted(spec["output"]))
        res = dict(job.resources)
        # a chain shared by several batches: attach to the job already queued or running for the same files
        row = queue_db.connect().execute("select id from jobs where outkey=? and state in ('ready','running')", (outkey,)).fetchone()
        if row:
            jid = row[0]
        else:
            jid = queue_db.connect().execute(
                "insert into jobs (batch, rule, spec, outkey, threads, mem_mb, priority, state, submitted) values (?,?,?,?,?,?,?, 'ready', ?)",
                (self.batch, job.rule.name, json.dumps(spec, default=str), outkey, job.threads, int(res.get("mem_mb", 100)),
                 int(job.priority or 0), time.time())).lastrowid
        self.report_job_submission(SubmittedJobInfo(job=job, external_jobid=str(jid)))

    async def check_active_jobs(self, active_jobs: List[SubmittedJobInfo]) -> Generator[SubmittedJobInfo, None, None]:
        for j in active_jobs:
            state, err = queue_db.connect().execute("select state, error from jobs where id=?", (int(j.external_jobid),)).fetchone()
            if state == "done":
                self.report_job_success(j)
            elif state in ("failed", "cancelled"):
                self.report_job_error(j, msg=f"{state} in the worker pool: {err}")
            else:
                yield j

    def cancel_jobs(self, active_jobs: List[SubmittedJobInfo]):
        ids = [int(j.external_jobid) for j in active_jobs]
        queue_db.connect().executemany("update jobs set state='cancel' where id=? and state in ('ready','running')", [(i,) for i in ids])
