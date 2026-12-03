"""Taille de position en lots MT5 à partir du risque en devise du compte."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class SymbolSpec:
    tick_size: float        # plus petit mouvement de prix
    tick_value: float       # gain/perte pour 1 lot quand le prix bouge d'un tick
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01


def lots_for_risk(risk_money: float, sl_dist: float, spec: SymbolSpec) -> float:
    """Nombre de lots (arrondi vers le bas) pour perdre au plus `risk_money` si le stop
    à `sl_dist` (en prix) est touché. 0 si même le lot minimum risque trop."""
    if risk_money <= 0 or sl_dist <= 0:
        return 0.0
    loss_per_lot = sl_dist / spec.tick_size * spec.tick_value
    raw = risk_money / loss_per_lot
    steps = math.floor(raw / spec.volume_step + 1e-9)
    lots = round(steps * spec.volume_step, 8)
    if lots < spec.volume_min:
        return 0.0
    return min(lots, spec.volume_max)


def risk_of(lots: float, sl_dist: float, spec: SymbolSpec) -> float:
    return lots * sl_dist / spec.tick_size * spec.tick_value
