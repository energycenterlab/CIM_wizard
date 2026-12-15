"""
Quality tagging system for the distribution grid generation pipeline.

Every data element produced, estimated, or assumed must carry a QualityRecord
that describes its provenance and confidence level. Records are persisted to the
data_quality_log table and used to generate per-case-study confidence reports.

Tags (in descending confidence order):
  MEASURED  — from official/proprietary source, directly recorded
  DERIVED   — computed deterministically from measured data
  ESTIMATED — statistical estimate with a documented methodology
  ASSUMED   — assumption with a documented basis
  SYNTHETIC — fabricated with no local data basis
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


class QualityTag(Enum):
    MEASURED  = "MEASURED"
    DERIVED   = "DERIVED"
    ESTIMATED = "ESTIMATED"
    ASSUMED   = "ASSUMED"
    SYNTHETIC = "SYNTHETIC"

    @property
    def default_confidence(self) -> float:
        return {
            "MEASURED":  92.0,
            "DERIVED":   87.0,
            "ESTIMATED": 60.0,
            "ASSUMED":   35.0,
            "SYNTHETIC": 10.0,
        }[self.value]


@dataclass
class QualityRecord:
    field_name: str
    entity_type: str        # 'substation', 'census_section', 'demand_area', 'mv_line', etc.
    tag: QualityTag
    source: str             # human-readable provenance string
    confidence_pct: float   # 0–100
    area_id: str = ""
    entity_id: str = ""
    notes: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def log_quality(conn, record: QualityRecord) -> None:
    """Insert a QualityRecord into data_quality_log."""
    import psycopg2.extras
    sql = """
        INSERT INTO data_quality_log
            (area_id, field_name, entity_type, entity_id,
             tag, confidence_pct, source, notes, created_at)
        VALUES
            (%(area_id)s, %(field_name)s, %(entity_type)s, %(entity_id)s,
             %(tag)s, %(confidence_pct)s, %(source)s, %(notes)s, %(created_at)s)
    """
    with conn.cursor() as cur:
        cur.execute(sql, {
            "area_id":        record.area_id,
            "field_name":     record.field_name,
            "entity_type":    record.entity_type,
            "entity_id":      record.entity_id,
            "tag":            record.tag.value,
            "confidence_pct": record.confidence_pct,
            "source":         record.source,
            "notes":          record.notes,
            "created_at":     record.created_at,
        })
    conn.commit()


def log_quality_bulk(conn, records: list[QualityRecord]) -> None:
    """Insert many QualityRecords in a single transaction."""
    if not records:
        return
    import psycopg2.extras
    rows = [
        (r.area_id, r.field_name, r.entity_type, r.entity_id,
         r.tag.value, r.confidence_pct, r.source, r.notes, r.created_at)
        for r in records
    ]
    sql = """
        INSERT INTO data_quality_log
            (area_id, field_name, entity_type, entity_id,
             tag, confidence_pct, source, notes, created_at)
        VALUES %s
    """
    with conn.cursor() as cur:
        psycopg2.extras.execute_values(cur, sql, rows)
    conn.commit()


def generate_confidence_report(area_id: str, conn, output_path: Optional[str] = None) -> str:
    """
    Query data_quality_log for the given area_id, compute confidence
    statistics, and write a markdown report.

    Returns the report as a string. Also writes to output_path if provided.
    """
    import psycopg2.extras

    sql = """
        SELECT entity_type, field_name, tag, confidence_pct, source, notes
        FROM data_quality_log
        WHERE area_id = %(area_id)s
        ORDER BY entity_type, field_name
    """
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, {"area_id": area_id})
        rows = [dict(r) for r in cur.fetchall()]

    if not rows:
        return f"# Confidence Report: {area_id}\n\nNo quality records found.\n"

    import pandas as pd
    df = pd.DataFrame(rows)

    tag_order = ["MEASURED", "DERIVED", "ESTIMATED", "ASSUMED", "SYNTHETIC"]
    tag_counts = df["tag"].value_counts().reindex(tag_order, fill_value=0)
    overall_confidence = df["confidence_pct"].mean()

    # Per-stage breakdown (entity_type as proxy for pipeline stage)
    stage_summary = (
        df.groupby("entity_type")["confidence_pct"]
        .agg(["mean", "min", "count"])
        .rename(columns={"mean": "avg_confidence", "min": "min_confidence", "count": "n_records"})
        .round(1)
    )

    # Tag distribution as percentage
    tag_pct = (tag_counts / tag_counts.sum() * 100).round(1)

    lines = [
        f"# Data Confidence Report: {area_id}",
        "",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Overall",
        "",
        f"**Weighted mean confidence: {overall_confidence:.1f}%**",
        f"Total quality records: {len(df)}",
        "",
        "## Tag Distribution",
        "",
        "| Tag | Count | Share |",
        "|---|---|---|",
    ]
    for tag in tag_order:
        lines.append(f"| {tag} | {tag_counts[tag]} | {tag_pct[tag]:.1f}% |")

    lines += [
        "",
        "## Confidence by Pipeline Stage",
        "",
        "| Stage (entity_type) | Avg confidence | Min confidence | Records |",
        "|---|---|---|---|",
    ]
    for stage, row in stage_summary.iterrows():
        lines.append(
            f"| {stage} | {row['avg_confidence']:.1f}% | {row['min_confidence']:.1f}% | {int(row['n_records'])} |"
        )

    lines += [
        "",
        "## Field-Level Detail",
        "",
        "| Entity type | Field | Tag | Confidence | Source |",
        "|---|---|---|---|---|",
    ]
    for _, r in df.drop_duplicates(subset=["entity_type", "field_name", "tag"]).iterrows():
        lines.append(
            f"| {r['entity_type']} | {r['field_name']} | {r['tag']} "
            f"| {r['confidence_pct']:.0f}% | {r['source']} |"
        )

    lines += ["", "---", "_Report generated by powergrid.quality_"]
    report = "\n".join(lines) + "\n"

    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w") as f:
            f.write(report)

    return report
