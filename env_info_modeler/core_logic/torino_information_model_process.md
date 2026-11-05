# A digitized model of Torino from heterogeneous sources: process toward CityGML LoD 3, and the inconsistencies that remain

This report records the process used in `env_info_modeler/core_logic/` to build a city model of Torino from open spatial and statistical sources, and the limits of that integration. The target representation is CityGML 2.0 in the building module, enriched with Energy ADE 3.0, at a geometric level that can carry distinct wall, roof, ground, and opening surfaces (LoD 3). The model that exists today does not yet meet that level. Footprints are LoD 0. The file written by `citygml_export.py` is an LoD 2 multi-surface, with the window stored as a ratio rather than as a window object. `wall.ipynb` is a prototype of the LoD 3 façade: edges become wall pieces, and openings are cut as geometry. Those openings are generated, not surveyed.

Every count below comes from a named notebook or table in this folder. Where two runs of the same source disagree, both numbers are kept.

## 1. Objective

The model has to do three things at once.

1. Represent each principal building as one city object, with a footprint, a use, an address where one can be defended, and an energy archetype where a source exists.
2. Raise the geometry from a footprint toward LoD 3: `WallSurface`, `RoofSurface`, `GroundSurface`, and openings that are their own surfaces.
3. Keep the provenance of every value, and leave a field empty when the source does not publish it.

The third point is where the sources conflict. They do not count the same object, they do not share a year, and they do not share a vocabulary for use.

## 2. Data sources

| Source | What it is | What it was asked to supply | What it cannot supply |
|---|---|---|---|
| Torino DBGT, WFS layer `Edificato` (Comune di Torino, served by CSI Piemonte) | Municipal geotopographic survey. Not the regional BDTRE product. Later cells still name some columns `bdtre_`; those columns are this download. | Footprint, use tag, construction epoch, floor string, height, ground and eave elevation | A stable building identifier, a second use, a dwelling count, a roof plane, a real window |
| ISTAT census 2011, sections in `cim_census` | Statistical sections. Torino is the section code starting with `1272`. | People (P1), families (PF1), residential buildings (E3), other-use buildings (E4), residential buildings by period (E8–E16) | Dwellings. A2, A3, A5, E1, and E27 are null in every section |
| Civic numbers, November 2022 (`civici_WGS84_EPSG4326_csv_202211.csv`) | Address points | A street and a number, to be attached to a footprint | A dwelling, and a guarantee that the point lies on the right building |
| URBEM scorecards, Piemonte, climate zone E | Energy performance certificates, aggregated by use and period | Envelope and system statistics for four uses | A map of Torino, and a class for the other DBGT uses |
| UNI EN 16798-1, via `scheduals.xlsx` | Standard hourly fractions | Occupancy, appliances, ventilation, domestic hot water, and set-points for a typical year | Observed behaviour in Torino |
| TABULA / EPISCOPE, Italy, Piedmont | National and regional typology | U-values and, where transcribed, system shares | A local dwelling count. Several SFH and MFH system tables are absent |

Geometry is handled in EPSG:32632. Payloads that leave the process stay in EPSG:4326.

## 3. From the survey to a footprint

The WFS is queried with a bounding box in EPSG:3003 and then clipped to the municipal boundary. Features whose `gruppo` contains `MINORI` are removed (garages, sheds, ancillary structures). The remainder is `EDIFICI PRINCIPALI`.

`codice_intesa` on this layer is the national class code of an *edificio* (`020102`), not a building identifier. The working `building_id` is the row number of that extract. It is stable only inside one download. `descrizione` was meant to carry a typology. In Torino it is almost entirely `generica`, so it is not used as a classifier.

Two downloads of the same service are both in the folder.

| Extract | Principal footprints | Tagged `residenziale` |
|---|---:|---:|
| `env_gdf.ipynb`, after the official boundary | 70,509 | 49,227 |
| `address.ipynb`, saved as `torino_buildings.csv` | 70,583 | 49,261 |

There is not yet one frozen building table. Comparisons later in this report name which extract they use.

## 4. How many buildings, and why the sources disagree

ISTAT 2011 and the DBGT both count buildings. They do not count the same object, and they do not share a year.

The census table holds 3,941 sections. 3,852 belong to Torino (`1272`). The other 89 are other municipalities in the same extract. Summing the whole table, which one notebook does, mixes them in. 148 sections have no population and no building counts, and every sum skips them.

| Quantity | Torino sections | All 3,941 sections |
|---|---:|---:|
| Resident people, P1 | 872,367 | 891,886 |
| Resident families, PF1 | 419,449 | 427,898 |
| Residential buildings, E3 | 36,158 | 37,962 |
| Other-use buildings and complexes, E4 | 26,485 | 27,061 |

E3 and E8–E16 add up to the same 36,158. The dwelling fields do not add up to anything: they are empty.

Against the 70,509 principal footprints:

| Use | Census 2011 | DBGT footprints | DBGT minus census |
|---|---:|---:|---:|
| Residential | 36,158 | 49,227 | +13,069 |
| Other use | 26,485 | 17,774 | −8,711 |
| Unknown (`non conosciuto`) | — | 3,508 | — |

![Census 2011 against the DBGT, for Torino sections and the 70,509-footprint download.](report_figures/building_counts_by_use.png)

A census residential building is a building used for residence, as the enumerator defined it in 2011. A DBGT footprint is one surveyed polygon with one use tag, after minor structures have been removed. A block that ISTAT recorded once can be several polygons. A complex that ISTAT placed in E4 can be tagged `residenziale` on the map, or the reverse. Five footprints in the join fall outside every Torino section, so the municipal clip and the census outline are not the same line.

The period comparison shows that the gap is not only a definition.

| Period | Census residential buildings | DBGT residential footprints | DBGT / census |
|---|---:|---:|---:|
| before 1919 | 5,178 | 5,852 | 1.13 |
| 1919–1945 | 7,516 | 9,429 | 1.25 |
| 1946–1960 | 10,146 | 11,699 | 1.15 |
| 1961–1970 | 7,522 | 9,342 | 1.24 |
| 1971–1980 | 3,349 | 4,314 | 1.29 |
| 1981–1990 | 1,080 | 1,587 | 1.47 |
| 1991–2000 | 700 | 1,232 | 1.76 |
| 2001–2005 | 432 | 992 | 2.30 |
| after 2005 | 235 | 2,410 | 10.26 |
| unknown | — | 2,370 | — |

![Residential buildings by construction period. The last pair is where the census year and the living map part company.](report_figures/residential_by_period.png)

The DBGT epoch `2006 - 2012`, plus any numeric year from 2006 on, is placed in "after 2005". That bin is coarser than census E16, and it includes construction the 2011 census could not see. Old stock is already 10–30% higher on the map. After 2005 the ratio is about ten.

Section by section, red means the DBGT has more residential footprints than E3. The centre stays near zero. The south and the hill go red. This map is `census_zone_comparison.csv`, so it uses the 70,583 extract, not the 70,509 bars above.

![DBGT residential footprints minus census E3, by census section.](report_figures/map_residential_gap.png)

URBEM is a fourth count, and it is not a census of Torino. The Piemonte zone-E scorecards hold 307,403 apartment-block certificates, 39,533 single-house certificates, 1,260 office certificates, and 565 education certificates. A certificate is not a footprint, and the geography is the region.

**Limitation.** No single number in this report is "the number of buildings in Torino". The defensible statement is: 70,509 or 70,583 principal DBGT footprints in the two extracts used here, against 36,158 residential buildings in the 2011 census of the municipality. They must not be averaged.

## 5. Use, and buildings that are more than one use

`categoria_uso` stores one label. The 70,509 footprints carry 54 labels. Residential is only the exact string `residenziale` (49,227). Unknown is `non conosciuto` (3,508). The other labels are paths, not mixtures: `commerciale - terziario`, `servizi - istruzione - sede di scuola`, `amministrativo - sede regione`.

![The ten largest use labels. Everything past ospedale is folded into the grey bar.](report_figures/landuse_labels.png)

![Principal footprints coloured by that one use tag. This drawing uses the 70,583-footprint file.](report_figures/map_footprint_use.png)

A block with flats over a shop is stored as one of those strings. If the string is `residenziale`, the shop is lost and the whole footprint enters the residential archetype path. If the string is `commerciale`, the flats are lost and the building never receives a residential archetype. There is no floor-area share and no second use. The mapping rules do list `mixed_residential_commercial` and similar classes, and they say a mixed class should be flagged low confidence. The DBGT field never arrives in that form, so the flag is never raised.

The archetype crosswalk recognises `residenziale`, the education labels, and three administrative labels (office). Hospitals, churches, barracks, industry, hotels, and sports halls remain "other use" and receive no URBEM scorecard.

The standard schedules cover six uses: residential, office, sport, commercial, library, educational. Those names are not the DBGT list. Eighteen footprints are tagged `ricreativo - biblioteca`. The library schedule is a standard week from UNI EN 16798, not a description of those eighteen buildings.

**Limitation.** A complex building (residential plus commercial, or residential plus a school) cannot be represented without inventing a split the survey did not publish. The process keeps the single label and accepts the loss. Treating the 3,508 unknown footprints as residential would move the residential total by that amount. The code does not do so.

## 6. Archetypes: four URBEM uses against more than fifty DBGT uses

URBEM, as integrated for this project, publishes four scorecards for Piemonte, zone E:

| URBEM scorecard | Certificates in the workbook | DBGT labels it can be asked to describe |
|---|---:|---|
| Residential apartment block | 307,403 | only `residenziale`, and only the subclass treated as apartments |
| Residential single house | 39,533 | only `residenziale`, and only the subclass treated as a single house |
| Office | 1,260 | `amministrativo` and two narrower administrative labels |
| Educational | 565 | the `servizi - istruzione` family |

That is four statistical populations. The DBGT has 54 use labels on the same city. Sport, commerce, health, worship, industry, hotels, and transport have footprints and have no zone-E scorecard. Their envelope and systems stay empty. Copying the apartment-block U-values onto a factory would invent a value the source does not publish, and the process does not do it.

### Residential subclass: apartment block or single house

Even inside `residenziale`, the sources do not share a subclass.

The census rule in `archetypes/mapping_rules.yaml` is the one the typology was designed for: one dwelling is a single-family house, 2–8 dwellings a small multi-family house, 9 or more an apartment block. The dwelling columns are null, so this rule cannot run. The configuration is explicit that an address count must not be used in its place.

The rule that did run, in `env_gdf.ipynb`, reads the DBGT floor string. `6+1` becomes 7 floors. `5+s` becomes 5, and the basement is ignored. One floor is SFH, 2 to 15 floors is MFH, 16 or more is AB. A missing floor count stays unclassified. The 47,075 residential footprints that reach `wall.ipynb` are the ones this rule could classify.

`archetype_mapping.py` then copies that floor class straight into `archetype_class`. It does not apply the height fallback in the yaml (one floor and at most 7.5 m for SFH, two or three floors or 7.5–12 m for MFH, otherwise apartments). Two different residential cuts therefore exist on paper, and only the floor cut was applied.

URBEM still only has two residential workbooks, apartment block and single house. There is no multi-family workbook. TABULA can supply an opaque-envelope U-value for SFH and MFH. Systems and windows for those classes are empty where the workbook was never transcribed. A two-storey house and a fifteen-storey block are not the same URBEM object, and the floor rule places both of them in MFH until the sixteenth floor.

**Limitation.** "Apartment" in URBEM, "AB" in the floor rule, and "nine or more dwellings" in the census rule are three different sets. Until dwellings are filled, the subclass of a residential building is a reading of the floor string, not a measured number of units. MFH, which is most of the classified stock under the 2–15 floor rule, has no URBEM system table of its own.

Period assignment has a smaller version of the same problem. DBGT epochs and the nine census periods do not share boundaries with TABULA's eight periods. A row labelled `1971 - 1980` is kept whole. It is not split at 1975 to satisfy TABULA.

## 7. Addresses

The civic file has 54,194 points. Matching is done in EPSG:32632. Each point is given to the nearest principal footprint within 30 m. Distance is 0 inside the polygon. If two footprints are equally close, the lower `building_id` wins.

`env_gdf.ipynb` stores the match with no score. `address.ipynb` adds a score. The current score is a sequence of distance rules, applied in order. The first rule that fits is kept. "No other building under 20 m" means the next footprint is at least 20 m from the point, or there is no other footprint inside the 30 m search. The score is local. It is not taken from a published geocoding method.

| Rule | Confidence | Addresses |
|---|---:|---:|
| Inside the footprint | 1.0 | 23,350 |
| Under 5 m, no other building under 20 m | 1.0 | 1,564 |
| Under 5 m, no other building under 10 m | 0.8 | 4,202 |
| Under 5 m, no other building under 5 m | 0.6 | 5,673 |
| Under 10 m, no other building under 20 m | 0.9 | 1,361 |
| Under 10 m, no other building under 10 m | 0.7 | 3,451 |
| Under 20 m, no other building under 20 m | 0.6 | 1,014 |
| No building under 30 m | 0.5 | 418 |

These eight rules cover 41,033 addresses. Confidence 1.0 is 24,914 of them, almost all from a point inside the footprint. A point inside a footprint scores 1 even when another footprint is a few metres away. The isolation test starts only once the point is outside.

The other 13,161 addresses have a building within 30 m and still have an empty score, because a second footprint sits inside the same distance band, or the nearest footprint is between 20 m and 30 m.

| Situation, confidence left empty | Addresses |
|---|---:|
| Under 5 m, another building also under 5 m | 4,564 |
| Under 10 m, another building also under 10 m | 6,581 |
| Under 20 m, another building also under 20 m | 1,473 |
| Nearest building is 20 m to 30 m away | 543 |

![The twelve distance rules. Colour is the confidence. Grey has no score.](report_figures/band_rule_counts.png)

On the 70,583-footprint extract the assignment, as distinct from the score, is:

- 418 addresses match nothing. Under the rules above they are the confidence 0.5 row, not a failed join with no building id.
- 34,888 footprints have no civic number.
- 35,695 footprints share 53,776 matched addresses. 18,081 of those are the second or later number on a footprint that already has one.
- 13 footprints have more than ten numbers. That tail is courtyards, markets, and campuses.

![How many civic numbers landed on each footprint.](report_figures/addresses_per_building.png)

A civic number is the street access. It often lies a few metres outside the wall, which is expected, and 1,564 such points still score 1.0 because the next building is at least 20 m away. The failure mode is the unnumbered footprint beside a numbered one. 15,721 residential footprints have no number of their own and lie within 15 m of a footprint that does. The nearest-point rule can attach the neighbour's address, or leave the nearer outline blank. Across sections, the share of other-use footprints and the share with no address move together (correlation 0.59).

![Share of footprints in each section with no civic number.](report_figures/map_unaddressed_share.png)

![Civic numbers coloured by the distance-rule confidence. Grey has no score.](report_figures/map_band_confidence.png)

![Civic numbers and the footprints they were offered to, in one central patch.](report_figures/map_band_detail.png)

**Limitation.** An address is not a dwelling, and the mapping rules forbid using it as one. A staircase letter is another door on the same outline. The match was not checked against the street network. A point that falls inside the wrong courtyard footprint scores 1.0. A point with two footprints inside 5 m is left unscored rather than forced.

City-wide ratios make the same point. On the Torino sections, people per family is 2.08, families per census residential building is 11.6, families per DBGT residential footprint is 8.5, and families per civic address on those footprints is 8.8. These ratios do not place eleven families inside a polygon.

## 8. The envelope, and how far it is from LoD 3

CityGML LoD 3, in the building module, is a boundary made of thematic surfaces in which openings are objects: a window or a door bounded by a wall or a roof, not a painted ratio on an extruded box. LoD 2 is the coarser solid: wall, roof, and ground, with a generalised roof and no individual opening geometry.

`citygml_export.py` writes LoD 2. Walls are the footprint edges extruded by building height. The roof is that footprint lifted to the eave. The window is an Energy ADE opening-to-surface ratio of 0.20 on the wall, not a `bldg:Window`.

`wall.ipynb` is the step past that, and it runs only on the 47,075 classified residential footprints. A shop or a school next door is absent, so a residential wall facing it is treated as fully exposed.

Edges are built in EPSG:32632, exterior so that the outside is to the left. Holes become courtyard edges: 714 of them, against 421,933 exterior edges. Edges shorter than 0.5 m are dropped. Ground and eave are the DBGT elevations. A missing eave is replaced by ground plus height. A wall whose eave is not above the ground is omitted.

A party wall is the stretch where another residential footprint lies within 0.5 m and the shared length is at least 1 m. The overlap is cut in plan and in height. If the neighbour's eave is within 1 m of this wall's eave, the party wall is extended to the top, so a survey discrepancy of less than a metre does not leave a false strip of façade. The piece above a genuinely lower neighbour stays solid. Any edge with no neighbour is marked for windows.

| Wall piece | Count |
|---|---:|
| Exposed, to be cut into windows | 345,959 |
| Party wall | 76,824 |
| Exposed and solid, above a neighbour | 29,752 |

![Wall pieces after the neighbour test. Blue is the exposed wall. Grey is shared. Orange is the solid strip above a lower neighbour.](report_figures/wall_classes.png)

Party walls are marked adiabatic. They receive neither a U-value nor a window in this notebook.

Windows are then cut on every non-party piece. The floor string sets the number of storeys, with the same reading as the size class, and the wall height is divided equally. One bay is taken every 5 m. The glass is 90% of the storey height and wide enough that the opening is 20% of the bay. The run produced 1,352,809 opening pieces on 42,117 buildings. The remaining residential buildings produced none: the exposed wall was shorter than a bay, or the building had only party walls. Courtyard edges receive the same windows when no other footprint fills the hole.

That 20% is the same number as the LoD 2 export ratio, and it is still not an observation. It does not vary by orientation, by period, or by the URBEM window-to-floor ratio.

The roof in the same notebook is a second reconstruction, not yet joined to these walls. Fill is footprint area over the area of the minimum rotated rectangle. The median footprint is 145 m² and the median rectangle is 160 m². The mean gap is 52 m², because a few irregular plans and courtyards inflate the rectangle. The largest gap is 16,119 m². Fill of at least 0.85 is accepted as a rectangle: 34,556 buildings receive a gable at a fixed 30°, ridge along the long side of the rectangle, so the roof can cover ground the footprint does not. The other 12,519 stay flat, and the flat roof follows the true outline, including holes.

![Gable or flat. The choice is how rectangular the footprint is, not a surveyed roof.](report_figures/roof_types.png)

The vertical datums do not match. Walls use absolute DBGT ground and eave. The roof uses building height as a local height, or 9 m when height is missing. A gable and the wall beneath it are not one solid. The DBGT extract contains no roof planes, so neither form is a measured roof.

**Limitation, stated against LoD 3.** The prototype can emit wall and opening surfaces, which is the geometric content LoD 3 asks for, but the surfaces are synthesized from the footprint and from three constants (0.5 m, 5 m, 20%, 30°). They are not a survey of the façade. The file that is actually written for the importer is still LoD 2. A residential wall against a non-residential neighbour is wrongly exposed, because that neighbour was removed before the test. Until the roof and the walls share one elevation, and until an opening is either measured or explicitly labelled as a generated fraction, the product should not be described as a LoD 3 model of Torino.

## 9. Inconsistencies by feature

| Feature | Sources brought together | What the process does | Inconsistency that remains |
|---|---|---|---|
| Number of buildings | DBGT footprints; census E3/E4; URBEM certificates | Keeps principal footprints as the geometric object. Reports census totals beside them. Does not average. | 70,509 or 70,583 footprints against 36,158 census residential buildings. URBEM counts certificates in the whole of Piemonte. Two DBGT downloads already differ by 74 footprints. |
| Year of construction | DBGT epoch; census E8–E16; TABULA periods; URBEM sheets | Maps the DBGT label onto the nine census periods without splitting a label. | Agreement is within about 30% before 1980 and fails after 2005 (ratio about 10). TABULA cuts the same century in different places. |
| Building use | 54 DBGT labels; 4 URBEM scorecards; 6 standard schedules | One label per footprint. Archetype only where a scorecard exists. | Mixed use is not stored. Unknown use is 3,508 footprints. Most named non-residential uses have no archetype. Schedule names do not match DBGT labels. |
| Residential subclass | Floor string; census dwelling thresholds; URBEM apartment block and single house | Classifies by floors: 1 → SFH, 2–15 → MFH, ≥16 → AB. | Dwellings are null, so the census rule cannot run. URBEM has no MFH workbook. "Single house", "one floor", and "one dwelling" are not the same set. |
| Dwellings and families | Census P1, PF1; null A2/E27; civic numbers | Reports city-wide ratios only. | No source places a dwelling or a family on a footprint. An address is forbidden as a substitute. |
| Address | Civic points; DBGT footprints | Nearest footprint within 30 m, then a distance-rule confidence. | 34,888 footprints have no number. 13,161 matched addresses have no score. 15,721 unnumbered residential footprints sit within 15 m of a numbered one. A point inside the wrong polygon scores 1.0. |
| Archetype systems and U-values | URBEM for apartments, offices, schools; TABULA for opaque U | Joins on period and class. Leaves SFH/MFH systems empty rather than copying apartments. | Four scorecards cannot cover 54 uses. Certificate counts are regional, not Torino. |
| Walls and party walls | Residential footprints only; DBGT elevations | Shared edge within 0.5 m and at least 1 m becomes a party wall. | Non-residential neighbours are invisible, so those façades are fully exposed. Courtyard edges are treated as exterior. |
| Windows | Generated from wall length and storey count | One bay per 5 m, glass = 20% of the bay. LoD 2 export stores the same 0.20 as a ratio. | Not surveyed, not the URBEM window-to-floor ratio, not dependent on orientation or period. 4,958 classified residential buildings receive no opening. |
| Roof | Footprint and its minimum rectangle | Gable at 30° if fill ≥ 0.85, otherwise flat. | The gable is drawn on the rectangle, not on the footprint. No surveyed roof plane. Roof height and wall elevation are not in the same frame. |
| CityGML level of detail | LoD 0 footprints; LoD 2 export; LoD 3 prototype in the notebook | Export is LoD 2. The notebook cuts opening geometry but does not write it as CityGML LoD 3. | Calling the present product a LoD 3 model would overstate the survey. It is a reconstructed envelope on LoD 0 footprints. |

## 10. Conclusion

The integration is reference-plus-enrichment. The DBGT footprint decides what counts as one building and supplies the geometry. The census fills people, families, and a 2011 building total at section level, and leaves dwellings empty. URBEM fills envelope and system statistics only for the uses and subclasses it actually publishes. Civic numbers are attached with an explicit confidence, and left unscored when two footprints are equally plausible. Nothing in the process averages a census building with a footprint, or a certificate with a polygon.

The geometric ambition is LoD 3 in CityGML 2.0. The delivered geometry is LoD 0, plus an LoD 2 multi-surface for the residential stock, plus a notebook prototype in which walls, party walls, and openings exist as separate pieces. Those pieces are a method, with constants written down, not a measurement of the façade.

The next sources that would change the limitations above are a dwelling count that can be joined to a footprint, a use description that allows more than one function, one frozen DBGT extract, and either a measured opening ratio or a decision to keep publishing the generated 20% as generated. Until then, each feature in the table in Section 9 should be read with the source named beside it.
