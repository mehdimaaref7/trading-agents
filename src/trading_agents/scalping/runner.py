"""Boucle de scalping en démo : une étape par bougie clôturée.

Par défaut tout est simulé (dry-run) : le signal, la taille et la décision des
garde-fous sont journalisés, aucun ordre n'est envoyé. `--execute` envoie les
ordres sur le compte DÉMO.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .guard import FtmoGuard
from .pineconnector import command as pc_command
from .settings import ScalpSettings
from .sizing import lots_for_risk, risk_of
from .strategy import ScalpParams, _hm, last_signal

JOURNAL_DIR = Path("journal/scalp")
STATE_FILE = Path("state/scalp.json")


def _journal(event: dict, journal_dir: Path) -> None:
    journal_dir.mkdir(parents=True, exist_ok=True)
    day = str(event.get("server_time", datetime.now().isoformat()))[:10]
    with open(journal_dir / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event, default=str, ensure_ascii=False) + "\n")


def _last_processed(state_file: Path) -> str | None:
    try:
        return json.loads(state_file.read_text(encoding="utf-8")).get("last_bar")
    except (OSError, ValueError):
        return None


def _save_processed(state_file: Path, bar_time: str) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"last_bar": bar_time}), encoding="utf-8")


def step(broker, settings: ScalpSettings, params: ScalpParams = ScalpParams(),
         guard: FtmoGuard | None = None, execute: bool = False,
         journal_dir: Path = JOURNAL_DIR, state_file: Path = STATE_FILE) -> dict:
    """Une itération. Retourne l'événement journalisé."""
    guard = guard or FtmoGuard()
    sym = settings.symbol
    now = broker.server_now(sym)
    state = broker.account_state(sym, settings.initial_balance)
    ev: dict = {"server_time": now.isoformat(), "symbol": sym, "execute": execute,
                "account": asdict(state)}

    ks = guard.kill_switch(state)
    if ks:
        ev["action"] = "coupe-circuit"
        ev["reasons"] = ks
        if execute and state.is_demo:
            ev["closed"] = broker.close_all("scalp-kill")
        _journal(ev, journal_dir)
        return ev

    if now.hour * 60 + now.minute >= _hm(params.flat_at):
        ev["action"] = "fermeture de fin de session"
        if execute:
            ev["closed"] = broker.close_all()
        _journal(ev, journal_dir)
        return ev

    bars = broker.bars(sym, settings.timeframe_minutes)
    bar_time = str(bars.index[-1])
    if _last_processed(state_file) == bar_time:
        ev["action"] = "bougie déjà traitée"
        return ev  # pas de journal : rien de nouveau
    sig = last_signal(bars, params)
    _save_processed(state_file, bar_time)
    ev["bar"] = bar_time
    if sig is None:
        ev["action"] = "aucun signal"
        _journal(ev, journal_dir)
        return ev

    spec = broker.spec(sym)
    lots = lots_for_risk(guard.risk_budget(state), sig["sl_dist"], spec)
    risk = risk_of(lots, sig["sl_dist"], spec)
    decision = guard.check_new_trade(state, risk)
    if lots <= 0:
        decision.allowed = False
        decision.reasons.append("Stop trop large pour le lot minimum avec ce budget de risque")
    ev.update({"signal": sig, "lots": lots, "risk": risk, "allowed": bool(decision),
               "reasons": decision.reasons})
    if settings.pineconnector_license:
        ev["pineconnector"] = pc_command(
            settings.pineconnector_license, sig["side"], sym,
            risk_pct=guard.limits.risk_per_trade_pct * 100, sl=sig["sl_dist"], tp=sig["tp_dist"])
    if not decision:
        ev["action"] = "refusé par les garde-fous"
    elif not execute:
        ev["action"] = "dry-run : ordre non envoyé"
    else:
        tick = broker.tick(sym)
        price = tick.ask if sig["side"] == "buy" else tick.bid
        sgn = 1 if sig["side"] == "buy" else -1
        sl, tp = price - sgn * sig["sl_dist"], price + sgn * sig["tp_dist"]
        try:
            res = broker.market_order(sym, sig["side"], lots, sl, tp)
            ev["action"] = "ordre envoyé"
            ev["order"] = {"price": price, "sl": sl, "tp": tp, "ticket": getattr(res, "order", None)}
        except (RuntimeError, ValueError) as e:
            ev["action"] = "ordre refusé par MT5"
            ev["error"] = str(e)
    _journal(ev, journal_dir)
    return ev


def session_over(now: datetime, params: ScalpParams) -> bool:
    """Vrai une fois l'heure de fermeture passée (heure serveur) : la boucle du jour s'arrête."""
    return now.hour * 60 + now.minute >= _hm(params.flat_at)


def run_loop(broker, settings: ScalpSettings, params: ScalpParams = ScalpParams(),
             execute: bool = False, poll_seconds: int = 10,
             stop_at_session_end: bool = True) -> None:  # pragma: no cover - boucle temps réel
    """Appelle `step` peu après chaque clôture de bougie, jusqu'à la fin de session
    (ou Ctrl+C). Une erreur passagère de MT5 est journalisée et on réessaie."""
    tf = settings.timeframe_minutes * 60
    print(f"Scalping {settings.symbol} M{settings.timeframe_minutes} - "
          f"{'EXÉCUTION (démo)' if execute else 'dry-run'} - Ctrl+C pour arrêter", flush=True)
    errors = 0
    while True:
        try:
            ev = step(broker, settings, params, execute=execute)
            errors = 0
            if ev["action"] != "bougie déjà traitée":
                print(f"[{ev['server_time']}] {ev['action']}" +
                      (f" : {'; '.join(ev['reasons'])}" if ev.get("reasons") else ""), flush=True)
            if stop_at_session_end and session_over(broker.server_now(settings.symbol), params):
                print("Fin de session : arrêt de la boucle jusqu'à demain.", flush=True)
                return
        except Exception as e:  # MT5 déconnecté, cotation absente...
            errors += 1
            print(f"Erreur ({errors}) : {e}", flush=True)
            if errors >= 10:
                raise
        now = time.time()
        wait = tf - (now % tf) + 3  # 3 s après la clôture
        time.sleep(min(wait, poll_seconds * 30))
