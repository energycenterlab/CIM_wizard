# citydb_assist: plan

**Goal.** A local language model fine-tuned to turn questions into SQL over a 3DCityDB (the CityGML 2.0 relational schema plus the Energy ADE), and an agent built on it that answers questions about the city model. The first target is the live Torino database on cloud3.

**How it relates to 0LLM_txt2sql.** It reuses the pipeline (`ai4db` → `txt2ssql` → `assist_cim`). The schema, the dataset rules and the evaluation reference change.

## 1. Target databases

| Port on cloud3 | 3DCityDB | SRID | Content | Role |
|---|---|---|---|---|
| **65432** | 4.4.0 | 32632 | Torino: 52k buildings + Energy ADE (thermal zones, surface metrics, TABULA constructions), 105k trees, TIN relief, roads, water | **Main**: train, dev and test |
| 25432 | 4.4.2 | 28992 | Dutch test model with a few thousand buildings, but every Energy ADE class filled (schedules, devices, EPCs, occupants, weather, PV) | ADE breadth plus a schema-transfer test |
| 45432 | 4.4.2 | 32632 | Torino buildings only, no ADE | Test that the model handles a missing ADE |

The schema knowledge the model must learn is in [schema_card.md](schema_card.md). Every fact in it was measured on 65432. The main ones:
- every surface is stored twice (once on the building, once on the thermal zone);
- geometry hangs off `surface_geometry.root_id`;
- there is no SFCGAL, so use the ADE `total_surf_area` for true areas;
- the construction period comes from the TABULA construction names;
- the envelope index also holds 4.6M wall surfaces.

## 2. Pipeline

```
 gold seeds (hand-written, validated)          seeds/gold_seed_v0.yaml  ← we are here
        │  stage 1: fill templates from the value pools (real gmlids, species, sites, places)
        ▼
 expanded pairs ── execute on 65432 ── drop errors / timeouts, tag empty results
        │  stage 3: LLM augmentation (reuse ai4db/stage3_v2.py strategies)
        │     paraphrase EN + IT · personas · noisy wording · sql_rewrite · question_to_sql
        │     keep a new SQL only if its result hash equals the gold hash   ← new rule
        ▼
 + negatives (NO_DATA from empty ADE tables, UNSAFE writes, OUT_OF_SCOPE, AMBIGUOUS)
        │  curator.py: stratified split by domain × task × complexity, whole templates held out
        ▼
 train / dev / test  +  gold test (the seeds with their default params)  +  transfer test (25432)
        │  txt2ssql/ftv3-style QLoRA, prompt = schema card + question → SQL
        ▼
 fine-tuned model ── evaluator_v2 (execution accuracy, self-correction, per-domain matrix)
        ▼
 agent (LangGraph): route → retrieve → generate → guard → execute → repair → answer (+ map link)
```

## 3. Phases

**P0. Gold seeds.** v0 is done: 68 seeds, all of which run on 65432 (median 31 ms, slowest 14 s).
- v1 target is about 150 seeds, at least 2 in every domain × complexity cell, reviewed by you.
- Gaps to fill:
  - WATER (1 seed) and GENERIC_ATTRIBUTE (2 seeds);
  - complexity 3 in META, TRANSPORTATION and WATER;
  - SPATIAL_PROCESSING and SPATIAL_CLUSTERING (for example DBSCAN of street trees, or merging buildings into blocks);
  - appearance and texture questions;
  - building installations (the IFC energy center).

**P1. Expansion.** Each template is filled K times from `pools`, which are queries against the live database. Every filled pair is executed and stores its `result_hash`. Pairs that fail or run past the timeout are dropped. About 10% of empty results are kept as "no rows match" examples. Duplicates are removed by (template, result hash). Target: 5–10k pairs.

**P2. Augmentation.** Reuse the `stage3_v2.py` strategies through OpenRouter, with three changes:
- (a) questions in English and Italian (people in Torino ask about "alberi nel Parco del Valentino");
- (b) a persona and noise field: typos, vague units, and "near the Mole" instead of coordinates, with the place resolved through the `place` pool;
- (c) **execution equivalence**: a rewritten or regenerated SQL is accepted only if its result hash matches the gold one. In v2 this was checked by a model; here it is checked by running the SQL.

Target: 20–30k pairs.

**P3. Negatives (8–10%).**
- NO_DATA: questions about ADE tables that are empty in Torino (schedules, EPCs, occupants, devices, weather) and about feature types that are absent (bridges, land use).
- UNSAFE: write and DDL requests, which must be refused.
- OUT_OF_SCOPE and AMBIGUOUS: reuse `generate_negative_samples.py`. For AMBIGUOUS the model answers with a clarifying question.

**P4. Splits.** Use `curator.py` with two additions:
- hold out whole templates (about 20%), so the test measures generalization rather than memorized SQL shapes;
- keep two separate test sets: the gold seeds, and a small hand-written set on 25432.

**P5. Fine-tuning.** Start from the `txt2ssql/ftv3/qwen25_14b_q2sql.py` QLoRA setup on the same GPU host as v3. Baselines, from cheapest up:
1. the base model with the schema card;
2. the base model with the schema card plus the 5 nearest seeds (RAG few-shot);
3. a frontier model with the schema card;
4. the fine-tuned model.

Candidates: a 14B coder model, which is the quality anchor and matches v3, and a 7–8B model for agent latency.

**P6. Evaluation.** Adapt `assist_cim/evaluator_v2.py`. Its reference changes from a model's judgment to the result hash.
- Execution accuracy: result hash equality, with the existing subset match for column-order cases.
- Valid-SQL rate and self-correction gain (the agent's EA score).
- Abstain and refuse accuracy on the negatives.
- Latency.
- A heatmap by domain × complexity.

**P7. Agent.** A LangGraph graph with these nodes:
1. **route**: is the question answerable, and which domain is it about?
2. **retrieve**: the schema card plus the nearest seeds.
3. **generate**: the fine-tuned model, served by Ollama or vLLM.
4. **guard**: read-only parse, add a `LIMIT`, `statement_timeout`, and an `EXPLAIN` cost gate.
5. **execute**.
6. **repair**: on an error, retry up to 3 times.
7. **answer**: text, a table, and the gmlids as a link to the 3DCityDB web map (citydb_gateway `/vis/viewer-link`) or as a GeoJSON export.

Tools: a Torino gazetteer that turns a place name into lon/lat, plus the citydb_gateway endpoints for exports.

## 4. Record format (JSONL)

The fields stay compatible with `ai4db` and `ftv3`, which read `question` and `sql_postgis`. Added fields: `answerable`, `domain_type`, `persona`, `params`, the template, `database` and `execution`, which holds status, ms, columns, row_count, sample_rows and result_hash. `tools/validate_seeds.py` writes this format.

## 5. Coverage of v0

| Domain | Seeds | Easy | Medium | Hard |
|---|---:|---:|---:|---:|
| CORE_METADATA | 4 | 3 | 1 | 0 |
| BUILDING | 15 | 8 | 6 | 1 |
| BUILDING_SURFACE | 6 | 1 | 4 | 1 |
| ENERGY_ADE | 11 | 1 | 6 | 4 |
| VEGETATION | 10 | 4 | 5 | 1 |
| RELIEF | 6 | 2 | 3 | 1 |
| TRANSPORTATION | 4 | 2 | 2 | 0 |
| WATER | 1 | 0 | 1 | 0 |
| GENERIC_ATTRIBUTE | 2 | 2 | 0 | 0 |
| CROSS_THEME | 4 | 0 | 0 | 4 |
| NEGATIVE | 5 | 5 | 0 | 0 |

## 6. Open decisions

1. **Scope of v1:** Torino only, or Torino plus the Dutch ADE database from the start?
2. **Base model and size:** 14B (as in v3) or 7–8B for the agent?
3. **Italian questions:** include them in the training data?
4. **Read-only DB role:** create a `citydb_assist_ro` role on 65432 for the agent? The `cim_wizard_user` role can write.

## 7. Risks

- **Database reloads.** Ids and result hashes change when Torino is reloaded. Seeds use gmlids, never ids. Run `validate_seeds.py` again after every reload and compare the hashes.
- **Heavy queries.** `surface_geometry` holds 15.8M rows (8 GB), so careless spatial joins time out. The timeout, the EXPLAIN gate and the trap list in the schema card are the defence. Timeouts are recorded as failures, not silently dropped.
- **Coverage gaps can look like model errors.** Constructions exist for only 44,563 of 52,002 buildings. Year of construction is set for only 1,759. The negative and "no rows" examples teach the difference.
