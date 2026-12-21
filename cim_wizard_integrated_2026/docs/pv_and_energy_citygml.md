# Solar PV polygons and Energy ADE CityGML projects in the CIM DB

Two ways data from outside the backend reaches the CIM integrated DB
(`cim-integrateddb` on eclab3, port 15432, database `cim_wizard_integrated`).

## 1. PV polygons from a solar city run

`cim_vector.pv` is the layer `POST /api/v1/building/assign_pv` matches to the
buildings of a scenario. It now holds two sets, told apart by `source`:

| `source` | Polygons | What they are |
|---|---|---|
| `cim_solar` | 99,160 (run `torino_2026_11_pitched`) | Suitable roof areas of the GRASS `r.sun` city run (solar service, `0micro_services/rest-grass-gis-solar-api-main`). One polygon lies inside one project footprint. |
| `legacy_pv_wgs84` | 8,338 | The older `0micro_services/pv/pv_wgs84.geojson`, digitised from roofprints. |

Columns of a `cim_solar` polygon:

| Column | Meaning |
|---|---|
| `run_id`, `tile`, `suitable_area_id` | Key of the area in `cim_solar.pv_area` |
| `source_building_id` | Project building id (CSV `building_id`, CityGML `b_<id>`) |
| `roof_type` | `pitched` (or `flat` for runs with the flat-roof rule) |
| `area_m2` | Horizontal area |
| `area_inclined_m2` | Area along the roof slope (also copied into `area_reale`) |
| `tilt_deg` | Mean roof tilt (also copied into `slope`) |
| `azimuth_deg` | Mean facing direction, compass degrees, 180 = south |
| `clearsky_kwh_m2_yr` | Yearly clear-sky irradiation per m2 of sloped roof |
| `clearsky_kwh_yr` | `clearsky_kwh_m2_yr` x `area_inclined_m2` |
| `clearsky_kwh_m2_month`, `clearsky_kwh_month` | 12 values, January..December |

Clear-sky irradiation is sunlight on the roof, not PV electricity.

### Publish a run

1. Load the run into `cim_solar` with
   `0micro_services/rest-grass-gis-solar-api-main/tools/export_solar_to_cim_db.py`
   (see that service's `docs/city_tiles.md`).
2. Copy it into `cim_vector.pv`:

   ```bash
   ssh eclabuser@130.192.238.11 docker exec -i cim-integrateddb psql -U cim_wizard_user \
       -d cim_wizard_integrated -v ON_ERROR_STOP=1 [-v run_id=<run>] \
       < cim-database/migrations/pv_from_cim_solar.sql
   ```

   `pv_id` is uuid5 of `cim_solar/<run>/<tile>/<area>`, so re-running updates
   rows in place and keeps their scenario assignments.

### Assign PV to a scenario

```bash
curl -s -X POST http://130.192.238.11:8001/api/v1/building/assign_pv \
     -H 'Content-Type: application/json' \
     -d '{"project_id": "<pid>", "scenario_id": "<sid>"}'
```

Optional body fields: `pv_source` (`cim_solar`, the default, or
`legacy_pv_wgs84`), `pv_run_id` (default: the newest `cim_solar` run),
`offset_m` (default 2 m), `lod`. One call uses one source and one run, because
the sets overlap. The response reports the source, run, buildings matched,
polygons, areas and `clearsky_kwh_yr`.
`GET /api/v1/building/pv_buildings/{pid}/{sid}` returns the assigned polygons
with all the columns above.

Matching rule. A `cim_solar` polygon lies inside one footprint, so it goes to
the scenario building that holds at least half of it (the one holding most,
if two do). A legacy polygon overhangs, so it goes to the building whose
footprint buffered by `offset_m` it overlaps most. A first version used the
buffered rule for both: on "torino express gml" it gave 7,774 polygons
(27,215 m2) to a neighbouring building, because a polygon along a shared wall
ties with the neighbour.

Scenarios assigned before 2026-12-17 keep their legacy polygons until
`assign_pv` is run again for them.

## 2. An Energy ADE CityGML file as a project-scenario

`tools/energy_citygml_to_cim.py` streams a CityGML 2.0 + Energy ADE 3.0 file
and writes one psql script that creates (or replaces) a project-scenario:

```bash
python tools/energy_citygml_to_cim.py \
    --gml ../env_info_modeler/core_logic/torino_residenziale.gml \
    --core ../env_info_modeler/core_logic/torino_residenziale_core.gml \
    --project-name "torino express gml" --scenario-name baseline \
    --out /tmp/torino_express_gml_baseline.sql.gz
zcat /tmp/torino_express_gml_baseline.sql.gz | ssh eclabuser@130.192.238.11 \
    docker exec -i cim-integrateddb psql -U cim_wizard_user -d cim_wizard_integrated \
    -q -v ON_ERROR_STOP=1
```

The script runs in one transaction. The module docstring lists every table and
column it fills. In short:

- `cim_vector`: project-scenario row, footprint, ground z, height, footprint
  area, gross volume, storeys, type, construction year, and the TABULA
  construction archetype (`MFH_05`, ...) in `tabula_type`.
- `citydb` (3DCityDB 4 + Energy ADE 3.0 `ng2_*` tables, the layout
  `CitydbMapperCalculator` writes): every wall, roof and ground surface with
  its 3D polygon, azimuth, inclination, area, opening ratio and construction;
  the construction library with U-values; one thermal zone per building
  (heated, cooled, hull flags, footprint area, gross floor area, gross
  volume, solid); the heating system (boiler or heat pump, condensation,
  space-heating operation).

Ids: building uuid = uuid5(`cim_wizard/building`, `torino_express|<building_id>`),
project uuid = uuid5(`cim_wizard/project`, `<project name>`); a baseline
scenario shares the project's uuid.

## 3. Loaded so far

| Project / scenario | ids | Content |
|---|---|---|
| torino express gml / baseline | project = scenario = `e7f8de3c-6d12-53a7-ba6f-c54c55e6201b` | `torino_residenziale.gml`, loaded 2026-12-17 in 13 min |

Counts: 45,082 buildings (all with height, footprint area, gross volume and
storeys; 1,621 with a construction year; 42,919 with one construction
archetype), 526,057 surfaces with Energy ADE physics, 45,082 thermal zones
(with solid, footprint area, gross floor area, gross volume), 54
constructions, 27,476 heating systems (26,894 boilers, 582 heat pumps). The
loader checked that every zone boundary matches its building surface and
that no GML element was left out.

`torino_residenziale_core.gml` adds nothing: it is the Energy-ADE-stripped
copy of the first 9,154 buildings of the full file, cut off before
`</core:CityModel>`, and all 9,154 are identical to the full file. Each
building records it in the generic attribute `inCoreFile`.

PV (`assign_pv`, run `torino_2026_11_pitched`): 45,802 polygons on 24,601
buildings, 883,181 m2 (1,003,845 m2 along the slope), 2,097 GWh/yr clear-sky
irradiation. Matching by project id instead gives 45,827 polygons and
883,207 m2; 111 single-cell polygons (115 m2) along shared walls land on the
neighbour.
