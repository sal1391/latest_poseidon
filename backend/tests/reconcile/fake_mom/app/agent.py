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
    def _safe_sum(df, col):
        return float(df[col].sum()) if col in df.columns else 0.0

    def _kpi(val_a, val_b):
        change = val_b - val_a
        pct = (change / val_a * 100) if val_a else 0.0
        return {"month_a": val_a, "month_b": val_b, "change": change, "pct_change": pct}

    out = {}
    for key, col in (("volume", "VOLUME"), ("gp", "GP"), ("won", "WON")):
        out[key] = _kpi(_safe_sum(df_a, col), _safe_sum(df_b, col))
    return out
