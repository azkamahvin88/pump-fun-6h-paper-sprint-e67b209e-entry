"""Stress harness: rebuild the dev dataset four ways and re-run the strategy.

Families (5 variants each, seeds fixed so the run is reproducible):
  bootstrap - sample the 1222 universe coins with replacement (duplicate
              copies get fresh synthetic mint ids, so the bot sees a new
              universe of the same size drawn from the same coins).
  scale     - multiply every SOL amount of each coin (trade sizes and quote
              reserves) by an independent lognormal(0, 0.1) factor.
  shift     - move each coin's whole life by a uniform(-150, +150) slots.
  blocks    - splice each coin's tape: its middle 40% of trades is replaced
              by a block from another coin, re-based to the coin's own price
              level at the splice point.

Prints each variant's net PnL plus the median and worst per family. This is
the honest robustness check: a strategy whose dev edge lives in a few coins
or a few slots collapses here.
"""
import copy
import hashlib
import math
import random
import sys

sys.path.insert(0, __file__.rsplit("/tools/", 1)[0] + "/tools")
import sim

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _synthetic_mint(mint, k):
    h = hashlib.sha256(f"stress:{mint}:{k}".encode()).digest()
    n = int.from_bytes(h[:24], "big")
    out = []
    while n > 0:
        n, r = divmod(n, 58)
        out.append(B58[r])
    s = "".join(reversed(out)) or "1"
    return (s + "1" * 32)[:32]


def _batches(events, end_slot, sha256):
    batches = []
    for e in events:
        if batches and batches[-1][0] == e["slot"]:
            batches[-1][1].append(e)
        else:
            batches.append((e["slot"], [e]))
    return {"events": events, "batches": batches, "end_slot": end_slot, "sha256": sha256}


def _group_by_coin(events):
    coins = {}
    order = []
    for e in events:
        if e["mint"] not in coins:
            coins[e["mint"]] = []
            order.append(e["mint"])
        coins[e["mint"]].append(e)
    return coins, order


def variant_bootstrap(ds, rng):
    coins, order = _group_by_coin(ds["events"])
    events = []
    for k in range(len(order)):
        src = rng.choice(order)
        new_mint = _synthetic_mint(src, k) if k > 0 and src == order[k] else src
        # give every copy a fresh id except when it is the first occurrence
        # of that source coin; simpler: always remint, keeps ids unique.
        new_mint = _synthetic_mint(src, k)
        for e in coins[src]:
            e2 = dict(e)
            e2["mint"] = new_mint
            events.append(e2)
    events.sort(key=lambda e: e["slot"])
    return _batches(events, ds["end_slot"], ds["sha256"])


def variant_scale(ds, rng):
    coins, order = _group_by_coin(ds["events"])
    events = []
    for mint in order:
        s = math.exp(rng.gauss(0, 0.1))
        for e in coins[mint]:
            e2 = dict(e)
            if "sol_amount" in e2:
                e2["sol_amount"] = str(max(1, round(int(e2["sol_amount"]) * s)))
            for k in ("virtual_quote_reserves", "real_quote_reserves"):
                if k in e2:
                    e2[k] = str(max(1, round(int(e2[k]) * s)))
            events.append(e2)
    events.sort(key=lambda e: e["slot"])
    return _batches(events, ds["end_slot"], ds["sha256"])


def variant_shift(ds, rng):
    coins, order = _group_by_coin(ds["events"])
    events = []
    for mint in order:
        d = rng.randint(-150, 150)
        for e in coins[mint]:
            e2 = dict(e)
            e2["slot"] = e["slot"] + d
            events.append(e2)
    events.sort(key=lambda e: e["slot"])
    return _batches(events, ds["end_slot"], ds["sha256"])


def variant_blocks(ds, rng):
    coins, order = _group_by_coin(ds["events"])
    events = []
    for mint in order:
        evs = coins[mint]
        trades = [e for e in evs if e["event"] == "TradeEvent"]
        if len(trades) < 10:
            events.extend(dict(e) for e in evs)
            continue
        donor_mint = rng.choice(order)
        donor = [e for e in coins[donor_mint] if e["event"] == "TradeEvent"]
        if len(donor) < 10:
            events.extend(dict(e) for e in evs)
            continue
        a = len(trades) // 5
        b = (len(trades) * 3) // 5
        n = min(b - a, len(donor))
        b = a + n
        d0 = rng.randrange(0, len(donor) - n + 1)
        block = donor[d0:d0 + n]
        # re-base donor prices to the recipient's price at the splice point
        p_recv = int(trades[a]["virtual_quote_reserves"]) / int(trades[a]["virtual_token_reserves"])
        p_donor = int(block[0]["virtual_quote_reserves"]) / int(block[0]["virtual_token_reserves"])
        f = p_recv / p_donor if p_donor > 0 else 1.0
        new_trades = [dict(e) for e in trades[:a]]
        for e in block:
            e2 = dict(e)
            e2["mint"] = mint
            e2["slot"] = trades[a]["slot"] + (e["slot"] - block[0]["slot"])
            e2["virtual_quote_reserves"] = str(max(1, round(int(e["virtual_quote_reserves"]) * f)))
            e2["real_quote_reserves"] = str(max(0, round(int(e["real_quote_reserves"]) * f)))
            new_trades.append(e2)
        new_trades.extend(dict(e) for e in trades[b:])
        # keep the create (and complete) events, merge with the new trade list
        merged = []
        ti = 0
        for e in evs:
            if e["event"] == "TradeEvent":
                merged.append(new_trades[ti])
                ti += 1
            else:
                merged.append(dict(e))
        events.extend(merged)
    events.sort(key=lambda e: e["slot"])
    return _batches(events, ds["end_slot"], ds["sha256"])


FAMILIES = {
    "bootstrap": variant_bootstrap,
    "scale": variant_scale,
    "shift": variant_shift,
    "blocks": variant_blocks,
}


def main():
    ds = sim.load_dataset()
    seed = sim.phase_seed("u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e", "dev", ds["sha256"])
    hello = sim.make_hello(seed)
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    all_nets = []
    for family, fn in FAMILIES.items():
        nets = []
        for i in range(n):
            rng = random.Random(hash((family, i)) & 0xFFFFFFFF)
            vds = fn(ds, rng)
            bot = sim.load_strategy()
            r = sim.simulate(vds, hello, bot)
            nets.append(sim.sol(r.net_pnl))
            print(f"{family} #{i}: net {sim.sol(r.net_pnl):+.4f} trips {len(r.trips)} dd {r.max_dd:.3f}", flush=True)
        nets_s = sorted(nets)
        print(f"{family}: median {nets_s[len(nets_s)//2]:+.4f} worst {nets_s[0]:+.4f} best {nets_s[-1]:+.4f}")
        all_nets.extend(nets)
    all_nets.sort()
    print(f"ALL {len(all_nets)} stress runs: median {all_nets[len(all_nets)//2]:+.4f} "
          f"worst {all_nets[0]:+.4f} best {all_nets[-1]:+.4f} "
          f"positive {sum(1 for x in all_nets if x > 0)}/{len(all_nets)}")


if __name__ == "__main__":
    main()
