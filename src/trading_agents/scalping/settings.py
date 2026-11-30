"""Configuration du scalping, lue depuis l'environnement (ou .env).

Les identifiants MT5 / PineConnector ne sont jamais écrits dans le code.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

from ..config import ConfigError


@dataclass(frozen=True)
class Mt5Credentials:
    login: int
    password: str
    server: str
    path: str | None = None   # chemin de terminal64.exe, optionnel


@dataclass(frozen=True)
class ScalpSettings:
    symbol: str = "EURUSD"
    timeframe_minutes: int = 5
    initial_balance: float = 10_000.0     # solde de départ du compte FTMO (base des limites)
    pineconnector_license: str = ""


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def load_scalp_settings() -> ScalpSettings:
    load_dotenv(override=False)
    tf = int(_env("SCALP_TIMEFRAME", "5"))
    if tf not in (5, 10):
        raise ConfigError("SCALP_TIMEFRAME doit valoir 5 ou 10 (minutes).")
    return ScalpSettings(
        symbol=_env("SCALP_SYMBOL", "EURUSD").upper(),
        timeframe_minutes=tf,
        initial_balance=float(_env("FTMO_INITIAL_BALANCE", "10000")),
        pineconnector_license=_env("PINECONNECTOR_LICENSE_ID"),
    )


def load_mt5_credentials() -> Mt5Credentials:
    load_dotenv(override=False)
    login, password, server = _env("MT5_LOGIN"), _env("MT5_PASSWORD"), _env("MT5_SERVER")
    if not login or not password or not server:
        raise ConfigError("MT5_LOGIN, MT5_PASSWORD et MT5_SERVER manquent (voir .env.example).")
    if not login.isdigit():
        raise ConfigError("MT5_LOGIN doit être le numéro de compte (chiffres uniquement).")
    return Mt5Credentials(int(login), password, server, _env("MT5_PATH") or None)
