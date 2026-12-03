"""Read-only comparison reports using the dashboard's metric contracts."""
import math

import pandas as pd

from carbonates.metrics import (
    REGIONS, company_share_change_pp, reduced_share, region_summary, top_company,
    volume_cagr,
)


METRICS = {
    "reduced_share_pct": ("Reduced share (%)", "pp"),
    "reduced_volume_ml": ("Reduced volume (M L)", "M L"),
    "regular_volume_ml": ("Regular volume (M L)", "M L"),
    "reduced_cagr_pct": ("Reduced CAGR (%)", "pp"),
    "regular_cagr_pct": ("Regular CAGR (%)", "pp"),
    "share_change_pp": ("Share change (pp)", "pp"),
}


def _reported(frame, value):
    result = frame.copy()
    result.loc[result.value_status.eq("not_reported"), value] = float("nan")
    return result


def _flag(series):
    return series.astype(str).str.lower().eq("true")


def acceptance_checks(tables):
    """Recompute benchmarks; retain failed/uncheckable audit checks."""
    market = _reported(tables["fact_market_size"], "volume_million_litres")
    checks = []
    for name, result, column, region, target in [
        ("North America 2025 reduced share ≈ 32.6%", reduced_share(market).data,
         "reduced_share_pct", "North America", 32.6),
        ("Asia Pacific 2020–2025 reduced CAGR ≈ 16.7%", volume_cagr(market, 2020, 2025).data,
         "volume_cagr_pct", "Asia Pacific", 16.7),
    ]:
        rows = result[result.geography.eq(region)]
        if "year" in rows:
            rows = rows[rows.year.eq(2025)]
        if "category" in rows:
            rows = rows[rows.category.eq("Reduced Sugar Carbonates")]
        value = rows[column].iloc[0] if len(rows) else float("nan")
        status = "Uncheckable" if pd.isna(value) else (
            "Pass" if math.isclose(value, target, abs_tol=.1) else "Fail")
        checks.append({"Check": name, "Status": status,
                       "Observed": "not reported" if pd.isna(value) else f"{value:.3f}%"})
    regional = market[market.geo_level.eq("region") & market.geography.isin(REGIONS)]
    p = regional.pivot_table(index=["geography", "year"], columns="category",
                             values="volume_million_litres", aggfunc="first").reindex(
                                 columns=["Regular Carbonates", "Reduced Sugar Carbonates", "Carbonates"])
    delta = (p["Regular Carbonates"] + p["Reduced Sugar Carbonates"] - p.Carbonates).abs()
    complete = len(p) == len(REGIONS) * regional.year.nunique() and p.notna().all().all()
    checks.append({"Check": "Regular + Reduced = Carbonates (test tolerance 0.11 M L; brief 0.15 M L)",
                   "Status": "Fail" if delta.gt(.11).any() else ("Pass" if complete else "Uncheckable"),
                   "Observed": f"Maximum gap {delta.max():.3f} M L" if delta.notna().any() else "not reported"})
    for source in ["validation_checks", "cleaning_audit"]:
        if source not in tables:
            checks.append({"Check": source, "Status": "Uncheckable", "Observed": "Source absent"})
    audit = tables.get("validation_checks")
    if audit is not None:
        for _, row in audit.iterrows():
            if str(row.passed).lower() != "true":
                checks.append({"Check": str(row["check"]), "Status": "Fail", "Observed": str(row.detail)})
    for name, passed in [
        ("Unique regional market keys", not regional.duplicated(["geography", "category", "year"]).any()),
        ("Market-size years end by 2025", market.year.dropna().le(2025).all()),
    ]:
        checks.append({"Check": name, "Status": "Pass" if passed else "Fail", "Observed": str(passed)})
    return pd.DataFrame(checks)


def company_context(companies, region, category, baseline, year):
    d = _reported(companies, "volume_share_pct")
    d = d[d.geography.eq(region) & d.category.eq(category) & ~_flag(d.is_total)]
    years = sorted(d.loc[d.volume_share_pct.notna(), "year"].dropna().astype(int).unique())
    end = max((y for y in years if y <= year), default=None)
    start = max((y for y in years if y <= baseline), default=None)
    result = {"Region": region, "Category": category, "Selected share year": end,
              "Movement baseline": start, "Top company": "not reported", "Top share (%)": None,
              "n (both years)": 0, "Movers": "not reported", "Excluded companies": "none",
              "Note": "", "Modelled": False}
    if end is None:
        result["Note"] = "No reported company-share year at or before selection."
        return result
    eligible = d[~_flag(d.is_aggregate_company)].copy()
    top = top_company(eligible, region, category, end).data
    if not top.empty:
        result.update({"Top company": top.iloc[0].company, "Top share (%)": top.iloc[0].volume_share_pct})
    if end != year or start != baseline:
        result["Note"] = f"Requested {baseline}–{year}; using {start if start is not None else 'not reported'}–{end}. "
    if start is None or start >= end:
        result["Note"] += "Movement not reported: two distinct endpoint years required."
        return result
    endpoints = d[d.year.isin([start, end])]
    names = [set(endpoints.loc[endpoints.year.eq(y) & endpoints.volume_share_pct.notna(), "company"])
             for y in [start, end]]
    excluded = set(endpoints.company) - (names[0] & names[1])
    result["Excluded companies"] = ", ".join(sorted(excluded)) or "none"
    movement = company_share_change_pp(d, region, category, start, end)
    result["n (both years)"] = movement.n
    # A tiny tolerance handles binary representation of an exactly 0.1 pp change.
    movers = movement.data[movement.data.share_change_pp.abs().ge(.1 - 1e-12)].copy()
    movers = movers.sort_values("share_change_pp", key=lambda s: s.abs(), ascending=False).head(3)
    result["Movers"] = "; ".join(f"{r.company} {r.share_change_pp:+.1f} pp" for r in movers.itertuples()) or "none ≥ 0.1 pp"
    if "is_modelled" in endpoints:
        result["Modelled"] = bool(_flag(endpoints.is_modelled).any())
    return result


def comparison_report(tables, first, second, year, baseline):
    if first not in REGIONS or second not in REGIONS or first == second:
        raise ValueError("Choose two distinct supported regions.")
    if year > 2025 or baseline > year:
        raise ValueError("Use a market year through 2025 and a baseline at or before it.")
    market = _reported(tables["fact_market_size"], "volume_million_litres")
    checks = acceptance_checks(tables)
    pair = region_summary(market, year, baseline).data.set_index("geography").loc[[first, second]].copy()
    if baseline == year:
        pair[["reduced_cagr_pct", "regular_cagr_pct", "share_change_pp"]] = float("nan")
    findings = []
    for col, (label, unit) in METRICS.items():
        a, b = pair[col]
        if pd.isna(a) or pd.isna(b):
            findings.append(f"{label}: not reported for both regions")
        elif math.isclose(a, b, abs_tol=1e-9):
            findings.append(f"{label}: tied")
        else:
            gap = abs(a - b)
            display_gap = f"{gap:,.1f}" if gap >= .05 else "<0.1"
            findings.append(f"{label}: {first if a > b else second} leads by {display_gap} {unit}")
    base = market[market.geo_level.eq("region") & market.year.eq(baseline) &
                  market.category.eq("Reduced Sugar Carbonates")].set_index("geography").volume_million_litres
    base_values = [base.get(r, float("nan")) for r in [first, second]]
    reading = "Baseline reduced volumes: " + "; ".join(
        f"{r} {v:,.1f} M L" if pd.notna(v) else f"{r} not reported"
        for r, v in zip([first, second], base_values)) + ". "
    if all(pd.notna(v) and v > 0 for v in base_values):
        smaller = 0 if base_values[0] < base_values[1] else 1
        larger = 1 - smaller
        if (base_values[smaller] < base_values[larger] and
                pair.iloc[smaller].reduced_cagr_pct > pair.iloc[larger].reduced_cagr_pct):
            reading += f"{[first, second][smaller]}'s higher reduced CAGR starts from a smaller base. "
    for r, row in pair.iterrows():
        if pd.isna(row.reduced_cagr_pct) or pd.isna(row.regular_cagr_pct):
            reading += f"{r}: CAGR comparison not reported. "
        else:
            relation = "above" if row.reduced_cagr_pct > row.regular_cagr_pct else (
                "below" if row.reduced_cagr_pct < row.regular_cagr_pct else "equal to")
            reading += f"{r}: Reduced CAGR is {relation} Regular CAGR. "
    endpoints = market[market.geo_level.eq("region") & market.geography.isin([first, second]) &
                       market.year.isin([baseline, year])]
    modelled = endpoints.loc[_flag(endpoints.is_modelled), ["geography", "category", "year"]]
    missing = pair[list(METRICS)].isna()
    problems = not checks.Status.eq("Pass").all()
    confidence = "Low" if problems or missing.any().any() else ("Medium" if len(modelled) else "High")
    reason = "failed/uncheckable checks or missing metrics" if confidence == "Low" else (
        "modelled endpoints" if len(modelled) else "complete endpoints and passing checks")
    # This dashboard's sources are explicitly synthetic, irrespective of modelled flags.
    confidence_text = (f"Calculation confidence: {confidence} — {reason}; company shares are rounded to 0.1 pp. "
                       "Expansion-decision confidence: Low — synthetic data cannot establish a regional ranking for real expansion.")
    display = pair[list(METRICS)].rename(columns={c: v[0] for c, v in METRICS.items()})
    display.index.name = "Region"
    display = display.map(lambda v: "not reported" if pd.isna(v) else f"{v:,.1f}").reset_index()
    unavailable = [f"{r}: {', '.join(METRICS[c][0] for c in METRICS if missing.loc[r, c])}"
                   for r in pair.index if missing.loc[r].any()]
    return {"table": display, "findings": "; ".join(findings) + ".", "reading": reading,
            "confidence": confidence_text, "checks": checks, "modelled": modelled,
            "n": int(pair.reduced_share_pct.notna().sum()), "unavailable": unavailable,
            "missing_cells": int(market.volume_million_litres.isna().sum()),
            "not_reported_cells": int(market.value_status.eq("not_reported").sum())}
