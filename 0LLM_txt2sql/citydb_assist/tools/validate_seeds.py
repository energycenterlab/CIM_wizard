#!/usr/bin/env python3
"""Run every seed's SQL on the live 3DCityDB and record what comes back.

Each seed is rendered with its default params and executed in a read-only
transaction with a statement timeout. The output JSONL keeps the fields the
ai4db / txt2ssql pipeline expects (question, sql_postgis, task_type, ...) plus
an `execution` block with the status, run time, columns, row count, the first
rows and a hash of the full result set. The hash is the reference for
execution-accuracy scoring later.

Connection: CITYDB_HOST / CITYDB_PORT / CITYDB_NAME / CITYDB_USERNAME /
CITYDB_PASSWORD (same names as citydb_gateway/.env). The password can also come
from PGPASSWORD.

    python tools/validate_seeds.py                      # all seeds
    python tools/validate_seeds.py --only NRG_05 VEG_07 # some seeds
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import psycopg
import yaml

HERE = Path(__file__).resolve().parent.parent
DEFAULT_SEEDS = HERE / "seeds" / "gold_seed_v0.yaml"
WRITE_SQL = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy)\b", re.I)


def render(text: str | None, params: dict) -> str | None:
    if text is None:
        return None
    for key, value in params.items():
        text = text.replace("{" + key + "}", str(value))
    left = re.findall(r"\{([a-z_]+)\}", text)
    if left:
        raise ValueError(f"unfilled params {left}")
    return text


def jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, (bytes, memoryview)):
        return "<bytes>"
    if isinstance(v, str) and len(v) > 200:
        return v[:200] + "…"
    return v


def result_hash(rows: list[tuple]) -> str:
    norm = sorted(json.dumps([jsonable(x) for x in r], default=str) for r in rows)
    return hashlib.sha256("\n".join(norm).encode()).hexdigest()[:16]


def connect():
    pw = os.environ.get("CITYDB_PASSWORD") or os.environ.get("PGPASSWORD")
    if not pw:
        sys.exit("Set CITYDB_PASSWORD (or PGPASSWORD).")
    return psycopg.connect(
        host=os.environ.get("CITYDB_HOST", "130.192.238.11"),
        port=int(os.environ.get("CITYDB_PORT", "65432")),
        dbname=os.environ.get("CITYDB_NAME", "citydb"),
        user=os.environ.get("CITYDB_USERNAME", "cim_wizard_user"),
        password=pw,
        connect_timeout=10,
        autocommit=False,
    )


def run(conn, sql: str, timeout_s: int) -> dict:
    t0 = time.perf_counter()
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = '{int(timeout_s)}s'")
            cur.execute(sql)
            cols = [d.name for d in cur.description] if cur.description else []
            rows = cur.fetchall() if cur.description else []
        conn.rollback()
        return {
            "status": "ok" if rows else "empty",
            "ms": round((time.perf_counter() - t0) * 1000),
            "columns": cols,
            "row_count": len(rows),
            "sample_rows": [[jsonable(x) for x in r] for r in rows[:5]],
            "result_hash": result_hash(rows),
        }
    except Exception as exc:  # noqa: BLE001 - every failure is a finding
        conn.rollback()
        return {"status": "error", "ms": round((time.perf_counter() - t0) * 1000),
                "error": str(exc).strip().splitlines()[0]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=Path, default=DEFAULT_SEEDS)
    ap.add_argument("--out", type=Path, default=None, help="default: <seeds>.validated.jsonl")
    ap.add_argument("--only", nargs="*", default=None, help="seed ids to run")
    ap.add_argument("--timeout", type=int, default=90, help="statement timeout in seconds")
    args = ap.parse_args()

    doc = yaml.safe_load(args.seeds.read_text())
    seeds = doc["seeds"]
    if args.only:
        seeds = [s for s in seeds if s["id"] in set(args.only)]
    out = args.out or args.seeds.with_suffix(".validated.jsonl")

    ids = [s["id"] for s in doc["seeds"]]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        sys.exit(f"duplicate seed ids: {sorted(dupes)}")

    conn = connect()
    records, failures = [], 0
    for s in seeds:
        params = s.get("params") or {}
        question = render(s["question"], params)
        sql = render(s.get("sql"), params)
        if sql and WRITE_SQL.search(re.sub(r"'[^']*'", "''", sql)):
            sys.exit(f"{s['id']}: seed SQL must be read-only")
        execution = run(conn, sql, args.timeout) if sql else {"status": "no_sql"}
        answerable = s.get("answerable", True)
        bad = execution["status"] == "error" or (answerable and execution["status"] != "ok")
        failures += bad
        records.append({
            "id": s["id"],
            "question": question,
            "sql_postgis": sql.strip() if sql else None,
            "answerable": answerable,
            "expected_answer": s.get("expected_answer"),
            "domain_type": s["domain"],
            "task_type": s["task_type"],
            "task_complexity": s["complexity"],
            "persona": s.get("persona"),
            "params": params,
            "template_question": s["question"],
            "template_sql": s.get("sql"),
            "note": s.get("note"),
            "database": doc["meta"]["target"],
            "execution": execution,
        })
        flag = "FAIL" if bad else "ok  "
        detail = execution.get("error") or f"{execution.get('row_count', '-')} rows"
        print(f"{flag} {s['id']:<8} {execution.get('ms', 0):>7} ms  {detail}")

    conn.close()
    with out.open("w") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\n{len(records) - failures}/{len(records)} passed -> {out}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
