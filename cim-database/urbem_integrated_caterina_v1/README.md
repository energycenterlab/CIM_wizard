# Integrated URBEM scorecards — Turin (Piemonte, climatic zone E)

English version of the integrated URBEM scorecards used to build the Italian UWG archetypes.

| Path | Content |
|---|---|
| `data/archetypes/urbem_integrated_en/*_integrated.xlsx` | the four URBEM scorecards for Piemonte, zone E (apartment blocks, single houses, offices, schools), same sheets, rows and columns as URBEM, with the missing cells filled and coloured; sheet `LEGEND` first |
| `data/archetypes/urbem_integrated_en.csv` | the same content in long format ("," separator, "." decimals) |
| `docs/methodology_urbem_integrated_scorecards.md` | full methodology: sources, hierarchy, zone-E proxy, rules by field, formulas, assumptions |
| `scripts/build_urbem_integrato.py` | generator (`--lang en` for this version, `--lang it` for the Italian one) |

Colours: green = integrated from Piemonte data, TABULA IT or standards; light blue = proxy from URBEM scorecards of the same climatic zone (bordering regions first); orange = missing. Columns M–P give origin, source, method and the proxy values.

To regenerate (from the project folder):

```
python scripts/build_urbem_integrato.py --lang en
```

Inputs: original URBEM zip files in `data/sources/urbem/`, `data/archetypes/uni_tr_11552.xlsx`, `data/archetypes/archetipi_ita.xlsx` (sheet `tabula`).
