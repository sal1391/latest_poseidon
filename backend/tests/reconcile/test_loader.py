import os
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("pandas")

from poseidon.scripts.reconcile.loader import MomFunctions, load_mom  # noqa: E402

FIXTURE = Path(__file__).parent / "fake_mom"
SENTINEL = "POSEIDON_RECONCILE_FIXTURE_SENTINEL"


@pytest.fixture
def mom_copy(tmp_path):
    root = tmp_path / "mom"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("__pycache__"))
    for d in (root, root / "app"):
        (d / ".env").write_text(f"{SENTINEL}=changed\n")
    return root


@pytest.fixture(autouse=True)
def _clean_deploy_mode(monkeypatch):
    monkeypatch.delenv("DEPLOY_MODE", raising=False)
    monkeypatch.delenv(SENTINEL, raising=False)


def test_loader_returns_functions_from_fixture():
    import pandas as pd

    funcs = load_mom(FIXTURE)
    assert isinstance(funcs, MomFunctions)
    a = pd.DataFrame({"VOLUME": [1.0, 2.0], "GP": [10.0, 5.0]})
    b = pd.DataFrame({"VOLUME": [4.0], "GP": [1.0]})
    kpis = funcs.compute_kpis(a, b)
    assert kpis["volume"]["month_a"] == 3.0
    assert kpis["volume"]["month_b"] == 4.0
    assert callable(funcs.execute_query)


def test_loader_leaves_environ_unchanged(mom_copy):
    before = dict(os.environ)
    load_mom(mom_copy)
    assert dict(os.environ) == before
    assert SENTINEL not in os.environ


def test_loader_does_not_leak_stubs():
    sys.modules.pop("streamlit", None)
    path_before = list(sys.path)
    load_mom(FIXTURE)
    assert "streamlit" not in sys.modules
    assert "snowflake.snowpark" not in sys.modules
    assert sys.path == path_before


def test_loader_restores_preexisting_modules():
    sentinel = object()
    original = sys.modules.get("dotenv")
    sys.modules["dotenv"] = sentinel  # type: ignore[assignment]
    try:
        load_mom(FIXTURE)
        assert sys.modules["dotenv"] is sentinel
    finally:
        if original is None:
            sys.modules.pop("dotenv", None)
        else:
            sys.modules["dotenv"] = original


def test_loader_removes_app_modules():
    load_mom(FIXTURE)
    assert not [n for n in sys.modules if n == "app" or n.startswith("app.")]


def test_loader_refuses_non_local_deploy_mode(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "prod")
    with pytest.raises(RuntimeError, match="DEPLOY_MODE"):
        load_mom(FIXTURE)
    assert "app" not in sys.modules


def test_loader_refuses_when_app_already_imported(monkeypatch):
    import types

    monkeypatch.setitem(sys.modules, "app", types.ModuleType("app"))
    with pytest.raises(RuntimeError, match="app"):
        load_mom(FIXTURE)
