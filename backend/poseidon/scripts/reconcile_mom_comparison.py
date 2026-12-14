"""Reconcile Poseidon's Snowflake numbers against mom-comparison's deterministic functions.

    cd backend && .venv/Scripts/python.exe -m poseidon.scripts.reconcile_mom_comparison

Counts only on stdout; the mismatch detail file goes outside the repo. See
``poseidon/scripts/reconcile/run.py``.
"""

from __future__ import annotations

import sys

PANDAS_MESSAGE = 'install the reconcile extra: uv pip install -e "backend[reconcile]"'


def main(argv: list[str] | None = None) -> int:
    try:
        import pandas  # noqa: F401  (checked first: nothing below may import it before this)
    except ImportError:
        print(PANDAS_MESSAGE, file=sys.stderr)
        return 2
    from poseidon.scripts.reconcile.run import cli

    return cli(argv)


if __name__ == "__main__":
    sys.exit(main())
