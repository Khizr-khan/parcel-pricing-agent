"""Pricing engine (POC). Public 2026 FedEx Ground/FHD list rates and surcharges;
made-up contract and cost model. All money is per package unless named 'total'."""
import copy
import numpy as np
import pandas as pd

DAYS = 255
PRODUCTS = ["OB/3P SP", "IB/RB SP", "FHD"]
ZONES = [2, 3, 4, 5, 6, 7, 8]
BANDS = ["Zone 2", "Zones 3-4", "Zones 5-6", "Zones 7-8"]

# ---------- public 2026 surcharges (list amounts, by zone band) ----------
SURCHARGES = {
    "Residential delivery (FHD)": [6.45] * 4,
    "DAS Commercial":             [4.45] * 4,
    "DAS Extended Commercial":    [5.55] * 4,
    "DAS Residential":            [6.60] * 4,
    "DAS Extended Residential":   [8.80] * 4,
    "DAS Remote":                 [16.75] * 4,
    "AHS Dimension":              [29.50, 32.75, 38.50, 40.75],
    "AHS Weight":                 [46.00, 50.25, 56.25, 58.75],
    "Oversize":                   [255, 275, 320, 330],
}

# ---------- made-up starting contract (the levers) ----------
def _grid(base, step=2.0):
    """Discount % by weight break; lighter breaks get a little less. base = [z2..z8]."""
    breaks = [(1, 5), (6, 10), (11, 20), (21, 50), (51, 150)]
    out = []
    for i, (a, b) in enumerate(breaks):
        adj = step * (i - 2)
        out.append({"from_lb": a, "to_lb": b, **{f"z{z}": round(max(base[k] + adj, 0), 1) for k, z in enumerate(ZONES)},
                    "locked": False})
    return out

DEFAULT_CONTRACT = {
    "fuel_pct": 25.0,
    "min_charge": {"OB/3P SP": 10.50, "IB/RB SP": 10.50, "FHD": 10.00},
    "discounts": {
        "OB/3P SP": _grid([32, 35, 35, 38, 38, 40, 40]),
        "IB/RB SP": _grid([25, 28, 28, 30, 30, 32, 32]),
        "FHD":      _grid([28, 30, 30, 33, 33, 36, 36]),
    },
    "reductions": {"Residential delivery (FHD)": 40.0, "DAS Commercial": 30.0, "DAS Extended Commercial": 30.0,
                   "DAS Residential": 30.0, "DAS Extended Residential": 30.0, "DAS Remote": 0.0,
                   "AHS Dimension": 10.0, "AHS Weight": 10.0, "Oversize": 0.0},
}

def new_contract():
    return copy.deepcopy(DEFAULT_CONTRACT)

# ---------- made-up cost model, per package (calibrated: default contract ~10% operating margin) ----------
COST = {"pickup": {"OB/3P SP": 1.8, "IB/RB SP": 3.0, "FHD": 1.8},
        "linehaul_fixed": 1.2, "linehaul_per_lb_zone": 0.135,
        "delivery": {"commercial": 3.0, "residential": 8.3},
        "delivery_das": {"none": 0, "DAS": 4.0, "DAS Extended": 6.5, "DAS Remote": 15.0},
        "delivery_ahs": 40.0, "delivery_oversize": 200.0, "other": 0.9, "fixed": 2.4}


def zone_band(z):
    return np.select([z == 2, z <= 4, z <= 6], [0, 1, 2], 3)


def prepare(shipments: pd.DataFrame, list_rates: pd.DataFrame) -> pd.DataFrame:
    """Everything that does NOT depend on the contract: billable weight, list base, list surcharges, costs."""
    d = shipments.copy()
    s = np.sort(d[["L_in", "W_in", "H_in"]].values, axis=1)[:, ::-1]
    girth, cube = s[:, 0] + 2 * (s[:, 1] + s[:, 2]), s.prod(axis=1)
    d["oversize"] = (s[:, 0] > 96) | (girth > 130)
    d["ahs_dim"] = ~d.oversize & ((s[:, 0] > 48) | (s[:, 1] > 30) | (cube > 10368))
    d["ahs_wt"] = ~d.oversize & (d.actual_lb > 50)
    d["dim_lb"] = np.ceil(cube / 139).astype(int)
    lb = np.maximum(np.ceil(d.actual_lb).astype(int), d.dim_lb)
    lb = np.where(d.ahs_dim, np.maximum(lb, 40), lb)            # AHS-dimension minimum billable weight
    lb = np.where(d.oversize, np.maximum(lb, 90), lb)            # oversize minimum billable weight
    d["billable_lb"] = np.minimum(lb, 150)
    table = list_rates.set_index("lb")[[f"z{z}" for z in ZONES]].values   # [lb-1, zone-2]
    d["gross"] = table[d.billable_lb - 1, d.zone - 2]
    band = zone_band(d.zone.values)
    d["band"] = band

    # list surcharges: up to one of each kind per package
    d["resi_name"] = np.where(d.residential, "Residential delivery (FHD)", "")
    d["das_name"] = np.select(
        [d.das_type == "DAS Remote", d.das_type == "none"], ["DAS Remote", ""],
        np.where(d.das_type == "DAS",
                 np.where(d.residential, "DAS Residential", "DAS Commercial"),
                 np.where(d.residential, "DAS Extended Residential", "DAS Extended Commercial")))
    ahs_d = np.array(SURCHARGES["AHS Dimension"])[band] * d.ahs_dim
    ahs_w = np.array(SURCHARGES["AHS Weight"])[band] * d.ahs_wt
    d["hand_name"] = np.select([d.oversize, ahs_w >= ahs_d, ahs_d > 0], ["Oversize", "AHS Weight", "AHS Dimension"], "")
    d.loc[(ahs_w == 0) & (ahs_d == 0) & ~d.oversize, "hand_name"] = ""   # only the highest handling charge applies
    for col in ["resi", "das", "hand"]:
        names = d[f"{col}_name"]
        d[f"{col}_list"] = [SURCHARGES[n][b] if n else 0.0 for n, b in zip(names, band)]

    k = COST
    d["c_pickup"] = d["product"].map(k["pickup"])
    d["c_linehaul"] = k["linehaul_fixed"] + k["linehaul_per_lb_zone"] * d.billable_lb * d.zone
    d["c_delivery"] = (np.where(d.residential, k["delivery"]["residential"], k["delivery"]["commercial"])
                       + d.das_type.map(k["delivery_das"])
                       + np.where(d.ahs_dim | d.ahs_wt, k["delivery_ahs"], 0)
                       + np.where(d.oversize, k["delivery_oversize"], 0))
    d["c_other"] = k["other"]
    d["c_var"] = d.c_pickup + d.c_linehaul + d.c_delivery + d.c_other
    d["c_fixed"] = k["fixed"]
    d["c_total"] = d.c_var + d.c_fixed
    d["prod_idx"] = d["product"].map({p: i for i, p in enumerate(PRODUCTS)})
    return d


def check_breaks(rows):
    """Return a list of problems with a product's weight breaks (gaps, overlaps, bad values)."""
    problems, covered = [], np.zeros(151, int)
    for r in rows:
        a, b = int(r["from_lb"]), int(r["to_lb"])
        if not (1 <= a <= b <= 150):
            problems.append(f"break {a}-{b} lb is not inside 1-150 lb")
            continue
        covered[a:b + 1] += 1
        for z in ZONES:
            if not (0 <= float(r[f"z{z}"]) <= 90):
                problems.append(f"break {a}-{b} lb, zone {z}: discount must be 0-90%")
    gaps = [lb for lb in range(1, 151) if covered[lb] == 0]
    overlaps = [lb for lb in range(1, 151) if covered[lb] > 1]
    if gaps:
        problems.append(f"no discount for {len(gaps)} weights (e.g. {gaps[0]} lb) -> 0% used")
    if overlaps:
        problems.append(f"{len(overlaps)} weights are in more than one break (e.g. {overlaps[0]} lb) -> last row wins")
    return problems


def break_index(prep, contract):
    """Row number of each package's weight break in its product's grid (-1 = no break covers it)."""
    idx = np.full(len(prep), -1)
    for p in PRODUCTS:
        m = (prep["product"] == p).values
        for i, r in enumerate(contract["discounts"][p]):
            idx[m & (prep.billable_lb.values >= int(r["from_lb"])) & (prep.billable_lb.values <= int(r["to_lb"]))] = i
    return idx


def discount_matrix(contract):
    """[product, lb 0..150, zone 0..8] -> discount fraction."""
    m = np.zeros((len(PRODUCTS), 151, 9))
    for i, p in enumerate(PRODUCTS):
        for r in contract["discounts"][p]:
            a, b = max(int(r["from_lb"]), 1), min(int(r["to_lb"]), 150)
            for z in ZONES:
                m[i, a:b + 1, z] = min(max(float(r[f"z{z}"]), 0), 90) / 100
    return m


def price(prep: pd.DataFrame, contract) -> pd.DataFrame:
    """Apply a contract to prepared shipments. Returns per-package revenue lines."""
    d = prep
    pct = discount_matrix(contract)[d.prod_idx.values, d.billable_lb.values, d.zone.values]
    floor = d["product"].map(contract["min_charge"]).values
    net = np.maximum(d.gross.values * (1 - pct), floor)          # revenue = max(minimum, rate after discount)
    red = {n: v / 100 for n, v in contract["reductions"].items()}
    esc = sum(d[f"{c}_list"].values * (1 - d[f"{c}_name"].map(red).fillna(0).values) for c in ["resi", "das", "hand"])
    out = pd.DataFrame({"product": d["product"].values, "gross": d.gross.values, "incentive": d.gross.values - net,
                        "net": net, "esc": esc})
    out["at_min"] = d.gross.values * (1 - pct) < floor            # minimum charge used instead of discounted rate
    out["fsc"] = (out.net + out.esc) * contract["fuel_pct"] / 100
    out["total_rev"] = out.net + out.esc + out.fsc
    for c in ["c_pickup", "c_delivery", "c_linehaul", "c_other", "c_var", "c_fixed", "c_total"]:
        out[c] = d[c].values
    return out


LINES = [("gross", "Gross revenue"), ("incentive", "Effective incentive"), ("net", "Net revenue"),
         ("esc", "ESC revenue"), ("fsc", "FSC revenue"), ("total_rev", "Total revenue"),
         ("c_pickup", "Pickup cost"), ("c_delivery", "Delivery cost"), ("c_linehaul", "Linehaul cost"),
         ("c_other", "Other cost"), ("c_var", "Total variable cost"), ("c_fixed", "Fixed cost"), ("c_total", "Total cost")]


def pnl(priced: pd.DataFrame, products=None, mask=None) -> dict:
    """P&L for the selected products (and optional package filter), rolled up: per-package lines, margins, totals."""
    x = priced if not products else priced[priced["product"].isin(products)]
    if mask is not None:
        x = x[np.asarray(mask)[x.index]]
    n = len(x)
    if n == 0:
        return None
    t = {k: float(x[k].sum()) for k, _ in LINES}
    r = {"Packages": n, "ADV (pkgs/day)": n / DAYS, "Packages at minimum": int(x.at_min.sum())}
    r.update({f"{lab} /pkg": t[k] / n for k, lab in LINES})
    # effective incentive = (gross - max(min, rate after discount)) / gross, summed over packages
    r["Effective incentive %"] = 100 * t["incentive"] / t["gross"]
    r["Contribution margin %"] = 100 * (t["total_rev"] - t["c_var"]) / t["total_rev"]
    r["Operating margin %"] = 100 * (t["total_rev"] - t["c_total"]) / t["total_rev"]
    r.update({f"{lab} (total $)": t[k] for k, lab in LINES})
    r["Contribution margin (total $)"] = t["total_rev"] - t["c_var"]
    r["Operating profit (total $)"] = t["total_rev"] - t["c_total"]
    return r


def load(folder="."):
    ship = pd.read_csv(f"{folder}/shipments_2026.csv")
    rates = pd.read_csv(f"{folder}/list_rates_2026.csv")
    return prepare(ship, rates)
