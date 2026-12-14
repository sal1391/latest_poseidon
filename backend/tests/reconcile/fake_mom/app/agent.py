import pandas as pd
import streamlit  # noqa: F401
from snowflake.snowpark import Session  # noqa: F401

try:
    from app.azure_client import call_azure_complete  # noqa: F401
    from app.config import FULLY_QUALIFIED_TABLE  # noqa: F401
    from app.skill_loader import load_reference, load_skill_tree  # noqa: F401
    from app.snowflake_client import execute_query, get_available_months  # noqa: F401
except ImportError:
    from azure_client import call_azure_complete  # noqa: F401
    from config import FULLY_QUALIFIED_TABLE  # noqa: F401
    from skill_loader import load_reference, load_skill_tree  # noqa: F401
    from snowflake_client import execute_query, get_available_months  # noqa: F401


def _compute_kpis(df_a: pd.DataFrame, df_b: pd.DataFrame) -> dict:
    """Compute summary KPIs from the full dataframes (not truncated).

    This avoids the LLM computing different totals when dimensions change,
    since the totals are the same regardless of grouping.
    """
    def _safe_sum(df, col):
        if col in df.columns:
            return float(df[col].sum())
        return 0.0

    def _kpi(label, val_a, val_b):
        change = val_b - val_a
        pct = (change / val_a * 100) if val_a else 0.0
        return {"month_a": val_a, "month_b": val_b, "change": change, "pct_change": pct}

    vol_a = _safe_sum(df_a, "VOLUME")
    vol_b = _safe_sum(df_b, "VOLUME")
    gp_a = _safe_sum(df_a, "GP")
    gp_b = _safe_sum(df_b, "GP")
    margin_a = (gp_a / vol_a) if vol_a else 0.0
    margin_b = (gp_b / vol_b) if vol_b else 0.0
    won_a = _safe_sum(df_a, "WON")
    won_b = _safe_sum(df_b, "WON")
    inq_a = _safe_sum(df_a, "INQUIRIES")
    inq_b = _safe_sum(df_b, "INQUIRIES")
    lost_a = _safe_sum(df_a, "LOST")
    lost_b = _safe_sum(df_b, "LOST")

    return {
        "volume": _kpi("volume", vol_a, vol_b),
        "gp": _kpi("gp", gp_a, gp_b),
        "margin": _kpi("margin", margin_a, margin_b),
        "won": _kpi("won", won_a, won_b),
        "inquiries": _kpi("inquiries", inq_a, inq_b),
        "lost": _kpi("lost", lost_a, lost_b),
    }
