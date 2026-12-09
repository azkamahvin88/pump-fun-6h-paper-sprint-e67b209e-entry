"""Faithful Python port of the kit's local replay engine (baselines/pilot/momentum/tools/sim.ts).

Drives the REAL strategy module (repo root strategy.py) through the REAL vendor shim
(vendor/makefun_bot.py), so numbers here should match `grade-local` for the same strategy.
Used only for offline sweeps; the graded bot never imports this file.
"""
import gzip
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KIT = Path.home() / "workspace/makefun/kit-e67b209e/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e-kit"
sys.path.insert(0, str(REPO / "vendor"))
import makefun_bot  # noqa: E402

BPS = 10_000
MASK = (1 << 64) - 1
GAMMA = 0x9E3779B97F4A7C15
FAILED_TX = 0x6661696C65642D74
PUBLIC_FAIL_KEY = 0x6661696C2D6B6579


def mix64(z0):
    z = z0 & MASK
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return z ^ (z >> 31)


def keyed_u64(seed, *parts):
    h = mix64((seed + GAMMA) & MASK)
    for p in parts:
        h = mix64((h ^ (p & MASK)) + GAMMA)
    return h


def ceil_div(a, b):
    return (a + b - 1) // b


def fee_of(amount, bps):
    return ceil_div(amount * bps, BPS)


def sell_quote_out(t, s):
    return (t * s["vq"]) // (s["vt"] + t)


def buy_quote_in_for_tokens(t, s):
    return (t * s["vq"]) // (s["vt"] - t) + 1


def buy_tokens_out_for_quote(q, s):
    return 0 if q <= 1 else ((q - 1) * s["vt"]) // (s["vq"] + q - 1)


def quote_buy_exact_in(spend, s, bps):
    net0 = (spend * BPS) // (BPS + bps[0] + bps[1])
    fee = fee_of(net0, bps[0])
    creator_fee = fee_of(net0, bps[1])
    over = net0 + fee + creator_fee - spend
    if over < 0:
        over = 0
    q0 = net0 - over
    t = buy_tokens_out_for_quote(q0, s)
    if t > s["rt"]:
        tc = s["rt"]
        if tc == 0:
            return (0, 0, 0)
        q = buy_quote_in_for_tokens(tc, s)
        return (q, tc, q + fee_of(q, bps[0]) + fee_of(q, bps[1]))
    return (q0, t, q0 + fee + creator_fee)


def quote_sell(t, s, bps):
    q = sell_quote_out(t, s)
    return (q, q - fee_of(q, bps[0]) - fee_of(q, bps[1]))


def load_dataset(kit=KIT):
    man = json.loads((kit / "dataset/manifest.json").read_text())
    files = [f["path"] for f in man["files"]]
    evs = []
    for p in files:
        with gzip.open(kit / "dataset" / p, "rt") as f:
            for line in f:
                if line.strip():
                    evs.append(json.loads(line))
    mod, res = man["universe"]["sample"]["modulus"], man["universe"]["sample"]["residue"]
    excl = set(x["mint"] for x in (man.get("excluded_mints") or []))
    members, out = set(), []
    for e in evs:
        if e["event"] == "CreateEvent" and e["mint"] not in members:
            h = int.from_bytes(hashlib.sha256(e["mint"].encode()).digest(), "big")
            if (e["quote_mint"] == "11111111111111111111111111111111"
                    and not e.get("is_mayhem_mode") and not e.get("is_cashback_enabled")
                    and e["mint"] not in excl and h % mod == res):
                members.add(e["mint"])
        if e["mint"] in members:
            out.append(e)
    batches = []
    for e in out:
        if batches and batches[-1][0] == e["slot"]:
            batches[-1][1].append(e)
        else:
            batches.append((e["slot"], [e]))
    end_slot = man["window"]["end_slot"]
    return {"events": out, "batches": batches, "end_slot": end_slot,
            "sha256": man["dataset_sha256"]}


def phase_seed(competition, phase, dataset_sha):
    h = hashlib.sha256(f"agent-fun/seed/v1\0{competition}\0{phase}\0{dataset_sha}".encode()).hexdigest()
    return str(int(h[:16], 16))


def make_hello(seed):
    return {
        "type": "hello", "protocol": "agent-fun/replay/v2", "seed": seed,
        "universe": {"program": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P", "quote": "SOL",
                     "mayhem": "excluded", "exclude_cashback": True,
                     "sample": {"hash": "sha256", "modulus": 16, "residue": 0}},
        "capital": {"lamports": "10000000000"},
        "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                 "max_orders_per_batch": 16, "shorts": False, "leverage": False},
        "latency_slots": 2,
        "fees": {"protocol_bps_fallback": 95, "creator_bps_fallback": 30,
                 "base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                 "failed_tx_bps": 200},
    }


def load_strategy(params=None):
    spec = importlib.util.spec_from_file_location("strategy", str(REPO / "strategy.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if params is not None and hasattr(mod, "set_params"):
        mod.set_params(params)
    return mod


class SimResult:
    pass


def simulate(ds, hello, bot, fail_key="default", fee_mult=1):
    if fail_key == "default":
        fail_key = keyed_u64(int(hello["seed"]), PUBLIC_FAIL_KEY)
    mult = fee_mult
    tx_fee = (int(hello["fees"]["base_fee_lamports"]) + int(hello["fees"]["priority_fee_lamports"])) * mult
    latency = hello["latency_slots"]
    caps = hello["caps"]
    mints = {}          # mint -> dict(state vq/vt/rq/rt, state_slot, last_trade, last_trade_slot, complete, offset)
    pending = []        # dicts
    used_ids = set()
    positions = {}      # mint -> [tokens, cost]
    start_cash = int(hello["capital"]["lamports"])
    cash = start_cash
    undelivered = []
    seq = 0
    close_counter = 0
    spent_seq = -1
    spent_by_mint = {}
    fills = rejected = failed = 0
    reject_reasons = {}
    filled_mints = set()
    per_mint = {}
    open_pnl = {}
    trips = []
    peak = start_cash
    max_dd = 0.0

    def flow(mint, d):
        per_mint[mint] = per_mint.get(mint, 0) + d
        o = open_pnl.get(mint)
        if o is not None:
            o["pnl"] += d

    def close_trip(mint, slot, why="sell"):
        o = open_pnl.pop(mint, None)
        if o is not None:
            trips.append({"mint": mint, "open": o["open"], "close": slot, "pnl": o["pnl"], "why": why})

    def reserves(m):
        return offset_reserves(m["state"], m["offset"])

    def offset_reserves(r, off):
        num, den = 1, 1
        if off["tokens"] > r["rt"]:
            num, den = r["rt"], off["tokens"]
        if off["quote"] < 0 and r["rq"] * den < num * (-off["quote"]):
            num, den = r["rq"], -off["quote"]
        def scale(x):
            if num == den:
                return x
            return (x * num) // den if x >= 0 else -((-x * num) // den)
        q, t = scale(off["quote"]), scale(off["tokens"])
        return {"vq": r["vq"] + q, "rq": r["rq"] + q, "vt": r["vt"] - t, "rt": r["rt"] - t}

    def fees_for(landing):
        if landing is not None and int(landing["fee_basis_points"]) > 0:
            return (int(landing["fee_basis_points"]) * mult,
                    int(landing["creator_fee_basis_points"]) * mult)
        return (int(hello["fees"]["protocol_bps_fallback"]) * mult,
                int(hello["fees"]["creator_bps_fallback"]) * mult)

    def impact(m, is_buy, q, t):
        if is_buy:
            m["offset"]["quote"] += q
            m["offset"]["tokens"] += t
        else:
            m["offset"]["quote"] -= q
            m["offset"]["tokens"] -= t

    def close_quote(m, tokens, s=None):
        if s is None:
            s = reserves(m)
        bps = fees_for(m["last_trade"])
        q, proceeds = quote_sell(tokens, s, bps)
        if q > s["rq"]:
            q = s["rq"]
        proceeds = q - fee_of(q, bps[0]) - fee_of(q, bps[1])
        net = proceeds - tx_fee
        return {"q": q, "proceeds": proceeds, "net": net, "abandon": net <= 0}

    def equity_now():
        e = cash
        for mint, p in positions.items():
            c = close_quote(mints[mint], p[0])
            if not c["abandon"]:
                e += c["net"]
        return e

    def push_equity(e):
        nonlocal peak, max_dd
        if e > peak:
            peak = e
        dd = (peak - e) / peak
        if dd > max_dd:
            max_dd = dd

    def do_fill(p, status, reason, quote, tokens):
        nonlocal rejected, failed, fills
        if status == "rejected":
            rejected += 1
            reject_reasons[reason] = reject_reasons.get(reason, 0) + 1
        if status == "failed":
            failed += 1
        if status == "filled":
            fills += 1
            filled_mints.add(p["order"]["mint"])
        undelivered.append({
            "client_id": p["order"]["client_id"], "mint": p["order"]["mint"],
            "side": p["order"]["side"], "status": status, "reason": reason,
            "decided_slot": p["decided_slot"], "slot": p["fill_slot"],
            "quote_lamports": str(quote), "token_amount": str(tokens),
            "fee_lamports": "0",
            "tx_fee_lamports": "0" if status == "rejected" else str(tx_fee),
            "fee_fallback": False,
        })

    def open_count():
        return sum(1 for p in positions.values() if p[0] > 0)

    def is_failed(p):
        return (fail_key is not None
                and keyed_u64(fail_key, FAILED_TX, p["seq"], p["index"]) % 10000
                < int(hello["fees"]["failed_tx_bps"]))

    def resolve(p):
        nonlocal cash
        if p["reject"] is not None:
            return do_fill(p, "rejected", p["reject"], 0, 0)
        m = mints[p["order"]["mint"]]
        if m["complete"]:
            return do_fill(p, "rejected", "token_complete", 0, 0)
        landing = m["last_trade"] if m["last_trade_slot"] == p["fill_slot"] else None
        bps = fees_for(landing)
        slip = int(p["order"]["max_slippage_bps"])
        decision = p["decision"]
        s = reserves(m)
        if p["order"]["side"] == "sell":
            pos = positions.get(p["order"]["mint"])
            t = int(p["order"]["token_amount"])
            if pos is None or pos[0] < t:
                return do_fill(p, "rejected", "insufficient_tokens", 0, 0)
            sq_q, sq_proceeds = quote_sell(t, s, bps)
            if sq_q > s["rq"]:
                return do_fill(p, "rejected", "max_order_size", 0, 0)
            if sq_proceeds <= 0:
                return do_fill(p, "rejected", "zero_amount", 0, 0)
            exp_q, exp_proceeds = quote_sell(t, decision, bps)
            if sq_proceeds * BPS < exp_proceeds * (BPS - slip):
                return do_fill(p, "rejected", "max_slippage", 0, 0)
            if cash < tx_fee:
                return do_fill(p, "rejected", "insufficient_cash", 0, 0)
            if is_failed(p):
                cash -= tx_fee
                flow(p["order"]["mint"], -tx_fee)
                return do_fill(p, "failed", None, 0, 0)
            cash += sq_proceeds - tx_fee
            flow(p["order"]["mint"], sq_proceeds - tx_fee)
            removed = pos[1] if pos[0] == t else (pos[1] * t) // pos[0]
            pos[0] -= t
            pos[1] -= removed
            impact(m, False, sq_q, t)
            if pos[0] == 0:
                del positions[p["order"]["mint"]]
                close_trip(p["order"]["mint"], p["fill_slot"], "sell")
            return do_fill(p, "filled", None, sq_proceeds, t)
        spend = int(p["order"]["quote_lamports"])
        held = positions.get(p["order"]["mint"])
        if (held is None or held[0] == 0) and open_count() >= caps["max_open_positions"]:
            return do_fill(p, "rejected", "max_open_positions", 0, 0)
        nonlocal_spent = p["seq"]
        if spent_seq != p["seq"]:
            pass
        # handled via closure vars below (see resolve_buy below)
        return resolve_buy(p, m, bps, slip, decision, s, spend)

    def resolve_buy(p, m, bps, slip, decision, s, spend):
        nonlocal cash, spent_seq
        if spent_seq != p["seq"]:
            spent_seq = p["seq"]
            spent_by_mint.clear()
        total = spent_by_mint.get(p["order"]["mint"], 0) + spend
        if total * BPS > decision["rq"] * caps["max_order_bps_of_real_reserve"]:
            return do_fill(p, "rejected", "max_order_size", 0, 0)
        spent_by_mint[p["order"]["mint"]] = total
        bq_q, bq_t, bq_paid = quote_buy_exact_in(spend, s, bps)
        if bq_t == 0:
            return do_fill(p, "rejected", "zero_amount", 0, 0)
        exp_q, exp_t, exp_paid = quote_buy_exact_in(spend, decision, bps)
        if bq_t * BPS < exp_t * (BPS - slip):
            return do_fill(p, "rejected", "max_slippage", 0, 0)
        if cash < spend + tx_fee:
            return do_fill(p, "rejected", "insufficient_cash", 0, 0)
        if is_failed(p):
            cash -= tx_fee
            flow(p["order"]["mint"], -tx_fee)
            return do_fill(p, "failed", None, 0, 0)
        cash -= bq_paid + tx_fee
        pos = positions.get(p["order"]["mint"])
        opening = pos is None or pos[0] == 0
        if pos is None:
            pos = [0, 0]
            positions[p["order"]["mint"]] = pos
        if opening:
            open_pnl[p["order"]["mint"]] = {"pnl": 0, "open": p["fill_slot"]}
        flow(p["order"]["mint"], -(bq_paid + tx_fee))
        pos[0] += bq_t
        pos[1] += bq_paid
        impact(m, True, bq_q, bq_t)
        return do_fill(p, "filled", None, bq_paid, bq_t)

    def force_close(mint, why, slot):
        nonlocal cash, close_counter
        pos = positions[mint]
        m = mints[mint]
        c = close_quote(m, pos[0])
        n = close_counter
        close_counter += 1
        kind = "writeoff" if c["abandon"] else why
        if not c["abandon"]:
            cash += c["net"]
            flow(mint, c["net"])
            impact(m, False, c["q"], pos[0])
        undelivered.append({
            "client_id": f"_{kind}_{n}", "mint": mint, "side": "sell",
            "status": "filled", "reason": None, "decided_slot": slot, "slot": slot,
            "quote_lamports": "0" if c["abandon"] else str(c["proceeds"]),
            "token_amount": str(pos[0]), "fee_lamports": "0",
            "tx_fee_lamports": "0" if c["abandon"] else str(tx_fee),
            "fee_fallback": False,
        })
        del positions[mint]
        close_trip(mint, slot, why)

    def account():
        return {"cash_lamports": str(cash),
                "positions": [{"mint": mint, "token_amount": str(p[0]), "cost_lamports": str(p[1])}
                              for mint, p in sorted(positions.items())]}

    def marks():
        want = set(positions.keys())
        for p in pending:
            if p["order"]["mint"] in mints:
                want.add(p["order"]["mint"])
        out = []
        for mint in sorted(want):
            m = mints[mint]
            s = reserves(m)
            out.append({"mint": mint, "slot": m["state_slot"],
                        "virtual_token_reserves": str(s["vt"]),
                        "virtual_quote_reserves": str(s["vq"]),
                        "real_token_reserves": str(s["rt"]),
                        "real_quote_reserves": str(s["rq"])})
        return out

    state = makefun_bot.BotState(hello)
    if hasattr(bot, "on_hello"):
        bot.on_hello(state)
    for (x, events) in ds["batches"]:
        while pending and pending[0]["fill_slot"] < x:
            resolve(pending.pop(0))
        completed = []
        for e in events:
            if e["event"] == "CreateEvent":
                mints[e["mint"]] = {
                    "state": {"vq": int(e["virtual_quote_reserves"]), "vt": int(e["virtual_token_reserves"]),
                              "rq": 0, "rt": int(e["real_token_reserves"])},
                    "state_slot": x, "last_trade": None, "last_trade_slot": -1,
                    "complete": False, "offset": {"quote": 0, "tokens": 0}}
            elif e["event"] == "TradeEvent":
                m = mints[e["mint"]]
                m["state"] = {"vq": int(e["virtual_quote_reserves"]), "vt": int(e["virtual_token_reserves"]),
                              "rq": int(e["real_quote_reserves"]), "rt": int(e["real_token_reserves"])}
                m["state_slot"] = x
                m["last_trade"] = e
                m["last_trade_slot"] = x
            else:
                mints[e["mint"]]["complete"] = True
                completed.append(e["mint"])
        for mint in completed:
            if mint in positions:
                force_close(mint, "complete", x)
        while pending and pending[0]["fill_slot"] == x:
            resolve(pending.pop(0))
        batch = {"type": "batch", "seq": seq, "slot": x, "events": events,
                 "marks": marks(), "fills": undelivered, "account": account()}
        undelivered = []
        push_equity(equity_now())
        state.apply_batch(batch)
        orders = state.to_orders(bot.on_batch(state, batch))
        state.record_orders(orders)
        for index, order in enumerate(orders):
            reject = None
            amount = order["quote_lamports"] if order["side"] == "buy" else order["token_amount"]
            if index >= caps["max_orders_per_batch"]:
                reject = "max_orders_per_batch"
            elif order["client_id"] in used_ids:
                reject = "duplicate_client_id"
            elif amount == "0":
                reject = "zero_amount"
            elif order["mint"] not in mints:
                reject = "not_in_universe"
            used_ids.add(order["client_id"])
            m = mints.get(order["mint"])
            pending.append({"order": order, "seq": seq, "index": index,
                            "decided_slot": x, "fill_slot": x + latency,
                            "reject": reject,
                            "decision": reserves(m) if m else None})
        seq += 1
    while pending:
        p = pending.pop(0)
        if p["fill_slot"] > ds["end_slot"]:
            do_fill(p, "rejected", "after_end", 0, 0)
        else:
            resolve(p)
    for mint in sorted(list(positions.keys())):
        force_close(mint, "flatten", ds["end_slot"])
    push_equity(cash)

    r = SimResult()
    r.net_pnl = cash - start_cash
    r.fills = fills
    r.mints = len(filled_mints)
    r.rejected = rejected
    r.failed = failed
    r.max_dd = max_dd
    r.trips = trips
    r.per_mint = per_mint
    r.reject_reasons = reject_reasons
    return r


def sol(x):
    return x / 1e9


def summarize(r, label=""):
    trips = r.trips
    wins = [t for t in trips if t["pnl"] > 0]
    # round trips >= 0.01 SOL buy: approximate by trips whose pnl magnitude + costs... use per-mint buys>=0.01
    # (exact guardrail computed by grader; here count trips)
    pm = sorted(r.per_mint.values())
    med = pm[len(pm) // 2] / 1e9 if pm else 0
    pos = sum(1 for v in pm if v > 0)
    print(f"{label} net {sol(r.net_pnl):+.4f} SOL fills {r.fills} coins {r.mints} "
          f"trips {len(trips)} wins {len(wins)} ({len(wins)/max(1,len(trips)):.2f}) "
          f"dd {r.max_dd:.3f} rej {r.rejected} {r.reject_reasons} failed {r.failed} "
          f"per-coin median {med:+.4f} SOL, {pos}/{len(pm)} coins positive")
    return r


if __name__ == "__main__":
    import sys
    ds = load_dataset()
    seed = phase_seed("u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e", "dev", ds["sha256"])
    hello = make_hello(seed)
    bot = load_strategy()
    r = simulate(ds, hello, bot)
    summarize(r, "dev")
