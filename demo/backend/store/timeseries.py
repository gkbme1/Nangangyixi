"""Parquet time-series store (开发说明 §5.1): long table ts | tag | value | quality,
one file per batch under data/ts/. Readers convert to wide on demand."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from .db import DATA_DIR

TS_DIR = DATA_DIR / "ts"


def to_long(wide: pd.DataFrame, quality: dict[str, int] | None = None) -> pd.DataFrame:
    long = wide.reset_index().melt(id_vars="ts", var_name="tag", value_name="value")
    long["value"] = long["value"].astype("float32")
    long["tag"] = long["tag"].astype("category")
    long["quality"] = 0
    if quality:
        bad = [t for t, q in quality.items() if q]
        long.loc[long["tag"].isin(bad), "quality"] = 1
    long["quality"] = long["quality"].astype("int8")
    return long


def write_batch(batch_id: str, wide: pd.DataFrame, quality=None, ts_dir: Path | None = None) -> Path:
    d = Path(ts_dir or TS_DIR)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{batch_id}.parquet"
    to_long(wide, quality).to_parquet(path, compression="zstd", index=False)
    return path


def read_wide(batch_id: str, tags: list[str] | None = None, start: datetime | None = None,
              end: datetime | None = None, ts_dir: Path | None = None) -> pd.DataFrame:
    path = Path(ts_dir or TS_DIR) / f"{batch_id}.parquet"
    filters = []
    if tags:
        filters.append(("tag", "in", list(tags)))
    if start is not None:
        filters.append(("ts", ">=", pd.Timestamp(start)))
    if end is not None:
        filters.append(("ts", "<=", pd.Timestamp(end)))
    long = pd.read_parquet(path, filters=filters or None)
    wide = long.pivot(index="ts", columns="tag", values="value")
    wide.columns = wide.columns.astype(str)
    return wide.sort_index()
