# Related work: natural language to SQL over 3D city databases

Web search done on 2026-11-23. **Read** means the full text was read. **Abstract** means only the abstract or a summary of the page was read.

## Bottom line

**No one has fine-tuned an LLM to write SQL for the 3DCityDB schema, and no one queries Energy ADE data in natural language.** Every 3DCityDB/CityGML system so far prompts a large commercial model: GPT, Claude, Gemini or DeepSeek. They are tested on 20–100 hand-graded questions about buildings only, and none releases an execution-checked question/SQL dataset. The 3DCityDB core team names both gaps as future work: small local models such as Qwen, and ADEs including the Energy ADE (Yao et al. 2026). Fine-tuning works for spatial SQL in general (AtlasSQL-BR) and for building models (BIMCoder), but nobody has applied it to 3DCityDB.

## 1. Natural language to SQL on 3DCityDB (closest)

| Work | What | Model / adaptation | Evaluation | Read |
|---|---|---|---|---|
| **Yao, Patenge, Gong, Nagel, Kolbe**: *Extending 3DCityDB with Oracle AI Database Support and LLM-Based Natural Language Interfaces*, 3D GeoInfo 2026 (ISPRS Archives L-4/W2-2026) | 3DCityDB **v5** on Oracle 26ai with SELECT AI. Annotating tables fails on the v5 schema, where attributes are stored as rows (EAV), so they generate a `PROPERTY_CATALOG` view from the JSON schema mappings and render it into the prompt. | GPT-5.4, Gemini 3.5 Flash, Claude Opus 4.8. Prompting only, explicitly "without task-specific fine-tuning". | More than 20 queries on **one** building (HFT Stuttgart, IFC converted to CityGML 3.0), checked by hand. All correct, and none correct without the catalog. **Future work:** local open models such as Qwen, and automatic support for ADEs (they name the Energy ADE). | Read |
| **tum-gis/3dcitydb-mcp-server** (TUM: Kanna, Kolbe), Apache-2.0, v1.2.2 of Nov 2026 | An MCP server plus a chat app for 3DCityDB **v5**. About 18 tools (object classes, property resolution, examples, `run_query` limited to SELECT/WITH with a read-only role), assembled into one system prompt. | Anthropic, OpenAI, or Ollama (local). No fine-tuning. No ADE support mentioned. | 100 queries at 4 complexity levels for an ISPRS Annals 2026 paper. Graded by hand on correctness, completeness, relevance, clarity and language. Results are not on the page. | Abstract (README) |
| **Kanna & Kolbe**: *Advanced User Interaction with Urban Digital Twins using LLMs*, ISPRS Annals X-G-2025 | Natural language to SQL over CityGML plus SensorThings (time series), for the EU ASCEND Positive Energy District project (Harthof, Munich). | GPT-3.5, prompting. | Stakeholder questions, qualitative. | Abstract |
| **Kanna & Kolbe**: *Automatic Enrichment of Semantic 3D City Models using LLMs*, 3D GeoInfo 2025 (ISPRS Annals X-4/W6-2025) | An enrichment agent that writes INSERTs and a query agent that writes SELECTs, both on 3DCityDB with CityGML 3.0. | GPT-4o, prompt carrying a 3DCityDB description. | SQL scored with BLEU and ROUGE-L, **not by executing it**. | Read |
| Kanna, talk at the Energy ADE 3.0 workshop 2026 (TU Delft) | An LLM agent with an SQL tool over the urban digital twin. | Not known. | Not known. | Not reachable |

## 2. CityGML through a graph and Cypher instead of SQL

| Work | What | Model | Evaluation | Read |
|---|---|---|---|---|
| **pykci** (Nguyen, Arzoumanidis, Dehbi, HafenCity Univ. Hamburg), SIGSPATIAL '26, [code](https://github.com/hcu-cml/pykci) | CityGML 2.0 converted to a compact Neo4j property graph; text to Cypher. | Claude Opus 4.8; local Gemma 4 31B, Qwen3.5 122B, Mistral Medium 3.5. Prompting only. | 20 questions. Claude got all 18 answerable ones right and flagged the 2 unanswerable ones. **Local models struggled with spatial tasks.** Average query length was 290 characters against **970 for the same queries in 3DCityDB SQL**, and database time 0.37 s against 2.62 s. | Abstract plus summary |
| **KCitychatBot** (Liu, Wang, Anhui Univ.), 3D GeoInfo 2025 | CityGML converted to a Neo4j knowledge graph, with CrewAI multi-agents. | DeepSeek-R1 writes the Cypher and DeepSeek-V3 writes the answer. Few-shot templates; the authors say explicitly "without fine-tuning". | Qualitative: accuracy, relevance and coherence. | Read |
| **CityLLM** (Lamsal, Zlatanova, Shen, UNSW), arXiv 2607.14542, Jul 2026 | A LangGraph agent over a deliberately **simplified** PostGIS schema built from CityJSON (Rotterdam, 853 LoD2 buildings), plus Neo4j holding OSM. Not 3DCityDB. | GPT-OSS-120B, Gemini 3.1 Flash Lite, GPT-5.4. Prompting with a system prompt of more than 3k tokens. | 54 queries graded by hand: GPT-OSS 54/54, Gemini 51/54, GPT-5.4 46/54. | Read (truncated) |
| AuthentiCity, arXiv 2607.25243 | A provenance knowledge graph and a natural-language-to-Cypher benchmark that includes declaring a question infeasible. | Not known. | Not known. | Search result only |
| *An Agent-Oriented Framework for CityGML Querying*, Sensors 26(21) 6817, 2026 | Metadata retrieval and a deterministic workflow over CityGML files. The LLM is optional. | Not known. | Not known. | Blocked (403) |

## 3. Spatial (PostGIS) text-to-SQL with fine-tuning or benchmarks

| Work | Relevance |
|---|---|
| **AtlasSQL-BR** (Lopes, Braghetto, USP), SBBD 2026 | 980 hand-annotated question/SQL pairs in Brazilian Portuguese, with 4 complexity tiers and 22 PostGIS functions. **LoRA on Llama-3.1-8B** (r=8, α=32, q/v projections). Token F1 went from 0.22 to 0.62 and geospatial-function F1 from 0.17 to 0.52. The scores are string metrics, not execution, and exact spatial-function match stayed at 7.7%. The authors argue that prompting alone does not hold to a closed vocabulary of spatial functions. Read. |
| **GeoSQL-Bench / GeoSQL-Eval** (Hou et al., Wuhan Univ.), arXiv 2509.25264 | 14,178 instances, 340 PostGIS functions and 82 synthetic databases, built from seeds, templates and an LLM. 24 models are evaluated, with no fine-tuning. Its scoring is worth borrowing: execution plus result type plus syntax tree, and for 3D results it compares each vertex Z through `ST_DumpPoints`. Read. |
| SpatialSQL (PVLDB vol. 19, 2026), a multi-agent spatial text-to-SQL paper (arXiv 2510.21045), FloodSQL-Bench (arXiv 2512.12084), GS-QA (arXiv 2605.22811) | Agent pipelines and benchmarks on flat thematic schemas. None uses a CityGML schema. Search result only. |
| Hugging Face `Llama-3.2-3B-Instruct-Spatial-SQL` and `nargesghv/text_2_sql_spitial` | Small QLoRA spatial-SQL model and dataset. Training data and evaluation are undocumented. |

## 4. Building models (BIM/IFC), the adjacent field

- **BIMCoder** (Applied Sciences 15(14) 7647, 2025) fine-tuned SQLCoder on 1,680 BIM query pairs and reports **88.75% execution accuracy**. It is the closest published case of "fine-tune for one building data model". Abstract.
- IfcLLM (arXiv 2605.13236), Query2Property (ISPRS Annals XI-4-2026), the MCP-tools approach (arXiv 2511.05533) and SK-BIM rely on retrieval, a graph or tools rather than fine-tuning. Gao et al. (arXiv 2508.05676) found fine-tuning better for intent recognition and prompting better for table QA. Abstract.

## 5. General text-to-SQL recipes worth reusing

- **OmniSQL** (arXiv 2503.02240): SynSQL-2.5M, an execution-checked synthetic dataset of 2.5M pairs, with 7B/14B/32B models. It is a stronger starting checkpoint than a plain coder model, and its synthesis pipeline is close to P1–P2 of our plan.
- **Arctic-Text2SQL-R1** (arXiv 2505.20315): GRPO with an **execution-only** reward. AGRO-SQL (2512.23366), Progress-SQL (2606.06825) and the dense-reward paper (2504.15077) refine the reward. Our seeds already store a result hash, so an execution reward costs almost nothing to add after SFT.

## What this means for citydb_assist

1. **The fine-tuning question is open.** The 3DCityDB papers say prompting is enough. The evidence that it is not enough locally: pykci's local models fail at spatial tasks; 3DCityDB SQL is about 3× longer than graph queries; AtlasSQL-BR and BIMCoder both gain a lot from fine-tuning. The paper has to show a small local fine-tuned model **beating prompted frontier models on execution accuracy** over the same questions.
2. **Our dataset would be the first public resource of its kind:** a 3DCityDB question/SQL benchmark that is checked by execution, uses real data at city scale, and covers buildings, Energy ADE, trees, terrain, roads and water. Released datasets so far: CityLLM 54 (not released), Yao et al. 20+, pykci 20, MCP server 100 (Notion only). None is execution-graded or covers an ADE.
3. **Energy ADE is unclaimed.** Yao et al. list it as future work, and the MCP server has no ADE support.
4. **Version risk.** The TUM work targets 3DCityDB **v5**. Ours is 4.4, because that is where the Energy ADE runs today. Keep the record schema version-aware and plan a v5 buildings-only transfer set. **tum-gis/3dcitydb-mcp-server on v5 is the natural strong baseline** to compare against on shared questions.
5. **Evaluation must be execution-based.** Most prior work grades by hand or with BLEU, so execution accuracy against result hashes is a methodological contribution in itself.

## Sources

- Yao et al. 2026: https://isprs-archives.copernicus.org/articles/L-4-W2-2026/253/2026/
- 3dcitydb-mcp-server: https://github.com/tum-gis/3dcitydb-mcp-server · https://github.com/tum-gis/3dcitydb-mcp-server/releases/tag/v1.1.0 · https://pypi.org/project/3dcitydb-mcp-server/0.3.2/
- Kanna & Kolbe 2025a: https://isprs-annals.copernicus.org/articles/X-G-2025/469/2025/
- Kanna & Kolbe 2025b: https://isprs-annals.copernicus.org/articles/X-4-W6-2025/105/2025/
- Kanna, Energy ADE 3.0 workshop: https://3d.bk.tudelft.nl/events/energy2026/Presentation_Pdf/Kanna_ppt_EnergyADE3_Workshop.pdf
- pykci: https://arxiv.org/abs/2607.01605
- KCitychatBot: https://isprs-archives.copernicus.org/articles/XLVIII-4-W15-2025/99/2025/
- CityLLM: https://arxiv.org/html/2607.14542v1
- AuthentiCity: https://arxiv.org/pdf/2607.25243
- Agent-oriented CityGML querying: https://doi.org/10.3390/s26216817
- AtlasSQL-BR: https://sol.sbc.org.br/index.php/sbbd/article/download/43962/43725/
- GeoSQL-Eval: https://arxiv.org/abs/2509.25264
- SpatialSQL: https://www.vldb.org/pvldb/vol19/p4522-tong.pdf
- Multi-agent spatial text-to-SQL: https://www.arxiv.org/pdf/2510.21045
- FloodSQL-Bench: https://arxiv.org/pdf/2512.12084
- GS-QA: https://arxiv.org/pdf/2605.22811
- Spatial SQL model on Hugging Face: https://huggingface.co/markrodrigo/Llama-3.2-3B-Instruct-Spatial-SQL-1.1-Docs
- Spatial SQL dataset on Hugging Face: https://huggingface.co/datasets/nargesghv/text_2_sql_spitial
- BIMCoder: https://www.mdpi.com/2076-3417/15/14/7647
- Gao et al., fine-tuning vs prompting for BIM: https://arxiv.org/abs/2508.05676v1
- IfcLLM: https://arxiv.org/html/2605.13236
- Query2Property: https://isprs-annals.copernicus.org/articles/XI-4-2026/323/2026/
- MCP tools for BIM: https://arxiv.org/pdf/2511.05533v1
- OmniSQL: https://arxiv.org/abs/2503.02240v1
- Arctic-Text2SQL-R1: https://arxiv.org/html/2505.20315v1
- AGRO-SQL: https://arxiv.org/html/2512.23366v1
- Progress-SQL: https://arxiv.org/pdf/2606.06825
- Dense execution reward: https://arxiv.org/pdf/2504.15077v3
