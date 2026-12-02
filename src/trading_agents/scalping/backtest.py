"""Backtest bougie par bougie du scalping ATR, coûts compris.

Règles d'exécution (prudentes) :
- signal à la clôture de la bougie i, entrée à l'ouverture de i+1 ;
- les bougies MT5 sont en prix BID : un achat paie l'ASK (bid + spread), un short se
  rachète à l'ASK. Le spread est donc payé une fois par trade, comme en réel ;
- glissement supplémentaire `slippage` (en prix) à l'entrée et sur les stops ;
- si le stop et l'objectif sont touchés dans la même bougie, on compte le STOP ;
- commission par lot aller-retour (`commission_per_lot`, en devise du compte) ;
- tout est fermé à `flat_at`, et les garde-fous FTMO s'appliquent comme en démo.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .guard import AccountState, FtmoGuard
from .sizing import SymbolSpec, lots_for_risk, risk_of
from .strategy import ScalpParams, _hm, compute_signals, minute_of_day


@dataclass(frozen=True)
class Costs:
    commission_per_lot: float = 5.0   # FTMO forex : environ 2,5 $ par lot et par côté
    slippage: float = 0.00002         # 0,2 pip


@dataclass
class Trade:
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    side: int
    lots: float
    entry: float
    exit: float
    reason: str
    pnl: float          # net, commission comprise
    commission: float
    spread_cost: float
    risk: float

    @property
    def r_multiple(self) -> float:
        return self.pnl / self.risk if self.risk else 0.0


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity: pd.Series
    initial: float
    stopped_reason: str | None = None
    daily_stops: int = 0
    extra: dict = field(default_factory=dict)

    def stats(self) -> dict:
        t = self.trades
        n = len(t)
        wins = [x.pnl for x in t if x.pnl > 0]
        losses = [x.pnl for x in t if x.pnl <= 0]
        gross_profit, gross_loss = sum(wins), -sum(losses)
        eq = self.equity
        dd = ((eq - eq.cummax()) / eq.cummax()).min() if len(eq) else 0.0
        costs = sum(x.commission + x.spread_cost for x in t)
        gross_before_costs = sum(x.pnl for x in t) + costs
        return {
            "trades": n,
            "win_rate": len(wins) / n if n else 0.0,
            "avg_r": sum(x.r_multiple for x in t) / n if n else 0.0,
            "profit_factor": gross_profit / gross_loss if gross_loss else float("inf") if gross_profit else 0.0,
            "net_pnl": sum(x.pnl for x in t),
            "return_pct": (eq.iloc[-1] / self.initial - 1) if len(eq) else 0.0,
            "max_drawdown_pct": float(dd),
            "costs": costs,
            "pnl_before_costs": gross_before_costs,
            "daily_stops": self.daily_stops,
            "stopped_reason": self.stopped_reason,
        }


def run_backtest(bars: pd.DataFrame, params: ScalpParams = ScalpParams(),
                 spec: SymbolSpec = SymbolSpec(tick_size=0.00001, tick_value=1.0),
                 costs: Costs = Costs(), initial_balance: float = 10_000.0,
                 guard: FtmoGuard | None = None) -> BacktestResult:
    guard = guard or FtmoGuard()
    df = compute_signals(bars, params)
    mod = minute_of_day(df.index)
    flat_at = _hm(params.flat_at)
    days = df.index.normalize()

    o, h, lo, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    spread = df["spread"].to_numpy() if "spread" in df else [0.0] * len(df)
    sig, sl_d, tp_d = df["signal"].to_numpy(), df["sl_dist"].to_numpy(), df["tp_dist"].to_numpy()

    balance = initial_balance
    day_start_balance, cur_day = balance, None
    trades_today, day_stopped = 0, False
    daily_stops = 0
    pos = None  # dict
    trades: list[Trade] = []
    eq_times, eq_vals = [], []
    stopped_reason = None
    floor_blocked = None  # date à partir de laquelle le plancher total empêche tout nouveau trade

    def close(i, price, reason, t):
        nonlocal balance, pos
        side, lots = pos["side"], pos["lots"]
        move = (price - pos["entry"]) * side
        gross = lots * move / spec.tick_size * spec.tick_value
        comm = costs.commission_per_lot * lots
        pnl = gross - comm
        balance += pnl
        trades.append(Trade(pos["time"], t, side, lots, pos["entry"], price, reason, pnl, comm,
                            pos["spread_cost"], pos["risk"]))
        pos = None

    for i in range(1, len(df)):
        t = df.index[i]
        if days[i] != cur_day:
            if pos is not None:  # sécurité : jamais de position la nuit
                close(i, o[i] + (spread[i] if pos["side"] < 0 else 0.0), "fin de journée", t)
            cur_day, day_start_balance, trades_today, day_stopped = days[i], balance, 0, False

        # 1) gestion de la position ouverte sur la bougie i
        if pos is not None:
            ask_adj = spread[i] if pos["side"] < 0 else 0.0  # un short se rachète à l'ask
            if mod[i] >= flat_at:
                close(i, o[i] + ask_adj, "heure de fermeture", t)
            elif pos["side"] > 0:
                if lo[i] <= pos["sl"]:
                    close(i, min(o[i], pos["sl"]) - costs.slippage, "stop", t)
                elif h[i] >= pos["tp"]:
                    close(i, pos["tp"], "objectif", t)
            else:
                if h[i] + ask_adj >= pos["sl"]:
                    close(i, max(o[i] + ask_adj, pos["sl"]) + costs.slippage, "stop", t)
                elif lo[i] + ask_adj <= pos["tp"]:
                    close(i, pos["tp"], "objectif", t)

        # 2) garde-fous sur le solde réalisé
        state = AccountState(True, initial_balance, day_start_balance, balance,
                             int(pos is not None), pos["risk"] if pos else 0.0, trades_today)
        ks = guard.kill_switch(state)
        if ks:
            if pos is not None:
                close(i, c[i], "coupe-circuit", t)
            if balance <= guard.total_floor(state):
                stopped_reason = ks[-1]
                eq_times.append(t); eq_vals.append(balance)
                break
            if not day_stopped:
                day_stopped, daily_stops = True, daily_stops + 1

        # 3) entrée sur le signal de la bougie i-1, à l'ouverture de i
        if pos is None and not day_stopped and sig[i - 1] != 0 and mod[i] < flat_at and days[i - 1] == days[i]:
            side = int(sig[i - 1])
            entry = o[i] + (spread[i] if side > 0 else 0.0) + side * costs.slippage
            sl = entry - side * sl_d[i - 1]
            tp = entry + side * tp_d[i - 1]
            lots = lots_for_risk(guard.risk_budget(state), sl_d[i - 1], spec)
            risk = risk_of(lots, sl_d[i - 1], spec)
            ok = lots > 0 and guard.check_new_trade(state, risk)
            if lots > 0 and not ok and floor_blocked is None and \
                    state.equity - risk < guard.total_floor(state):
                floor_blocked = t
            if ok:
                pos = {"side": side, "lots": lots, "entry": entry, "sl": sl, "tp": tp, "time": t, "risk": risk,
                       "spread_cost": lots * spread[i] / spec.tick_size * spec.tick_value}
                trades_today += 1
                # stop/objectif touchés dès la bougie d'entrée
                ask_adj = spread[i] if side < 0 else 0.0
                if side > 0 and lo[i] <= sl:
                    close(i, sl - costs.slippage, "stop", t)
                elif side < 0 and h[i] + ask_adj >= sl:
                    close(i, sl + costs.slippage, "stop", t)
        eq_times.append(t)
        eq_vals.append(balance)

    if pos is not None:
        close(len(df) - 1, c[-1], "fin des données", df.index[-1])
        eq_vals[-1] = balance
    if stopped_reason is None and floor_blocked is not None:
        stopped_reason = f"plus aucun trade possible depuis {floor_blocked:%Y-%m-%d} (trop près du plancher de perte totale)"
    return BacktestResult(trades, pd.Series(eq_vals, index=pd.DatetimeIndex(eq_times), dtype=float),
                          initial_balance, stopped_reason, daily_stops)


def report(name: str, res: BacktestResult) -> str:
    s = res.stats()
    lines = [
        f"### {name}",
        "",
        "| Mesure | Valeur |",
        "|---|---|",
        f"| Trades | {s['trades']} |",
        f"| Taux de réussite | {s['win_rate']:.1%} |",
        f"| R moyen par trade (net) | {s['avg_r']:+.3f} |",
        f"| Profit factor | {s['profit_factor']:.2f} |",
        f"| Résultat net | {s['net_pnl']:+,.2f} ({s['return_pct']:+.2%}) |",
        f"| Résultat avant coûts | {s['pnl_before_costs']:+,.2f} |",
        f"| Coûts (spread + commission) | {s['costs']:,.2f} |",
        f"| Drawdown max | {s['max_drawdown_pct']:.2%} |",
        f"| Jours arrêtés par le stop journalier | {s['daily_stops']} |",
        f"| Arrêt définitif | {s['stopped_reason'] or 'non'} |",
        "",
    ]
    return "\n".join(lines)
