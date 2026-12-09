# Torino express area: 5 m layers

The area drawn on the Miro board `paper_torino_express`: the historic centre from the
Quadrilatero to the Po, across the river to Gran Madre and Monte dei Cappuccini.

| | |
|---|---|
| Area | **336.4 ha (3.36 km²)**, measured in EPSG:32632; the pen stroke alone moves it by about ±4.5 ha |
| Perimeter | 7.2 km |
| Extent | 2.6 km east–west × 2.2 km north–south; 7.676–7.709 E, 45.057–45.077 N |
| Grid | 524 × 433 cells of 5 m, EPSG:32632, top-left corner 395760 E, 4992290 N; cell edges on multiples of 5 m, the same edges as the regional DTM |

Built by `../area_layers.py` (`python area_layers.py` from `core_logic/`). All sources are
public web services; nothing here comes from `cim_database`.

## How the area was drawn

The boundary was traced from the Google Maps screenshot pasted into the chat. The screenshot was
georeferenced by fitting its blue river pixels to the BDTRE polygons of the Po and the Dora
(`ab_cda`). 99.9% of those pixels fall within 10 m of the real rivers, at 6.19 m per pixel; the
map's own scale bar reads 6.17 m per pixel. Where map pins cover the pen line, the gap was
bridged by interpolation. Edit `aoi.geojson` and rerun to change the area.

## Files

Rasters cover the whole rectangle around the area, so nothing near the edge is lost to
clipping. `aoi_mask_5m.tif` is 1 inside the drawn area. Vectors are EPSG:4326.

| File | Content | NODATA |
|---|---|---|
| `dtm_5m.tif` | Terrain elevation, m a.s.l. Regione Piemonte ICE 2009–2011 LiDAR DTM 5 m, read on its native cells (no resampling) | −9999 |
| `dsm_5m.tif` | **Composed** surface elevation, m a.s.l.: DTM, raised to the DBGT eave elevation (`qt_gronda`) on buildings and by the published tree height on tree crowns | −9999 where a building or tree has no published height |
| `vegetation_canopy_height_5m.tif` | Canopy top above ground (m), 0 where there is no tree. UMEP CDSM convention (relative heights) | −9999 where a crown or wood exists but no height is published |
| `vegetation_crown_base_5m.tif` | Crown base above ground (m), from `altezza_impalcato`. UMEP TDSM convention | −9999 as above, or where the crown base is not published |
| `landcover_5m.tif` | Land-cover code per cell, below | none |
| `road_network.gpkg` | Layer `edges`: BDTRE road elements (`el_str`) cut at the area boundary, with `length_m`, `from_node`, `to_node`, street name `tp_str_nom`, functional class, width class, one-way flag `el_str_sm`. Layer `nodes`: `degree`, `on_boundary` | |
| `tree_crowns.gpkg` | One polygon per inventory tree touching the grid: crown circle from `diametro_medio_chioma`, or the one 5 m cell around the trunk when no diameter is published; `height_m`, `crown_base_m`, `leaf_type` | |
| `aoi.geojson` | The drawn area | |

## Land-cover codes

Codes 1–7 use the UMEP/SOLWEIG land-cover classes. Codes 8 and 0 stay separate because no source
records their surface; UMEP users usually reclassify 8 to 1 (paved).

| Code | Class | Source | Share of the area |
|---:|---|---|---:|
| 0 | No source maps this cell | — | 3.5% |
| 1 | Paved: road area | BDTRE `ac_vei`, `ar_vms` | 14.0% |
| 2 | Building | Torino DBGT `Edificato`, principal and minor | 37.6% |
| 3 | Evergreen tree crown | Torino street-tree inventory | 0.2% |
| 4 | Deciduous tree crown, or broadleaf wood | inventory; BDTRE `bosco` | 5.4% |
| 5 | Grass / garden | BDTRE `ar_vrd` (all typed `giardino`) | 11.1% |
| 6 | Bare soil | BDTRE `a_pveg` (none in the area) | 0.0% |
| 7 | Water | BDTRE `ab_cda` (Po, Dora) | 5.6% |
| 8 | Open anthropized area, surface not recorded | BDTRE `aatt` (squares, courtyards, yards) | 22.5% |

Priority, highest first: building, tree crown, wood, road on a bridge, water, garden, bare soil,
road, open area. A cell takes the class whose polygon covers its centre.

Leaf type comes from the species: the evergreen genera in the inventory (Pinus, Taxus, Picea,
Cedrus, Abies, Calocedrus, Cupressus, Cryptomeria, Juniperus, Trachycarpus, Eriobotrya, Ilex,
Laurus, Osmanthus) plus *Magnolia grandiflora* and *Ligustrum lucidum*; every other tree is
deciduous. The one wood in the area is typed "a prevalenza di latifoglie" and is coded 4.

## Inside the area

- 6,296 DBGT buildings (4,407 principal, 1,889 minor). 920 have no eave elevation, so their cells
  are NODATA in the DSM. DBGT ground elevation sits a median 0.21 m below the LiDAR DTM.
- 3,938 inventory trees, all with a species. 271 have no height, 390 no crown diameter. Two
  published heights, 85 m and 100 m, are treated as not published (limit 50 m).
- Road network: 1,295 edges, 80.2 km, 899 nodes.
- DTM 211.0–283.7 m.

## What this DSM is not

The LiDAR DSM of the same 2009–2011 survey is catalogued by the Regione but not served, so the
DSM here is composed from vectors. Roofs stand flat at the eave, so pitched roofs, domes and spires
are low: the Mole Antonelliana, the Gran Madre dome. Bridge decks are not raised. Private trees
are missing: the inventory holds public trees only. The `cim_raster.dsm_raster` table in
`cim_database` should replace this DSM, and its difference from the DTM can fill the canopy
heights the inventory lacks.
