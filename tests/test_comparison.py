from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from carbonates.comparison import comparison_report, company_context
from carbonates.load import load_tables


def test_report_preserves_missing_values_and_discloses_failed_checks():
    tables = load_tables()
    m = tables["fact_market_size"]
    endpoint = m.geography.eq("North America") & m.geo_level.eq("region") & m.year.eq(2025)
    # Even a numeric placeholder labelled not_reported must never become evidence.
    m.loc[endpoint & m.category.eq("Reduced Sugar Carbonates"), "value_status"] = "not_reported"
    report = comparison_report(tables, "North America", "Asia Pacific", 2025, 2020)
    assert report["n"] == 1
    assert report["table"].iloc[0]["Reduced share (%)"] == "not reported"
    assert "Low" in report["confidence"]
    assert report["checks"].Status.eq("Uncheckable").any()
    assert report["unavailable"]


def test_company_context_excludes_aggregates_and_unpaired_companies():
    rows = []
    for year, name, share, aggregate in [
        (2020, "Aggregate", 70., True), (2025, "Aggregate", 70., True),
        (2020, "Leader", 20., False), (2025, "Leader", 22., False),
        (2020, "Tiny", 1., False), (2025, "Tiny", 1.04, False),
        (2025, "One year only", 5., False),
    ]:
        rows.append(dict(geography="North America", category="Reduced Sugar Carbonates",
                         year=year, company=name, volume_share_pct=share,
                         is_total=False, is_aggregate_company=aggregate, value_status="reported"))
    companies = pd.DataFrame(rows)
    report = company_context(companies, "North America", "Reduced Sugar Carbonates", 2020, 2025)
    assert report["Top company"] == "Leader"
    assert report["Excluded companies"] == "One year only"
    assert report["n (both years)"] == 3
    assert report["Movers"] == "Leader +2.0 pp"
    early = company_context(companies, "North America", "Reduced Sugar Carbonates", 2011, 2015)
    assert early["Selected share year"] is None
    assert early["Top company"] == "not reported"
    substituted = company_context(companies, "North America", "Reduced Sugar Carbonates", 2021, 2024)
    assert substituted["Selected share year"] == 2020
    assert "two distinct" in substituted["Note"]


def test_comparison_controls_follow_shared_filters_and_handle_first_year():
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run(timeout=60)
    assert not app.exception
    assert app.selectbox(key="comparison_region").value == "Asia Pacific"
    app.checkbox(key="comparison_companies").check().run(timeout=60)
    assert not app.exception
    company_table = next(df.value for df in app.dataframe if "Movers" in df.value.columns)
    assert len(company_table) == 2
    app.selectbox(key="dashboard_region").set_value("Asia Pacific").run(timeout=60)
    assert not app.exception
    assert app.selectbox(key="comparison_region").value != "Asia Pacific"
    app.slider(key="dashboard_year").set_value(2011).run(timeout=60)
    assert not app.exception
    pair = next(df.value for df in app.dataframe if "Reduced CAGR (%)" in df.value.columns)
    assert pair["Reduced CAGR (%)"].eq("not reported").all()
    assert pair["Share change (pp)"].eq("not reported").all()
    company_table = next(df.value for df in app.dataframe if "Movers" in df.value.columns)
    assert company_table["Top company"].eq("not reported").all()
