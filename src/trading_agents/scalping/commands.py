"""Commandes CLI du scalping (branchées dans `trading_agents.cli`)."""
from __future__ import annotations

import argparse
from pathlib import Path

from .strategy import ScalpParams


def add_parsers(sub) -> dict:
    b = sub.add_parser("scalp-backtest", help="Backtest du scalping ATR sur un CSV exporté de MT5 (coûts compris)")
    b.add_argument("csv", help="Fichier de bougies M5 exporté de MT5 (ou écrit par scalp-download)")
    b.add_argument("--timeframe", type=int, choices=(5, 10), default=5)
    b.add_argument("--split", help="Date de début du hors-échantillon, ex. 2026-06-01")
    b.add_argument("--balance", type=float, default=10_000)
    b.add_argument("--commission", type=float, default=5.0, help="Commission par lot aller-retour")
    b.add_argument("--point", type=float, default=0.00001, help="Taille du point MT5 (0.00001 pour EURUSD)")
    b.add_argument("--tick-value", type=float, default=1.0, help="Valeur d'un tick pour 1 lot (EURUSD : 1 $)")
    _add_params(b)
    s = sub.add_parser("scalp-status", help="Compte démo FTMO : solde, limites, positions (lecture seule)")
    s.add_argument("--symbol")
    r = sub.add_parser("scalp-run", help="Boucle de scalping sur le compte démo (dry-run par défaut)")
    r.add_argument("--execute", action="store_true", help="Envoyer réellement les ordres sur le compte DÉMO")
    r.add_argument("--once", action="store_true", help="Une seule itération puis sortie")
    _add_params(r)
    d = sub.add_parser("scalp-download", help="Télécharger des bougies M5 depuis MT5 vers un CSV")
    d.add_argument("--days", type=int, default=180)
    d.add_argument("--out", default="data/scalp_m5.csv")
    return {"scalp-backtest": _backtest, "scalp-status": _status, "scalp-run": _run, "scalp-download": _download}


def _add_params(p: argparse.ArgumentParser) -> None:
    d = ScalpParams()
    p.add_argument("--sl-atr", type=float, default=d.sl_atr)
    p.add_argument("--tp-atr", type=float, default=d.tp_atr)
    p.add_argument("--breakout", type=int, default=d.breakout)
    p.add_argument("--session", default=f"{d.session_start}-{d.session_end}", help="Heures serveur, ex. 09:00-17:30")
    p.add_argument("--flat-at", default=d.flat_at)


def _params(a) -> ScalpParams:
    start, end = a.session.split("-")
    return ScalpParams(breakout=a.breakout, sl_atr=a.sl_atr, tp_atr=a.tp_atr,
                       session_start=start, session_end=end, flat_at=a.flat_at)


def _backtest(a) -> int:
    from .backtest import Costs, report, run_backtest
    from .data import load_bars, resample
    from .sizing import SymbolSpec

    bars = resample(load_bars(a.csv, point=a.point), a.timeframe)
    p = _params(a)
    spec = SymbolSpec(tick_size=a.point, tick_value=a.tick_value)
    costs = Costs(commission_per_lot=a.commission, slippage=2 * a.point)
    parts = [("Période complète", bars)]
    if a.split:
        parts += [("Apprentissage (avant " + a.split + ")", bars[bars.index < a.split]),
                  ("Hors échantillon (depuis " + a.split + ")", bars[bars.index >= a.split])]
    out = [f"# Backtest scalping ATR M{a.timeframe}",
           "",
           f"Données : {a.csv}, {bars.index[0]} -> {bars.index[-1]} ({len(bars)} bougies, heure serveur)",
           f"Paramètres : {p}",
           f"Coûts : commission {a.commission} par lot aller-retour, spread du fichier, glissement 0,2 pip",
           ""]
    for name, part in parts:
        if len(part) < 200:
            out.append(f"### {name}\n\nPas assez de données.\n")
            continue
        out.append(report(name, run_backtest(part, p, spec, costs, a.balance)))
    out.append("Lecture : un R moyen net négatif ou un profit factor sous 1,1 hors échantillon = pas d'avantage, on ne passe pas à la suite.")
    text = "\n".join(out)
    Path("reports").mkdir(exist_ok=True)
    Path("reports/scalp_backtest.md").write_text(text, encoding="utf-8")
    print(text)
    print("\nRapport écrit dans reports/scalp_backtest.md")
    return 0


def _broker():
    from .mt5_broker import Mt5Broker
    from .settings import load_mt5_credentials
    return Mt5Broker(load_mt5_credentials())


def _status(a) -> int:
    from .guard import FtmoGuard
    from .settings import load_scalp_settings
    st = load_scalp_settings()
    sym = (a.symbol or st.symbol).upper()
    br = _broker()
    try:
        s = br.account_state(sym, st.initial_balance)
        g = FtmoGuard()
        print(f"Compte {'DÉMO' if s.is_demo else 'RÉEL (!)'}  |  equity {s.equity:,.2f}  |  solde début de journée {s.day_start_balance:,.2f}")
        print(f"Plancher journalier (notre stop 3 %) : {g.daily_floor(s):,.2f}  |  plancher total (6 %) : {g.total_floor(s):,.2f}")
        print(f"Positions ouvertes : {s.open_positions}  |  risque ouvert : {s.open_risk:,.2f}  |  trades aujourd'hui : {s.trades_today}")
        print(f"Budget de risque par trade : {g.risk_budget(s):,.2f}")
        ks = g.kill_switch(s)
        print("Coupe-circuit : " + ("; ".join(ks) if ks else "aucun"))
    finally:
        br.shutdown()
    return 0


def _run(a) -> int:
    from .runner import run_loop, step
    from .settings import load_scalp_settings
    st = load_scalp_settings()
    br = _broker()
    try:
        if a.once:
            ev = step(br, st, _params(a), execute=a.execute)
            print(ev["action"], "-", "; ".join(ev.get("reasons", [])))
        else:
            run_loop(br, st, _params(a), execute=a.execute)
    except KeyboardInterrupt:
        print("Arrêt demandé.")
    finally:
        br.shutdown()
    return 0


def _download(a) -> int:
    from datetime import datetime, timedelta

    import pandas as pd

    from .settings import load_scalp_settings
    st = load_scalp_settings()
    br = _broker()
    try:
        mt5 = br.mt5
        end = datetime.now()
        rates = mt5.copy_rates_range(st.symbol, mt5.TIMEFRAME_M5, end - timedelta(days=a.days), end)
        if rates is None or len(rates) == 0:
            print(f"Aucune bougie reçue : {mt5.last_error()}")
            return 1
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(a.out, index=False)
        print(f"{len(df)} bougies M5 {st.symbol} écrites dans {a.out}")
    finally:
        br.shutdown()
    return 0
