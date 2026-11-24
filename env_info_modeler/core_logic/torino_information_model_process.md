# A digitized model of Torino from heterogeneous sources: process toward CityGML LoD 3, and the inconsistencies that remain

This report records the process used in `env_info_modeler/core_logic/` of the CIM Wizard framework [1] to build a city model of Torino from open spatial and statistical sources, and the limits of that integration. The target representation is CityGML 2.0 [2] in the building module, enriched with Energy ADE 3.0, at a geometric level that can carry distinct wall, roof, ground, and opening surfaces (LoD 3). The model that exists today does not yet meet that level. Footprints are LoD 0. The file written by `citygml_export.py` is an LoD 2 multi-surface, with the window stored as a ratio rather than as a window object. `wall.ipynb` is a prototype of the LoD 3 façade: edges become wall pieces, and openings are cut as geometry. Those openings are generated, not surveyed.

Every count below comes from a named notebook or table in this folder. Where two runs of the same source disagree, both numbers are kept.

Section 1 reviews the literature that frames this work and identifies its main lines of research. Sections 2 to 11 describe the process and its limits. References are numbered in order of first citation and listed at the end.

## 1. Literature review and research context

This work sits where three fields meet: urban building energy modelling (UBEM), the description of building stocks through archetypes, and semantic 3D city models. A fourth line, the integration of heterogeneous and sparse open data, is the practical problem that joins them. This section reviews each line, names its main research directions, and states where the Torino process stands against them.

### 1.1 Urban building energy modelling

Models of building-stock energy use are usually divided into top-down models, which relate aggregate consumption to economic and climatic indicators, and bottom-up models, which build the total from individual or representative buildings [3, 4]. UBEM is the bottom-up, physics-based branch applied to a district or a city. Each building receives a geometry, an envelope, systems, and operating schedules, and is then simulated [5]. Reviews of the field agree on its structure and on its main weakness [6–9]. The simulation engines are mature. The limit is the input data, which at city scale is incomplete, heterogeneous, and of uneven quality.

A first research direction automates the chain from city data to simulation. Chen et al. generate and simulate building models from city datasets for city-scale retrofit analysis [10]. TEASER builds reduced-order models of whole building stocks from few attributes [11]. Fonseca and Schlueter characterise the spatio-temporal energy consumption of neighbourhoods and city districts [12]. Buildings.city infers missing archetypes from open data with machine learning and publishes open archetype templates [13]. Zone-level modelling for data-scarce areas [14] and the Berlin study of data acquisition, enrichment, and evaluation [15] attack the same bottleneck from the data side. Nouvel et al. combine statistical and engineering heat demand models so that one framework serves several scales of policy [16].

A second direction studies the data themselves. At Politecnico di Torino, the passage from single-building energy models to UBEM has been examined in terms of input data and modelling approaches [17], of ICT solutions for urban energy system models [18], of the uncertainty that data introduce into large-scale models [19], and of automatic calibration [20]. These studies, together with the analysis by Nouvel et al. of how data quality changes simulated heating demand [21], place the input data, rather than the simulation engine, at the centre of UBEM reliability. This report belongs to that second direction.

### 1.2 Building stock characterisation and archetypes

A city cannot be surveyed building by building, so UBEM assigns most non-geometric properties through archetypes: representative buildings defined by use, size class, and construction period. The European TABULA and EPISCOPE projects produced harmonised residential building typologies for 20 countries [22]. The Italian typology was developed at Politecnico di Torino. It has been used to estimate the energy saving potential of the residential stock [23] and the energy and cost effect of refurbishing it [24]. Earlier work applied energy rating methods to residential buildings in Turin [25]. Reference buildings for cost-optimal analysis follow the same logic for regulatory purposes [26].

A second direction derives archetypes from data rather than from expert definition. Energy performance certificates (EPCs) are the largest source. They have been used to classify residential stock at urban scale [27], to build data-driven archetypes [28], and to estimate heating demand from building features on a database of almost 90,000 EPCs of flats in Piedmont [29]. EPC databases also carry errors and assessment uncertainty, which pass into every archetype built on them [30, 31]. GIS datasets can drive archetype identification directly [32].

The URBEM project joins both directions. It built an Italian library of reference buildings for UBEM, described with scorecards, through a data classification framework, the integration and harmonisation of heterogeneous sources, statistical clustering, and archetype formalisation [33]. The library holds 380 scorecards for residential, educational, office, commercial, and catering buildings across climate zones and construction periods. This report integrates four of its building categories, for Piedmont and climate zone E (Section 7). The gap reported there, between four integrated categories and more than fifty survey use labels, is therefore partly a measure of how much of the library has been integrated so far.

### 1.3 Semantic 3D city models and levels of detail

Semantic 3D city models describe buildings as objects with thematic surfaces and attributes, not only as geometry, and they serve a wide range of applications, energy among them [34]. CityGML is the OGC standard for such models. Version 2.0 defines the building module and four levels of detail (LoD) for buildings [2]. Version 3.0 revises the LoD concept and the extension mechanism [35, 36]. CityJSON encodes the CityGML data model in JSON, which makes it more compact and easier to process [37]. 3DCityDB stores and manages CityGML models in a spatial database [38].

The CityGML levels are coarse categories. Biljecki et al. proposed a refined specification with 16 levels for buildings [39], and showed that a finer level of detail does not always improve a spatial analysis once acquisition error is taken into account [40]. For energy, the step that matters most is from a block model to a model with distinct wall, roof, ground, and opening surfaces, because heat losses and solar gains are computed per surface.

The Energy Application Domain Extension (Energy ADE) adds to CityGML the classes an energy simulation needs: thermal zones and boundaries, constructions and materials, occupancy, and energy systems [41]. It has been used, for example, to predict heating demand in Helsinki [42]. The first Energy ADE extends CityGML 2.0. CityGML 3.0 changed the ADE mechanism, and the extension has since been mapped to the new version [43]. The Torino export is written in CityGML 2.0 (Section 9).

### 1.4 Integration of heterogeneous and sparse data

Building a city model from open sources is a conflation problem. Several datasets describe the same objects with different geometry, identifiers, dates, and vocabularies, and they have to be matched before their attributes can be combined [44]. Address matching is a special case. Address points, parcels, and street segments give different positional accuracy, and the reference chosen changes which object an address is assigned to [45].

When an attribute is missing, the literature fills it by inference. Building age has been estimated from 3D building models [46], building type from OpenStreetMap features [47], and roof shape for LoD 2 models without aerial surveys [48], each with machine learning. Large GIS datasets have been combined into building stock models [49]. In Turin, GIS-based and statistical models have related space heating consumption to building and urban characteristics [50, 51], and urban-scale methods support the choice of cost-optimal retrofit policies [52].

The CIM Wizard line of work treats the same problem as a software framework. An automated tool generates CityJSON for UBEM from sparse datasets [53]. CIM Wizard extends it into a flexible framework for automated CityJSON generation from sparse urban data, in which configurable calculators fill each building attribute by trying alternative methods in order of priority and keeping the first that succeeds [1]. The present report applies that approach to Torino and records, feature by feature, where the sources disagree.

### 1.5 Envelope geometry, openings, and adjacency

The geometry given to each building changes the simulated energy use of the city. Chen and Hong compared building geometry modelling methods in UBEM and quantified their effect on the results [54]. Two simplifications are common, and both appear in this report. The first is the treatment of walls shared with neighbouring buildings, which are close to adiabatic. The second is the window-to-wall ratio, which in most city models is a default value.

Openings can be measured or generated. LoD 3 reconstruction from laser scanning, with windows and doors as semantic objects, is an active research field [55]. Window-to-wall ratios have been extracted from street view imagery for urban daylighting and energy simulation [56], and detected with deep learning and an automatic classification algorithm for urban-scale building simulation [57]. Where no measurement exists, procedural modelling generates multi-LoD CityGML buildings, openings included, from rules [58]. The window generation in Section 9 belongs to this last group, and the report labels it as generated.

### 1.6 Occupancy and operation

Operating schedules are the inputs most often taken from standards. EN 16798-1 gives occupancy, appliance, and ventilation profiles for standard uses [59]. Stochastic models of occupant presence describe the variation that standard profiles average out [60]. At city scale both are limited by the lack of local observation, which is also the situation of the Torino model (Section 3).

### 1.7 District-scale planning

The district is where these models are used. Positive energy districts, which aim at a net surplus of energy over a year, have become a target of European urban energy policy [61]. In Turin, an integrated evaluation framework has compared alternative solutions for a net zero energy district [62]. Such studies need a city model in which every building is present, classified, and described with its source, which is the object of this report.

### 1.8 Main lines of research and the position of this report

| Line of research | Main directions | Representative works | Open issue for this report |
|---|---|---|---|
| UBEM methods and tools | Bottom-up physics-based simulation; automatic model generation from city data; calibration | [5, 6, 10, 20] | Input data, not the simulation engine, limit reliability |
| Archetypes and building stock | National typologies; EPC-derived archetypes; reference-building libraries | [22, 23, 28, 33] | Libraries cover a limited set of uses; mixed use and dwelling-based subclasses need data that are often missing |
| Semantic 3D city models | CityGML and CityJSON encodings; refined LoD; Energy ADE | [2, 37, 39, 41, 43] | LoD 3 content for energy, openings above all, is rarely surveyed at city scale |
| Data integration | Conflation and geocoding; inference of missing attributes; automated pipelines | [1, 44–46] | The source and confidence of each integrated value are seldom reported |
| Envelope and operation | Geometry simplification; window-to-wall ratio detection; standard and stochastic schedules | [54, 57, 59, 60] | Generated openings and standard schedules are seldom labelled as generated |

Three gaps follow from the review. Archetype libraries and the surveys they are joined to do not share a list of uses, so mixed-use buildings and unclassified uses fall between them. City models seldom state, value by value, which source supplied an attribute and how far it can be trusted. LoD 3 content that matters for energy, the openings, is usually generated, yet it is often published without saying so.

This report does not propose a new method for any of these gaps. It applies the CIM Wizard approach [1] to the whole of Torino and documents, for each feature, which source was used, what the process did with it, and which inconsistency remains. The rest of the report follows that order: objective and sources (Sections 2 and 3), the building count (Sections 4 and 5), use and archetypes (Sections 6 and 7), addresses (Section 8), and the envelope (Section 9), with the inconsistencies collected in Section 10.

## 2. Objective

The model has to do three things at once.

1. Represent each principal building as one city object, with a footprint, a use, an address where one can be defended, and an energy archetype where a source exists.
2. Raise the geometry from a footprint toward LoD 3: `WallSurface`, `RoofSurface`, `GroundSurface`, and openings that are their own surfaces.
3. Keep the provenance of every value, and leave a field empty when the source does not publish it.

The third point is where the sources conflict. They do not count the same object, they do not share a year, and they do not share a vocabulary for use.

## 3. Data sources

| Source | What it is | What it was asked to supply | What it cannot supply |
|---|---|---|---|
| Torino DBGT, WFS layer `Edificato` (Comune di Torino, served by CSI Piemonte) [63] | Municipal geotopographic survey. Not the regional BDTRE product. Later cells still name some columns `bdtre_`; those columns are this download. | Footprint, use tag, construction epoch, floor string, height, ground and eave elevation | A stable building identifier, a second use, a dwelling count, a roof plane, a real window |
| ISTAT census 2011, sections in `cim_census` [64] | Statistical sections. Torino is the section code starting with `1272`. | People (P1), families (PF1), residential buildings (E3), other-use buildings (E4), residential buildings by period (E8–E16) | Dwellings. A2, A3, A5, E1, and E27 are null in every section |
| Civic numbers, November 2022 (`civici_WGS84_EPSG4326_csv_202211.csv`) [65] | Address points | A street and a number, to be attached to a footprint | A dwelling, and a guarantee that the point lies on the right building |
| URBEM scorecards, Piemonte, climate zone E [33] | Energy performance certificates, aggregated by use and period | Envelope and system statistics for four uses | A map of Torino, and a class for the other DBGT uses |
| UNI EN 16798-1, via `scheduals.xlsx` [59] | Standard hourly fractions | Occupancy, appliances, ventilation, domestic hot water, and set-points for a typical year | Observed behaviour in Torino |
| TABULA / EPISCOPE, Italy, Piedmont [22, 23, 66] | National and regional typology | U-values and, where transcribed, system shares | A local dwelling count. Several SFH and MFH system tables are absent |

Geometry is handled in EPSG:32632. Payloads that leave the process stay in EPSG:4326.

## 4. From the survey to a footprint

The WFS is queried with a bounding box in EPSG:3003 and then clipped to the municipal boundary. Features whose `gruppo` contains `MINORI` are removed (garages, sheds, ancillary structures). The remainder is `EDIFICI PRINCIPALI`.

`codice_intesa` on this layer is the national class code of an *edificio* (`020102`), not a building identifier. The working `building_id` is the row number of that extract. It is stable only inside one download. `descrizione` was meant to carry a typology. In Torino it is almost entirely `generica`, so it is not used as a classifier.

Two downloads of the same service are both in the folder.

| Extract | Principal footprints | Tagged `residenziale` |
|---|---:|---:|
| `env_gdf.ipynb`, after the official boundary | 70,509 | 49,227 |
| `address.ipynb`, saved as `torino_buildings.csv` | 70,583 | 49,261 |

There is not yet one frozen building table. Comparisons later in this report name which extract they use.

## 5. How many buildings, and why the sources disagree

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

## 6. Use, and buildings that are more than one use

`categoria_uso` stores one label. The 70,509 footprints carry 54 labels. Residential is only the exact string `residenziale` (49,227). Unknown is `non conosciuto` (3,508). The other labels are paths, not mixtures: `commerciale - terziario`, `servizi - istruzione - sede di scuola`, `amministrativo - sede regione`.

![The ten largest use labels. Everything past ospedale is folded into the grey bar.](report_figures/landuse_labels.png)

![Principal footprints coloured by that one use tag. This drawing uses the 70,583-footprint file.](report_figures/map_footprint_use.png)

A block with flats over a shop is stored as one of those strings. If the string is `residenziale`, the shop is lost and the whole footprint enters the residential archetype path. If the string is `commerciale`, the flats are lost and the building never receives a residential archetype. There is no floor-area share and no second use. The mapping rules do list `mixed_residential_commercial` and similar classes, and they say a mixed class should be flagged low confidence. The DBGT field never arrives in that form, so the flag is never raised.

The archetype crosswalk recognises `residenziale`, the education labels, and three administrative labels (office). Hospitals, churches, barracks, industry, hotels, and sports halls remain "other use" and receive no URBEM scorecard.

The standard schedules cover six uses: residential, office, sport, commercial, library, educational. Those names are not the DBGT list. Eighteen footprints are tagged `ricreativo - biblioteca`. The library schedule is a standard week from UNI EN 16798, not a description of those eighteen buildings.

**Limitation.** A complex building (residential plus commercial, or residential plus a school) cannot be represented without inventing a split the survey did not publish. The process keeps the single label and accepts the loss. Treating the 3,508 unknown footprints as residential would move the residential total by that amount. The code does not do so.

## 7. Archetypes: four URBEM uses against more than fifty DBGT uses

The URBEM library has more categories than this project uses [33]. Four of them are integrated, for Piemonte and climate zone E:

| URBEM scorecard | Certificates in the workbook | DBGT labels it can be asked to describe |
|---|---:|---|
| Residential apartment block | 307,403 | only `residenziale`, and only the subclass treated as apartments |
| Residential single house | 39,533 | only `residenziale`, and only the subclass treated as a single house |
| Office | 1,260 | `amministrativo` and two narrower administrative labels |
| Educational | 565 | the `servizi - istruzione` family |

That is four statistical populations. The DBGT has 54 use labels on the same city.

Commerce has a URBEM scorecard that is not yet integrated. It describes department stores and shopping malls built from 2010 to 2023, in climate zones C, D, and E, from 18 records in seven regions, Piemonte among them (`archetipi_urbem/COMM_DEPT_2010_2023_CDE_ITA-1.pdf`). The nearest DBGT label is `commerciale - sede di supermercato, ipermercato`. In the 70,583-footprint file it has 101 footprints: 49 carry a year from 2010 to 2023, 49 have no epoch, 2 fall in the `2006 - 2012` band, and 1 is from 1961–1970. The 4,125 footprints tagged only `commerciale` or `commerciale - terziario` do not say whether they are department stores, so the scorecard cannot be given to them without guessing.

Sport, health, worship, industry, hotels, and transport have footprints and have no scorecard among the categories the URBEM library lists. Until a scorecard is integrated, their envelope and systems stay empty, and so do those of commerce. Copying the apartment-block U-values onto a factory would invent a value the source does not publish, and the process does not do it.

### Residential subclass: apartment block or single house

Even inside `residenziale`, the sources do not share a subclass.

The census rule in `archetypes/mapping_rules.yaml` is the one the typology was designed for: one dwelling is a single-family house, 2–8 dwellings a small multi-family house, 9 or more an apartment block. The dwelling columns are null, so this rule cannot run. The configuration is explicit that an address count must not be used in its place.

The rule that did run, in `env_gdf.ipynb`, reads the DBGT floor string. `6+1` becomes 7 floors. `5+s` becomes 5, and the basement is ignored. One floor is SFH, 2 to 15 floors is MFH, 16 or more is AB. A missing floor count stays unclassified. The 47,075 residential footprints that reach `wall.ipynb` are the ones this rule could classify.

`archetype_mapping.py` then copies that floor class straight into `archetype_class`. It does not apply the height fallback in the yaml (one floor and at most 7.5 m for SFH, two or three floors or 7.5–12 m for MFH, otherwise apartments). Two different residential cuts therefore exist on paper, and only the floor cut was applied.

URBEM still only has two residential workbooks, apartment block and single house. There is no multi-family workbook. TABULA can supply an opaque-envelope U-value for SFH and MFH. Systems and windows for those classes are empty where the workbook was never transcribed. A two-storey house and a fifteen-storey block are not the same URBEM object, and the floor rule places both of them in MFH until the sixteenth floor.

**Limitation.** "Apartment" in URBEM, "AB" in the floor rule, and "nine or more dwellings" in the census rule are three different sets. Until dwellings are filled, the subclass of a residential building is a reading of the floor string, not a measured number of units. MFH, which is most of the classified stock under the 2–15 floor rule, has no URBEM system table of its own.

Period assignment has a smaller version of the same problem. DBGT epochs and the nine census periods do not share boundaries with TABULA's eight periods. A row labelled `1971 - 1980` is kept whole. It is not split at 1975 to satisfy TABULA.

## 8. Addresses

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

## 9. The envelope, and how far it is from LoD 3

CityGML LoD 3, in the building module, is a boundary made of thematic surfaces in which openings are objects: a window or a door bounded by a wall or a roof, not a painted ratio on an extruded box [2, 39]. LoD 2 is the coarser solid: wall, roof, and ground, with a generalised roof and no individual opening geometry.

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

## 10. Inconsistencies by feature

| Feature | Sources brought together | What the process does | Inconsistency that remains |
|---|---|---|---|
| Number of buildings | DBGT footprints; census E3/E4; URBEM certificates | Keeps principal footprints as the geometric object. Reports census totals beside them. Does not average. | 70,509 or 70,583 footprints against 36,158 census residential buildings. URBEM counts certificates in the whole of Piemonte. Two DBGT downloads already differ by 74 footprints. |
| Year of construction | DBGT epoch; census E8–E16; TABULA periods; URBEM sheets | Maps the DBGT label onto the nine census periods without splitting a label. | Agreement is within about 30% before 1980 and fails after 2005 (ratio about 10). TABULA cuts the same century in different places. |
| Building use | 54 DBGT labels; 4 URBEM scorecards; 6 standard schedules | One label per footprint. Archetype only where a scorecard exists. | Mixed use is not stored. Unknown use is 3,508 footprints. Most named non-residential uses have no archetype. Schedule names do not match DBGT labels. |
| Residential subclass | Floor string; census dwelling thresholds; URBEM apartment block and single house | Classifies by floors: 1 → SFH, 2–15 → MFH, ≥16 → AB. | Dwellings are null, so the census rule cannot run. URBEM has no MFH workbook. "Single house", "one floor", and "one dwelling" are not the same set. |
| Dwellings and families | Census P1, PF1; null A2/E27; civic numbers | Reports city-wide ratios only. | No source places a dwelling or a family on a footprint. An address is forbidden as a substitute. |
| Address | Civic points; DBGT footprints | Nearest footprint within 30 m, then a distance-rule confidence. | 34,888 footprints have no number. 13,161 matched addresses have no score. 15,721 unnumbered residential footprints sit within 15 m of a numbered one. A point inside the wrong polygon scores 1.0. |
| Archetype systems and U-values | URBEM for apartments, offices, schools; TABULA for opaque U | Joins on period and class. Leaves SFH/MFH systems empty rather than copying apartments. | Four integrated categories cannot cover 54 uses. The commercial scorecard (department stores and malls, 2010–2023) is not yet integrated. Certificate counts are regional, not Torino. |
| Walls and party walls | Residential footprints only; DBGT elevations | Shared edge within 0.5 m and at least 1 m becomes a party wall. | Non-residential neighbours are invisible, so those façades are fully exposed. Courtyard edges are treated as exterior. |
| Windows | Generated from wall length and storey count | One bay per 5 m, glass = 20% of the bay. LoD 2 export stores the same 0.20 as a ratio. | Not surveyed, not the URBEM window-to-floor ratio, not dependent on orientation or period. 4,958 classified residential buildings receive no opening. |
| Roof | Footprint and its minimum rectangle | Gable at 30° if fill ≥ 0.85, otherwise flat. | The gable is drawn on the rectangle, not on the footprint. No surveyed roof plane. Roof height and wall elevation are not in the same frame. |
| CityGML level of detail | LoD 0 footprints; LoD 2 export; LoD 3 prototype in the notebook | Export is LoD 2. The notebook cuts opening geometry but does not write it as CityGML LoD 3. | Calling the present product a LoD 3 model would overstate the survey. It is a reconstructed envelope on LoD 0 footprints. |

## 11. Conclusion

The integration is reference-plus-enrichment. The DBGT footprint decides what counts as one building and supplies the geometry. The census fills people, families, and a 2011 building total at section level, and leaves dwellings empty. URBEM fills envelope and system statistics only for the uses and subclasses integrated so far. Civic numbers are attached with an explicit confidence, and left unscored when two footprints are equally plausible. Nothing in the process averages a census building with a footprint, or a certificate with a polygon.

The geometric ambition is LoD 3 in CityGML 2.0. The delivered geometry is LoD 0, plus an LoD 2 multi-surface for the residential stock, plus a notebook prototype in which walls, party walls, and openings exist as separate pieces. Those pieces are a method, with constants written down, not a measurement of the façade.

The next sources that would change the limitations above are a dwelling count that can be joined to a footprint, a use description that allows more than one function, one frozen DBGT extract, and either a measured opening ratio or a decision to keep publishing the generated 20% as generated. Until then, each feature in the table in Section 10 should be read with the source named beside it.

## References

1. Taherdoustmohammadi, A., Schiera, D. S., Patti, E., Bottaccioli, L., & Mazzarino, P. R. (2026). CIM Wizard: A flexible framework for automated CityJSON generation from sparse urban data. In *2026 IEEE 50th Annual Computers, Software, and Applications Conference (COMPSAC)* (pp. 2647–2652). IEEE. https://doi.org/10.1109/COMPSAC69091.2026.00397
2. Gröger, G., Kolbe, T. H., Nagel, C., & Häfele, K.-H. (2012). *OGC City Geography Markup Language (CityGML) Encoding Standard, version 2.0.0* (OGC 12-019). Open Geospatial Consortium. https://doi.org/10.62973/12-019
3. Swan, L. G., & Ugursal, V. I. (2009). Modeling of end-use energy consumption in the residential sector: A review of modeling techniques. *Renewable and Sustainable Energy Reviews*, 13, 1819–1835. https://doi.org/10.1016/j.rser.2008.09.033
4. Kavgic, M., Mavrogianni, A., Mumovic, D., Summerfield, A., Stevanovic, Z., & Djurovic-Petrovic, M. (2010). A review of bottom-up building stock models for energy consumption in the residential sector. *Building and Environment*, 45, 1683–1697. https://doi.org/10.1016/j.buildenv.2010.01.021
5. Reinhart, C. F., & Cerezo Davila, C. (2016). Urban building energy modeling – A review of a nascent field. *Building and Environment*, 97, 196–202. https://doi.org/10.1016/j.buildenv.2015.12.001
6. Ferrando, M., Causone, F., Hong, T., & Chen, Y. (2020). Urban building energy modeling (UBEM) tools: A state-of-the-art review of bottom-up physics-based approaches. *Sustainable Cities and Society*, 62, 102408. https://doi.org/10.1016/j.scs.2020.102408
7. Hong, T., Chen, Y., Luo, X., Luo, N., & Lee, S. H. (2020). Ten questions on urban building energy modeling. *Building and Environment*, 168, 106508. https://doi.org/10.1016/j.buildenv.2019.106508
8. Johari, F., Peronato, G., Sadeghian, P., Zhao, X., & Widén, J. (2020). Urban building energy modeling: State of the art and future prospects. *Renewable and Sustainable Energy Reviews*, 128, 109902. https://doi.org/10.1016/j.rser.2020.109902
9. Ali, U., Shamsi, M. H., Hoare, C., Mangina, E., & O'Donnell, J. (2021). Review of urban building energy modeling (UBEM) approaches, methods and tools using qualitative and quantitative analysis. *Energy and Buildings*, 246, 111073. https://doi.org/10.1016/j.enbuild.2021.111073
10. Chen, Y., Hong, T., & Piette, M. A. (2017). Automatic generation and simulation of urban building energy models based on city datasets for city-scale building retrofit analysis. *Applied Energy*, 205, 323–335. https://doi.org/10.1016/j.apenergy.2017.07.128
11. Remmen, P., Lauster, M., Mans, M., Fuchs, M., Osterhage, T., & Müller, D. (2018). TEASER: An open tool for urban energy modelling of building stocks. *Journal of Building Performance Simulation*, 11, 84–98. https://doi.org/10.1080/19401493.2017.1283539
12. Fonseca, J. A., & Schlueter, A. (2015). Integrated model for characterization of spatiotemporal building energy consumption patterns in neighborhoods and city districts. *Applied Energy*, 142, 247–265. https://doi.org/10.1016/j.apenergy.2014.12.068
13. Lyu, P., Wong, H., Soh, R., Wang, T., & Ang, Y. Q. (2026). Buildings.city: Scalable urban building energy modeling and carbon emissions mapping using open archetype templates. *Computers, Environment and Urban Systems*, 128, 102453. https://doi.org/10.1016/j.compenvurbsys.2026.102453
14. Iseri, O. K., Duran, A., Canlı, I., Akgul, C. M., Kalkan, S., & Dino, I. G. (2025). A method for zone-level urban building energy modeling in data-scarce built environments. *Energy and Buildings*, 337, 115620. https://doi.org/10.1016/j.enbuild.2025.115620
15. Rehmann, F., Mosteiro-Romero, M., Miller, C., & Streblow, R. (2025). Enhancing urban energy modeling: A case study of data acquisition, enrichment, and evaluation in Berlin. *Energy and Buildings*, 346, 116070. https://doi.org/10.1016/j.enbuild.2025.116070
16. Nouvel, R., Mastrucci, A., Leopold, U., Baume, O., Coors, V., & Eicker, U. (2015). Combining GIS-based statistical and engineering urban heat consumption models: Towards a new framework for multi-scale policy support. *Energy and Buildings*, 107, 204–212. https://doi.org/10.1016/j.enbuild.2015.08.021
17. Piro, M., Ballarini, I., & Corrado, V. (2023). From building energy models (BEM) to urban building energy models (UBEM): Input data and modelling approaches. In *Proceedings of Building Simulation 2023: 18th Conference of IBPSA*. https://doi.org/10.26868/25222708.2023.1662
18. Ballarini, I., Corrado, V., & Piro, M. (2021). Building stock energy models and ICT solutions for urban energy systems. In *Handbook of Research on Developing Smart Cities Based on Digital Twins* (pp. 490–514). IGI Global. https://doi.org/10.4018/978-1-7998-7091-3.ch022
19. Piro, M., Ballarini, I., & Corrado, V. (2025). Assessing data uncertainty in large-scale energy model. In *Proceedings of Building Simulation 2025: 19th Conference of IBPSA*. https://doi.org/10.26868/25222708.2025.1706
20. Piro, M., Kämpf, J. H., Ballarini, I., & Corrado, V. (2026). A scalable, automatic, and evolutionary algorithm for calibrating urban building energy models. *Sustainable Cities and Society*, 144, 107428. https://doi.org/10.1016/j.scs.2026.107428
21. Nouvel, R., Zirak, M., Coors, V., & Eicker, U. (2017). The influence of data quality on urban heating demand modeling using 3D city models. *Computers, Environment and Urban Systems*, 64, 68–80. https://doi.org/10.1016/j.compenvurbsys.2016.12.005
22. Loga, T., Stein, B., & Diefenbach, N. (2016). TABULA building typologies in 20 European countries—Making energy-related features of residential building stocks comparable. *Energy and Buildings*, 132, 4–12. https://doi.org/10.1016/j.enbuild.2016.06.094
23. Ballarini, I., Corgnati, S. P., & Corrado, V. (2014). Use of reference buildings to assess the energy saving potentials of the residential building stock: The experience of TABULA project. *Energy Policy*, 68, 273–284. https://doi.org/10.1016/j.enpol.2014.01.027
24. Ballarini, I., Corrado, V., Madonna, F., Paduos, S., & Ravasio, F. (2017). Energy refurbishment of the Italian residential building stock: Energy and cost analysis through the application of the building typology. *Energy Policy*, 105, 148–160. https://doi.org/10.1016/j.enpol.2017.02.026
25. Ballarini, I., & Corrado, V. (2009). Application of energy rating methods to the existing building stock: Analysis of some residential buildings in Turin. *Energy and Buildings*, 41, 790–800. https://doi.org/10.1016/j.enbuild.2009.02.009
26. Corgnati, S. P., Fabrizio, E., Filippi, M., & Monetti, V. (2013). Reference buildings for cost optimal analysis: Method of definition and application. *Applied Energy*, 102, 983–993. https://doi.org/10.1016/j.apenergy.2012.06.001
27. Dall'O', G., Galante, A., & Torri, M. (2012). A methodology for the energy performance classification of residential building stock on an urban scale. *Energy and Buildings*, 48, 211–219. https://doi.org/10.1016/j.enbuild.2012.01.034
28. Pasichnyi, O., Wallin, J., & Kordas, O. (2019). Data-driven building archetypes for urban building energy modelling. *Energy*, 181, 360–377. https://doi.org/10.1016/j.energy.2019.04.197
29. Attanasio, A., Savino Piscitelli, M., Chiusano, S., Capozzoli, A., & Cerquitelli, T. (2019). Towards an automated, fast and interpretable estimation model of heating energy demand: A data-driven approach exploiting building energy certificates. *Energies*, 12, 1273. https://doi.org/10.3390/en12071273
30. Tronchin, L., & Fabbri, K. (2012). Energy performance certificate of building and confidence interval in assessment: An Italian case study. *Energy Policy*, 48, 176–184. https://doi.org/10.1016/j.enpol.2012.05.011
31. Hardy, A., & Glew, D. (2019). An analysis of errors in the Energy Performance certificate database. *Energy Policy*, 129, 1168–1178. https://doi.org/10.1016/j.enpol.2019.03.022
32. Deng, Z., Chen, Y., Yang, J., & Chen, Z. (2022). Archetype identification and urban building energy modeling for city-scale buildings based on GIS datasets. *Building Simulation*, 15, 1547–1559. https://doi.org/10.1007/s12273-021-0878-4
33. Ferrando, M., Causone, F., Banfi, A., Corrado, V., Ballarini, I., Piro, M., et al. (2025). Developing an Italian library of reference buildings for urban building energy modeling (UBEM): Lessons learnt from the URBEM project. *Energies*, 18, 6026. https://doi.org/10.3390/en18226026
34. Biljecki, F., Stoter, J., Ledoux, H., Zlatanova, S., & Çöltekin, A. (2015). Applications of 3D city models: State of the art review. *ISPRS International Journal of Geo-Information*, 4, 2842–2889. https://doi.org/10.3390/ijgi4042842
35. Kolbe, T. H., Kutzner, T., Smyth, C. S., Nagel, C., Roensdorf, C., & Heazel, C. (2021). *OGC City Geography Markup Language (CityGML) Part 1: Conceptual Model Standard, version 3.0.0* (OGC 20-010). Open Geospatial Consortium. https://doi.org/10.62973/20-010
36. Kutzner, T., Chaturvedi, K., & Kolbe, T. H. (2020). CityGML 3.0: New functions open up new applications. *PFG – Journal of Photogrammetry, Remote Sensing and Geoinformation Science*, 88, 43–61. https://doi.org/10.1007/s41064-020-00095-z
37. Ledoux, H., Arroyo Ohori, K., Kumar, K., Dukai, B., Labetski, A., & Vitalis, S. (2019). CityJSON: A compact and easy-to-use encoding of the CityGML data model. *Open Geospatial Data, Software and Standards*, 4, 4. https://doi.org/10.1186/s40965-019-0064-0
38. Yao, Z., Nagel, C., Kunde, F., Hudra, G., Willkomm, P., Donaubauer, A., Adolphi, T., & Kolbe, T. H. (2018). 3DCityDB – a 3D geodatabase solution for the management, analysis, and visualization of semantic 3D city models based on CityGML. *Open Geospatial Data, Software and Standards*, 3, 5. https://doi.org/10.1186/s40965-018-0046-7
39. Biljecki, F., Ledoux, H., & Stoter, J. (2016). An improved LOD specification for 3D building models. *Computers, Environment and Urban Systems*, 59, 25–37. https://doi.org/10.1016/j.compenvurbsys.2016.04.005
40. Biljecki, F., Heuvelink, G. B. M., Ledoux, H., & Stoter, J. (2018). The effect of acquisition error and level of detail on the accuracy of spatial analyses. *Cartography and Geographic Information Science*, 45, 156–176. https://doi.org/10.1080/15230406.2017.1279986
41. Agugiaro, G., Benner, J., Cipriano, P., & Nouvel, R. (2018). The Energy Application Domain Extension for CityGML: Enhancing interoperability for urban energy simulations. *Open Geospatial Data, Software and Standards*, 3, 2. https://doi.org/10.1186/s40965-018-0042-y
42. Rossknecht, M., & Airaksinen, E. (2020). Concept and evaluation of heating demand prediction based on 3D city models and the CityGML Energy ADE—Case study Helsinki. *ISPRS International Journal of Geo-Information*, 9, 602. https://doi.org/10.3390/ijgi9100602
43. Bachert, C., León-Sánchez, C., Kutzner, T., & Agugiaro, G. (2024). Mapping the CityGML Energy ADE to CityGML 3.0 using a model-driven approach. *ISPRS International Journal of Geo-Information*, 13, 121. https://doi.org/10.3390/ijgi13040121
44. Ruiz, J. J., Ariza, F. J., Ureña, M. A., & Blázquez, E. B. (2011). Digital map conflation: A review of the process and a proposal for classification. *International Journal of Geographical Information Science*, 25, 1439–1466. https://doi.org/10.1080/13658816.2010.519707
45. Zandbergen, P. A. (2008). A comparison of address point, parcel and street geocoding techniques. *Computers, Environment and Urban Systems*, 32, 214–232. https://doi.org/10.1016/j.compenvurbsys.2007.11.006
46. Biljecki, F., & Sindram, M. (2017). Estimating building age with 3D GIS. *ISPRS Annals of the Photogrammetry, Remote Sensing and Spatial Information Sciences*, IV-4/W5, 17–24. https://doi.org/10.5194/isprs-annals-IV-4-W5-17-2017
47. Atwal, K. S., Anderson, T., Pfoser, D., & Züfle, A. (2022). Predicting building types using OpenStreetMap. *Scientific Reports*, 12, 19976. https://doi.org/10.1038/s41598-022-24263-w
48. Biljecki, F., & Dehbi, Y. (2019). Raise the roof: Towards generating LoD2 models without aerial surveys using machine learning. *ISPRS Annals of the Photogrammetry, Remote Sensing and Spatial Information Sciences*, IV-4/W8, 27–34. https://doi.org/10.5194/isprs-annals-IV-4-W8-27-2019
49. Buffat, R., Froemelt, A., Heeren, N., Raubal, M., & Hellweg, S. (2017). Big data GIS analysis for novel approaches in building stock modelling. *Applied Energy*, 208, 277–290. https://doi.org/10.1016/j.apenergy.2017.10.041
50. Mutani, G., & Todeschi, V. (2017). Space heating models at urban scale for buildings in the city of Turin (Italy). *Energy Procedia*, 122, 841–846. https://doi.org/10.1016/j.egypro.2017.07.445
51. Torabi Moghadam, S., Toniolo, J., Mutani, G., & Lombardi, P. (2018). A GIS-statistical approach for assessing built environment energy use at urban scale. *Sustainable Cities and Society*, 37, 70–84. https://doi.org/10.1016/j.scs.2017.10.002
52. Delmastro, C., Mutani, G., & Corgnati, S. P. (2016). A supporting method for selecting cost-optimal energy retrofit policies for residential buildings at the urban scale. *Energy Policy*, 99, 42–56. https://doi.org/10.1016/j.enpol.2016.09.051
53. Mazzarino, P. R., Finocchiaro, S., Barbierato, L., Schiera, D. S., Bottaccioli, L., & Patti, E. (2024). An automated tool for urban building energy modelling: From sparse datasets to CityJSON. In *2024 IEEE International Conference on Environment and Electrical Engineering and 2024 IEEE Industrial and Commercial Power Systems Europe (EEEIC / I&CPS Europe)* (pp. 1–7). IEEE. https://doi.org/10.1109/EEEIC/ICPSEurope61470.2024.10751147
54. Chen, Y., & Hong, T. (2018). Impacts of building geometry modeling methods on the simulation results of urban building energy models. *Applied Energy*, 215, 717–735. https://doi.org/10.1016/j.apenergy.2018.02.073
55. Wysocki, O., Xia, Y., Wysocki, M., Grilli, E., Hoegner, L., Cremers, D., & Stilla, U. (2023). Scan2LoD3: Reconstructing semantic 3D building models at LoD3 using ray casting and Bayesian networks. In *2023 IEEE/CVF Conference on Computer Vision and Pattern Recognition Workshops (CVPRW)* (pp. 6548–6558). https://doi.org/10.1109/CVPRW59228.2023.00696
56. Szcześniak, J. T., Ang, Y. Q., Letellier-Duchesne, S., & Reinhart, C. F. (2022). A method for using street view imagery to auto-extract window-to-wall ratios and its relevance for urban-level daylighting and energy simulations. *Building and Environment*, 207, 108108. https://doi.org/10.1016/j.buildenv.2021.108108
57. Suppa, A. R., Aliberti, A., Bottero, M. C., & Corrado, V. (2025). Detecting window-to-wall ratio for urban-scale building simulations using deep learning with street view imagery and an automatic classification algorithm. *Building Simulation*, 18, 2175–2199. https://doi.org/10.1007/s12273-025-1301-3
58. Biljecki, F., Ledoux, H., & Stoter, J. (2016). Generation of multi-LOD 3D city models in CityGML with the procedural modelling engine Random3Dcity. *ISPRS Annals of the Photogrammetry, Remote Sensing and Spatial Information Sciences*, IV-4/W1, 51–59. https://doi.org/10.5194/isprs-annals-IV-4-W1-51-2016
59. CEN (2019). *EN 16798-1:2019 Energy performance of buildings – Ventilation for buildings – Part 1: Indoor environmental input parameters for design and assessment of energy performance of buildings addressing indoor air quality, thermal environment, lighting and acoustics – Module M1-6*. European Committee for Standardization. Adopted in Italy as UNI EN 16798-1:2019.
60. Page, J., Robinson, D., Morel, N., & Scartezzini, J.-L. (2008). A generalised stochastic model for the simulation of occupant presence. *Energy and Buildings*, 40, 83–98. https://doi.org/10.1016/j.enbuild.2007.01.018
61. Derkenbaeva, E., Halleck Vega, S., Hofstede, G. J., & van Leeuwen, E. (2022). Positive energy districts: Mainstreaming energy transition in urban areas. *Renewable and Sustainable Energy Reviews*, 153, 111782. https://doi.org/10.1016/j.rser.2021.111782
62. Becchio, C., Bottero, M. C., Corgnati, S. P., & Dell'Anna, F. (2018). Decision making for sustainable urban energy planning: An integrated evaluation framework of alternative solutions for a NZED (Net Zero-Energy District) in Turin. *Land Use Policy*, 78, 803–817. https://doi.org/10.1016/j.landusepol.2018.06.048
63. Città di Torino and CSI Piemonte. *Database geotopografico (DBGT), layer Edificato*, WFS service. https://geomap.reteunitaria.piemonte.it/ws/siccms/coto-01/wfsg01/wfs_sicc140_edificato_dbgt
64. ISTAT. *15° Censimento generale della popolazione e delle abitazioni 2011: basi territoriali e variabili censuarie, descrizione dei dati*. Istituto Nazionale di Statistica. https://www.istat.it/it/files/2013/11/2015.04.28-Descrizione-dati-Pubblicazione.pdf
65. Città di Torino. *Numeri civici* (address points), CSV in EPSG:4326, edition November 2022. AperTO open data portal. https://aperto.comune.torino.it
66. EPISCOPE / TABULA. *Building typology, Italy country page*. https://episcope.eu/building-typology/country/it.html
