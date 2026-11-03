from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class CoSimCli:
    def __init__(self) -> None:
        self.repo_root = REPO_ROOT
        self.args: argparse.Namespace | None = None
        self._service: Any = None
        self._support: Any = None

    def run(self) -> int:
        self.args = self.parse_args()

        try:
            ctx = self.resolve_context()
            run_inputs = self.resolve_run_inputs(ctx)
            result = self.execute(ctx=ctx, run_inputs=run_inputs)
            self.print_result(result)
            return 0
        except KeyboardInterrupt:
            print()
            print("Cancelled by user.")
            return 130
        except Exception as exc:
            print()
            print(f"Error: {exc}")
            return 1

    def parse_args(self) -> argparse.Namespace:
        parser = argparse.ArgumentParser(
            description="Run co-simulation in an interactive, user-friendly way.",
        )
        parser.add_argument("--user-id", type=int)
        parser.add_argument("--session-id", type=int)
        parser.add_argument("--suitable-areas-root")
        parser.add_argument("--hot-root")
        parser.add_argument("--location")
        parser.add_argument("--mapset")
        parser.add_argument("--timestamp")
        parser.add_argument("--dni", type=float)
        parser.add_argument("--dhi", type=float)
        parser.add_argument("--temp-air", type=float)
        parser.add_argument("--wind-speed", type=float)
        parser.add_argument("--area-id", type=int)
        parser.add_argument("--area-ids")
        parser.add_argument("--all-areas", action="store_true")
        parser.add_argument("--result-format", default="summary_by_area")
        parser.add_argument("--power-density", type=float, default=180.0)
        parser.add_argument("--output-mode", default="dc_ac")
        parser.add_argument("--dc-ac-ratio", type=float, default=1.2)
        parser.add_argument("--eta-inv-nom", type=float, default=0.96)
        parser.add_argument("--eta-inv-ref", type=float, default=0.9637)
        parser.add_argument("--temp-model", default="sapm")
        parser.add_argument("--temp-class")
        parser.add_argument("--ray-num-cpus", type=int)
        return parser.parse_args()

    def load_service(self) -> Any:
        if self._service is None:
            from backend.app.services.solar.photovoltaic.real_sky_co_simulation import (
                RealSkyCoSimulationService,
            )

            self._service = RealSkyCoSimulationService()
        return self._service

    def load_support(self) -> Any:
        if self._support is None:
            from backend.app.services.solar.photovoltaic.real_sky_co_simulation_support import (
                RealSkyCoSimulationSupport,
            )

            self._support = RealSkyCoSimulationSupport()
        return self._support

    def prompt_text(self, label: str, *, default: str | None = None) -> str:
        suffix = f" [{default}]" if default is not None and default != "" else ""
        while True:
            value = input(f"{label}{suffix}: ").strip()
            if value:
                return value
            if default is not None:
                return default
            print("Please enter a value.")

    def prompt_int(self, label: str, *, default: int | None = None) -> int:
        while True:
            raw = self.prompt_text(label, default=str(default) if default is not None else None)
            try:
                return int(raw)
            except ValueError:
                print("Please enter a valid integer.")

    def prompt_float(self, label: str, *, default: float | None = None) -> float:
        while True:
            raw = self.prompt_text(label, default=str(default) if default is not None else None)
            try:
                return float(raw)
            except ValueError:
                print("Please enter a valid number.")

    def prompt_choice(self, label: str, choices: dict[str, str], *, default: str) -> str:
        rendered = ", ".join([f"{key}={value}" for key, value in choices.items()])
        while True:
            raw = self.prompt_text(f"{label} ({rendered})", default=default).strip().lower()
            if raw in choices:
                return raw
            print(f"Please choose one of: {', '.join(choices)}")

    @staticmethod
    def parse_timestamp(raw: str) -> datetime:
        try:
            ts = datetime.fromisoformat(raw.strip())
        except ValueError as exc:
            raise ValueError(
                "timestamp must be ISO8601 with timezone, e.g. 2026-02-12T12:00:00+00:00"
            ) from exc
        if ts.tzinfo is None:
            raise ValueError(
                "timestamp must include a timezone offset, e.g. 2026-02-12T12:00:00+00:00"
            )
        return ts

    @staticmethod
    def load_area_ids(suitable_areas_parquet_path: str) -> list[int]:
        df = pd.read_parquet(suitable_areas_parquet_path, columns=["suitable_area_id"])
        return df["suitable_area_id"].dropna().astype(int).tolist()

    @staticmethod
    def parse_area_ids(raw: str) -> list[int]:
        out: list[int] = []
        for part in raw.split(","):
            token = part.strip()
            if not token:
                continue
            out.append(int(token))
        if not out:
            raise ValueError("No suitable area ids were provided.")
        return out

    def resolve_context(self) -> dict[str, Any]:
        assert self.args is not None
        use_session = bool(self.args.user_id is not None and self.args.session_id is not None)

        if not use_session:
            mode = self.prompt_choice(
                "Choose context mode",
                {"1": "session-based (recommended)", "2": "manual paths"},
                default="1",
            )
            use_session = mode == "1"

        if use_session:
            user_id = self.args.user_id if self.args.user_id is not None else self.prompt_int("User ID")
            session_id = self.args.session_id if self.args.session_id is not None else self.prompt_int("Session ID")
            ctx = self.load_support().resolve_cosim_context_from_valkey(user_id=user_id, session_id=session_id)
            ctx["user_id"] = user_id
            ctx["session_id"] = session_id
            ctx["mode"] = "session"
            return ctx

        suitable_areas_root = self.args.suitable_areas_root or self.prompt_text(
            "Suitable areas root",
            default=str(self.repo_root / "data/actinia-data/userdata/suitable_areas"),
        )
        hot_root = self.args.hot_root or self.prompt_text(
            "Area clear-sky means root",
            default=str(self.repo_root / "data/actinia-data/userdata/area_clearsky_means"),
        )
        location = self.args.location or self.prompt_text("Location")
        mapset = self.args.mapset or self.prompt_text("Mapset", default="session_1")
        suitable_areas_path = str(Path(suitable_areas_root) / location / mapset / "suitable_areas.parquet")
        return {
            "mode": "manual",
            "location": location,
            "mapset": mapset,
            "hot_root": hot_root,
            "suitable_areas_root": suitable_areas_root,
            "suitable_areas_parquet_path": suitable_areas_path,
        }

    def resolve_run_inputs(self, ctx: dict[str, Any]) -> dict[str, Any]:
        assert self.args is not None
        available_area_ids = self.load_area_ids(ctx["suitable_areas_parquet_path"])
        if not available_area_ids:
            raise ValueError("No suitable_area_id values found in suitable_areas.parquet.")

        timestamp_raw = self.args.timestamp or self.prompt_text(
            "Timestamp (ISO8601 with timezone)",
            default="2026-02-12T12:00:00+00:00",
        )
        timestamp = self.parse_timestamp(timestamp_raw)

        dni = self.args.dni if self.args.dni is not None else self.prompt_float("DNI", default=600.0)
        dhi = self.args.dhi if self.args.dhi is not None else self.prompt_float("DHI", default=120.0)
        temp_air = self.args.temp_air if self.args.temp_air is not None else self.prompt_float(
            "Air temperature (C)", default=15.0
        )
        wind_speed = self.args.wind_speed if self.args.wind_speed is not None else self.prompt_float(
            "Wind speed", default=2.0
        )

        explicit_area_ids = self.parse_area_ids(self.args.area_ids) if self.args.area_ids else None
        if self.args.area_id is not None:
            area_mode = "single"
            selected_area_ids = [int(self.args.area_id)]
        elif self.args.all_areas:
            area_mode = "all"
            selected_area_ids = available_area_ids
        elif explicit_area_ids:
            area_mode = "multiple"
            selected_area_ids = explicit_area_ids
        else:
            area_mode_raw = self.prompt_choice(
                "Choose area mode",
                {"1": "single area", "2": "multiple specific areas", "3": "all available areas"},
                default="3",
            )
            if area_mode_raw == "1":
                selected_area_ids = [self.prompt_int("Area ID", default=available_area_ids[0])]
                area_mode = "single"
            elif area_mode_raw == "2":
                selected_area_ids = self.parse_area_ids(self.prompt_text("Area IDs (comma-separated)"))
                area_mode = "multiple"
            else:
                selected_area_ids = available_area_ids
                area_mode = "all"

        invalid = [area_id for area_id in selected_area_ids if area_id not in available_area_ids]
        if invalid:
            raise ValueError(f"Unknown suitable_area_id values: {invalid}")

        result_format = self.args.result_format or "summary_by_area"
        if area_mode == "single" and result_format in {"summary_by_area", "summary_list", "by_area"}:
            result_format = "detail_single"

        return {
            "timestamp": timestamp,
            "dni": float(dni),
            "dhi": float(dhi),
            "temp_air": float(temp_air),
            "wind_speed": float(wind_speed),
            "area_mode": area_mode,
            "selected_area_ids": selected_area_ids,
            "result_format": result_format,
            "available_area_count": len(available_area_ids),
        }

    @staticmethod
    def build_weather_by_area(
        area_ids: list[int],
        *,
        dni: float,
        dhi: float,
        temp_air: float,
        wind_speed: float,
    ) -> dict[int, dict[str, float]]:
        return {
            int(area_id): {
                "dni": float(dni),
                "dhi": float(dhi),
                "temp_air": float(temp_air),
                "wind_speed": float(wind_speed),
            }
            for area_id in area_ids
        }

    def execute(self, *, ctx: dict[str, Any], run_inputs: dict[str, Any]) -> Any:
        assert self.args is not None
        service = self.load_service()
        common_kwargs = {
            "timestamp": run_inputs["timestamp"],
            "power_density_W_per_m2": float(self.args.power_density),
            "output_mode": str(self.args.output_mode),
            "dc_ac_ratio": float(self.args.dc_ac_ratio),
            "eta_inv_nom": float(self.args.eta_inv_nom),
            "eta_inv_ref": float(self.args.eta_inv_ref),
            "temp_model": str(self.args.temp_model),
            "temp_class": self.args.temp_class,
        }

        single_step_weather_kwargs = {
            "dni_real": run_inputs["dni"],
            "dhi_real": run_inputs["dhi"],
            "temp_air": run_inputs["temp_air"],
            "wind_speed": run_inputs["wind_speed"],
        }

        if run_inputs["area_mode"] == "single":
            area_id = int(run_inputs["selected_area_ids"][0])
            if ctx["mode"] == "session":
                return service.run_step_for_session(
                    user_id=int(ctx["user_id"]),
                    session_id=int(ctx["session_id"]),
                    suitable_area_id=area_id,
                    **single_step_weather_kwargs,
                    **common_kwargs,
                )
            return service.run_step(
                suitable_areas_root=str(ctx["suitable_areas_root"]),
                hot_root=str(ctx["hot_root"]),
                location=str(ctx["location"]),
                mapset=str(ctx["mapset"]),
                suitable_area_id=area_id,
                **single_step_weather_kwargs,
                **common_kwargs,
            )

        weather_by_area = self.build_weather_by_area(
            run_inputs["selected_area_ids"],
            dni=run_inputs["dni"],
            dhi=run_inputs["dhi"],
            temp_air=run_inputs["temp_air"],
            wind_speed=run_inputs["wind_speed"],
        )
        if ctx["mode"] == "session":
            return service.run_step_parallel_for_session(
                user_id=int(ctx["user_id"]),
                session_id=int(ctx["session_id"]),
                suitable_area_ids=list(run_inputs["selected_area_ids"]),
                weather_by_area=weather_by_area,
                ray_num_cpus=self.args.ray_num_cpus,
                result_format=str(run_inputs["result_format"]),
                **common_kwargs,
            )
        return service.run_step_parallel(
            suitable_areas_root=str(ctx["suitable_areas_root"]),
            hot_root=str(ctx["hot_root"]),
            location=str(ctx["location"]),
            mapset=str(ctx["mapset"]),
            suitable_area_ids=list(run_inputs["selected_area_ids"]),
            weather_by_area=weather_by_area,
            ray_num_cpus=self.args.ray_num_cpus,
            result_format=str(run_inputs["result_format"]),
            **common_kwargs,
        )

    @staticmethod
    def json_default(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    def print_result(self, result: Any) -> None:
        print()
        print("Co-sim result")
        print("=" * 72)
        print(json.dumps(result, indent=2, ensure_ascii=False, default=self.json_default))


def main() -> int:
    return CoSimCli().run()


if __name__ == "__main__":
    raise SystemExit(main())
