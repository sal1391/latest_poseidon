import os

try:
    from dotenv import load_dotenv

    load_dotenv(override=True)
except ImportError:
    pass

FULLY_QUALIFIED_TABLE = os.getenv("FAKE_TABLE", "FAKE.DB.TABLE")
