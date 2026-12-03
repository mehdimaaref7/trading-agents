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
    b.add_argument("--symbol", help="Symbole (par défaut SCALP_SYMBOL, XAUUSD)")
    b.add_argument("--commission", type=float, help="Commission par lot aller-retour (sinon estimation du symbole)")
    _add_params(b)
    s = sub.add_parser("scalp-status", help="Compte démo FTMO : solde, limites, positions (lecture seule)")
    s.add_argument("--symbol")
    r = sub.add_parser("scalp-run", help="Boucle de scalping sur le compte démo (dry-run par défaut)")
    r.add_argument("--execute", action="store_true", help="Envoyer réellement les ordres sur le compte DÉMO")
    r.add_argument("--once", action="store_true", help="Une seule itération puis sortie")
    _add_params(r)
    d = sub.add_parser("scalp-download", help="Télécharger des bougies M5 depuis MT5 vers un CSV")
    d.add_argument("--days", type=int, default=180)
    d.add_argument("--out", help="Fichier de sortie (par défaut data/scalp_<SYMBOLE>_m5.csv)")
    t = sub.add_parser("scalp-test-order", help="Test sur la DÉMO : ouvre 1 micro-lot avec stop, puis le ferme")
    t.add_argument("--side", choices=("buy", "sell"), default="buy")
    return {"scalp-test-order": _test_order, "scalp-backtest": _backtest, "scalp-status": _status, "scalp-run": _run, "scalp-download": _download}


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

    from .settings import load_scalp_settings
    from .symbols import load_spec

    symbol = (a.symbol or load_scalp_settings().symbol).upper()
    info, origin = load_spec(a.csv, symbol)
    commission = a.commission if a.commission is not None else info.commission_per_lot
    bars = resample(load_bars(a.csv, point=info.point), a.timeframe)
    p = _params(a)
    spec = SymbolSpec(tick_size=info.tick_size, tick_value=info.tick_value)
    slippage = max(2 * info.point, 0.5 * float(bars["spread"].median()))
    costs = Costs(commission_per_lot=commission, slippage=slippage)
    parts = [("Période complète", bars)]
    if a.split:
        parts += [("Apprentissage (avant " + a.split + ")", bars[bars.index < a.split]),
                  ("Hors échantillon (depuis " + a.split + ")", bars[bars.index >= a.split])]
    out = [f"# Backtest scalping ATR {info.symbol} M{a.timeframe}",
           "",
           f"Données : {a.csv}, {bars.index[0]} -> {bars.index[-1]} ({len(bars)} bougies, heure serveur)",
           f"Paramètres : {p}",
           f"Spécification : point {info.point:g}, valeur du tick {info.tick_value:g} par lot ({origin})",
           f"Coûts : commission {commission:g} par lot aller-retour, spread du fichier, glissement {slippage:g}",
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
    from .settings import load_scalp_settings
    st = load_scalp_settings()
    br = _broker()
    try:
        from .symbols import PRESETS, SymbolInfo, save_spec
        df = br.history(st.symbol, 5, a.days)
        a.out = a.out or f"data/scalp_{st.symbol}_m5.csv"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(a.out, index=False)
        si = br.mt5.symbol_info(st.symbol)
        preset = PRESETS.get(st.symbol)
        save_spec(a.out, SymbolInfo(st.symbol, si.point, si.trade_tick_size, si.trade_tick_value,
                                    preset.commission_per_lot if preset else 5.0))
        first, last = df["time"].iloc[0], df["time"].iloc[-1]
        print(f"{len(df)} bougies M5 {st.symbol} ({first} -> {last}, heure serveur) écrites dans {a.out}")
        if (last - first).days < a.days * 0.9:
            print("Historique plus court que demandé : dans MT5, Outils > Options > Graphiques, "
                  "mets « Nb max de barres dans le graphique » sur Unlimited, redémarre MT5 et relance.")
    finally:
        br.shutdown()
    return 0


def _test_order(a) -> int:
    """Vérifie toute la chaîne d'ordre (Algo Trading, remplissage, stop) avec le plus petit lot."""
    import time as _time

    from .settings import load_scalp_settings
    st = load_scalp_settings()
    br = _broker()  # refuse un compte réel
    try:
        sym = st.symbol
        mt5 = br.mt5
        info = mt5.terminal_info()
        if info is not None and not getattr(info, "trade_allowed", True):
            print("Algo Trading est DÉSACTIVÉ dans MT5 : clique sur le bouton « Algo Trading » (il doit être vert).")
            return 1
        spec = br.spec(sym)
        tick = br.tick(sym)
        price = tick.ask if a.side == "buy" else tick.bid
        dist = max(50 * br.point(sym), 3 * (tick.ask - tick.bid))
        sgn = 1 if a.side == "buy" else -1
        sl, tp = price - sgn * dist, price + sgn * dist
        print(f"Ordre test {a.side} {spec.volume_min} lot {sym} à ~{price}, stop {sl:.2f}, objectif {tp:.2f}")
        res = br.market_order(sym, a.side, spec.volume_min, sl, tp, comment="scalp-test")
        print(f"OK : ordre accepté (ticket {getattr(res, 'order', '?')}, prix {getattr(res, 'price', '?')})")
        _time.sleep(3)
        n = br.close_all("scalp-test-close")
        print(f"Position fermée : {n}. Regarde l'onglet Historique de MT5 (commentaire scalp-test).")
        return 0 if n == 1 else 1
    except RuntimeError as e:
        print(f"ÉCHEC : {e}")
        print("Code 10027 = Algo Trading désactivé dans le terminal ; 10018 = marché fermé.")
        return 1
    finally:
        br.shutdown()
