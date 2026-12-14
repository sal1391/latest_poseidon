import os

import streamlit as st


@st.cache_data
def load_skill_tree():
    return os.getcwd()


def load_reference():
    return None
