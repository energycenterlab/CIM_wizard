# citydb_assist

Text-to-SQL for 3DCityDB (CityGML 2.0 plus Energy ADE): a dataset, a fine-tuned model and an agent. The first target is the Torino database on cloud3:65432. The plan is in [PLAN.md](PLAN.md).

| Path | What |
|---|---|
| [PLAN.md](PLAN.md) | Phases, record format, open decisions |
| [RELATED_WORK.md](RELATED_WORK.md) | Who else does natural language to SQL over 3DCityDB/CityGML, and where this project fits (web search of 2026-11-23) |
| [schema_card.md](schema_card.md) | Schema context and traps, measured on the live DB; used as the prompt context |
| [seeds/gold_seed_v0.yaml](seeds/gold_seed_v0.yaml) | 68 hand-written question/SQL templates with params and value pools |
| `seeds/gold_seed_v0.validated.jsonl` | The seeds rendered and executed, with result hashes (generated) |
| [tools/validate_seeds.py](tools/validate_seeds.py) | Runs every seed read-only on the live DB |

## Validate the seeds

```bash
cd 0LLM_txt2sql/citydb_assist
CITYDB_PASSWORD=... /home/matia/anaconda3/envs/webgis/bin/python tools/validate_seeds.py
```

It connects with the same `CITYDB_*` variables as `citydb_gateway/.env`, defaulting to 130.192.238.11:65432/citydb. Each seed runs in a read-only transaction with a 90 s statement timeout. It exits with code 1 if any answerable seed fails or returns no rows. Use `--only ID ...` to run some seeds only.

## Add a seed

Copy an entry in the YAML and give it a new `DOMAIN_NN` id. Put the defaults in `params` and use `{name}` in both the question and the SQL. Then run the validator. Rules:
- write the SQL by hand and check it against the result;
- use gmlids, never database ids;
- count surfaces through `building_id`;
- cast double precision before `ROUND`.
