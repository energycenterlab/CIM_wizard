# Full Italy Distribution Grid Generation — Roadmap

This document captures the strategy for generating synthetic MV/LV distribution
networks for all Italian comuni. It is **not implemented** in the current codebase
(branch `feature/distribution-study`). The two case studies (Turin, Bergamo) in
that branch serve as the pilot and must be completed first.

---

## Prerequisites

1. Case study pipeline fully validated for Turin and Bergamo.
2. `generation_log` table in place (created by `setup_db.py`).
3. External data sources working: ISTAT census sections, CLC, OSM buildings.
4. Dingo and PyLovo wrappers stable with Italian configuration.

---

## Regional Tiers

Process regions in three tiers based on DB data quality. Work smallest→largest
within each tier to catch pipeline bugs early.

### Tier 1 — Best data (start here)

| Region | Code | ~Total records | Rationale |
|---|---|---|---|
| Veneto | 5 | 451,459 | Highest record density |
| Lombardia | 3 | 235,527 | Best HV voltage fill rate (4,759 HV lines) |
| Toscana | 9 | 193,958 | High coverage, good geographic spread |

Start with a single province (e.g. Provincia di Bergamo for Lombardia, already
validated), expand to all comuni in the province, then the full region.

### Tier 2 — Medium data

Friuli-Venezia Giulia (6), Emilia-Romagna (8), Lazio (12), Calabria (18),
Abruzzo (13).

### Tier 3 — Sparse data (PyPSA-Eur backbone required)

Piemonte (1), Sardegna (20), Sicilia (19), Molise (14), Basilicata (17),
Valle d'Aosta (2).

Turin is the Tier 3 pilot — its pipeline already handles the zero-substation fallback.

---

## Execution Strategy

### `scripts/generate_full_italy.py` (to be implemented)

```python
def generate_region(
    region_code: int,
    tool: str = "dingo",        # or "pylovo" or "both"
    parallel_workers: int = 4,
    resume: bool = True,        # check generation_log before re-running
):
    """
    For each comune in the region:
    1. Check generation_log WHERE area_id=X AND status='done' — skip if exists
    2. get_study_area(comune_name, istat_code)
    3. build_load_areas_gdf(study_area)
    4. run_dingo_for_area / run_pylovo_for_area
    5. export_to_db — writes to synthetic_distribution_* tables
    6. Update generation_log: status='done', n_mv_lines, n_lv_lines, etc.
    """
```

### Parallelism

Use `concurrent.futures.ProcessPoolExecutor(max_workers=4)` with one worker per
comune. Each worker opens its own DB connection. The `generation_log` table
prevents duplicate runs.

### Estimated runtime

Italy has 7,904 comuni. With ~3 s per comune (Dingo MV only, no PyLovo):
- Single worker: ~6.5 hours
- 4 workers: ~1.6 hours

Adding PyLovo LV generation roughly doubles the time.

### Storage estimate

Each comune produces ~50–500 MV line segments + ~200–2,000 LV segments.
Estimated total rows in `synthetic_distribution_lines`: 10M–50M.
Estimated disk: ~5–25 GB for geometry + indexes.

---

## HV/MV Gap Management for National Run

For the national run, the imputation strategies in `powergrid/imputation.py`
must be run before generation starts. Additional steps needed:

1. **Load all ISTAT comuni SHP** into a `istat_comuni` PostGIS table
   (currently only sezioni di censimento are fetched per-comune).
2. **Batch-fetch OSM buildings** per province rather than per-comune
   (avoids Overpass rate limiting).
3. **Pre-compute Voronoi service areas** for all substations nationally using
   PostGIS `ST_VoronoiPolygons`, store in `substation_service_areas` table.
4. **Validate against TERNA statistics**: after generating a full region,
   compare aggregate MV feeder lengths and transformer counts against
   TERNA's published regional statistics.

---

## Output Validation

After generating a region, run:

```bash
conda run -n powergrid python scripts/validate_region.py --region 3
```

Checks:
- Total MV length vs TERNA published value (±30% tolerance)
- Transformer count per 1,000 inhabitants vs national average
- Zero rows in `generation_log WHERE status='failed'`

---

## Known Risks

| Risk | Mitigation |
|---|---|
| Overpass API rate limiting for 7,904 communes | Batch by province; use local OSM extract if needed |
| Dingo fails on very small communes (<100 population) | Set minimum demand threshold; skip and log |
| PyPSA-Eur backbone missing for some Tier 3 areas | Use TERNA's published substation coordinates as fallback |
| DB size grows beyond single-machine limits | Partition `synthetic_distribution_lines` by region |
