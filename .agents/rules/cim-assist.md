---
description: CIM Assist stages — dataset generation, fine-tuning, and evaluation
globs: 0LLM_txt2sql/**
alwaysApply: false
---

# CIM Assist

Text-to-spatial-SQL over the CIM Wizard database (objectives O3–O4 in `0derivable_docs/paper2/`). One project in three folders under `0LLM_txt2sql/`; each stage consumes the previous one's output.

| Stage | Folder | Output |
|---|---|---|
| Dataset | `0LLM_txt2sql/ai4db/` | Training pairs and benchmark JSONL |
| Fine-tune | `0LLM_txt2sql/txt2ssql/` | Adapters per base model, in `ftv2/` and `ftv3/` |
| Evaluate | `0LLM_txt2sql/assist_cim/` | Agent runs, execution accuracy, figures and tables |

## Rules

- The stages point at each other with sibling paths (`--benchmark ../ai4db/...`). Run a script from its own stage folder, and keep the three folders side by side.
- Generation scripts are staged and reproducible: seed the RNG, keep the taxonomy declarations (`TASK_TAXONOMY`, `DOMAIN_TAXONOMY`, `CIM_SCHEMAS`) at module top, and write JSONL. Do not hand-edit a generated `.jsonl`.
- The schema in `0LLM_txt2sql/ai4db/stage1_cim_v2.py` and `0LLM_txt2sql/assist_cim/CIM_DATABASE_SCHEMA.txt` describes the real `cim_vector` tables. When the backend schema changes, update these too, or the generated SQL trains on a schema that no longer exists.
- One fine-tuning script per base model and task shape (`*_q2sql.py`, `*_q2inst.py`, `*_qinst2sql.py`). Copy an existing script rather than adding a model branch inside one.
- Report execution accuracy from `0LLM_txt2sql/assist_cim/evaluator_v2.py`. Keep the benchmark split fixed so numbers stay comparable with the thesis (`0derivable_docs/thesis_CIM_wizard_Assist/`) and `0derivable_docs/paper2/`.
- These scripts run against a database and local or Ollama models. Read connection details and model endpoints from environment variables, not hardcoded hosts.
