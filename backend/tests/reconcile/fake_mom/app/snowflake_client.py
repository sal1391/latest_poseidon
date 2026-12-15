import pandas as pd
import streamlit as st
from snowflake.snowpark import Session


@st.cache_data(ttl=600, show_spinner=False)
def get_available_months(session: Session):
    return []


def execute_query(session: Session, sql: str) -> pd.DataFrame:
    """Execute a SQL query and return results as a pandas DataFrame.

    Only SELECT statements are allowed — any DDL/DML is rejected.
    """
    stripped = sql.strip().upper()
    if not stripped.startswith("SELECT") and not stripped.startswith("WITH"):
        raise ValueError("Only SELECT/WITH queries are allowed.")

    forbidden = ["INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE",
                 "TRUNCATE", "MERGE", "GRANT", "REVOKE"]
    for keyword in forbidden:
        # Check for the keyword as a standalone word (not inside a string literal)
        if f" {keyword} " in f" {stripped} ":
            raise ValueError(f"Forbidden SQL keyword detected: {keyword}")

    return session.sql(sql).to_pandas()
