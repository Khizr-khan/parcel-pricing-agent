"""Pricing POC UI.  Run:  streamlit run app.py"""
import copy, os
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
import engine as E
import harness as H
from tools import Tools

load_dotenv()
st.set_page_config(page_title="Pricing POC", layout="wide")


# ---------------- state ----------------
@st.cache_resource
def prepared():
    return E.load(os.path.dirname(os.path.abspath(__file__)))

P = prepared()
S = st.session_state
S.setdefault("start", E.new_contract())       # starting contract (never edited)
S.setdefault("current", E.new_contract())     # what the user has applied
S.setdefault("draft", None)                   # agent proposal waiting for approval
S.setdefault("chat", [])
S.setdefault("ver", 0)                        # bump to reload the editors


def recalc():
    """Freeze the contracts the P&L is calculated from (P&L only changes when this runs)."""
    S.calc = {"Starting": copy.deepcopy(S.start), "Current": copy.deepcopy(S.current),
              "Agent draft": copy.deepcopy(S.draft) if S.draft else None}


if "calc" not in S:
    recalc()
stale = S.calc["Current"] != S.current


def money(v): return f"${v:,.2f}"
def pct(v): return f"{v:,.1f}%"


def filters(page_key):
    """Product dropdown + billable-weight and zone ranges. Returns (products or None, mask, scope text)."""
    f1, f2, f3 = st.columns([1.2, 1.4, 1.2])
    pick = f1.selectbox("Product", ["All products (total)"] + E.PRODUCTS, key=f"{page_key}_prod")
    lb = f2.slider("Billable weight (lb)", 1, 150, (1, 150), key=f"{page_key}_lb")
    zn = f3.slider("Zone", 2, 8, (2, 8), key=f"{page_key}_zone")
    sel = None if pick.startswith("All") else [pick]
    mask = P.billable_lb.between(*lb).values & P.zone.between(*zn).values
    if sel:
        mask &= (P["product"] == pick).values
    return sel, mask, f"{pick} · {lb[0]}-{lb[1]} lb · zones {zn[0]}-{zn[1]}"


def draft_buttons(where):
    """Apply / Discard for a pending agent draft (same on every screen)."""
    a, b, _ = st.columns([1, 1, 4])
    if a.button("Apply draft", type="primary", key=f"apply_{where}", width="stretch"):
        S.current, S.draft, S.ver = S.draft, None, S.ver + 1
        recalc()
        st.rerun()
    if b.button("Discard draft", key=f"discard_{where}", width="stretch"):
        S.draft = None
        recalc()
        st.rerun()


def highlight_changes(new: pd.DataFrame, old: pd.DataFrame):
    """Yellow cells where the draft differs from current."""
    same_shape = new.shape == old.shape and list(new.columns) == list(old.columns)
    def color(_):
        if not same_shape:
            return pd.DataFrame("background-color:#fff3b0", index=new.index, columns=new.columns)
        diff = new.ne(old.values)
        return diff.replace({True: "background-color:#fff3b0;font-weight:700", False: ""})
    return new.style.apply(color, axis=None)


# ---------------- sidebar ----------------
st.sidebar.title("Pricing POC")
PAGES = ["Shipments", "Discounts", "Surcharges", "P&L"]
start = st.query_params.get("page", "Shipments")          # page kept in the URL, so refresh stays put
page = st.sidebar.radio("Screen", PAGES, index=PAGES.index(start) if start in PAGES else 0)
st.query_params["page"] = page
st.sidebar.divider()
if st.sidebar.button("Recalculate P&L", type="primary" if stale else "secondary", width="stretch"):
    recalc()
    st.rerun()
if stale:
    st.sidebar.warning("Inputs changed since the last calculation. Click Recalculate P&L.")
else:
    st.sidebar.success("P&L is up to date.")
st.sidebar.divider()
if st.sidebar.button("Set everything to defaults", width="stretch"):
    S.current, S.draft, S.ver = E.new_contract(), None, S.ver + 1
    recalc()
    st.rerun()
st.sidebar.caption("FedEx Ground single-piece, 2026 public list rates and surcharges. "
                   "Customer shipments, contract and costs are made up. Independent demo.")


# ---------------- Shipments ----------------
if page == "Shipments":
    st.header("Shipments 2026")
    sel, mask, scope = filters("ship")
    x = P[mask]
    st.caption(f"Showing: **{scope}**")
    if x.empty:
        st.warning("No packages match. Widen the filters.")
        st.stop()
    c = st.columns(6)
    c[0].metric("Packages", f"{len(x):,}")
    c[1].metric("ADV (÷255 days)", f"{len(x) / E.DAYS:,.1f}")
    c[2].metric("Avg billable lb", f"{x.billable_lb.mean():.1f}")
    c[3].metric("Residential", pct(100 * x.residential.mean()))
    c[4].metric("With DAS", pct(100 * (x.das_name != "").mean()))
    c[5].metric("AHS / oversize", f"{(x.hand_name != '').sum():,}")
    a, b = st.columns(2)
    a.subheader("Packages by zone")
    a.bar_chart(x.groupby(["zone", "product"]).size().unstack(fill_value=0))
    b.subheader("ADV by product")
    b.dataframe((x["product"].value_counts() / E.DAYS).round(1).rename("ADV"), width="stretch")
    st.subheader("Package detail")
    st.dataframe(x[["package_id", "ship_date", "product", "zone", "actual_lb", "L_in", "W_in", "H_in", "dim_lb",
                    "billable_lb", "residential", "das_name", "hand_name", "gross"]].rename(columns={"gross": "list rate $"}),
                 width="stretch", hide_index=True, height=420)


# ---------------- Discounts ----------------
elif page == "Discounts":
    st.header("Discounts (incentive % off list)")
    prod = st.selectbox("Product", E.PRODUCTS)
    if S.draft:
        st.info("The agent has a pending DRAFT. Showing the draft discounts; changed cells are yellow. "
                "Apply or Discard it to edit the grid again.")
        draft_buttons("disc")
        zc = [f"z{z}" for z in E.ZONES]
        new = pd.DataFrame(S.draft["discounts"][prod]).set_index(["from_lb", "to_lb"])[zc]
        old = pd.DataFrame(S.current["discounts"][prod]).set_index(["from_lb", "to_lb"])[zc]
        new.columns = old.columns = [f"Zone {z} %" for z in E.ZONES]
        st.dataframe(highlight_changes(new, old).format("{:.1f}"), width="stretch")
        locked = [f"{r['from_lb']}-{r['to_lb']} lb" for r in S.current["discounts"][prod] if r.get("locked")]
        if locked:
            st.caption(f"🔒 Locked (agent can't change): {', '.join(locked)}")
        m_new, m_old = S.draft["min_charge"][prod], S.current["min_charge"][prod]
        st.write(f"Minimum net charge: **${m_new:.2f}**" + ("" if m_new == m_old else f" (current ${m_old:.2f})"))
        st.stop()
    st.caption("Rows are weight breaks (lb). Add or delete rows with the table controls, edit %, then Save. "
               "Tick 🔒 Locked to stop the agent from changing a weight break (all zones).")
    grid = pd.DataFrame(S.current["discounts"][prod])
    if "locked" not in grid:
        grid["locked"] = False
    grid["locked"] = grid["locked"].fillna(False).astype(bool)
    cfg = {"from_lb": st.column_config.NumberColumn("From lb", min_value=1, max_value=150, step=1),
           "to_lb": st.column_config.NumberColumn("To lb", min_value=1, max_value=150, step=1),
           **{f"z{z}": st.column_config.NumberColumn(f"Zone {z} %", min_value=0, max_value=90, format="%.1f")
              for z in E.ZONES},
           "locked": st.column_config.CheckboxColumn("🔒 Locked", default=False)}
    edited = st.data_editor(grid, column_config=cfg, num_rows="dynamic", hide_index=True,
                            width="stretch", key=f"disc_{prod}_{S.ver}")
    minc = st.number_input("Minimum net charge per package ($)", value=float(S.current["min_charge"][prod]),
                           step=0.25, key=f"min_{prod}_{S.ver}")
    edited["locked"] = edited["locked"].fillna(False).astype(bool)
    rows = edited.dropna().sort_values("from_lb").to_dict("records")
    for p in E.check_breaks(rows):
        st.warning(p)
    b1, b2, b3, _ = st.columns([1, 1, 1, 3])
    if b1.button("Save discounts", type="primary", width="stretch"):
        S.current["discounts"][prod] = [{k: (int(v) if k in ("from_lb", "to_lb") else bool(v) if k == "locked"
                                             else float(v)) for k, v in r.items()} for r in rows]
        S.current["min_charge"][prod] = float(minc)
        S.ver += 1
        S.flash = f"{prod} discounts saved. Click Recalculate P&L to see the effect."
        st.rerun()
    if b2.button("Undo unsaved edits", width="stretch"):
        S.ver += 1                                   # reload the grid from the last save
        st.rerun()
    if b3.button(f"Set {prod} to defaults", width="stretch"):
        d = E.new_contract()
        S.current["discounts"][prod], S.current["min_charge"][prod] = d["discounts"][prod], d["min_charge"][prod]
        S.ver += 1
        S.flash = f"{prod} discounts and minimum set to defaults. Click Recalculate P&L to see the effect."
        st.rerun()
    if S.get("flash"):
        st.success(S.pop("flash"))


# ---------------- Surcharges ----------------
elif page == "Surcharges":
    st.header("Surcharges (2026 list amounts) and contract reductions")
    counts = pd.concat([P.resi_name, P.das_name, P.hand_name]).value_counts()
    if S.draft:
        st.info("The agent has a pending DRAFT. Showing the draft reductions; changed cells are yellow. "
                "Apply or Discard it to edit again.")
        draft_buttons("sur")
        new = pd.DataFrame({"Reduction %": S.draft["reductions"]})
        old = pd.DataFrame({"Reduction %": S.current["reductions"]})
        st.dataframe(highlight_changes(new, old).format("{:.1f}"), width="stretch")
        st.write(f"Fuel surcharge: **{S.draft['fuel_pct']:.2f}%**")
        st.stop()
    tbl = pd.DataFrame([{"Surcharge": n, **{b: v for b, v in zip(E.BANDS, vals)},
                         "Reduction %": S.current["reductions"][n], "Packages hit": int(counts.get(n, 0))}
                        for n, vals in E.SURCHARGES.items()])
    cfg = {b: st.column_config.NumberColumn(b, format="$%.2f", disabled=True) for b in E.BANDS}
    cfg.update({"Surcharge": st.column_config.TextColumn(disabled=True),
                "Packages hit": st.column_config.NumberColumn(disabled=True),
                "Reduction %": st.column_config.NumberColumn(min_value=0, max_value=100, format="%.1f")})
    edited = st.data_editor(tbl, column_config=cfg, hide_index=True, width="stretch", key=f"sur_{S.ver}")
    fuel = st.number_input("Fuel surcharge % (FSC = (Net + ESC) × fuel %)", value=float(S.current["fuel_pct"]),
                           step=0.25, key=f"fuel_{S.ver}")
    b1, b2, b3, _ = st.columns([1, 1, 1, 3])
    if b1.button("Save surcharges", type="primary", width="stretch"):
        S.current["reductions"] = {r["Surcharge"]: float(r["Reduction %"]) for r in edited.to_dict("records")}
        S.current["fuel_pct"] = float(fuel)
        S.ver += 1
        S.flash = "Surcharges saved. Click Recalculate P&L to see the effect."
        st.rerun()
    if b2.button("Undo unsaved edits", width="stretch"):
        S.ver += 1
        st.rerun()
    if b3.button("Set surcharges to defaults", width="stretch"):
        d = E.new_contract()
        S.current["reductions"], S.current["fuel_pct"] = d["reductions"], d["fuel_pct"]
        S.ver += 1
        S.flash = "Surcharge reductions and fuel % set to defaults. Click Recalculate P&L to see the effect."
        st.rerun()
    if S.get("flash"):
        st.success(S.pop("flash"))


# ---------------- P&L ----------------
else:
    st.header("P&L")
    sel, mask, scope = filters("pnl")
    if stale:
        st.warning("You changed discounts or surcharges since the last calculation. "
                   "The P&L below is NOT updated yet. Click **Recalculate P&L** in the side panel.")
    cols = {k: c for k, c in S.calc.items() if c is not None}
    res = {k: E.pnl(E.price(P, c), sel, mask) for k, c in cols.items()}
    if res["Current"] is None:
        st.warning(f"No packages in {scope}. Widen the filters.")
        st.stop()
    st.caption(f"Showing: **{scope}**")

    left, right = st.columns([2.1, 1])

    with left:

        def fmt(label, v):
            if label.startswith(("Packages",)): return f"{v:,.0f}"
            if label.startswith("ADV"): return f"{v:,.1f}"
            return pct(v) if label.endswith("%") else money(v)

        REV = ["gross", "incentive", "net", "esc", "fsc", "total_rev"]
        name = dict(E.LINES)

        def lines(keys, suffix):   # effective incentive shown only as %
            return ["Effective incentive %" if k == "incentive" else f"{name[k]}{suffix}" for k in keys]

        cost_keys = [k for k, _ in E.LINES if k not in REV]
        sections = {"VOLUME": ["Packages", "ADV (pkgs/day)", "Packages at minimum"],
                    "REVENUE / PKG": lines(REV, " /pkg"),
                    "COST / PKG": lines(cost_keys, " /pkg"),
                    "MARGINS": ["Contribution margin %", "Operating margin %"],
                    "TOTAL REVENUE ($ for the year)": lines(REV, " (total $)"),
                    "TOTAL COST ($ for the year)": lines(cost_keys, " (total $)"),
                    "TOTAL PROFIT ($ for the year)": ["Contribution margin (total $)", "Operating profit (total $)"]}
        out = []
        for sec, labels in sections.items():
            out.append({"Line": sec})
            for lab in labels:
                row = {"Line": lab}
                for k in cols:
                    row[k] = fmt(lab, res[k][lab])
                d = res["Current"][lab] - res["Starting"][lab]
                row["Δ current vs start"] = "" if abs(d) < 1e-9 else fmt(lab, d).replace("$-", "-$")
                if "Agent draft" in cols:
                    d2 = res["Agent draft"][lab] - res["Current"][lab]
                    row["Δ draft vs current"] = "" if abs(d2) < 1e-9 else fmt(lab, d2).replace("$-", "-$")
                out.append(row)
        table = pd.DataFrame(out).fillna("")
        heads = set(sections)
        bold = {"Total revenue /pkg", "Total cost /pkg", "Operating margin %", "Total revenue (total $)",
                "Total cost (total $)", "Operating profit (total $)"}

        def style(row):
            if row["Line"] in heads:
                return ["background-color:#1f3b57;color:white;font-weight:700"] * len(row)
            if row["Line"] in bold:
                return ["font-weight:700;background-color:#eef3f8"] * len(row)
            return [""] * len(row)

        st.dataframe(table.style.apply(style, axis=1), hide_index=True, width="stretch",
                     height=35 * (len(table) + 1) + 3)

        # ---- dilution: total revenue change % by weight break x zone ----
        new_k, old_k = ("Agent draft", "Current") if "Agent draft" in cols else ("Current", "Starting")
        a, b = E.price(P, cols[old_k]), E.price(P, cols[new_k])
        g = P[["product", "zone", "billable_lb"]].copy()
        g["band"] = pd.cut(g.billable_lb, [0, 5, 10, 20, 50, 150],
                           labels=["1-5 lb", "6-10 lb", "11-20 lb", "21-50 lb", "51-150 lb"])
        g["old"], g["new"] = a.total_rev.values, b.total_rev.values
        g = g[mask] if sel is None else g[mask & (g["product"] == sel[0]).values]
        st.subheader(f"Dilution: {new_k} vs {old_k}")
        st.caption("Dilution = (new total revenue − old) ÷ old, same volume. Positive = revenue up.")
        if (g.new - g.old).abs().sum() < 0.005:
            st.write("No change.")
        else:
            piv = g.groupby(["band", "zone"], observed=True)[["old", "new"]].sum()
            dil = (100 * (piv.new / piv.old - 1)).unstack("zone")
            dil.columns = [f"Zone {z}" for z in dil.columns]
            tot = 100 * (g.new.sum() / g.old.sum() - 1)
            st.dataframe(dil.style.format("{:+.2f}%", na_rep="")
                         .background_gradient(cmap="RdYlGn", vmin=-10, vmax=10, axis=None), width="stretch")
            st.write(f"Total dilution: **{tot:+.2f}%** (${g.new.sum() - g.old.sum():+,.0f})")

    with right:
        st.subheader("Pricing agent")
        if S.draft:
            st.info("The agent has a draft. Review the 'Agent draft' column, then:")
            draft_buttons("pnl")
        box = st.container(height=560)
        for m in S.chat:
            with box.chat_message(m["role"]):
                st.markdown(m["content"])
                if m.get("steps"):
                    with st.expander(f"{len(m['steps'])} tool calls"):
                        for s in m["steps"]:
                            st.code(f"{s['tool']}({s['args']})", language="text")
        with st.form("ask", clear_on_submit=True):
            msg = st.text_area("Ask the agent", height=90,
                               placeholder="e.g. Increase revenue by 5% by adjusting OB/3P discounts")
            sent = st.form_submit_button("Send", type="primary")
        if sent and msg.strip():
            key = os.environ.get("GROQ_API_KEY")
            S.chat.append({"role": "user", "content": msg})
            if not key:
                S.chat.append({"role": "assistant", "content": "GROQ_API_KEY not found. Put it in the .env file next to app.py."})
            else:
                tools = Tools(P, S.current, S.draft)
                with st.spinner("Agent is running scenarios..."):
                    try:
                        hist = [{"role": m["role"], "content": m["content"]} for m in S.chat[:-1]]
                        lines = []
                        answer, steps = H.run_turn(msg, hist, tools, H.Brain(key),
                                                   log=lambda x: (print(x), lines.append(x)))
                        H.save_log(lines + ["", "ANSWER:", answer])
                    except Exception as e:
                        answer, steps = f"Error calling Groq: {e}", []
                S.draft = tools.draft if tools.draft != S.current else None
                recalc()                                    # agent changes show immediately
                S.chat.append({"role": "assistant", "content": answer or "(no answer)", "steps": steps})
            st.rerun()
