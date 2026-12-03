"""Caractéristiques des symboles et fichier de spécification écrit à côté des données.

`scalp-download` lit la vraie spécification dans MT5 (taille du point, valeur du tick)
et l'écrit dans `<csv>.spec.json`. Le backtest la relit : pas de valeur devinée.
Les valeurs ci-dessous ne servent qu'en secours, et la commission est à vérifier
sur le premier trade démo (onglet Historique de MT5).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    point: float          # taille du point (prix)
    tick_size: float
    tick_value: float     # gain/perte pour 1 lot et 1 tick, en devise du compte
    commission_per_lot: float  # aller-retour, devise du compte (estimation)


PRESETS = {
    # Or : 1 lot = 100 onces, 2 décimales, 0,01 $ de mouvement = 1 $ par lot.
    "XAUUSD": SymbolInfo("XAUUSD", 0.01, 0.01, 1.0, 6.0),
    "EURUSD": SymbolInfo("EURUSD", 0.00001, 0.00001, 1.0, 5.0),
}


def spec_path(csv: str | Path) -> Path:
    return Path(str(csv) + ".spec.json")


def save_spec(csv: str | Path, info: SymbolInfo) -> Path:
    p = spec_path(csv)
    p.write_text(json.dumps(asdict(info), indent=2), encoding="utf-8")
    return p


def load_spec(csv: str | Path, symbol: str) -> tuple[SymbolInfo, str]:
    """Spécification du fichier si elle existe, sinon le préréglage du symbole."""
    p = spec_path(csv)
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        return SymbolInfo(**d), f"lue dans MT5 ({p.name})"
    sym = symbol.upper()
    if sym not in PRESETS:
        raise ValueError(f"Pas de spécification pour {sym} : relance scalp-download pour la récupérer dans MT5.")
    return PRESETS[sym], "préréglage (relance scalp-download pour la vraie valeur MT5)"
