"""Sweep PARAMS combos through the local sim (dataset loaded once).

Usage: python3 tools/sweep.py <grid.json>   grid.json = list of param dicts
Prints one line per combo, sorted by net PnL desc.
"""
import sys, json, time
sys.path.insert(0, __file__.rsplit("/tools/", 1)[0] + "/tools")
import sim

if __name__ == "__main__":
    grid = json.load(open(sys.argv[1]))
    ds = sim.load_dataset()
    seed = sim.phase_seed("u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e", "dev", ds["sha256"])
    hello = sim.make_hello(seed)
    rows = []
    t0 = time.time()
    for params in grid:
        bot = sim.load_strategy(params)
        r = sim.simulate(ds, hello, bot)
        pm = sorted(r.per_mint.values())
        med = pm[len(pm)//2]/1e9 if pm else 0
        pos = sum(1 for v in pm if v > 0)
        wins = sum(1 for t in r.trips if t["pnl"] > 0)
        rows.append((r.net_pnl, params, r.fills, len(r.trips), wins, r.max_dd, med, pos, len(pm)))
        print(f"net {sim.sol(r.net_pnl):+.4f} trips {len(r.trips)} win {wins/max(1,len(r.trips)):.2f} "
              f"dd {r.max_dd:.3f} med {med:+.4f} pos {pos}/{len(pm)} :: {json.dumps(params)}", flush=True)
    print(f"--- {len(grid)} combos in {time.time()-t0:.0f}s ---")
    rows.sort(key=lambda x: -x[0])
    print("BEST:", json.dumps(rows[0][1]), f"net {sim.sol(rows[0][0]):+.4f}")
