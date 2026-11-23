"""Copy the CityGML 2.0 + GML 3.1.1 + Energy ADE 3.0 beta 7 XSDs into schemas/, laid out as
their canonical URL tree, so validation can map every absolute schemaLocation to a local file.

Source: cim-database/CityGml_ADE_SChema (the copy the project already uses). Run from anywhere:
    python citydb_gateway/scripts/build_schema_bundle.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
SOURCE_DIR = PROJECT_DIR.parent / "cim-database" / "CityGml_ADE_SChema"
BUNDLE_DIR = PROJECT_DIR / "schemas" / "xsd"

CITYGML_MODULES = {
    "citygml/2.0/cityGMLBase.xsd": "cityGMLBase.xsd",
    "citygml/appearance/2.0/appearance.xsd": "appearance.xsd",
    "citygml/bridge/2.0/bridge.xsd": "bridge.xsd",
    "citygml/building/2.0/building.xsd": "building.xsd",
    "citygml/cityfurniture/2.0/cityFurniture.xsd": "cityFurniture.xsd",
    "citygml/cityobjectgroup/2.0/cityObjectGroup.xsd": "cityObjectGroup.xsd",
    "citygml/generics/2.0/generics.xsd": "generics.xsd",
    "citygml/landuse/2.0/landUse.xsd": "landUse.xsd",
    "citygml/relief/2.0/relief.xsd": "relief.xsd",
    "citygml/transportation/2.0/transportation.xsd": "transportation.xsd",
    "citygml/tunnel/2.0/tunnel.xsd": "tunnel.xsd",
    "citygml/vegetation/2.0/vegetation.xsd": "vegetation.xsd",
    "citygml/waterbody/2.0/waterBody.xsd": "waterBody.xsd",
}

OTHER_FILES = {
    "www.w3.org/1999/xlink.xsd": "xlink.xsd",
    "www.w3.org/2001/xml.xsd": "xml.xsd",
    "www.w3.org/2009/01/xml.xsd": "xml.xsd",
    "docs.oasis-open.org/election/external/xAL.xsd": "xAL.xsd",
    "www.citygml.org/ade/energy/3.0/Energy_ADE_3.0_beta7.xsd": "Energy_ADE_3.0_beta7.xsd",
}


def bundle_layout() -> dict[str, Path]:
    """Target path inside the bundle -> source file."""
    layout = {f"schemas.opengis.net/{target}": SOURCE_DIR / source for target, source in CITYGML_MODULES.items()}
    for source in sorted((SOURCE_DIR / "gml3.1.1base").glob("*.xsd")):
        layout[f"schemas.opengis.net/gml/3.1.1/base/{source.name}"] = source
    for name in ("smil20.xsd", "smil20-language.xsd"):
        layout[f"schemas.opengis.net/gml/3.1.1/smil/{name}"] = SOURCE_DIR / "gml3.1.1base" / name
    layout.update({target: SOURCE_DIR / source for target, source in OTHER_FILES.items()})
    return layout


def build_bundle() -> int:
    layout = bundle_layout()
    missing = sorted(str(source) for source in layout.values() if not source.is_file())
    if missing or len(layout) < len(CITYGML_MODULES) + len(OTHER_FILES) + 10:
        raise FileNotFoundError(f"schema sources missing under {SOURCE_DIR}: {missing[:5]}; bundle left unchanged")
    if BUNDLE_DIR.exists():
        shutil.rmtree(BUNDLE_DIR)
    for target, source in layout.items():
        destination = BUNDLE_DIR / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    return len(layout)


if __name__ == "__main__":
    count = build_bundle()
    print(f"copied {count} schema files into {BUNDLE_DIR}")
