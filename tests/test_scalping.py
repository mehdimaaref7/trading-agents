"""Tests hors ligne du pipeline de scalping (aucun MT5, aucun réseau)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from trading_agents.scalping.backtest import Costs, run_backtest
from trading_agents.scalping.data import load_bars, resample
from trading_agents.scalping.guard import AccountState, FtmoGuard, FtmoLimits
from trading_agents.scalping.pineconnector import command
from trading_agents.scalping.runner import step
from trading_agents.scalping.settings import ScalpSettings
from trading_agents.scalping.sizing import SymbolSpec, lots_for_risk, risk_of
from trading_agents.scalping.strategy import ScalpParams, compute_signals

EURUSD = SymbolSpec(tick_size=0.00001, tick_value=1.0)


def make_bars(days=20, seed=1, drift=0.0, spread=0.00002):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-05", periods=days * 288, freq="5min")
    idx = idx[idx.day_of_week < 5]
    steps = rng.normal(drift, 0.00025, len(idx))
    close = 1.10 + np.cumsum(steps)
    open_ = np.r_[close[0], close[:-1]]
    wick = np.abs(rng.normal(0, 0.00015, len(idx)))
    high = np.maximum(open_, close) + wick
    low = np.minimum(open_, close) - wick
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "spread": spread}, index=idx)


def state(**kw):
    base = dict(is_demo=True, initial_balance=10_000, day_start_balance=10_000, equity=10_000,
                open_positions=0, open_risk=0.0, trades_today=0)
    base.update(kw)
    return AccountState(**base)


# ------------------------------------------------------------------ garde-fous
def test_limits_must_be_stricter_than_ftmo():
    with pytest.raises(ValueError):
        FtmoLimits(daily_stop_pct=0.05)
    with pytest.raises(ValueError):
        FtmoLimits(total_stop_pct=0.10)


def test_real_account_is_refused():
    g = FtmoGuard()
    assert not g.check_new_trade(state(is_demo=False), 20)
    assert g.kill_switch(state(is_demo=False))


def test_daily_and_total_floors():
    g = FtmoGuard()
    s = state(day_start_balance=9_800, equity=9_500)  # plancher jour 9 800 - 300 = 9 500
    assert any("journalière" in r for r in g.kill_switch(s))
    s = state(day_start_balance=9_400, equity=9_390)  # sous 9 400 = -6 %
    assert any("totale" in r for r in g.kill_switch(s))
    assert g.kill_switch(state()) == []


def test_new_trade_checks():
    g = FtmoGuard()
    assert g.check_new_trade(state(), 25)
    assert not g.check_new_trade(state(), 26)                       # au-delà de 0,25 %
    assert not g.check_new_trade(state(open_positions=1), 10)       # 1 position max
    assert not g.check_new_trade(state(trades_today=10), 10)
    assert not g.check_new_trade(state(), 0)                        # pas de stop
    # pire cas sous le plancher journalier : 9 720 - 25 < 9 700
    assert not g.check_new_trade(state(equity=9_720), 25)


# --------------------------------------------------------------------- taille
def test_lots_round_down_and_respect_risk():
    lots = lots_for_risk(25.0, 0.0015, EURUSD)   # 15 pips : 150 $ par lot -> 0,16 lot
    assert lots == pytest.approx(0.16)
    assert risk_of(lots, 0.0015, EURUSD) <= 25.0
    assert lots_for_risk(1.0, 0.0050, EURUSD) == 0.0  # même 0,01 lot risque trop
    assert lots_for_risk(25.0, 0, EURUSD) == 0.0


# --------------------------------------------------------------- PineConnector
def test_pineconnector_command():
    c = command("123456789", "buy", "eurusd", risk_pct=0.25, sl=0.0015, tp=0.002)
    assert c == "123456789,buy,EURUSD,risk=0.25,sl=0.00150,tp=0.00200"
    assert command("1", "closeall", "EURUSD") == "1,closeall,EURUSD"
    with pytest.raises(ValueError):
        command("1", "buy", "EURUSD", risk_pct=0.25)            # pas de stop
    with pytest.raises(ValueError):
        command("", "buy", "EURUSD", risk_pct=0.25, sl=0.001)  # pas de licence
    with pytest.raises(ValueError):
        command("1", "buy", "EURUSD", risk_pct=5, sl=0.001)    # risque absurde


# ------------------------------------------------------------------- signaux
def test_signals_only_in_session_and_no_lookahead():
    bars = make_bars(days=10)
    p = ScalpParams()
    sig = compute_signals(bars, p)
    hours = sig.index[sig["signal"] != 0].hour
    assert len(hours) > 0
    assert hours.min() >= 9 and (sig.index[sig["signal"] != 0].hour * 60 + sig.index[sig["signal"] != 0].minute).max() < 17 * 60 + 30
    # modifier le futur ne change pas les signaux passés
    cut = len(bars) // 2
    altered = bars.copy()
    altered.iloc[cut:, :4] *= 1.05
    assert compute_signals(altered, p)["signal"].iloc[:cut].equals(sig["signal"].iloc[:cut])


def test_wide_spread_blocks_signals():
    bars = make_bars(days=10, spread=0.01)
    assert (compute_signals(bars)["signal"] == 0).all()


# ------------------------------------------------------------------ backtest
def test_backtest_runs_costs_counted_and_flat_overnight():
    res = run_backtest(make_bars(days=30), costs=Costs())
    s = res.stats()
    assert s["trades"] > 0
    assert s["costs"] > 0
    assert s["pnl_before_costs"] > s["net_pnl"]
    for t in res.trades:
        assert t.entry_time.normalize() == t.exit_time.normalize()  # jamais de position la nuit
        assert t.risk <= 25.0 + 1e-6
    # aucune perte au-delà du risque prévu + coûts et glissement raisonnables
    assert min(t.pnl for t in res.trades) > -40


def test_backtest_no_lookahead():
    bars = make_bars(days=20)
    cut = bars.index[len(bars) // 2]
    base = run_backtest(bars)
    altered = bars.copy()
    altered.loc[altered.index > cut, ["open", "high", "low", "close"]] *= 0.97
    other = run_backtest(altered)
    before = [t for t in base.trades if t.exit_time < cut]
    assert before == [t for t in other.trades if t.exit_time < cut]


def test_backtest_stops_at_total_floor():
    # Spread énorme mais toléré par le filtre : chaque trade perd, le stop total doit arrêter le test.
    bars = make_bars(days=60, spread=0.0)
    res = run_backtest(bars, ScalpParams(sl_atr=0.3, tp_atr=5, max_spread_atr=1),
                       costs=Costs(commission_per_lot=200))
    assert res.equity.min() > 10_000 * 0.94 - 300  # jamais loin sous le plancher -6 %


# ------------------------------------------------------------------ données
def test_load_mt5_export(tmp_path):
    f = tmp_path / "EURUSD_M5.csv"
    f.write_text("<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
                 "2026.11.02\t09:00:00\t1.10000\t1.10050\t1.09980\t1.10020\t100\t0\t6\n"
                 "2026.11.02\t09:05:00\t1.10020\t1.10060\t1.10000\t1.10010\t90\t0\t0\n", encoding="utf-8")
    df = load_bars(f)
    assert list(df.columns) == ["open", "high", "low", "close", "spread"]
    assert df["spread"].iloc[0] == pytest.approx(0.00006)
    assert df["spread"].iloc[1] == pytest.approx(0.0001)  # 0 -> spread par défaut
    m10 = resample(df, 10)
    assert len(m10) == 1 and m10["high"].iloc[0] == pytest.approx(1.10060)


# -------------------------------------------------------------------- runner
class FakeBroker:
    def __init__(self, bars, st, now):
        self._bars, self._state, self._now = bars, st, now
        self.orders, self.closed = [], 0

    def server_now(self, symbol):
        return self._now

    def account_state(self, symbol, initial_balance):
        return self._state

    def bars(self, symbol, minutes, count=500):
        return self._bars

    def spec(self, symbol):
        return EURUSD

    def tick(self, symbol):
        last = self._bars["close"].iloc[-1]
        return SimpleNamespace(bid=last, ask=last + 0.00008)

    def market_order(self, symbol, side, lots, sl, tp, comment=""):
        self.orders.append((side, lots, sl, tp))
        return SimpleNamespace(order=1)

    def close_all(self, comment=""):
        self.closed += 1
        return 1


def _bars_ending_on_signal():
    bars = compute_signals(make_bars(days=10))
    last = bars.index[bars["signal"] != 0][-1]
    return make_bars(days=10).loc[:last]


def test_runner_dry_run_sends_nothing(tmp_path):
    bars = _bars_ending_on_signal()
    br = FakeBroker(bars, state(), bars.index[-1].to_pydatetime())
    ev = step(br, ScalpSettings(pineconnector_license="42"), journal_dir=tmp_path / "j",
              state_file=tmp_path / "s.json")
    assert ev["action"] == "dry-run : ordre non envoyé"
    assert br.orders == []
    assert ev["pineconnector"].startswith("42,")
    assert list((tmp_path / "j").glob("*.jsonl"))
    # même bougie une seconde fois : ignorée
    assert step(br, ScalpSettings(), journal_dir=tmp_path / "j", state_file=tmp_path / "s.json")["action"] == "bougie déjà traitée"


def test_runner_execute_places_protected_order(tmp_path):
    bars = _bars_ending_on_signal()
    br = FakeBroker(bars, state(), bars.index[-1].to_pydatetime())
    ev = step(br, ScalpSettings(), execute=True, journal_dir=tmp_path, state_file=tmp_path / "s.json")
    assert ev["action"] == "ordre envoyé"
    side, lots, sl, tp = br.orders[0]
    assert lots > 0 and sl > 0
    assert (sl < tp) if side == "buy" else (sl > tp)


def test_runner_kill_switch_closes_everything(tmp_path):
    bars = _bars_ending_on_signal()
    br = FakeBroker(bars, state(equity=9_600, day_start_balance=9_900), bars.index[-1].to_pydatetime())
    ev = step(br, ScalpSettings(), execute=True, journal_dir=tmp_path, state_file=tmp_path / "s.json")
    assert ev["action"] == "coupe-circuit"
    assert br.closed == 1 and br.orders == []


# --------------------------------------------------------- pont MT5 (simulé)
def _fake_mt5(trade_mode=0):
    NS = SimpleNamespace
    sent = []
    m = NS(
        ACCOUNT_TRADE_MODE_DEMO=0, DEAL_TYPE_BUY=0, DEAL_TYPE_SELL=1, DEAL_ENTRY_IN=0,
        TIMEFRAME_M5=5, TIMEFRAME_M10=10, TRADE_ACTION_DEAL=1, ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
        ORDER_TIME_GTC=0, ORDER_FILLING_FOK=0, ORDER_FILLING_IOC=1, ORDER_FILLING_RETURN=2,
        TRADE_RETCODE_DONE=10009, POSITION_TYPE_SELL=1, sent=sent,
    )
    m.initialize = lambda **kw: True
    m.shutdown = lambda: None
    m.last_error = lambda: (0, "ok")
    m.account_info = lambda: NS(trade_mode=trade_mode, balance=10_050.0, equity=10_020.0)
    m.symbol_info_tick = lambda s: NS(time=1_764_500_000, bid=1.1, ask=1.10002)
    m.symbol_info = lambda s: NS(trade_tick_size=0.00001, trade_tick_value=1.0, volume_min=0.01,
                                 volume_max=100, volume_step=0.01, point=0.00001, filling_mode=2)
    m.history_deals_get = lambda a, b: (NS(type=0, profit=50.0, commission=-1.0, swap=0.0, fee=0.0, magic=5_100_516, entry=0),)
    m.positions_get = lambda: (NS(symbol="EURUSD", sl=1.0985, price_open=1.1, volume=0.1, magic=5_100_516,
                                  type=1, ticket=7),)
    m.order_send = lambda req: (sent.append(req), NS(retcode=10009, order=99, comment="done"))[1]
    return m


def test_mt5_broker_refuses_real_account():
    from trading_agents.config import ConfigError
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    with pytest.raises(ConfigError):
        Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=_fake_mt5(trade_mode=2))


def test_mt5_broker_state_and_orders():
    from trading_agents.scalping.mt5_broker import MAGIC, Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    br = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake)
    s = br.account_state("EURUSD", 10_000)
    assert s.is_demo and s.day_start_balance == pytest.approx(10_001.0)
    assert s.trades_today == 1 and s.open_positions == 1
    assert s.open_risk == pytest.approx(15.0)    # 15 pips x 0,1 lot = 15 $
    br.market_order("EURUSD", "buy", 0.1, 1.0985, 1.102)
    assert fake.sent[-1]["magic"] == MAGIC and fake.sent[-1]["sl"] == 1.0985
    assert fake.sent[-1]["type_filling"] == fake.ORDER_FILLING_IOC
    with pytest.raises(ValueError):
        br.market_order("EURUSD", "buy", 0.1, 0, 1.102)
    assert br.close_all() == 1 and fake.sent[-1]["type"] == fake.ORDER_TYPE_BUY  # rachat du short


def test_mt5_history_falls_back_when_range_refused():
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    calls = {}
    fake.symbol_select = lambda s, on: True
    from datetime import datetime, timezone
    def rng(s, tf, a, b):
        calls.setdefault("tz", a.tzinfo)
        assert b <= datetime.now(timezone.utc)   # jamais de date future
        calls["chunks"] = calls.get("chunks", 0) + 1
        return None
    fake.copy_rates_range = rng
    fake.terminal_info = lambda: SimpleNamespace(maxbars=1000)
    rows = [(1_764_500_000 + 300 * i, 1.1, 1.1001, 1.0999, 1.1, 10, 2, 0) for i in range(5)]
    arr = np.array(rows, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                                ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")])
    fake.copy_rates_from_pos = lambda s, tf, start, n: (calls.setdefault("n", n), arr)[1]
    br = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake)
    df = br.history("EURUSD", 5, 365)
    assert calls["tz"] is not None          # dates UTC « aware »
    assert calls["n"] == 1000               # plafonné à maxbars
    assert calls["chunks"] >= 12            # tranches de 30 jours
    assert len(df) == 5 and str(df["time"].dtype).startswith("datetime64")


def test_mt5_history_concatenates_chunks():
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    fake.symbol_select = lambda s, on: True
    dt = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
          ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")]
    def rng(s, tf, a, b):
        t0 = int(a.timestamp())
        return np.array([(t0 + 300 * i, 1.1, 1.1, 1.1, 1.1, 1, 2, 0) for i in range(3)], dtype=dt)
    fake.copy_rates_range = rng
    df = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake).history("EURUSD", 5, 90)
    assert len(df) == 9 and df["time"].is_monotonic_increasing


def test_backtest_reports_floor_blocking():
    # Commission énorme : chaque trade perd, on finit coincé près du plancher -6 %.
    res = run_backtest(make_bars(days=120), costs=Costs(commission_per_lot=60))
    s = res.stats()
    if s["return_pct"] < -0.055:
        assert s["stopped_reason"] is not None


# ------------------------------------------------------------------- or (XAUUSD)
def test_spec_file_wins_over_preset(tmp_path):
    from trading_agents.scalping.symbols import PRESETS, SymbolInfo, load_spec, save_spec
    csv = tmp_path / "scalp_XAUUSD_m5.csv"
    info, origin = load_spec(csv, "xauusd")
    assert info == PRESETS["XAUUSD"] and "préréglage" in origin
    save_spec(csv, SymbolInfo("XAUUSD", 0.01, 0.01, 1.0, 7.0))
    info, origin = load_spec(csv, "XAUUSD")
    assert info.commission_per_lot == 7.0 and "MT5" in origin
    with pytest.raises(ValueError):
        load_spec(tmp_path / "x.csv", "BTCUSD")


def test_gold_backtest_sizes_in_lots_of_100_oz():
    # Or autour de 2 600 $, mouvements de quelques dollars par bougie M5.
    bars = make_bars(days=30, spread=0.15)
    for c in ("open", "high", "low", "close"):
        bars[c] = (bars[c] - 1.10) * 10_000 + 2600   # 1 pip EURUSD -> 1 $ sur l'or
    spec = SymbolSpec(tick_size=0.01, tick_value=1.0)
    res = run_backtest(bars, spec=spec, costs=Costs(commission_per_lot=6.0, slippage=0.02))
    assert res.trades
    for t in res.trades:
        assert t.risk <= 25.0 + 1e-6
        assert 0.01 <= t.lots <= 1.0


def test_session_over_at_flat_time():
    from datetime import datetime
    from trading_agents.scalping.runner import session_over
    p = ScalpParams()
    assert not session_over(datetime(2026, 12, 3, 17, 59), p)
    assert session_over(datetime(2026, 12, 3, 18, 0), p)


def test_test_order_command_opens_and_closes(monkeypatch):
    from trading_agents.scalping import commands
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    fake.terminal_info = lambda: SimpleNamespace(trade_allowed=True)
    br = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake)
    monkeypatch.setattr(commands, "_broker", lambda: br)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert commands._test_order(SimpleNamespace(side="buy")) == 0
    opened, closed = fake.sent[0], fake.sent[-1]
    assert opened["volume"] == 0.01 and opened["sl"] < opened["price"] < opened["tp"]
    assert closed["position"] == 7


def test_test_order_stops_if_algo_trading_off(monkeypatch):
    from trading_agents.scalping import commands
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    fake.terminal_info = lambda: SimpleNamespace(trade_allowed=False)
    br = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake)
    monkeypatch.setattr(commands, "_broker", lambda: br)
    assert commands._test_order(SimpleNamespace(side="buy")) == 1
    assert fake.sent == []


def test_test_orders_do_not_count_as_trades_today():
    from trading_agents.scalping.mt5_broker import Mt5Broker
    from trading_agents.scalping.settings import Mt5Credentials
    fake = _fake_mt5()
    fake.history_deals_get = lambda a, b: (
        SimpleNamespace(type=0, profit=-0.8, commission=0.0, swap=0.0, fee=0.0, magic=5_100_516, entry=0, comment="scalp-test"),
    )
    s = Mt5Broker(Mt5Credentials(1, "x", "FTMO-Demo"), mt5=fake).account_state("XAUUSD", 10_000)
    assert s.trades_today == 0
