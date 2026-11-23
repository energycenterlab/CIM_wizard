# Gemini review: S1

_Model: gemini-4-argon-high via agy, plan mode, on a snapshot without .env. Generated 2026-11-18T12:06:44+01:00._

warning: --mode plan has no effect while slash command expansion is disabled.
1. [app/citydb/meta.py:37-66](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/app/citydb/meta.py#L37-L66) - **high** - Every `GET /api/v1/meta` call executes two uncached full/index scans over the 4M-row `cityobject` table (`GROUP BY` in `read_object_counts` and `ST_Extent(envelope)` in `read_building_extent_4326`); concurrent requests will saturate DB CPU and exhaust the 10-connection pool. Also, `read_object_counts` joins `objectclass` across all 4M rows before grouping instead of after. - Group by `objectclass_id` in a subquery before joining `objectclass`, and cache `read_meta` results (e.g., via a TTL cache or startup preload) or use `ST_EstimatedExtent` for fast bbox estimation.

2. [app/db.py:35-49](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/app/db.py#L35-L49) - **medium** - `create_engine` omits `connect_timeout` in `connect_args` and uses default transactional mode. If the DB host/tunnel is unreachable, `psycopg2` hangs until OS TCP timeout, blocking FastAPI threadpool workers; on normal requests, SQLAlchemy wraps read-only queries in unnecessary `BEGIN`/`ROLLBACK` round-trips. - Add `"connect_timeout": 5` to `connect_args` and set `isolation_level="AUTOCOMMIT"` on `create_engine` (since `default_transaction_read_only=on` is already enforced).

3. [app/settings.py:38-40](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/app/settings.py#L38-L40) - **medium** - `STATEMENT_TIMEOUT_MS` defaults to `120_000` (2 minutes) with a max pool of 10 connections (`POOL_SIZE=5`, `MAX_OVERFLOW=5`), and none of these fields validate bounds (`gt=0`). Ten slow queries can stall the entire gateway for 2 minutes, and setting `STATEMENT_TIMEOUT_MS=0` disables query timeouts completely. - Lower the default timeout (e.g., `15_000`–`30_000` ms) and constrain pool/timeout fields with `Field(gt=0, le=...)`.

4. [main.py:55-59](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/main.py#L55-L59) - **medium** - `/health` leaks internal DB topology (`CITYDB_HOST:CITYDB_PORT/CITYDB_NAME`) to unauthenticated callers and raises an unhandled 500 `OperationalError` when PostgreSQL is unreachable. - Return only `{"status": "ok"}` and catch `SQLAlchemyError` to return HTTP 503 with `{"status": "error"}`.

5. [app/settings.py:50](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/app/settings.py#L50) (and [.env.example:2](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/.env.example#L2)) - **low** - Hardcodes deployment IP `130.192.238.11` in committed defaults and example config, exposing internal infrastructure addresses. - Default `VIS_PUBLIC_BASE_URL` and `.env.example` hosts to `localhost` or `127.0.0.1`.

6. [main.py:42-49](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/main.py#L42-L49) - **low** - `allow_credentials=not allow_all` automatically enables cross-origin credentials whenever `CORS_ORIGINS` is restricted to explicit origins, even though this read-only gateway uses no cookies or auth headers. - Hardcode `allow_credentials=False`.

7. [main.py:21](file:///tmp/claude-1000/-home-matia-Desktop-ali-CIM-wizard/57075bfe-f14e-4ac5-b424-5036ad0dc04f/scratchpad/reviews/snap-S1/citydb_gateway/main.py#L21) - **low** - `settings = get_settings()` is evaluated at import time and captured by `lifespan`, preventing tests from overriding environment variables after importing `main`. - Call `get_settings()` inside `lifespan` and save it on `app.state.settings`.

Verdict: fix first

---

## Claude triage

| # | Decision | Reason / change |
|---|---|---|
| 1 | Accepted, partly | Measured: objectclass counts take 0.5 s and the extent 0.2 s. `read_object_counts` now groups before joining, and `/meta` is cached in-process for `META_CACHE_SECONDS` (300 s). |
| 2 | Accepted, partly | Added `connect_timeout=5`. Rejected AUTOCOMMIT: an export spans several queries and should read one consistent snapshot, which a read-only transaction gives. |
| 3 | Accepted | Default `STATEMENT_TIMEOUT_MS` lowered to 60 000. Pool and timeout fields are now bounded with `Field(gt=0, ...)`. |
| 4 | Accepted | `/health` returns only `{"status": ...}`, and 503 when the DB is unreachable. |
| 5 | Rejected | 130.192.238.11:28000 is the public 3DCityDB web map that `/vis/layers` must link to, and it is already published across the repo. It is a default, overridable through `VIS_PUBLIC_BASE_URL`. |
| 6 | Accepted | `allow_credentials=False`; the gateway uses no cookies or auth. |
| 7 | Rejected | Tests set environment variables and call `get_settings.cache_clear()` before importing `main`. CORS and the prefix need the settings at import time anyway. |

Tooling note: this run's `--mode plan` was disabled by `--disable-slash-commands`. The review ran on a scratch snapshot without `.env`, and no snapshot file was modified. Later reviews drop that flag.
