"""Garde-fous FTMO, codés en dur et plus stricts que les règles FTMO.

FTMO : perte journalière max 5 % du solde initial (mesurée depuis le solde de
minuit, heure serveur), perte totale max 10 % du solde initial.
Chez nous : arrêt à 3 % et 6 %, 1 position à la fois, 10 trades par jour,
0,25 % de risque par trade. Le compte doit être un compte démo.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FtmoLimits:
    ftmo_daily_loss_pct: float = 0.05
    ftmo_max_loss_pct: float = 0.10
    daily_stop_pct: float = 0.03
    total_stop_pct: float = 0.06
    risk_per_trade_pct: float = 0.0025
    max_trades_per_day: int = 10
    max_open_positions: int = 1

    def __post_init__(self):
        if self.daily_stop_pct >= self.ftmo_daily_loss_pct:
            raise ValueError("Notre stop journalier doit être plus strict que celui de FTMO")
        if self.total_stop_pct >= self.ftmo_max_loss_pct:
            raise ValueError("Notre stop total doit être plus strict que celui de FTMO")
        if not 0 < self.risk_per_trade_pct <= 0.01:
            raise ValueError("Risque par trade entre 0 et 1 %")


@dataclass(frozen=True)
class AccountState:
    is_demo: bool
    initial_balance: float      # solde de départ du challenge
    day_start_balance: float    # solde à minuit (heure serveur)
    equity: float
    open_positions: int
    open_risk: float            # perte totale si tous les stops ouverts sont touchés
    trades_today: int


@dataclass
class GuardDecision:
    allowed: bool
    reasons: list[str]

    def __bool__(self) -> bool:
        return self.allowed


class FtmoGuard:
    def __init__(self, limits: FtmoLimits = FtmoLimits()):
        self.limits = limits

    def daily_floor(self, s: AccountState) -> float:
        return s.day_start_balance - self.limits.daily_stop_pct * s.initial_balance

    def total_floor(self, s: AccountState) -> float:
        return s.initial_balance * (1 - self.limits.total_stop_pct)

    def risk_budget(self, s: AccountState) -> float:
        """Montant risqué sur le prochain trade (en devise du compte)."""
        return self.limits.risk_per_trade_pct * s.initial_balance

    def kill_switch(self, s: AccountState) -> list[str]:
        """Raisons de tout fermer et d'arrêter pour la journée (liste vide = rien)."""
        out = []
        if not s.is_demo:
            out.append("Compte RÉEL détecté : ce pipeline ne tourne que sur un compte démo.")
        if s.equity <= self.daily_floor(s):
            out.append(f"Perte journalière atteinte : equity {s.equity:,.2f} <= {self.daily_floor(s):,.2f}")
        if s.equity <= self.total_floor(s):
            out.append(f"Perte totale atteinte : equity {s.equity:,.2f} <= {self.total_floor(s):,.2f}")
        return out

    def check_new_trade(self, s: AccountState, trade_risk: float) -> GuardDecision:
        """Autorise un nouveau trade seulement si, même stoppé avec tous les autres,
        le compte reste au-dessus de nos planchers."""
        reasons = self.kill_switch(s)
        L = self.limits
        if s.open_positions >= L.max_open_positions:
            reasons.append(f"Déjà {s.open_positions} position(s) ouverte(s) (max {L.max_open_positions})")
        if s.trades_today >= L.max_trades_per_day:
            reasons.append(f"{s.trades_today} trades aujourd'hui (max {L.max_trades_per_day})")
        if trade_risk <= 0:
            reasons.append("Risque du trade nul ou négatif : stop manquant ?")
        if trade_risk > self.risk_budget(s) * 1.0001:
            reasons.append(f"Risque {trade_risk:,.2f} > budget {self.risk_budget(s):,.2f}")
        worst = s.equity - s.open_risk - trade_risk
        floor = max(self.daily_floor(s), self.total_floor(s))
        if worst < floor:
            reasons.append(f"Pire cas {worst:,.2f} sous le plancher {floor:,.2f}")
        return GuardDecision(not reasons, reasons)
