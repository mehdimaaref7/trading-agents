"""Accès à MetaTrader 5 via le paquet officiel `MetaTrader5` (Windows uniquement).

Le terminal MT5 doit être installé et connecté au compte DÉMO FTMO. Ce module refuse
de fonctionner si MT5 annonce un compte réel ou concours (trade_mode != DEMO).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from ..config import ConfigError
from .guard import AccountState
from .settings import Mt5Credentials
from .sizing import SymbolSpec

MAGIC = 5_100_516  # identifie les ordres de ce pipeline dans MT5


def _import_mt5():
    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError as e:  # pragma: no cover - dépend de la machine
        raise ConfigError("Paquet MetaTrader5 absent : pip install -e \".[mt5]\" (Windows uniquement).") from e
    return mt5


class Mt5Broker:
    def __init__(self, creds: Mt5Credentials, mt5=None):
        self.mt5 = mt5 or _import_mt5()
        kw = {"login": creds.login, "password": creds.password, "server": creds.server}
        if creds.path:
            kw["path"] = creds.path
        if not self.mt5.initialize(**kw):
            raise ConfigError(f"Connexion MT5 impossible : {self.mt5.last_error()}")
        self.ensure_demo()

    # ------------------------------------------------------------------ compte
    def ensure_demo(self) -> None:
        info = self.mt5.account_info()
        if info is None:
            raise ConfigError(f"Compte MT5 illisible : {self.mt5.last_error()}")
        if info.trade_mode != self.mt5.ACCOUNT_TRADE_MODE_DEMO:
            self.mt5.shutdown()
            raise ConfigError("Ce compte MT5 n'est PAS un compte démo : arrêt. Ce pipeline ne tourne qu'en démo.")

    def is_demo(self) -> bool:
        info = self.mt5.account_info()
        return info is not None and info.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO

    def server_now(self, symbol: str) -> datetime:
        """Heure du serveur (les horodatages MT5 sont en heure serveur, codés comme de l'UTC)."""
        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            raise ConfigError(f"Pas de cotation pour {symbol} (symbole absent du Market Watch ?)")
        return datetime.fromtimestamp(tick.time, tz=timezone.utc).replace(tzinfo=None)

    def account_state(self, symbol: str, initial_balance: float) -> AccountState:
        mt5 = self.mt5
        info = mt5.account_info()
        now = self.server_now(symbol)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        deals = mt5.history_deals_get(midnight.replace(tzinfo=timezone.utc),
                                      now.replace(tzinfo=timezone.utc)) or ()
        realized_today = sum(d.profit + d.commission + d.swap + getattr(d, "fee", 0.0) for d in deals
                             if d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL))
        trades_today = sum(1 for d in deals if d.magic == MAGIC and d.entry == mt5.DEAL_ENTRY_IN
                           and not str(getattr(d, "comment", "")).startswith("scalp-test"))
        positions = mt5.positions_get() or ()
        open_risk = 0.0
        for p in positions:
            spec = self.spec(p.symbol)
            if p.sl == 0:
                open_risk += info.equity  # position sans stop : on bloque tout nouvel ordre
            else:
                open_risk += max(0.0, abs(p.price_open - p.sl)) * p.volume / spec.tick_size * spec.tick_value
        return AccountState(
            is_demo=info.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO,
            initial_balance=initial_balance,
            day_start_balance=info.balance - realized_today,
            equity=info.equity,
            open_positions=len(positions),
            open_risk=open_risk,
            trades_today=trades_today,
        )

    # ----------------------------------------------------------------- marché
    def spec(self, symbol: str) -> SymbolSpec:
        s = self.mt5.symbol_info(symbol)
        if s is None:
            raise ConfigError(f"Symbole inconnu : {symbol}")
        return SymbolSpec(s.trade_tick_size, s.trade_tick_value, s.volume_min, s.volume_max, s.volume_step)

    def point(self, symbol: str) -> float:
        return self.mt5.symbol_info(symbol).point

    def bars(self, symbol: str, minutes: int, count: int = 500) -> pd.DataFrame:
        """Bougies CLÔTURÉES uniquement (la bougie en cours est retirée)."""
        mt5 = self.mt5
        tf = {5: mt5.TIMEFRAME_M5, 10: mt5.TIMEFRAME_M10}[minutes]
        rates = mt5.copy_rates_from_pos(symbol, tf, 1, count)  # position 1 = dernière bougie close
        if rates is None or len(rates) == 0:
            raise ConfigError(f"Pas de bougies pour {symbol} : {mt5.last_error()}")
        df = pd.DataFrame(rates)
        df.index = pd.to_datetime(df["time"], unit="s")
        df.index.name = "time"
        df["spread"] = df["spread"].astype(float) * self.point(symbol)
        return df[["open", "high", "low", "close", "spread", "tick_volume"]]

    def history(self, symbol: str, minutes: int, days: int) -> pd.DataFrame:
        """Historique brut (time, open, high, low, close, tick_volume, spread, real_volume).

        MT5 exige des dates en UTC « aware » et un symbole visible dans le Market Watch.
        Si la plage est refusée (« Invalid params »), on retombe sur les N dernières
        bougies, plafonnées au réglage « Max bars in chart » du terminal.
        """
        from datetime import timedelta
        mt5 = self.mt5
        if not mt5.symbol_select(symbol, True):
            raise ConfigError(f"Symbole {symbol} introuvable dans MT5 : {mt5.last_error()}")
        tf = {5: mt5.TIMEFRAME_M5, 10: mt5.TIMEFRAME_M10}[minutes]
        # Jamais de date dans le futur (MT5 répond « Invalid params ») : fin = maintenant UTC - 1 min,
        # et découpage par tranches de 30 jours pour rester sous les limites du terminal.
        stop = datetime.now(timezone.utc) - timedelta(minutes=1)
        cur = stop - timedelta(days=days)
        chunks = []
        while cur < stop:
            nxt = min(cur + timedelta(days=30), stop)
            r = mt5.copy_rates_range(symbol, tf, cur, nxt)
            if r is not None and len(r):
                chunks.append(pd.DataFrame(r))
            cur = nxt
        if not chunks:
            want = days * 24 * 60 // minutes
            cap = getattr(mt5.terminal_info(), "maxbars", 0) or want
            n = min(want, cap)
            while n >= 500:  # on réduit tant que MT5 refuse
                r = mt5.copy_rates_from_pos(symbol, tf, 1, n)
                if r is not None and len(r):
                    chunks.append(pd.DataFrame(r))
                    break
                n //= 2
        if not chunks:
            raise ConfigError(f"Aucune bougie reçue pour {symbol} : {mt5.last_error()}. "
                              "Ouvre un graphique EURUSD M5 dans MT5, fais défiler vers la gauche pour charger "
                              "l'historique, puis relance.")
        rates = pd.concat(chunks, ignore_index=True).drop_duplicates("time").sort_values("time")
        df = rates.reset_index(drop=True)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        return df

    def tick(self, symbol: str):
        return self.mt5.symbol_info_tick(symbol)

    # ------------------------------------------------------------------ ordres
    def _filling(self, symbol: str):
        mt5 = self.mt5
        mode = self.mt5.symbol_info(symbol).filling_mode
        if mode & 1:   # SYMBOL_FILLING_FOK
            return mt5.ORDER_FILLING_FOK
        if mode & 2:   # SYMBOL_FILLING_IOC
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    def market_order(self, symbol: str, side: str, lots: float, sl: float, tp: float, comment: str = "scalp-atr"):
        mt5 = self.mt5
        self.ensure_demo()
        if sl <= 0:
            raise ValueError("Ordre sans stop refusé")
        tick = self.tick(symbol)
        req = {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": float(lots),
            "type": mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL,
            "price": tick.ask if side == "buy" else tick.bid,
            "sl": float(sl), "tp": float(tp), "deviation": 10, "magic": MAGIC,
            "comment": comment[:31], "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(symbol),
        }
        res = mt5.order_send(req)
        if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Ordre refusé par MT5 : {getattr(res, 'retcode', None)} {getattr(res, 'comment', mt5.last_error())}")
        return res

    def close_all(self, comment: str = "scalp-flat") -> int:
        """Ferme toutes les positions de ce pipeline (magic). Retourne le nombre fermé."""
        mt5 = self.mt5
        n = 0
        for p in mt5.positions_get() or ():
            if p.magic != MAGIC:
                continue
            tick = self.tick(p.symbol)
            buy_side = p.type == mt5.POSITION_TYPE_SELL
            req = {
                "action": mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "position": p.ticket,
                "type": mt5.ORDER_TYPE_BUY if buy_side else mt5.ORDER_TYPE_SELL,
                "price": tick.ask if buy_side else tick.bid, "deviation": 20, "magic": MAGIC,
                "comment": comment, "type_time": mt5.ORDER_TIME_GTC, "type_filling": self._filling(p.symbol),
            }
            res = mt5.order_send(req)
            if res is not None and res.retcode == mt5.TRADE_RETCODE_DONE:
                n += 1
        return n

    def shutdown(self) -> None:
        self.mt5.shutdown()
