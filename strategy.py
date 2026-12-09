"""Diversified dip scalper for the pump.fun 6H paper sprint.

Written by hand in this session for this competition. Stdlib only, deterministic:
no clock, no environment, no unseeded randomness; dicts are only ever iterated in
insertion order and sets are used for membership/counts only.

What the dev data showed (and what this bot does about it)
----------------------------------------------------------
* Most pump.fun coins pump hard in their first few trades, then decay; buying
  that burst after the fact loses (2-slot fill latency buys the top), and
  holding loses to the decay. The tradeable pattern is the bounce after a
  20-40% dip from the recent high, on a coin whose creator has NOT sold
  recently: on the dev window that subset bounced (median +27.7% forward
  150 slots in tape terms), while coins whose creator had just dumped kept
  falling. So the bot buys dips only when the creator has not sold in the
  last 1000 slots, the last trade is a buy, and buying is resuming.
* Edge is thin (a few tenths of a percent per trade after the ~2.5% curve
  fees plus 105000 lamports of tx fee per order), so stakes are small and
  identical (0.03 SOL, one buy per coin, never pyramided) and exits are fast
  (take-profit +8%, stop -8%, 150-slot time limit). The bot spreads the edge
  across ~150 coins per day rather than concentrating it in a few jackpots.
* A buy is capped at 1% of the coin's real SOL reserves per batch, so a coin
  only becomes buyable once it holds >= 1 SOL of real reserves; the bot waits
  for that instead of chasing.

Honest dev results (local sim, validated byte-identical against the kit's own
TypeScript engine on the equal-weight baseline): net -0.09 SOL over the 24h
dev window, 154 round trips, max drawdown 1.3%, per-coin median -0.0006 SOL.
Per 6h slice of dev: 24-51 trips (guardrail needs >= 20), net -0.06..+0.02
SOL per slice. The strategy is roughly breakeven plus noise on this data, not
a proven money-maker; the final 6h window is a fresh regime and the outcome
there is genuinely uncertain. See tools/ for the sim and stress harness.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
FEE_BPS = 125  # protocol 95 + creator 30, charged on the curve each way


PARAMS = {
    # --- entry: dip / reversion (the live strategy) ------------------------
    "dip_enabled": True,
    "dip_lookback": 2500,     # slots of price history for the recent high
    "dip_min": 0.20,          # buy when down this much from the recent high
    "dip_max": 0.40,          # ... and at most this much
    "dip_last_buy": True,     # last recorded trade must be a buy
    "dip_min_buys": 3,        # buys among the last 6 recorded trades
    "dip_max_rq_sol": 0.0,    # 0 = off; else dip only when real SOL is at most this
    "dip_min_net6_sol": 0.0,  # 0 = off; else net buy SOL over the last 6 trades
    "dip_no_creator_sell": False,  # dip only when the creator has never sold
    "dip_creator_cooloff": 1000,   # dip only when the creator has not sold
                                   # in the last N slots
    # --- entry: sniper / momentum (off in the shipped config) --------------
    "sniper_enabled": False,
    "sniper_max_age": 50,     # slots since CreateEvent; 0 = any age
    "stake_sol": 0.03,        # SOL per position (single buy, no pyramid)
    "min_rq_sol": 1.0,        # coin must hold this much real SOL (buy cap >= 0.01)
    "min_age": 0,             # slots since CreateEvent before entry allowed
    "mom_trades": 20,         # look at the last N recorded trades
    "min_net_sol": 0.05,      # net buy SOL (buys minus sells) over those trades
    "min_buys": 3,            # buy trades in the window
    "min_buyers": 2,          # distinct buying wallets in the window
    "min_up": 10.0,           # momentum off (price never rises 1000% in-window)
    "max_up": 0.80,           # ... and at most this much (already ran too far)
    "mom_no_creator_sell": False,  # same filter for momentum entries
    "mom_creator_cooloff": 0,     # same, slot-based, for momentum entries
    # --- exits --------------------------------------------------------------
    "tp": 0.08,               # take profit on net liquidation value vs cost
    "sl": 0.08,               # stop loss on the same basis
    "max_hold": 150,          # slots; sell whatever is left after this
    "max_trades": 0,          # 0 = off; else sell after this many recorded trades
    "cooldown": 150,          # slots to ignore a coin after an exit
    "max_entries": 1,         # entries per coin over the whole run
    # --- partial exit: bank half at tp1, trail the rest --------------------
    "tp1": 0.0,               # 0 = off; else sell tp1_part of the position here
    "tp1_part": 0.5,          # share of tokens sold at tp1
    "trail": 0.0,             # 0 = off; else sell the rest once value falls this
                              # far below its peak after tp1 (fraction)
    "trail_arm": 0.05,        # trailing stop arms once peak value reaches this
    "fade_trades": 0,         # 0 = off; else sell when net SOL over the last
    "fade_net_sol": 0.0,      #   N recorded trades falls below -fade_net_sol
    # --- order plumbing -----------------------------------------------------
    "buy_slip_bps": 3000,
    "sell_slip_bps": 10000,
    "min_buy_sol": 0.01,      # never send a buy below this (guardrail size)
}


def set_params(overrides):
    """Override PARAMS (used by the offline sweep harness, never at grade time)."""
    PARAMS.update(overrides)


class Tape:
    """Per-coin recorded-trade tape, kept in event order."""

    __slots__ = ("created", "p0", "trades", "entries", "cool_until", "high", "high_slot",
                 "creator", "creator_sold", "creator_last_sell_slot")

    def __init__(self, created, p0, creator=None):
        self.created = created
        self.p0 = p0
        self.trades = []          # (slot, price, is_buy, sol_lamports, user)
        self.entries = 0
        self.cool_until = -1
        self.high = p0
        self.high_slot = created
        self.creator = creator
        self.creator_sold = False
        self.creator_last_sell_slot = -1


class Held:
    __slots__ = ("entry_px", "opened", "peak", "took_tp1", "entry_trades")

    def __init__(self, entry_px, opened, entry_trades=0):
        self.entry_px = entry_px
        self.opened = opened
        self.peak = 1.0
        self.took_tp1 = False
        self.entry_trades = entry_trades


TAPES = {}
HELD = {}
EXITING = set()   # mints with a sell already sent and not yet answered
EXIT_STATS = {"tp": 0, "sl": 0, "timeout": 0, "tp1": 0, "trail": 0, "fade": 0}  # sells sent, by trigger (offline use)
SIGNAL_STATS = {"dip_ok": 0, "dip_skip_cap": 0, "dip_skip_cash": 0, "dip_skip_slots": 0,
                "dip_skip_held": 0, "mom_ok": 0}  # offline diagnostics only


def _price(curve):
    vt = curve.virtual_token_reserves
    if vt <= 0:
        return 0.0
    return curve.virtual_quote_reserves / vt


def _liq_value_lamports(state, mint, tokens):
    """What selling `tokens` would net now, curve fees and tx fee deducted."""
    curve = state.curves.get(mint)
    if curve is None or tokens <= 0:
        return 0
    vq = curve.virtual_quote_reserves
    vt = curve.virtual_token_reserves
    rq = curve.real_quote_reserves
    q = (tokens * vq) // (vt + tokens)
    if q > rq:
        q = rq
    q -= (q * FEE_BPS + 9999) // 10000
    return q - state.tx_fee_lamports()


def _momentum_ok(tape):
    p = PARAMS
    trades = tape.trades[-p["mom_trades"]:]
    if len(trades) < p["min_buys"]:
        return False
    net = 0
    buys = 0
    buyers = set()
    for (_slot, _px, is_buy, sol, user) in trades:
        if is_buy:
            net += sol
            buys += 1
            buyers.add(user)
        else:
            net -= sol
    if buys < p["min_buys"] or len(buyers) < p["min_buyers"]:
        return False
    return net >= int(p["min_net_sol"] * LAMPORTS)


def _creator_blocked(tape, slot, no_sell, cooloff):
    if no_sell and tape.creator_sold:
        return True
    if cooloff > 0 and tape.creator_last_sell_slot >= 0 \
            and slot - tape.creator_last_sell_slot < cooloff:
        return True
    return False


def _dip_ok(tape, slot, rq_sol=0.0):
    p = PARAMS
    if not tape.trades:
        return False
    if _creator_blocked(tape, slot, p["dip_no_creator_sell"], p["dip_creator_cooloff"]):
        return False
    if p["dip_max_rq_sol"] > 0 and rq_sol > p["dip_max_rq_sol"]:
        return False
    last = tape.trades[-1]
    if p["dip_last_buy"] and not last[2]:
        return False
    # recent high: max price among trades inside the lookback window
    cutoff = slot - p["dip_lookback"]
    high = 0.0
    for (ts, px, _b, _s, _u) in tape.trades:
        if ts >= cutoff and px > high:
            high = px
    if high <= 0:
        return False
    now = tape.trades[-1][1]
    dd = 1.0 - now / high
    if dd < p["dip_min"] or dd > p["dip_max"]:
        return False
    recent = tape.trades[-6:]
    buys = sum(1 for t in recent if t[2])
    if buys < p["dip_min_buys"]:
        return False
    if p["dip_min_net6_sol"] > 0:
        net6 = sum(t[3] if t[2] else -t[3] for t in recent)
        if net6 < int(p["dip_min_net6_sol"] * LAMPORTS):
            return False
    return True


def _note_trade(tape, slot, price, is_buy, sol, user):
    tape.trades.append((slot, price, is_buy, sol, user))
    if len(tape.trades) > 400:
        del tape.trades[:200]
    if price > tape.high:
        tape.high = price
        tape.high_slot = slot


def on_batch(state, batch):
    p = PARAMS
    slot = batch["slot"]
    orders = []

    # --- fold this batch's events into the tapes ---------------------------
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] == "CreateEvent":
            if mint not in TAPES:
                vt = int(e["virtual_token_reserves"])
                vq = int(e["virtual_quote_reserves"])
                TAPES[mint] = Tape(e["slot"], (vq / vt) if vt > 0 else 0.0,
                                   e.get("creator") or e.get("user"))
            continue
        tape = TAPES.get(mint)
        if tape is None:
            continue
        if e["event"] == "TradeEvent":
            vt = int(e["virtual_token_reserves"])
            vq = int(e["virtual_quote_reserves"])
            if vt > 0:
                _note_trade(tape, e["slot"], vq / vt, bool(e["is_buy"]),
                            int(e["sol_amount"]), e["user"])
            if tape.creator is not None and e["user"] == tape.creator and not e["is_buy"]:
                tape.creator_sold = True
                tape.creator_last_sell_slot = e["slot"]
        # CompleteEvent: nothing to record; the curve is closed to new buys.

    # --- fold this batch's fills: exits that landed, sells that failed -----
    for f in batch["fills"]:
        mint = f["mint"]
        if f["side"] == "sell":
            EXITING.discard(mint)
            if f["status"] == "filled" and mint not in state.positions:
                tape = TAPES.get(mint)
                if tape is not None:
                    tape.entries += 1
                    tape.cool_until = slot + p["cooldown"]
                HELD.pop(mint, None)
        elif f["side"] == "buy" and f["status"] == "filled":
            # a buy that landed opens (or adds to) a position; HELD is
            # (re)initialised from state.positions below.
            pass

    # --- exits: judge every open position on net liquidation value ---------
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        if mint in EXITING:
            continue
        tokens = holding.token_amount
        cost = holding.cost_lamports
        if tokens <= 0 or cost <= 0:
            continue
        held = HELD.get(mint)
        if held is None:
            tape0 = TAPES.get(mint)
            held = Held(cost / tokens, slot,
                        len(tape0.trades) if tape0 is not None else 0)
            HELD[mint] = held
        value = _liq_value_lamports(state, mint, tokens)
        ratio = value / cost if cost > 0 else 0.0
        if ratio > held.peak:
            held.peak = ratio
        age = slot - held.opened
        reason = None
        sell_tokens = tokens
        if p["tp1"] > 0 and not held.took_tp1 and ratio >= 1.0 + p["tp1"]:
            reason = "tp1"
            sell_tokens = max(1, int(tokens * p["tp1_part"]))
        elif p["trail"] > 0 and held.peak >= 1.0 + p["trail_arm"] \
                and ratio <= held.peak * (1.0 - p["trail"]):
            reason = "trail"
        elif ratio >= 1.0 + p["tp"]:
            reason = "tp"
        elif ratio <= 1.0 - p["sl"]:
            reason = "sl"
        elif age >= p["max_hold"]:
            reason = "timeout"
        elif p["fade_trades"] > 0:
            tape0 = TAPES.get(mint)
            if tape0 is not None:
                recent = tape0.trades[-p["fade_trades"]:]
                netf = sum(t[3] if t[2] else -t[3] for t in recent)
                if netf < -int(p["fade_net_sol"] * LAMPORTS):
                    reason = "fade"
        elif p["max_trades"] > 0:
            tape0 = TAPES.get(mint)
            ntr = len(tape0.trades) if tape0 is not None else 0
            if ntr - held.entry_trades >= p["max_trades"]:
                reason = "timeout"
        if reason is not None:
            if len(orders) < state.hello["caps"]["max_orders_per_batch"] and free >= tx:
                orders.append({"side": "sell", "mint": mint, "token_amount": sell_tokens,
                               "max_slippage_bps": p["sell_slip_bps"]})
                if reason == "tp1":
                    held.took_tp1 = True
                    # partial sale: stay in the position, do not mark exiting
                else:
                    EXITING.add(mint)
                EXIT_STATS[reason] += 1
                free -= tx

    # --- entries: one small confirmed buy per coin, in event order ----------
    if len(orders) < state.hello["caps"]["max_orders_per_batch"]:
        slots_free = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
        pending_buys = set()
        for po in state.pending.values():
            if po.order["side"] == "buy":
                pending_buys.add(po.order["mint"])
        stake = int(p["stake_sol"] * LAMPORTS)
        min_buy = int(p["min_buy_sol"] * LAMPORTS)
        for e in batch["events"]:
            if len(orders) >= state.hello["caps"]["max_orders_per_batch"] or slots_free <= 0:
                break
            mint = e["mint"]
            tape = TAPES.get(mint)
            if tape is None:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if mint in state.positions or mint in pending_buys or mint in EXITING:
                continue
            if tape.entries >= p["max_entries"] or slot < tape.cool_until:
                continue
            if slot - tape.created < p["min_age"]:
                continue
            if curve.real_quote_reserves < int(p["min_rq_sol"] * LAMPORTS):
                continue
            if not tape.trades:
                continue
            now_px = tape.trades[-1][1]
            if tape.p0 <= 0 or now_px <= 0:
                continue
            up = now_px / tape.p0 - 1.0
            signal = False
            kind = None
            if p["sniper_enabled"] and (p["sniper_max_age"] == 0
                                        or slot - tape.created <= p["sniper_max_age"]):
                signal = True
                kind = "sniper"
            elif p["min_up"] <= up <= p["max_up"] and _momentum_ok(tape):
                if not _creator_blocked(tape, slot, p["mom_no_creator_sell"],
                                        p["mom_creator_cooloff"]):
                    signal = True
                    kind = "mom"
                    SIGNAL_STATS["mom_ok"] += 1
            elif p["dip_enabled"] and _dip_ok(tape, slot,
                                              curve.real_quote_reserves / LAMPORTS):
                signal = True
                kind = "dip"
                SIGNAL_STATS["dip_ok"] += 1
            if not signal:
                continue
            cap = state.max_buy_lamports(mint)
            amount = min(stake, cap)
            if amount < min_buy:
                if kind == "dip":
                    SIGNAL_STATS["dip_skip_cap"] += 1
                continue
            if free < amount + tx:
                if kind == "dip":
                    SIGNAL_STATS["dip_skip_cash"] += 1
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": p["buy_slip_bps"]})
            pending_buys.add(mint)
            free -= amount + tx
            slots_free -= 1

    return orders
