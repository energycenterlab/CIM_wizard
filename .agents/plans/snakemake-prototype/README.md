# Snakemake fit tests for cim_wizard_2 (2026-11-26)

Scratch experiments behind arch-cim-wizard-2.md §23 and the "Snakemake" part of the architecture deck.
SQLite stands in for Postgres (`cim_wizard_process`); nothing here talks to a real database or gateway.

## Setup

A venv on top of the `webgis` env (geopandas comes from there; Snakemake is installed only in the venv):

    /home/matia/anaconda3/envs/webgis/bin/python -m venv --system-site-packages venv
    venv/bin/pip install snakemake==9.27.2

## Experiments

| Folder | What it shows | How to run (from the folder) |
|---|---|---|
| exp1 | Outputs that are only manifests; steps read and write the DB themselves; stale manifest after a DB delete; `reconcile.py`; crash after commit (plain INSERT fails on rerun, upsert passes); checksum of small files | `../venv/bin/python mkdb.py && ../venv/bin/snakemake -c4`; crash: `CRASH=c3 UPSERT=0 ../venv/bin/snakemake -c4` |
| exp2 | Checkpoint vs static chunk list in a dry run; DAG build time; per-job cost of `script:` | `../venv/bin/snakemake -s Snakefile.static -n --config nchunks=25` |
| exp3 | Lock in one folder; no lock across folders; SIGINT to the PID vs to the process group | `./run_tests.sh`, `./run_cancel_pg.sh` |
| exp4 | Executor plugin `cimw` + logger plugin `cimw` + warm worker pool: two batches, one budget, pause, live resize, cancel one job, shared chains attached | `./demo.sh`, `./compare.sh` |

Plugins are found because `exp4/plugins` is on `PYTHONPATH` (Snakemake discovers modules named
`snakemake_executor_plugin_*` and `snakemake_logger_plugin_*`).

## Results (workstation: 12 cores, 15 GB)

- `script:` job ≈ 0.65 s overhead; `run:` job ≈ 0.7 s (it starts a whole Snakemake per job).
- Warm pool: 17–24 ms per job (fork from a parent with geopandas loaded).
- 12 chunks × 3 steps (20.4 s of work) on 3 slots: local executor 22.8 s, `cimw` pool 8.9 s (ideal 6.8 s).
- Dry run: 2 jobs visible with a checkpoint, 126 with a static list; 12,501-job DAG in 3.5 s, 271 MB.
- Two batches on one pool: no job started while paused; never above the MB budget; B reused A's chains;
  cancelling one job failed only it; resume ran only it; 183 events from the logger plugin.
