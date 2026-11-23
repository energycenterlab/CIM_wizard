"""Recolour one material in a 3DCityDB VIS (COLLADA/glTF) export, in place.

The VIS exporter has no separate colour for openings: windows get the building's
wall colour. A windows-only layer (see window_offset_gml.py) therefore comes out
the same grey as the walls and is invisible in the web client. This rewrites the
diffuse colour in every .dae and the baseColorFactor in every .glb under a layer
folder, so the windows can be recoloured without exporting the layer again.

Colours are given as sRGB 0-255. The .dae gets them as written (COLLADA viewers
treat colours as sRGB); the .glb gets them converted to linear, which is what
glTF baseColorFactor means and how Cesium renders it. Each file is written to a
temporary file and renamed over the original, so a hard-linked copy of the folder
made beforehand keeps the old files.

Usage: python recolour_vis_tiles.py LAYER_DIR [--from 0.8,0.8,0.8] [--to 48,79,124] [--dry-run]
Runs on Python 3.8 with the standard library only (the web map server has no numpy).
"""
import argparse
import json
import os
import re
import struct
import sys
import tempfile


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".recolour_")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def recolour_glb(data, old, new):
    """Return the patched glb bytes, or None if no material had the old colour."""
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if magic != b"glTF" or version != 2 or json_type != b"JSON":
        raise ValueError("not a glTF 2.0 binary")
    gltf = json.loads(data[20:20 + json_len].decode("utf-8"))
    changed = False
    for material in gltf.get("materials", []):
        pbr = material.get("pbrMetallicRoughness", {})
        factor = pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])
        if all(abs(a - b) < 1e-4 for a, b in zip(factor[:3], old)):
            pbr["baseColorFactor"] = list(new) + factor[3:]
            changed = True
    if not changed:
        return None
    chunk = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    chunk += b" " * (-len(chunk) % 4)
    rest = data[20 + json_len:]  # the BIN chunk, untouched
    body = struct.pack("<I4s", len(chunk), b"JSON") + chunk + rest
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def dae_pattern(old):
    numbers = r"\s+".join(re.escape(repr(v)) + r"0*" for v in old)
    return re.compile(r"(<diffuse>\s*<color>)" + numbers + r"(\s+[\d.]+</color>)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("layer_dir")
    parser.add_argument("--from", dest="old", default="0.8,0.8,0.8",
                        help="current diffuse colour as written in the .dae, 0-1 (default 0.8,0.8,0.8)")
    parser.add_argument("--to", dest="new", default="48,79,124",
                        help="new colour, sRGB 0-255 (default 48,79,124: dark glass blue)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    old = [float(v) for v in args.old.split(",")]
    srgb = [int(v) / 255.0 for v in args.new.split(",")]
    glb_colour = [round(srgb_to_linear(c), 4) for c in srgb]
    dae_colour = " ".join("%.4f" % c for c in srgb)
    pattern = dae_pattern(old)
    print("glb baseColorFactor -> %s, dae diffuse -> %s" % (glb_colour, dae_colour))

    counts = {"glb": 0, "dae": 0, "unchanged": 0, "failed": 0}
    for root, _, files in os.walk(args.layer_dir):
        for name in files:
            path = os.path.join(root, name)
            try:
                if name.endswith(".glb"):
                    with open(path, "rb") as src:
                        patched = recolour_glb(src.read(), old, glb_colour)
                    kind = "glb"
                elif name.endswith(".dae"):
                    with open(path, encoding="utf-8") as src:
                        text, hits = pattern.subn(r"\g<1>" + dae_colour + r"\g<2>", src.read())
                    patched = text.encode("utf-8") if hits else None
                    kind = "dae"
                else:
                    continue
                if patched is None:
                    counts["unchanged"] += 1
                    continue
                if not args.dry_run:
                    write_atomic(path, patched)
                counts[kind] += 1
            except Exception as error:  # report and keep going; one bad tile must not stop the layer
                counts["failed"] += 1
                print("FAILED %s: %s" % (path, error), file=sys.stderr)
            if sum(counts.values()) % 10000 == 0:
                print("  ...", counts, flush=True)
    print(("would patch " if args.dry_run else "patched ") + str(counts))
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
