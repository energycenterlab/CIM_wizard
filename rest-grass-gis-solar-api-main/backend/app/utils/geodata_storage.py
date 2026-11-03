from __future__ import annotations

import os
from typing import Any, Dict, List
import zipfile

from fastapi import HTTPException, UploadFile

from backend.app.utils.geodata import _safe_filename_base


class GeodataStorageService:
    def save_upload_under_storage_vector(
        self,
        file: UploadFile,
        storage_root: str,
        username: str,
        session_id: str,
    ) -> Dict[str, Any]:
        """
        Save the uploaded file to the designated storage location, creating a unique filename.
        """
        os.makedirs(storage_root, exist_ok=True)

        original_name = file.filename or "upload.bin"
        original_name = os.path.basename(original_name)
        name_base, ext = os.path.splitext(original_name)
        safe_base = _safe_filename_base(name_base)
        ext = ext or ".bin"

        target_dir = os.path.join(storage_root, username, session_id)
        os.makedirs(target_dir, exist_ok=True)

        candidate = f"{safe_base}{ext}"
        i = 1
        while os.path.exists(os.path.join(target_dir, candidate)):
            candidate = f"{safe_base}_{i}{ext}"
            i += 1

        target_path = os.path.join(target_dir, candidate)

        with open(target_path, "wb") as f:
            content = file.file.read()
            f.write(content if isinstance(content, (bytes, bytearray)) else content.read())

        is_zip = ext.lower() == ".zip"
        return {
            "host_path": target_path,
            "target_dir": target_dir,
            "saved_name": candidate,
            "is_zip": is_zip,
        }

    def save_upload_under_storage_raster(
        self,
        file: UploadFile,
        storage_root: str,
        username: str,
        session_id: str,
    ) -> Dict[str, Any]:
        os.makedirs(storage_root, exist_ok=True)

        original_name = file.filename or "upload.bin"
        original_name = os.path.basename(original_name)
        name_base, ext = os.path.splitext(original_name)
        safe_base = _safe_filename_base(name_base)
        ext = ext or ".bin"

        target_dir = os.path.join(storage_root, username, session_id)
        os.makedirs(target_dir, exist_ok=True)

        candidate = f"{safe_base}{ext}"
        i = 1
        while os.path.exists(os.path.join(target_dir, candidate)):
            candidate = f"{safe_base}_{i}{ext}"
            i += 1

        target_path = os.path.join(target_dir, candidate)

        with open(target_path, "wb") as f:
            content = file.file.read()
            f.write(content if isinstance(content, (bytes, bytearray)) else content.read())

        return {"host_path": target_path, "target_dir": target_dir, "saved_name": candidate}

    def unzip_shapefile_zip(self, zip_path: str) -> str:
        """
        Unzip a Shapefile package and validate presence of .shp, .shx, .dbf, and .prj/.qpj.
        Extracts into a dedicated subfolder and returns the first .shp inside it.
        """
        if not zipfile.is_zipfile(zip_path):
            raise HTTPException(status_code=422, detail={"error": "invalid_package", "message": "Not a ZIP archive."})

        base_dir = os.path.dirname(zip_path)
        zip_base = os.path.splitext(os.path.basename(zip_path))[0]
        extract_dir = os.path.join(base_dir, f"unz_{_safe_filename_base(zip_base)}")

        i = 1
        cand = extract_dir
        while os.path.exists(cand):
            cand = f"{extract_dir}_{i}"
            i += 1
        extract_dir = cand
        os.makedirs(extract_dir, exist_ok=True)

        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        shp_candidates: List[str] = []
        for root, _, files in os.walk(extract_dir):
            for fn in files:
                if fn.lower().endswith(".shp"):
                    shp_candidates.append(os.path.join(root, fn))

        if not shp_candidates:
            raise HTTPException(status_code=422, detail={"error": "invalid_package", "message": "No .shp found in ZIP."})

        shp_path = shp_candidates[0]
        base, _ = os.path.splitext(shp_path)
        sidecars = [base + ".shx", base + ".dbf"]
        prj = base + ".prj"
        qpj = base + ".qpj"
        if os.path.exists(prj):
            sidecars.append(prj)
        elif os.path.exists(qpj):
            sidecars.append(qpj)
        else:
            raise HTTPException(status_code=422, detail={"error": "invalid_package", "message": "Missing .prj/.qpj; Shapefile lacks CRS info."})

        for cand_path in sidecars:
            if not os.path.exists(cand_path):
                raise HTTPException(status_code=422, detail={"error": "invalid_package", "message": f"Missing required Shapefile component: {os.path.basename(cand_path)}"})

        return shp_path
