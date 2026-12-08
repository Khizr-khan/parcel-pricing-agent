"""One-time setup: list rates from FedEx Excel -> CSV, and made-up 2026 shipments (single-piece only)."""
import sys, numpy as np, pandas as pd, openpyxl

def rates(xlsx):
    rows = list(openpyxl.load_workbook(xlsx, read_only=True)["2026 Ground & FHD rates"].iter_rows(values_only=True))
    out = []
    for r in rows[6:156]:                                   # 1..150 lb; zones 2..8 in columns 1..7
        lb = 1 if r[0] == "1 lb." else 2 if r[0] == "2 lbs." else int(r[0])
        out.append([lb] + list(r[1:8]))
    pd.DataFrame(out, columns=["lb"] + [f"z{z}" for z in range(2, 9)]).to_csv("list_rates_2026.csv", index=False)

def shipments():
    rng = np.random.default_rng(7)
    hol = pd.to_datetime(["2026-01-01","2026-05-25","2026-07-03","2026-09-07","2026-11-26","2026-12-25"])
    days = pd.bdate_range("2026-01-01", "2026-12-31").difference(hol)
    assert len(days) == 255                                  # operating days
    ADV = {"OB/3P SP": 18, "IB/RB SP": 7, "FHD": 45}
    season = {1:1.0,2:.9,3:.95,4:.95,5:1.0,6:.95,7:.9,8:.95,9:1.0,10:1.05,11:1.3,12:1.45}
    zones, zp = [2,3,4,5,6,7,8], [.08,.12,.18,.22,.16,.14,.10]
    rows = []
    for d in days:
        for prod, adv in ADV.items():
            f = season[d.month] * (1.3 if prod.startswith("IB") and d.month == 1 else 1)
            for _ in range(rng.poisson(adv * f)):
                lb = rng.lognormal(np.log(3 if prod == "FHD" else 5), .9)
                rows.append((d.date(), prod, rng.choice(zones, p=zp), float(np.clip(round(lb, 1), .5, 150))))
    df = pd.DataFrame(rows, columns=["ship_date", "product", "zone", "actual_lb"])
    v = df.actual_lb * rng.uniform(140, 260, len(df))       # box volume follows weight
    L = np.clip(v ** (1/3) * rng.uniform(1.1, 1.6, len(df)), 6, 70)
    W = np.sqrt(v / L) * rng.uniform(.8, 1.1, len(df))
    df["L_in"], df["W_in"] = L.round().astype(int), np.maximum(W.round(), 2).astype(int)
    df["H_in"] = np.maximum((v / (df.L_in * df.W_in)).round(), 2).astype(int)
    df["residential"] = df["product"] == "FHD"
    p = np.where(df.residential.values[:, None], [.12, .05, .01], [.06, .02, .0])
    u = rng.random(len(df))
    df["das_type"] = np.select([u < p[:,0], u < p[:,0]+p[:,1], u < p[:,:3].sum(1)],
                               ["DAS", "DAS Extended", "DAS Remote"], "none")
    df.insert(0, "package_id", [f"P{i:06d}" for i in range(1, len(df) + 1)])
    df.to_csv("shipments_2026.csv", index=False)
    print(df["product"].value_counts().to_string())

if __name__ == "__main__":
    rates(sys.argv[1]); shipments()
