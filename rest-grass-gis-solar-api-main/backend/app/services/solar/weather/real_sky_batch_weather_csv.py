from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from fastapi import HTTPException

import logging

CSV_DELIMITERS = [",", ";", "\t"]
CSV_HEADER_SCAN_MAX_LINES = 300


class RealSkyBatchWeatherCsvParser:
    def __init__(self, *, logger: Optional[logging.Logger] = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    @staticmethod
    def normalize_header_token(token: Any) -> str:
        return str(token).strip().lower().lstrip("\ufeff").strip("\"'")

    @staticmethod
    def display_delimiter(delimiter: str) -> str:
        return "\\t" if delimiter == "\t" else delimiter

    def read_text_lines_with_fallback(self, path: str, max_lines: Optional[int] = None) -> Tuple[List[str], str]:
        def _read_n(fh) -> List[str]:
            if max_lines is None:
                return fh.readlines()
            lines: List[str] = []
            for _ in range(max_lines):
                line = fh.readline()
                if not line:
                    break
                lines.append(line)
            return lines

        try:
            with open(path, "r", encoding="utf-8") as f:
                return _read_n(f), "utf-8"
        except UnicodeDecodeError:
            self._logger.info("weather CSV is not utf-8; using latin-1 fallback for %s", path)
            with open(path, "r", encoding="latin-1") as f:
                return _read_n(f), "latin-1"

    def detect_csv_header_row_and_delimiter(
        self,
        path: str,
        expected_cols: Dict[str, str],
    ) -> Tuple[int, str]:
        lines, _ = self.read_text_lines_with_fallback(path, max_lines=CSV_HEADER_SCAN_MAX_LINES)

        time_col_real = expected_cols.get("time_col_real")
        if not time_col_real:
            raise ValueError("missing_time_col_real")

        time_token = self.normalize_header_token(time_col_real)
        other_tokens = {
            self.normalize_header_token(expected_cols[k])
            for k in ["dni", "dhi", "temp_air", "wind_speed", "ghi"]
            if expected_cols.get(k)
        }
        other_tokens.discard(time_token)

        best: Optional[Tuple[int, int, int, str]] = None

        for idx, raw_line in enumerate(lines):
            line = raw_line.strip("\r\n")
            if not line.strip():
                continue

            for delimiter in CSV_DELIMITERS:
                tokens = [self.normalize_header_token(t) for t in line.split(delimiter)]
                token_set = {t for t in tokens if t}

                if time_token not in token_set:
                    continue

                matched_other_count = len(token_set.intersection(other_tokens))
                if matched_other_count < 2:
                    continue

                token_count = len(tokens)
                cand = (token_count, matched_other_count, -idx, delimiter)

                if best is None or cand > best:
                    best = cand

        if best is None:
            raise ValueError("csv_header_not_found")

        header_idx = -best[2]
        delimiter = best[3]
        self._logger.info(
            "Detected weather CSV header at line %s using delimiter '%s' for %s",
            header_idx + 1,
            self.display_delimiter(delimiter),
            path,
        )
        return header_idx, delimiter

    def trim_csv_non_data_rows_for_timestamp_format(
        self,
        *,
        df: pd.DataFrame,
        time_col_real: str,
        timestamp_format: Optional[str],
    ) -> pd.DataFrame:
        if df.empty or not timestamp_format or time_col_real not in df.columns:
            return df

        raw = df[time_col_real].astype(str).str.strip()
        parsed = pd.to_datetime(raw, format=timestamp_format, errors="coerce")
        valid_mask = parsed.notna()

        if bool(valid_mask.all()):
            return df

        valid_positions = [i for i, ok in enumerate(valid_mask.tolist()) if ok]
        if not valid_positions:
            bad_examples = raw[~valid_mask].head(8).tolist()
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timestamp_format",
                    "message": "Could not parse timestamps using provided timestamp_format.",
                    "field": time_col_real,
                    "timestamp_format": timestamp_format,
                    "bad_examples": bad_examples,
                },
            )

        first_valid = valid_positions[0]
        last_valid = valid_positions[-1]
        if bool((~valid_mask.iloc[first_valid : last_valid + 1]).any()):
            bad_examples = raw[~valid_mask].head(8).tolist()
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timestamp_format",
                    "message": "Could not parse timestamps using provided timestamp_format.",
                    "field": time_col_real,
                    "timestamp_format": timestamp_format,
                    "bad_examples": bad_examples,
                    "hint": "Remove malformed rows inside the weather time-series block.",
                },
            )

        cleaned = df.iloc[first_valid : last_valid + 1].copy()
        dropped_count = int(len(df) - len(cleaned))
        if dropped_count > 0:
            self._logger.info(
                "Dropped %s non-data weather CSV rows using timestamp_format '%s' on column '%s'.",
                dropped_count,
                timestamp_format,
                time_col_real,
            )
        return cleaned
