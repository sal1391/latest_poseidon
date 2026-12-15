import requests

try:
    from app.config import FULLY_QUALIFIED_TABLE
except ImportError:
    from config import FULLY_QUALIFIED_TABLE


def call_azure_complete(prompt):
    return requests, FULLY_QUALIFIED_TABLE
