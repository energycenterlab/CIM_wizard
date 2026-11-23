"""Shrink the textures of a GLB landmark so the web viewer needs less GPU memory.

Every image is resized by 1/FACTOR per side (power-of-two sizes stay power of
two, so mipmapping still works) and re-encoded as JPEG (PNG with alpha stays
PNG). Geometry, materials and UVs are not touched: the binary buffer is
rebuilt with the same bufferViews in the same order, only the image views get
new bytes, so accessors keep pointing at the same data. The tileset.json
written by glb_to_tileset.py stays valid for the output.

GPU memory of the textures drops by FACTOR^2 (2 -> a quarter). Images are
decoded one at a time, so memory stays low even for models with thousands of
textures.

Run (webgis env):
    python glb_downscale_textures.py landmarks/model.glb tiles/model/model.glb [--factor 2] [--quality 85]
"""
from __future__ import annotations

import argparse
import io
import json
import struct

from PIL import Image


def downscale(src: str, dst: str, factor: int = 2, quality: int = 85, min_side: int = 32) -> dict:
    with open(src, "rb") as f:
        data = f.read()
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if magic != b"glTF" or version != 2 or json_type != b"JSON":
        raise ValueError("not a glTF 2.0 binary")
    gltf = json.loads(data[20:20 + json_len])
    bin_len, bin_type = struct.unpack_from("<I4s", data, 20 + json_len)
    if bin_type != b"BIN\x00" or len(gltf["buffers"]) != 1:
        raise ValueError("expected one embedded BIN buffer")
    binary = memoryview(data)[28 + json_len: 28 + json_len + bin_len]

    image_views = {im["bufferView"]: i for i, im in enumerate(gltf.get("images", [])) if "bufferView" in im}
    pixels_before = pixels_after = 0
    out = bytearray()
    for index, view in enumerate(gltf["bufferViews"]):
        start = view.get("byteOffset", 0)
        chunk = bytes(binary[start:start + view["byteLength"]])
        if index in image_views:
            image = gltf["images"][image_views[index]]
            picture = Image.open(io.BytesIO(chunk))
            w, h = picture.size
            size = (max(min_side, w // factor), max(min_side, h // factor))
            pixels_before += w * h
            if size != (w, h):
                has_alpha = picture.mode in ("RGBA", "LA") or "transparency" in picture.info
                picture = picture.convert("RGBA" if has_alpha else "RGB").resize(size, Image.LANCZOS)
                buffer = io.BytesIO()
                if has_alpha:
                    picture.save(buffer, "PNG", optimize=True)
                    image["mimeType"] = "image/png"
                else:
                    picture.save(buffer, "JPEG", quality=quality, optimize=True)
                    image["mimeType"] = "image/jpeg"
                chunk = buffer.getvalue()
            pixels_after += picture.size[0] * picture.size[1]
        out += b"\x00" * (-len(out) % 4)          # 4-byte alignment for every view
        view["byteOffset"] = len(out)
        view["byteLength"] = len(chunk)
        out += chunk
    out += b"\x00" * (-len(out) % 4)
    gltf["buffers"][0]["byteLength"] = len(out)

    text = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    total = 12 + 8 + len(text) + 8 + len(out)
    with open(dst, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total))
        f.write(struct.pack("<I4s", len(text), b"JSON") + text)
        f.write(struct.pack("<I4s", len(out), b"BIN\x00") + out)
    return dict(images=len(image_views), mp_before=pixels_before / 1e6, mp_after=pixels_after / 1e6,
                mb_before=len(data) / 1e6, mb_after=total / 1e6)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--factor", type=int, default=2, help="divide each image side by this (default 2)")
    ap.add_argument("--quality", type=int, default=85, help="JPEG quality (default 85)")
    a = ap.parse_args()
    if a.src == a.dst:
        raise SystemExit("write to a different file; keep the full-resolution original")
    r = downscale(a.src, a.dst, a.factor, a.quality)
    print(f"{a.dst}: {r['images']} images, {r['mp_before']:.1f} -> {r['mp_after']:.1f} megapixels, "
          f"file {r['mb_before']:.1f} -> {r['mb_after']:.1f} MB")


if __name__ == "__main__":
    main()
