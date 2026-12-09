"""Run the strategy through the local sim on the dev dataset.

Usage: PYTHONHASHSEED=0 python3 tools/run.py [--params '{"tp":0.15}'] [--nofail] [--trips]
"""
import sys, json
sys.path.insert(0, __file__.rsplit("/tools/", 1)[0] + "/tools")
import sim

if __name__ == "__main__":
    params = {}
    nofail = False
    trips = False
    for a in sys.argv[1:]:
        if a.startswith("--params="):
            params = json.loads(a[len("--params="):])
        elif a == "--nofail":
            nofail = True
        elif a == "--trips":
            trips = True
    ds = sim.load_dataset()
    seed = sim.phase_seed("u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e", "dev", ds["sha256"])
    hello = sim.make_hello(seed)
    bot = sim.load_strategy(params if params else None)
    r = sim.simulate(ds, hello, bot, fail_key=None if nofail else "default")
    sim.summarize(r, "dev" + (" nofail" if nofail else ""))
    # guardrail proxy: distinct mints with round-trip buy >= 0.01 SOL.
    # Trips here are per position close; count distinct mints whose trips exist.
    # (Exact guardrail is computed by the grader from fills; buy size is stake>=0.01
    #  by construction, so trips count ~ guardrail coins.)
    print("distinct trip mints:", len(set(t["mint"] for t in r.trips)))
    if trips:
        for t in sorted(r.trips, key=lambda t: t["pnl"]):
            print(t["mint"][:12], t["close"] - t["open"], f"{sim.sol(t['pnl']):+.4f}")
