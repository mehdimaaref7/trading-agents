"""Stratégie de scalping ATR (v1, volontairement simple et mesurable).

- Tendance : clôture au-dessus (long) ou en dessous (short) de l'EMA lente.
- Déclencheur : la clôture casse le plus haut (long) ou le plus bas (short)
  des `breakout` bougies précédentes.
- Volatilité : ATR au-dessus de sa moyenne `atr_ma` (on ne scalpe pas un marché mort).
- Session : seulement entre `session_start` et `session_end` (heure serveur MT5).
- Sorties : stop = `sl_atr` x ATR, objectif = `tp_atr` x ATR, fermeture forcée à `flat_at`.

Le signal d'une bougie n'utilise que des données connues à sa clôture.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .indicators import atr, ema


@dataclass(frozen=True)
class ScalpParams:
    ema_len: int = 50
    atr_len: int = 14
    atr_ma: int = 50
    breakout: int = 6
    sl_atr: float = 1.5
    tp_atr: float = 2.0
    session_start: str = "09:00"   # heure serveur FTMO (UTC+2 l'hiver) = ouverture de Londres
    session_end: str = "17:30"     # plus de nouvelle entrée après
    flat_at: str = "18:00"         # tout est fermé à cette heure
    max_spread_atr: float = 0.15   # spread max = 15 % de l'ATR

    def __post_init__(self):
        if self.sl_atr <= 0 or self.tp_atr <= 0:
            raise ValueError("sl_atr et tp_atr doivent être positifs")
        if not (_hm(self.session_start) < _hm(self.session_end) <= _hm(self.flat_at)):
            raise ValueError("Il faut session_start < session_end <= flat_at")


def _hm(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def minute_of_day(index: pd.DatetimeIndex) -> np.ndarray:
    return (index.hour * 60 + index.minute).to_numpy()


def compute_signals(bars: pd.DataFrame, p: ScalpParams = ScalpParams()) -> pd.DataFrame:
    """Ajoute les colonnes `atr`, `signal` (+1 long, -1 short, 0 rien), `sl_dist`, `tp_dist`.

    `bars` : index temporel (heure d'ouverture de la bougie), colonnes open/high/low/close,
    et facultativement `spread` (en prix). Le signal est valable à la clôture de la bougie.
    """
    df = bars.copy()
    df["ema"] = ema(df["close"], p.ema_len)
    df["atr"] = atr(df, p.atr_len)
    atr_avg = df["atr"].rolling(p.atr_ma, min_periods=p.atr_ma).mean()
    hh = df["high"].shift(1).rolling(p.breakout, min_periods=p.breakout).max()
    ll = df["low"].shift(1).rolling(p.breakout, min_periods=p.breakout).min()

    mod = minute_of_day(df.index)
    in_session = (mod >= _hm(p.session_start)) & (mod < _hm(p.session_end))
    lively = df["atr"] > atr_avg
    spread = df["spread"] if "spread" in df else pd.Series(0.0, index=df.index)
    cheap = spread <= p.max_spread_atr * df["atr"]

    long_ = (df["close"] > df["ema"]) & (df["close"] > hh)
    short = (df["close"] < df["ema"]) & (df["close"] < ll)
    ok = in_session & lively & cheap & df["atr"].notna()
    df["signal"] = np.where(ok & long_, 1, np.where(ok & short, -1, 0))
    df["sl_dist"] = p.sl_atr * df["atr"]
    df["tp_dist"] = p.tp_atr * df["atr"]
    return df


def last_signal(bars: pd.DataFrame, p: ScalpParams = ScalpParams()) -> dict | None:
    """Signal de la dernière bougie CLÔTURÉE de `bars`, ou None."""
    df = compute_signals(bars, p)
    row = df.iloc[-1]
    if row["signal"] == 0:
        return None
    return {"time": df.index[-1], "side": "buy" if row["signal"] > 0 else "sell",
            "close": float(row["close"]), "atr": float(row["atr"]),
            "sl_dist": float(row["sl_dist"]), "tp_dist": float(row["tp_dist"])}
