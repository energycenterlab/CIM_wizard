# Replace the Energy Center in the Torino city model (torino_v2.2)

Put the georeferenced LoD4 Energy Center model in the place of the LoD2
buildings `b_42145` + `b_42410` and publish it as the `torino_v2.2`
visualisation layer.

## What is already done

| Item | Value |
|---|---|
| Model file | `cim-database/energy-center_32632.gml` (from `energy-center_senza-uro.gml`, no uro ADE) |
| CRS | EPSG:32632 (UTM 32N), z in metres above sea level |
| Replaces | `b_42145` (68 x 34 m, 24.2 m) + `b_42410` (37 x 4 m strip on the south-west side) |
| Placement | rotation 242.3 deg + shift, no scaling; model z = 0 set to 251 m (database ground height) |
| Fit | above-ground outline vs the two footprints: IoU 0.977, max outline gap 1.25 m |
| Fit plot | `cim-database/energy-center_32632_fit.png` |
| Basement | down to -4.5 m, i.e. 246.5 m |

The source IFC (`EC_17 June_Version 1.ifc`) carries no real georeference (its
IfcSite is Revit's default position in Rome), so the placement comes from the
footprint fit, not from the IFC.

## Version scheme

| Layer | Folder on the server (`~/cim/cim-database/webmap-data/`) | Content |
|---|---|---|
| torino_V2 | `torino_express` | full model |
| torino_v2.1 | `torino_v2.1` (files keep the `torino_v3_` prefix) | V2 without the Intesa Sanpaolo and Piemonte towers |
| torino_v2.2 | `torino_v2.2` | v2.1 with the Energy Center at LoD4 |

## 1. Connect (Importer/Exporter GUI on the laptop)

1. **Database** tab -> connection `Cloud3-citydb442` (server `130.192.238.11`, port `65432`, database `citydb`, schema `citydb`) -> **Connect**.
2. **Database -> Reference system** must show **32632**. If it shows 4326, stop: the model would be stored with the wrong coordinates.

## 2. Set the lineage

**Preferences -> Import -> Continuation -> Data lineage** = `energy_center_v1`.

This tags the imported building, so it can be filtered or removed later.

## 3. Import

1. **Import** tab -> **Browse** -> `cim-database/energy-center_32632.gml`.
2. Leave the bounding box and feature type filters off.
3. **Import**.

Expected in the console: `bldg:Building: 1`, plus some thousand wall surfaces
and building installations. The building keeps its own id (`bldg_a7cc5b1b-...`),
so nothing existing is overwritten.

## 4. Check it in the database (on the server)

```bash
docker exec citydb-v4-4.4.0 psql -U cim_wizard_user -d citydb -c "SELECT gmlid, ST_Z(ST_Centroid(envelope)) FROM citydb.cityobject WHERE lineage = 'energy_center_v1' AND objectclass_id = 26;"
```

Expected: one row, height between about 246 and 280 m.

## 5. Export torino_v2.2 (on the server, in `~/cim/cim-database`)

The old buildings stay in the database; the export filter leaves them out,
together with the two towers removed in v2.1. `LOD=halod` exports every
building at its highest LoD: LoD2 for Torino, LoD4 for the Energy Center.

```bash
mkdir -p webmap-data/torino_v2.2
```

```bash
EXPORT_NAME=torino_v2.2 LOD=halod EXPORT_SQL="SELECT id FROM citydb.cityobject WHERE objectclass_id = 26 AND gmlid NOT IN ('b_18734','b_46609','b_27662','b_55262','b_42145','b_42410')" docker compose -f docker-compose.impexp-vis.yml run --rm export-vis
```

- Takes about 20 minutes. If another export (e.g. trees) is running against
  the same database, wait for it or expect both to be slower.
- Follow progress: `tail -f webmap-data/torino_v2.2/torino_v2.2_export.log`
- Expected at the end: `bldg:Building: 155991`
  ((52,002 - 6 + 1) buildings x 3 display forms) and
  `Database export successfully finished.`

Excluded ids:

| gml:id | Building |
|---|---|
| `b_18734`, `b_46609` | Grattacielo Intesa Sanpaolo |
| `b_27662`, `b_55262` | Grattacielo Piemonte |
| `b_42145`, `b_42410` | Energy Center (replaced) |

## 6. View it

In the 3DCityDB Web Map Client (`http://130.192.238.11:28000/3dwebclient/`),
**Add / Configure Layer**:

| Field | Value |
|---|---|
| Type | COLLADA/KML/glTF |
| URL | `http://130.192.238.11:28000/data/torino_v2.2/torino_v2.2_collada_MasterJSON.json` |
| Name | `torino_v2.2` |
| glTF version | 2.0 |
| minLodPixels | 0 |
| maxLodPixels | 1.7976931348623157e+308 |
| MaxCountOfVisibleTiles / MaxSizeOfCachedTiles | 200 / 200 |
| Clamp to ground | on |

Then **Generate Scene Link** to get a link to share. When writing a share link
by hand, `maxLodPixels` must be the full number above, not `-1`: from a URL
the client reads `-1` as text and then hides every tile.

## Things to check in the viewer

- **Height:** with Clamp to ground on, the viewer may set the basement
  (4.5 m deep) on the terrain and lift the building by about 4.5 m. If so,
  make a display copy without the parts below z = 251 m.
- **Interior walls:** the model comes from IFC, so LoD4 includes interior
  walls. They are hidden inside the building and only matter if you zoom in.
- **Windows layer:** `torino_windows` still holds windows of `b_42145` and of
  the two towers. Shown together with v2.2 they float where those buildings
  were. Re-export the windows layer without these ids to fix it.
- **Ground slab:** the model has an 80 x 60 m slab at ground level (basement
  roof / plaza) that is wider than the Torino footprints, so it reaches past
  the building.

## Undo the import

Preview first (lists what would be deleted, changes nothing):

```bash
docker run --rm --add-host=host.docker.internal:host-gateway 3dcitydb/impexp:5.5.3 delete -v -H host.docker.internal -P 65432 -d citydb -S citydb -u cim_wizard_user -p cim_wizard_password -s "SELECT id FROM citydb.cityobject WHERE lineage = 'energy_center_v1' AND objectclass_id = 26"
```

Then the same command without `-v` to delete. Delete works on top-level
features, so this removes the Energy Center building with all its surfaces and
installations. The original `b_42145` and `b_42410` were never removed, so
nothing else needs restoring.
