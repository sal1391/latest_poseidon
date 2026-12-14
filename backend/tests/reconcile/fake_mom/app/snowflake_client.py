import pandas as pd
import streamlit as st
from snowflake.connector.errors import ProgrammingError
from snowflake.snowpark import Session


@st.cache_data(ttl=600, show_spinner=False)
def get_available_months(session: Session):
    return []


def execute_query(session, sql: str) -> pd.DataFrame:
    head = sql.lstrip().upper()
    if not (head.startswith("SELECT") or head.startswith("WITH")):
        raise ProgrammingError("only SELECT")
    return session.sql(sql).to_pandas()
