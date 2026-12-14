"""Load mom-comparison's deterministic functions from a read-only export folder.

The export's ``app.agent`` imports streamlit, snowflake.snowpark and (through
``app.config``) python-dotenv, which calls ``load_dotenv(override=True)``. The loader
stubs those for the duration of the import, then removes every trace: stubs, the
``app`` modules and the ``sys.path`` entry. It refuses to leave a changed environment.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class MomFunctions:
    compute_kpis: Callable[[Any, Any], dict]
    execute_query: Callable[[Any, str], Any]


def _decorator(*args: Any, **kwargs: Any) -> Any:
    """Works bare (``@st.cache_data``) and called (``@st.cache_data(ttl=1)``)."""
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]
    return lambda fn: fn


def _streamlit_stub() -> types.ModuleType:
    mod = types.ModuleType("streamlit")
    mod.cache_data = _decorator  # type: ignore[attr-defined]
    mod.cache_resource = _decorator  # type: ignore[attr-defined]
    return mod


def _snowpark_stub() -> types.ModuleType:
    mod = types.ModuleType("snowflake.snowpark")
    mod.Session = type("Session", (), {})  # type: ignore[attr-defined]
    return mod


def _dotenv_stub() -> types.ModuleType:
    mod = types.ModuleType("dotenv")
    mod.load_dotenv = lambda *a, **k: False  # type: ignore[attr-defined]
    return mod


def _requests_stub() -> types.ModuleType:
    return types.ModuleType("requests")


_MISSING = object()


def _is_app_module(name: str) -> bool:
    return name == "app" or name.startswith("app.")


def load_mom(path: Path) -> MomFunctions:
    deploy_mode = os.environ.get("DEPLOY_MODE")
    if deploy_mode not in (None, "local"):
        raise RuntimeError(
            "mom-comparison DEPLOY_MODE must be unset or 'local' to load it "
            f"(got {deploy_mode!r}); other modes call AWS Secrets Manager"
        )
    if any(_is_app_module(n) for n in sys.modules):
        raise RuntimeError("an 'app' module is already imported; refusing to load mom-comparison")

    stubs: dict[str, types.ModuleType] = {
        "streamlit": _streamlit_stub(),
        "snowflake.snowpark": _snowpark_stub(),
        "dotenv": _dotenv_stub(),
    }
    if importlib.util.find_spec("requests") is None:
        stubs["requests"] = _requests_stub()

    saved = {name: sys.modules.get(name, _MISSING) for name in stubs}
    env_before = dict(os.environ)
    path_entry = str(Path(path))
    try:
        # The real snowflake package (and snowflake.connector) must stay importable.
        importlib.import_module("snowflake")
        sys.modules.update(stubs)
        sys.path.insert(0, path_entry)
        agent = importlib.import_module("app.agent")
        functions = MomFunctions(
            compute_kpis=agent._compute_kpis, execute_query=agent.execute_query
        )
        if dict(os.environ) != env_before:
            os.environ.clear()
            os.environ.update(env_before)
            raise RuntimeError("mom-comparison import changed the environment")
        return functions
    finally:
        for name in [n for n in sys.modules if _is_app_module(n)]:
            del sys.modules[name]
        for name, previous in saved.items():
            if previous is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
        if path_entry in sys.path:
            sys.path.remove(path_entry)
