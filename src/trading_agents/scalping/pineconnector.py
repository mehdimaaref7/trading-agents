"""Format des commandes PineConnector (alerte TradingView -> EA PineConnector dans MT5).

Syntaxe : `LicenseID,action,symbole,param=valeur,...`
Ex. : `123456789,buy,EURUSD,risk=0.25,sl=0.0015,tp=0.0020`
Ici `sl` / `tp` sont des distances en prix (option « prix » de l'EA à régler en
conséquence) et `risk` est un pourcentage du solde si l'EA est réglé en
« risk % of balance ». Vérifie ces deux réglages dans l'EA avant le premier test.
"""
from __future__ import annotations

ACTIONS = {"buy", "sell", "closelong", "closeshort", "closeall", "cancellong", "cancelshort"}


def command(license_id: str, action: str, symbol: str, *, risk_pct: float | None = None,
            sl: float | None = None, tp: float | None = None, comment: str | None = None) -> str:
    if not license_id or not license_id.strip():
        raise ValueError("PINECONNECTOR_LICENSE_ID manquant")
    if "," in license_id:
        raise ValueError("Identifiant de licence invalide")
    action = action.lower()
    if action not in ACTIONS:
        raise ValueError(f"Action inconnue : {action}")
    if action in ("buy", "sell"):
        if sl is None or sl <= 0:
            raise ValueError("Un ordre d'entrée doit avoir un stop (sl > 0)")
        if risk_pct is None or not 0 < risk_pct <= 1:
            raise ValueError("risk doit être entre 0 et 1 (en %)")
    parts = [license_id.strip(), action, symbol.upper()]
    if risk_pct is not None:
        parts.append(f"risk={risk_pct:g}")
    if sl is not None:
        parts.append(f"sl={sl:.5f}")
    if tp is not None:
        parts.append(f"tp={tp:.5f}")
    if comment:
        parts.append(f'comment="{comment.replace(",", " ")}"')
    return ",".join(parts)
