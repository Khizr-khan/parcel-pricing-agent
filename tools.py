"""Tools the agent can call. Plain Python over the engine: no AI in here.
Every write goes to a DRAFT contract; guardrails (limits, names, locked fuel) are enforced here."""
import copy
import pandas as pd
import engine as E
import settings as S

KEY_LINES = ["Total revenue (total $)", "Operating margin %", "Effective incentive %", "Packages at minimum"]

# input schema for each tool (descriptions and costs live in settings.TOOL_RULES)
PARAMS = {'optimize_discounts': {'type': 'object', 'properties': {
     'products': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Products whose discounts may change.'},
     'target_change_pct': {'type': 'number', 'description': 'Revenue change to add on top of the draft, e.g. 3 for +3%.'},
     'target_change_usd': {'type': 'number', 'description': 'Target as dollars, e.g. 1000 for +$1,000 or -1000. Use instead of target_change_pct when the user gives an amount.'},
     'priority': {'type': 'string', 'enum': ['lowest_margin', 'heaviest', 'lightest', 'farthest_zone', 'nearest_zone', 'even'],
                  'description': 'Which cells change first. lowest_margin = least profitable cells first.'},
     'max_change_pp': {'type': 'number', 'description': 'Max discount change per cell in pp (default 10).'},
     'keep_breaks': {'type': 'array', 'items': {'type': 'object', 'properties': {'from_lb': {'type': 'integer'},
                     'to_lb': {'type': 'integer'}}}, 'description': 'Weight ranges the user wants unchanged in all zones.'},
     'keep_zones': {'type': 'array', 'items': {'type': 'integer'}, 'description': 'Zones the user wants unchanged.'},
     'measure': {'type': 'string', 'enum': ['total', 'changed_products']},
     'accept_best': {'type': 'boolean', 'description': "If the target can't be reached, apply the best possible "
                     "result instead (only when the user asked for the best possible / as much as possible)."}},
     'required': ['products']},
 'get_dilution': {'type': 'object', 'properties': {
     'by': {'type': 'string', 'enum': ['product', 'weight_break', 'zone']},
     'product': {'type': 'string', 'description': 'Optional: only this product.'}}},
 'set_discount': {'type': 'object',
                  'properties': {'product': {'type': 'string'},
                                 'discount_pct': {'type': 'number', 'description': 'New discount %, e.g. 90 for 90% off list.'},
                                 'zones': {'type': 'array', 'items': {'type': 'integer'}, 'description': 'Zones 2-8; empty = all.'},
                                 'from_lb': {'type': 'integer'},
                                 'to_lb': {'type': 'integer'}},
                  'required': ['product', 'discount_pct']},
 'get_pnl': {'type': 'object',
             'properties': {'products': {'type': 'array',
                                         'items': {'type': 'string'},
                                         'description': 'Products to roll up; empty = all.'}}},
 'get_discounts': {'type': 'object', 'properties': {'product': {'type': 'string'}}, 'required': ['product']},
 'get_surcharges': {'type': 'object', 'properties': {}},
 'change_discount': {'type': 'object',
                     'properties': {'product': {'type': 'string'},
                                    'points': {'type': 'number'},
                                    'zones': {'type': 'array',
                                              'items': {'type': 'integer'},
                                              'description': 'Zones 2-8; empty = all.'},
                                    'from_lb': {'type': 'integer'},
                                    'to_lb': {'type': 'integer'}},
                     'required': ['product', 'points']},
 'set_surcharge_reduction': {'type': 'object',
                             'properties': {'surcharge': {'type': 'string'}, 'reduction_pct': {'type': 'number'}},
                             'required': ['surcharge', 'reduction_pct']},
 'solve_discount_for_target': {'type': 'object',
                               'properties': {'products': {'type': 'array',
                                                           'items': {'type': 'string'},
                                                           'description': 'Products whose discounts may change.'},
                                              'target_change_pct': {'type': 'number',
                                                                    'description': 'e.g. 1 for +1%, added on top of the draft.'},
                                              'target_change_usd': {'type': 'number', 'description': 'Target as dollars, e.g. 1000 for +$1,000 or -1000. Use instead of target_change_pct when the user gives an amount.'},
                                              'measure': {'type': 'string', 'enum': ['total', 'changed_products'],
                                                          'description': "'total' (default) = % of ALL products' total "
                                                                         "revenue. 'changed_products' = % of the changed "
                                                                         "products' own revenue (only if the user says so)."},
                                              'zones': {'type': 'array',
                                                        'items': {'type': 'integer'},
                                                        'description': 'Zones 2-8 allowed to change; empty = all.'},
                                              'from_lb': {'type': 'integer',
                                                          'description': 'Only change weight breaks overlapping '
                                                                         'from_lb..to_lb.'},
                                              'to_lb': {'type': 'integer'}},
                               'required': ['products']},
 'solve_reduction_for_target': {'type': 'object',
                                'properties': {'surcharges': {'type': 'array',
                                                              'items': {'type': 'string'},
                                                              'description': 'Surcharge names from get_surcharges; '
                                                                             'empty = all surcharges that currently '
                                                                             'have a reduction.'},
                                               'target_change_pct': {'type': 'number',
                                                                     'description': "% of ALL products' total revenue."},
                                               'target_change_usd': {'type': 'number', 'description': 'Target as dollars, e.g. 1000 for +$1,000 or -1000. Use instead of target_change_pct when the user gives an amount.'},},
                                'required': []},
 'reset_draft': {'type': 'object', 'properties': {}}}


def target_amount(base_rev, pct=None, usd=None):
    """Revenue change in $ from a % target OR a $ target (exactly one)."""
    if (pct is None) == (usd is None):
        raise ValueError("give exactly one of target_change_pct or target_change_usd")
    return float(usd) if usd is not None else base_rev * float(pct) / 100


def norm_product(name):
    """Accept loose names like 'Ob/3P', 'home delivery'."""
    s = str(name).lower().replace(" ", "")
    for p in E.PRODUCTS:
        if s == p.lower().replace(" ", ""):
            return p
    if s.startswith("ob") or "3p" in s or "outbound" in s:
        return "OB/3P SP"
    if s.startswith("ib") or "rb" in s or "return" in s or "inbound" in s:
        return "IB/RB SP"
    if "fhd" in s or "home" in s or "resi" in s:
        return "FHD"
    raise ValueError(f"unknown product '{name}'. Use one of {E.PRODUCTS}")


class Tools:
    def __init__(self, prep, current, draft=None):
        self.prep, self.current = prep, current
        self.draft = copy.deepcopy(draft or current)

    def _pnl(self, contract, products):
        return E.pnl(E.price(self.prep, contract), products)

    def get_pnl(self, products=None):
        ps = [norm_product(p) for p in products] if products else None
        a, b = self._pnl(self.current, ps), self._pnl(self.draft, ps)
        by_prod, inc_prod = {}, {}
        if not ps:                                   # per-product numbers, so limits per product can be checked
            for p in E.PRODUCTS:
                x, y = self._pnl(self.current, [p]), self._pnl(self.draft, [p])
                by_prod[p] = round(100 * (y["Total revenue (total $)"] / x["Total revenue (total $)"] - 1), 2)
                inc_prod[p] = f"{x['Effective incentive %']:.2f}% -> {y['Effective incentive %']:.2f}%"
        return {"products": ps or "ALL products combined (not one product)",
                "revenue_change_pct_by_product": by_prod or None,
                "effective_incentive_by_product": inc_prod or None,
                **{k: {"current": round(a[k], 2), "draft": round(b[k], 2),
                                              "change": round(b[k] - a[k], 2)} for k in KEY_LINES},
                "total_revenue_change_pct": round(100 * (b["Total revenue (total $)"] / a["Total revenue (total $)"] - 1), 2)}

    def get_discounts(self, product):
        p = norm_product(product)
        return {"product": p, "min_charge": self.draft["min_charge"][p], "grid": self.draft["discounts"][p],
                "note": "rows with locked=true are locked by the user: no tool can change them"}

    def get_surcharges(self):
        return [{"surcharge": n, "list_by_band": dict(zip(E.BANDS, v)), "reduction_pct": self.draft["reductions"][n]}
                for n, v in E.SURCHARGES.items()]

    def _shift(self, contract, product, points, zones=None, from_lb=None, to_lb=None):
        zs = zones or E.ZONES
        for r in contract["discounts"][product]:
            if from_lb and r["to_lb"] < from_lb or to_lb and r["from_lb"] > to_lb or r.get("locked"):
                continue
            for z in zs:
                r[f"z{z}"] = round(min(max(r[f"z{z}"] + points, S.DISCOUNT_LIMITS[0]), S.DISCOUNT_LIMITS[1]), 4)

    def change_discount(self, product, points, zones=None, from_lb=None, to_lb=None):
        p = norm_product(product)
        bad = [z for z in (zones or []) if z not in E.ZONES]
        if bad:
            raise ValueError(f"zones must be 2-8, got {bad}")
        self._shift(self.draft, p, float(points), zones, from_lb, to_lb)
        return {"done": f"{p}: discount {points:+} pts", **self.get_pnl(), "changed_product_view": self.get_pnl([p])}

    def set_discount(self, product, discount_pct, zones=None, from_lb=None, to_lb=None):
        """Set the discount to an exact % (not add). Whole weight breaks that overlap from_lb..to_lb are set."""
        p = norm_product(product)
        bad = [z for z in (zones or []) if z not in E.ZONES]
        if bad:
            raise ValueError(f"zones must be 2-8, got {bad}")
        lo, hi = S.DISCOUNT_LIMITS
        val = float(min(max(discount_pct, lo), hi))
        touched, locked = [], []
        for r in self.draft["discounts"][p]:
            if from_lb and r["to_lb"] < from_lb or to_lb and r["from_lb"] > to_lb:
                continue
            if r.get("locked"):
                locked.append(f"{r['from_lb']}-{r['to_lb']} lb")
                continue
            touched.append(f"{r['from_lb']}-{r['to_lb']} lb")
            for z in zones or E.ZONES:
                r[f"z{z}"] = val
        if not touched:
            raise ValueError("no unlocked weight break overlaps that weight range" + (f" (locked: {locked})" if locked else ""))
        note = "" if val == discount_pct else f" (capped at the {lo}-{hi}% limit)"
        return {"done": f"{p}: discount set to {val}%{note} in breaks {touched}, zones {zones or 'all'}",
                "locked_breaks_skipped": locked or None,
                **self.get_pnl(), "changed_product_view": self.get_pnl([p])}

    def set_surcharge_reduction(self, surcharge, reduction_pct):
        if surcharge not in E.SURCHARGES:
            raise ValueError(f"unknown surcharge. Use one of {list(E.SURCHARGES)}")
        self.draft["reductions"][surcharge] = float(min(max(reduction_pct, S.REDUCTION_LIMITS[0]), S.REDUCTION_LIMITS[1]))
        return {"done": f"{surcharge} reduction = {self.draft['reductions'][surcharge]}%", **self.get_pnl()}

    def solve_discount_for_target(self, products, target_change_pct=None, measure="total", zones=None,
                                  from_lb=None, to_lb=None, target_change_usd=None):
        ps = [norm_product(p) for p in products]
        ms = ps if measure == "changed_products" else None
        start = copy.deepcopy(self.draft)
        base_rev = self._pnl(self.current, ms)["Total revenue (total $)"]
        # target is ADDED on top of the draft, in % of current revenue: two +1% steps = +2% total
        goal = self._pnl(start, ms)["Total revenue (total $)"] + target_amount(base_rev, target_change_pct, target_change_usd)

        def rev_at(shift):
            c = copy.deepcopy(start)
            for p in ps:
                self._shift(c, p, shift, zones, from_lb, to_lb)
            return c, self._pnl(c, ms)["Total revenue (total $)"]

        lo, hi = -90.0, 90.0                         # revenue falls as discount points rise
        c_lo, r_lo = rev_at(lo)
        c_hi, r_hi = rev_at(hi)
        tol = base_rev * 0.00006                      # rounding tolerance (0.006%)
        if not (r_hi - tol <= goal <= r_lo + tol):    # impossible: report the limit, DON'T touch the draft
            best = r_lo if goal > r_lo else r_hi
            start_rev = self._pnl(start, ms)["Total revenue (total $)"]
            return {"reachable": False, "draft_changed": False,
                    "note": "target not reachable with these discounts; draft left unchanged",
                    "best_possible_extra_change_pct": round(100 * (best - start_rev) / base_rev, 2),
                    "at_limit": "all chosen discount cells at 0%" if goal > r_lo else "all chosen discount cells at 90%"}
        for _ in range(40):
            mid = (lo + hi) / 2
            c, r = rev_at(mid)
            lo, hi = (mid, hi) if r > goal else (lo, mid)
        self.draft, _ = rev_at(round(hi, 4))
        return {"reachable": True, "this_step_change_pct": round(100 * (goal - self._pnl(start, ms)["Total revenue (total $)"]) / base_rev, 3), "discount_change_points": round(hi, 2),
                "products_changed": ps,
                "zones_changed": zones or "all", "weights_changed": f"{from_lb or 1}-{to_lb or 150} lb", **self.get_pnl(),
                "changed_product_view": self.get_pnl(ps)}

    def solve_reduction_for_target(self, target_change_pct=None, surcharges=None, target_change_usd=None):
        names = surcharges or [n for n, v in self.draft["reductions"].items() if v > 0]
        bad = [n for n in names if n not in E.SURCHARGES]
        if bad:
            raise ValueError(f"unknown surcharge(s) {bad}. Use names from {list(E.SURCHARGES)}")
        ms = None                                   # always measured on all products' total revenue
        start = copy.deepcopy(self.draft)
        base_rev = self._pnl(self.current, ms)["Total revenue (total $)"]
        goal = self._pnl(start, ms)["Total revenue (total $)"] + target_amount(base_rev, target_change_pct, target_change_usd)

        def rev_at(shift):
            c = copy.deepcopy(start)
            for n in names:
                c["reductions"][n] = round(min(max(c["reductions"][n] + shift, S.REDUCTION_LIMITS[0]), S.REDUCTION_LIMITS[1]), 4)
            return c, self._pnl(c, ms)["Total revenue (total $)"]

        lo, hi = -100.0, 100.0                       # revenue falls as reductions rise
        (c_lo, r_lo), (c_hi, r_hi) = rev_at(lo), rev_at(hi)
        tol = base_rev * 0.00006                      # rounding tolerance (0.006%)
        if not (r_hi - tol <= goal <= r_lo + tol):    # impossible: report the limit, DON'T touch the draft
            best = r_lo if goal > r_lo else r_hi
            start_rev = self._pnl(start, ms)["Total revenue (total $)"]
            return {"reachable": False, "draft_changed": False,
                    "note": "target not reachable with these surcharges; draft left unchanged",
                    "surcharges_considered": names,
                    "best_possible_extra_change_pct": round(100 * (best - start_rev) / base_rev, 2),
                    "at_limit": "chosen reductions at 0%" if goal > r_lo else "chosen reductions at 100%"}
        for _ in range(40):
            mid = (lo + hi) / 2
            _, r = rev_at(mid)
            lo, hi = (mid, hi) if r > goal else (lo, mid)
        self.draft, _ = rev_at(round(hi, 4))
        return {"reachable": True, "this_step_change_pct": round(100 * (goal - self._pnl(start, ms)["Total revenue (total $)"]) / base_rev, 3), "reduction_change_points": round(hi, 2),
                "surcharges_changed": names,
                "new_reductions": {n: self.draft["reductions"][n] for n in names}, **self.get_pnl(),
                "by_product": {p: self.get_pnl([p])["Total revenue (total $)"] for p in E.PRODUCTS}}

    # ---------------- optimizer ----------------
    def _cells(self, contract, products, keep_breaks, keep_zones):
        """Changeable cells (product, row, zone) with their packages' stats on the given contract."""
        priced = E.price(self.prep, contract)
        bidx = E.break_index(self.prep, contract)
        keep = [(int(k.get("from_lb", 1)), int(k.get("to_lb", 150))) for k in (keep_breaks or [])]
        out = []
        for p in products:
            for i, r in enumerate(contract["discounts"][p]):
                if r.get("locked") or any(not (r["to_lb"] < a or r["from_lb"] > b) for a, b in keep):
                    continue
                for z in E.ZONES:
                    if z in (keep_zones or []):
                        continue
                    m = (self.prep["product"].values == p) & (bidx == i) & (self.prep.zone.values == z)
                    if not m.any():
                        continue
                    rev, cost = priced.total_rev.values[m].sum(), priced.c_total.values[m].sum()
                    out.append({"product": p, "row": i, "zone": z, "lb": (r["from_lb"], r["to_lb"]),
                                "margin": (rev - cost) / rev, "packages": int(m.sum())})
        return out

    def optimize_discounts(self, products, target_change_pct=None, priority="lowest_margin", max_change_pp=10,
                           keep_breaks=None, keep_zones=None, measure="total", accept_best=False, target_change_usd=None):
        ps = [norm_product(p) for p in products]
        ms = ps if measure == "changed_products" else None
        start = copy.deepcopy(self.draft)
        base_rev = self._pnl(self.current, ms)["Total revenue (total $)"]
        start_rev = self._pnl(start, ms)["Total revenue (total $)"]
        delta = target_amount(base_rev, target_change_pct, target_change_usd)
        goal = start_rev + delta
        up = delta > 0                       # revenue up -> discounts go DOWN
        step = -abs(float(max_change_pp)) if up else abs(float(max_change_pp))
        cells = self._cells(start, ps, keep_breaks, keep_zones)
        if not cells:
            raise ValueError("no cells left to change (all locked or kept)")
        orders = {"lowest_margin": lambda c: c["margin"] if up else -c["margin"],
                  "heaviest": lambda c: -c["lb"][0], "lightest": lambda c: c["lb"][0],
                  "farthest_zone": lambda c: -c["zone"], "nearest_zone": lambda c: c["zone"]}
        if priority not in orders and priority != "even":
            raise ValueError(f"priority must be one of {list(orders) + ['even']}")

        def apply(c, cell, pts):
            r = c["discounts"][cell["product"]][cell["row"]]
            k = f"z{cell['zone']}"
            r[k] = round(min(max(start["discounts"][cell["product"]][cell["row"]][k] + pts, S.DISCOUNT_LIMITS[0]),
                             S.DISCOUNT_LIMITS[1]), 2)

        def rev(c):
            return self._pnl(c, ms)["Total revenue (total $)"]

        tol = base_rev * 0.00006                       # rounding tolerance (0.006%): the reported max (2 decimals) is reachable

        def reached(r):                               # exact, used while searching
            return r >= goal if up else r <= goal

        def feasible(r):                              # with tolerance, used only to decide possible / impossible
            return r >= goal - tol if up else r <= goal + tol

        def bisect(make):                             # make(f) -> contract with fraction f of the step; find f
            lo, hi = 0.0, 1.0
            for _ in range(30):
                mid = (lo + hi) / 2
                lo, hi = (lo, mid) if reached(rev(make(mid))) else (mid, hi)
            return make(round(hi, 4))

        if priority == "even":
            def make(f):
                c = copy.deepcopy(start)
                for cell in cells:
                    apply(c, cell, step * f)
                return c
            full = make(1.0)
            if not feasible(rev(full)):
                return self._not_reached(full, start_rev, base_rev, ms, len(cells), max_change_pp, accept_best)
            final, changed = (bisect(make) if reached(rev(full)) else full), cells
        else:
            cells.sort(key=orders[priority])
            c, changed, final = copy.deepcopy(start), [], None
            for cell in cells:
                trial = copy.deepcopy(c)
                apply(trial, cell, step)
                changed.append(cell)
                if reached(rev(trial)):
                    base_c = c
                    final = bisect(lambda f: (lambda x: (apply(x, cell, step * f), x)[1])(copy.deepcopy(base_c)))
                    break
                c = trial
            if final is None and feasible(rev(c)):        # within rounding of the maximum: take everything
                final = c
            if final is None:
                return self._not_reached(c, start_rev, base_rev, ms, len(cells), max_change_pp, accept_best)

        self.draft = final
        moves = []
        for cell in changed:
            k = f"z{cell['zone']}"
            old, new = start["discounts"][cell["product"]][cell["row"]][k], final["discounts"][cell["product"]][cell["row"]][k]
            if abs(new - old) > 1e-9:
                moves.append(f"{cell['product']} {cell['lb'][0]}-{cell['lb'][1]} lb z{cell['zone']}: {old}->{new}")
        return {"reachable": True, "priority": priority, "max_change_pp": max_change_pp, "cells_changed": len(moves),
                "changes": moves[:25] + (["..."] if len(moves) > 25 else []), **self.get_pnl(),
                "changed_product_view": self.get_pnl(ps)}

    def _not_reached(self, best, start_rev, base_rev, ms, n_cells, cap, accept_best=False):
        r = self._pnl(best, ms)["Total revenue (total $)"]
        if accept_best:                              # user asked for 'the best possible': write it to the draft
            self.draft = best
            return {"reachable": False, "draft_changed": True, "note": f"target not reachable; BEST POSSIBLE applied "
                    f"({n_cells} cells at max {cap} pp)", **self.get_pnl()}
        return {"reachable": False, "draft_changed": False,
                "note": f"target not reachable with {n_cells} changeable cells at max {cap} pp each; draft left unchanged. "
                        "Options: allow a bigger max_change_pp, more products, or unlock breaks.",
                "best_possible_extra_change_pct": round(100 * (r - start_rev) / base_rev, 2)}

    # ---------------- dilution ----------------
    def get_dilution(self, by="product", product=None):
        """Dilution = (draft total revenue - current) / current, same volume, grouped."""
        a, b = E.price(self.prep, self.current), E.price(self.prep, self.draft)
        g = self.prep[["product", "zone", "billable_lb"]].copy()
        g["band"] = pd.cut(g.billable_lb, [0, 5, 10, 20, 50, 150], labels=["1-5", "6-10", "11-20", "21-50", "51-150"]).astype(str)
        g["cur"], g["new"] = a.total_rev.values, b.total_rev.values
        if product:
            g = g[g["product"] == norm_product(product)]
        key = {"product": "product", "weight_break": "band", "zone": "zone"}.get(by)
        if not key:
            raise ValueError("by must be product, weight_break or zone")
        t = g.groupby(key, sort=False)[["cur", "new"]].sum()
        order = ["1-5", "6-10", "11-20", "21-50", "51-150"] if key == "band" else sorted(t.index)
        rows = [{"group": str(k), "current_rev": round(float(t.at[k, "cur"]), 2), "new_rev": round(float(t.at[k, "new"]), 2),
                 "change": round(float(t.at[k, "new"] - t.at[k, "cur"]), 2),
                 "dilution_pct": round(float(100 * (t.at[k, "new"] / t.at[k, "cur"] - 1)), 2)}
                for k in order if k in t.index]
        tot = g[["cur", "new"]].sum()
        return {"by": by, "product": product or "all", "rows": rows,
                "total_dilution_pct": round(float(100 * (tot.new / tot.cur - 1)), 2)}

    def reset_draft(self):
        self.draft = copy.deepcopy(self.current)
        return {"done": "draft reset"}

    def call(self, name, args):
        if name not in S.TOOL_RULES:
            return {"error": f"unknown tool {name}"}
        try:
            return getattr(self, name)(**args)
        except Exception as e:                       # tool errors go back to the model, not crash the app
            return {"error": str(e)}