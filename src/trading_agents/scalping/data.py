"""Chargement des bougies exportées de MetaTrader 5.

Deux formats acceptés :
- l'export du terminal MT5 (Centre d'historique > Exporter les barres), séparé par
  tabulations, colonnes <DATE> <TIME> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL> <SPREAD> ;
- le CSV écrit par `trading-agents scalp-download` (colonnes time,open,high,low,close,spread,...).

Dans les deux cas `spread` est en points MT5 ; on le convertit en prix avec `point`.
Les heures sont celles du serveur du courtier (FTMO : UTC+2 l'hiver, UTC+3 l'été).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def load_bars(path: str | Path, point: float = 0.00001, default_spread_points: float = 10) -> pd.DataFrame:
    path = Path(path)
    head = path.read_text(encoding="utf-8-sig", errors="replace")[:200]
    if "<DATE>" in head.upper():
        raw = pd.read_csv(path, sep="\t", encoding="utf-8-sig")
        raw.columns = [c.strip("<>").lower() for c in raw.columns]
        idx = pd.to_datetime(raw["date"] + " " + raw["time"], format="%Y.%m.%d %H:%M:%S")
    else:
        raw = pd.read_csv(path)
        raw.columns = [c.lower() for c in raw.columns]
        idx = pd.to_datetime(raw["time"])
    df = pd.DataFrame({c: raw[c].astype(float).to_numpy() for c in ("open", "high", "low", "close")},
                      index=pd.DatetimeIndex(idx, name="time"))
    spread_pts = raw["spread"].astype(float).to_numpy() if "spread" in raw else default_spread_points
    df["spread"] = pd.Series(spread_pts, index=df.index).replace(0, default_spread_points) * point
    df = df[~df.index.duplicated()].sort_index()
    if (df["high"] < df["low"]).any():
        raise ValueError("Fichier incohérent : high < low sur certaines bougies")
    return df


def resample(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Passe de M5 à M10, par exemple. Les bougies incomplètes en fin de série sont gardées."""
    if minutes == 5:
        return df
    rule = f"{minutes}min"
    out = df.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "spread": "max"})
    return out.dropna(subset=["open"])
