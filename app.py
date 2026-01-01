import re
import math
from dataclasses import dataclass
from typing import Optional, Tuple, List

import pandas as pd
import streamlit as st
from rapidfuzz import fuzz


# ----------------------------
# Helpers
# ----------------------------
def clean_str(x) -> str:
    if pd.isna(x):
        return ""
    return str(x).strip()

def clean_upc(x: str) -> str:
    s = re.sub(r"\D", "", clean_str(x))
    # Common UPC lengths: 8, 12, 13, 14. Keep as-is if plausible.
    if len(s) in (8, 12, 13, 14):
        return s
    return s  # still return digits-only; we'll treat as low confidence if odd length

def make_ebay_url(upc: str, mpn: str, title: str, brand: str) -> str:
    # Prefer UPC, then MPN+brand, then title
    if upc:
        q = upc
    elif mpn and brand:
        q = f"{brand} {mpn}"
    else:
        q = f"{brand} {title}".strip()
    q = re.sub(r"\s+", "+", q.strip())
    return f"https://www.ebay.com/sch/i.html?_nkw={q}&LH_Sold=1&LH_Complete=1"

def make_amz_url(upc: str, mpn: str, title: str, brand: str) -> str:
    if upc:
        q = upc
    elif mpn and brand:
        q = f"{brand} {mpn}"
    else:
        q = f"{brand} {title}".strip()
    q = re.sub(r"\s+", "+", q.strip())
    return f"https://www.amazon.com/s?k={q}"

def infer_columns(df: pd.DataFrame) -> dict:
    """
    Best-effort column inference. User can override in UI.
    """
    cols = {c.lower(): c for c in df.columns}
    def find_any(keys: List[str]) -> Optional[str]:
        for k in keys:
            for lc, orig in cols.items():
                if k in lc:
                    return orig
        return None

    return {
        "title": find_any(["title", "description", "item", "product", "name"]),
        "brand": find_any(["brand", "mfr", "manufacturer"]),
        "upc": find_any(["upc", "ean", "gtin", "barcode"]),
        "mpn": find_any(["mpn", "model", "part"]),
        "qty": find_any(["qty", "quantity", "count", "units"]),
        "condition": find_any(["condition", "grade"]),
        "msrp": find_any(["msrp", "retail", "list price"]),
        "cost": find_any(["cost", "unit cost", "price paid"]),
        "sku": find_any(["sku", "item #", "item#", "asin"]),
    }

def safe_int(x, default=1) -> int:
    try:
        v = int(float(str(x).replace(",", "")))
        return v if v > 0 else default
    except Exception:
        return default

def safe_float(x) -> Optional[float]:
    try:
        s = str(x).replace("$", "").replace(",", "").strip()
        if s == "" or s.lower() in ("nan", "none"):
            return None
        return float(s)
    except Exception:
        return None

def confidence_score(upc: str, mpn: str, title: str) -> float:
    # Purely identifier-based confidence (no API matching yet)
    if upc and len(upc) in (12, 13, 14):
        return 0.95
    if upc and len(upc) >= 8:
        return 0.80
    if mpn:
        return 0.70
    if title:
        return 0.40
    return 0.10

def condition_discount(condition_text: str) -> float:
    """
    Heuristic discounts; you can tune these.
    """
    t = (condition_text or "").lower()
    if "new" in t and "open" not in t:
        return 1.00
    if "open" in t or "like new" in t:
        return 0.85
    if "used" in t:
        return 0.70
    if "refurb" in t:
        return 0.65
    if "salvage" in t or "for parts" in t:
        return 0.35
    if "return" in t:
        return 0.60
    return 0.75  # default


# ----------------------------
# App
# ----------------------------
st.set_page_config(page_title="Manifest Valuer (No-API MVP)", layout="wide")
st.title("Manifest Valuer (No-API MVP)")

st.markdown(
    "Upload a manifest (CSV/XLSX). This app generates search links and a valuation sheet "
    "you can fill with comp prices. Then re-upload the filled sheet to compute totals."
)

mode = st.radio("Mode", ["1) Prepare valuation sheet", "2) Compute totals from filled sheet"], horizontal=True)

# Shared knobs
st.sidebar.header("Assumptions")
fee_pct = st.sidebar.slider("Marketplace + payment fees (%)", 0.0, 30.0, 13.0, 0.5) / 100.0
avg_ship = st.sidebar.number_input("Avg outbound shipping per unit ($)", 0.0, 200.0, 8.00, 0.25)
defect_rate = st.sidebar.slider("Defect / unsellable rate (%)", 0.0, 80.0, 15.0, 1.0) / 100.0
inbound_per_unit = st.sidebar.number_input("Inbound freight/allocation per unit ($)", 0.0, 200.0, 2.50, 0.25)

st.sidebar.caption("These are blunt defaults—tune per lot/category.")

uploaded = st.file_uploader("Upload CSV or XLSX", type=["csv", "xlsx"])

def load_df(file) -> pd.DataFrame:
    if file.name.lower().endswith(".csv"):
        return pd.read_csv(file)
    return pd.read_excel(file)

if uploaded:
    df_raw = load_df(uploaded)
    st.write("Preview:", df_raw.head(20))

    inferred = infer_columns(df_raw)

    if mode.startswith("1"):
        st.subheader("Map columns")
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            c_title = st.selectbox("Title/Description", df_raw.columns, index=df_raw.columns.get_loc(inferred["title"]) if inferred["title"] in df_raw.columns else 0)
            c_brand = st.selectbox("Brand", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["brand"]) if inferred["brand"] in df_raw.columns else 0)
        with col2:
            c_upc = st.selectbox("UPC/EAN/GTIN", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["upc"]) if inferred["upc"] in df_raw.columns else 0)
            c_mpn = st.selectbox("MPN/Model/Part", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["mpn"]) if inferred["mpn"] in df_raw.columns else 0)
        with col3:
            c_qty = st.selectbox("Quantity", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["qty"]) if inferred["qty"] in df_raw.columns else 0)
            c_condition = st.selectbox("Condition", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["condition"]) if inferred["condition"] in df_raw.columns else 0)
        with col4:
            c_msrp = st.selectbox("MSRP (optional)", ["(none)"] + list(df_raw.columns), index=(["(none)"] + list(df_raw.columns)).index(inferred["msrp"]) if inferred["msrp"] in df_raw.columns else 0)

        # Build normalized sheet
        norm = pd.DataFrame()
        norm["title"] = df_raw[c_title].apply(clean_str)
        norm["brand"] = df_raw[c_brand].apply(clean_str) if c_brand != "(none)" else ""
        norm["upc"] = df_raw[c_upc].apply(clean_upc) if c_upc != "(none)" else ""
        norm["mpn"] = df_raw[c_mpn].apply(clean_str) if c_mpn != "(none)" else ""
        norm["qty"] = df_raw[c_qty].apply(lambda x: safe_int(x, 1)) if c_qty != "(none)" else 1
        norm["condition"] = df_raw[c_condition].apply(clean_str) if c_condition != "(none)" else ""
        norm["msrp"] = df_raw[c_msrp].apply(lambda x: safe_float(x)) if c_msrp != "(none)" else None

        norm["ebay_search_url"] = norm.apply(lambda r: make_ebay_url(r["upc"], r["mpn"], r["title"], r["brand"]), axis=1)
        norm["amazon_search_url"] = norm.apply(lambda r: make_amz_url(r["upc"], r["mpn"], r["title"], r["brand"]), axis=1)

        # user-fill columns
        norm["comp_price_usd"] = ""          # user enters a representative sold price
        norm["comp_source"] = ""             # "ebay" / "amazon" / "both"
        norm["notes"] = ""

        # internal metrics
        norm["id_confidence"] = norm.apply(lambda r: confidence_score(r["upc"], r["mpn"], r["title"]), axis=1)

        st.subheader("Prepared valuation sheet")
        st.dataframe(norm, use_container_width=True, height=420)

        csv_bytes = norm.to_csv(index=False).encode("utf-8")
        st.download_button("Download valuation CSV", csv_bytes, file_name="valuation_sheet.csv", mime="text/csv")

        st.info(
            "Next: open the CSV, click search links, and fill in comp_price_usd + comp_source. "
            "Then re-upload the filled CSV using Mode 2."
        )

    else:
        st.subheader("Compute totals")
        st.caption("This mode expects the uploaded file already has comp_price_usd and comp_source columns.")

        required = {"title", "qty", "comp_price_usd"}
        missing = required - set(df_raw.columns.str.lower())
        # Since we didn't force normalized names, attempt case-insensitive mapping
        cols_lc = {c.lower(): c for c in df_raw.columns}
        if any(k not in cols_lc for k in required):
            st.error("Your sheet is missing required columns. Upload the CSV generated by Mode 1 (filled in).")
        else:
            title_col = cols_lc["title"]
            qty_col = cols_lc["qty"]
            price_col = cols_lc["comp_price_usd"]
            cond_col = cols_lc.get("condition", None)

            out = df_raw.copy()
            out["qty_norm"] = out[qty_col].apply(lambda x: safe_int(x, 1))
            out["comp_price_norm"] = out[price_col].apply(safe_float)

            if cond_col:
                out["cond_disc"] = out[cond_col].apply(condition_discount)
            else:
                out["cond_disc"] = 0.75

            # Expected sellable qty after defect rate
            out["expected_sellable_qty"] = out["qty_norm"] * (1.0 - defect_rate)

            # Gross = price * expected qty * condition discount
            out["gross_est"] = out["comp_price_norm"] * out["expected_sellable_qty"] * out["cond_disc"]

            # Net = gross - fees - shipping - inbound allocation
            out["fee_est"] = out["gross_est"] * fee_pct
            out["ship_est"] = out["expected_sellable_qty"] * avg_ship
            out["inbound_est"] = out["expected_sellable_qty"] * inbound_per_unit
            out["net_est"] = out["gross_est"] - out["fee_est"] - out["ship_est"] - out["inbound_est"]

            priced = out[out["comp_price_norm"].notna()].copy()
            unpriced = out[out["comp_price_norm"].isna()].copy()

            total_gross = float(priced["gross_est"].sum())
            total_net = float(priced["net_est"].sum())
            coverage_lines = len(priced) / max(len(out), 1)

            c1, c2, c3 = st.columns(3)
            c1.metric("Estimated gross (priced lines)", f"${total_gross:,.0f}")
            c2.metric("Estimated net (priced lines)", f"${total_net:,.0f}")
            c3.metric("Line coverage", f"{coverage_lines*100:,.1f}%")

            st.subheader("Top value lines (by net)")
            st.dataframe(priced.sort_values("net_est", ascending=False).head(25), use_container_width=True, height=420)

            st.subheader("Unpriced lines")
            st.dataframe(unpriced.head(50), use_container_width=True, height=320)

            csv_bytes = out.to_csv(index=False).encode("utf-8")
            st.download_button("Download results CSV", csv_bytes, file_name="valuation_results.csv", mime="text/csv")
