"""Tests for the internal Next.js-to-Python skill-dispatch contract
(``poseidon.api.internal``) and its wiring into ``create_app``.

Unlike ``api/dev_runner.py`` -- the other HTTP surface that dispatches a skill
-- this router is mounted in EVERY habitat, because after the Next.js
migration it is the only way the application tier reaches a skill at all. The
two habitat tests below pin that (``local`` and ``spcs``), and with it the
unconditional ``SkillRegistry.discover()`` in ``app.py`` that makes it
possible.

Also unlike ``dev_runner``, this route is NOT "every response is HTTP 200":
a body that does not carry an identity is a 422 and an unregistered
``skill_id`` is a 404, both at the HTTP level, because the caller is another
service whose own client raises on a non-2xx (``web/src/lib/skills.ts``)
rather than a router loop that reads a structured failure. Once a real skill
runs, its ``SkillResult`` -- ``ok=False`` included -- comes back verbatim
inside a 200, exactly as ``dev_runner`` serializes it.

Every test here builds a placeholder-DSN app that never touches a real
database. The envelope test dispatches ``data_qa.metric_query`` with
well-formed arguments, so the skill DOES run and DOES fail to reach Postgres;
that failure is the point -- what is asserted is the envelope's five keys
surviving the trip, not the numbers inside it. The pg-backed golden for that
skill already lives in ``tests/test_dev_runner.py`` and in the skill's own
test module; re-driving it here would buy a second copy of the same
assertion, not new coverage.
"""

import re

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from poseidon.core.config import Settings
from poseidon.core.identity import DISABLED_DEFAULT_USER
from poseidon.core.skills.context import SkillContext
from poseidon.core.skills.registry import RegisteredSkill, SkillRegistry
from poseidon.core.skills.result import SkillResult, text_part

DISPATCH_PATH_TEMPLATE = "/internal/v1/skills/{skill_id}/dispatch"

# Present-and-non-blank is all Settings needs from a DSN it never successfully
# connects with -- mirrors tests/test_dev_runner.py's own placeholder.
_PLACEHOLDER_DSN = "postgresql+psycopg://nobody:nope@127.0.0.1:1/void"

_SALES_IDENTITY = {"sub": "dev|local", "roles": ["Poseidon:Sales"]}


def _settings(**overrides) -> Settings:
    """Explicit Settings rather than ``create_app()``'s own ``get_settings()``
    -- ``database_url`` has no default, so a bare ``create_app()`` would make
    these tests depend on an ambient ``DATABASE_URL`` (or a host ``.env``)
    for both their pass and their meaning. Same helper shape as
    tests/test_dev_runner.py."""
    defaults: dict = dict(
        _env_file=None,
        database_url=_PLACEHOLDER_DSN,
        internal_token="test-internal-token",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _app(**overrides):
    from poseidon.api.app import create_app

    return create_app(_settings(**overrides))


_TOKEN_HEADERS = {"X-Poseidon-Internal-Token": "test-internal-token"}


@pytest.fixture()
def client():
    return TestClient(_app(), headers=_TOKEN_HEADERS)


# ---------------------------------------------------------------------------
# habitat: mounted everywhere, registry always built
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("deploy_mode", ["local", "spcs", "ec2"])
def test_the_route_is_mounted_in_every_habitat_but_hidden_from_openapi(deploy_mode):
    app = _app(deploy_mode=deploy_mode)
    assert DISPATCH_PATH_TEMPLATE not in app.openapi()["paths"], deploy_mode
    resp = TestClient(app, headers=_TOKEN_HEADERS).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"),
        json={"args": {}, "identity": _SALES_IDENTITY},
    )
    # 404 with the route's OWN detail (naming the skill) proves the route ran;
    # an unmounted path would be FastAPI's bare {"detail": "Not Found"}.
    assert resp.status_code == 404, deploy_mode
    assert "no.such_skill" in resp.json()["detail"], deploy_mode


# ---------------------------------------------------------------------------
# the shared-secret gate (R25) and trace-id adoption
# ---------------------------------------------------------------------------


def _dispatch_body():
    return {"args": {}, "identity": _SALES_IDENTITY}


def test_missing_internal_token_is_401_problem():
    resp = TestClient(_app()).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"), json=_dispatch_body()
    )
    assert resp.status_code == 401
    assert resp.json() == {
        "type": "about:blank",
        "title": "internal token invalid",
        "detail": "missing or wrong X-Poseidon-Internal-Token header",
        "status": 401,
    }


def test_wrong_internal_token_is_401():
    resp = TestClient(_app(), headers={"X-Poseidon-Internal-Token": "nope"}).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"), json=_dispatch_body()
    )
    assert resp.status_code == 401


def test_unset_internal_token_refuses_every_caller_with_503():
    resp = TestClient(_app(internal_token=None), headers=_TOKEN_HEADERS).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"), json=_dispatch_body()
    )
    assert resp.status_code == 503
    assert resp.json()["title"] == "internal contract not configured"
    assert "POSEIDON_INTERNAL_TOKEN" in resp.json()["detail"]


def test_blank_internal_token_setting_means_unset():
    assert _settings(internal_token="   ").internal_token is None


def test_internal_token_is_read_from_POSEIDON_INTERNAL_TOKEN(monkeypatch):
    """P16-R4: ``Settings`` has no ``env_prefix``, so without an explicit
    ``validation_alias`` this field would bind to the env var
    ``INTERNAL_TOKEN`` (the field name, uppercased) rather than the actual
    variable name (``POSEIDON_INTERNAL_TOKEN``) compose/Task 8 set -- every
    internal route would 503 forever even with the intended variable set."""
    monkeypatch.setenv("POSEIDON_INTERNAL_TOKEN", "from-env")
    s = Settings(_env_file=None, database_url=_PLACEHOLDER_DSN)
    assert s.internal_token == "from-env"


def test_generic_INTERNAL_TOKEN_env_var_is_ignored(monkeypatch):
    from poseidon.core.config import Settings

    monkeypatch.delenv("POSEIDON_INTERNAL_TOKEN", raising=False)
    monkeypatch.setenv("INTERNAL_TOKEN", "should-not-bind")
    s = Settings(_env_file=None, database_url=_PLACEHOLDER_DSN)
    assert s.internal_token is None


def test_internal_routes_adopt_a_well_formed_inbound_trace_id(client):
    trace = "0" * 31 + "a"
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"),
        json=_dispatch_body(),
        headers={"X-Trace-Id": trace},
    )
    assert resp.headers["X-Trace-Id"] == trace


def test_internal_routes_ignore_a_malformed_inbound_trace_id(client):
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="no.such_skill"),
        json=_dispatch_body(),
        headers={"X-Trace-Id": "not-hex; drop table"},
    )
    assert re.fullmatch(r"[0-9a-f]{32}", resp.headers["X-Trace-Id"])


def test_public_routes_never_adopt_an_inbound_trace_id():
    resp = TestClient(_app()).get("/health/live", headers={"X-Trace-Id": "0" * 32})
    assert resp.headers["X-Trace-Id"] != "0" * 32


# ---------------------------------------------------------------------------
# input validation and unknown skills are HTTP-level failures
# ---------------------------------------------------------------------------


def test_dispatch_requires_identity(client):
    """No identity in the body is a malformed request, not an anonymous one:
    there is no fallback to the middleware's own user (see the module
    docstring of ``api/internal.py``), so a caller that omits it would
    otherwise get someone else's scope."""
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="data_qa.metric_query"),
        json={"args": {}},
    )
    assert resp.status_code == 422


def test_dispatch_requires_a_sub_inside_the_identity(client):
    """``identity: {}`` is the same fault one level down -- an empty object
    must not resolve to an empty sub, which is a value RLS would happily
    match nothing (or, worse, a row written under it) against."""
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="data_qa.metric_query"),
        json={"args": {}, "identity": {"roles": ["Poseidon:Sales"]}},
    )
    assert resp.status_code == 422


def test_dispatch_rejects_an_empty_sub(client):
    """``{"sub": ""}`` is the missing-key fault wearing a value: pydantic is
    perfectly happy with an empty string, and what it would reach is
    ``set_config('app.user_sub', '', true)`` -- an identity that matches no row
    and writes rows nobody can read back."""
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="data_qa.metric_query"),
        json={"args": {}, "identity": {"sub": "", "roles": ["Poseidon:Sales"]}},
    )
    assert resp.status_code == 422


def test_dispatch_rejects_a_whitespace_only_sub(client):
    """And the same fault with a length, which ``min_length`` alone does not
    catch."""
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="data_qa.metric_query"),
        json={"args": {}, "identity": {"sub": "   ", "roles": ["Poseidon:Sales"]}},
    )
    assert resp.status_code == 422


def test_dispatch_rejects_an_unknown_skill(client):
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="does_not.exist"),
        json={"args": {}, "identity": _SALES_IDENTITY},
    )
    assert resp.status_code == 404
    assert "does_not.exist" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# the SkillResult envelope, verbatim
# ---------------------------------------------------------------------------


def test_dispatch_returns_a_skill_result_envelope(client):
    """All five keys of ``dev_runner._serialize``'s wire shape, from a real
    dispatch of a real skill. The DSN is unreachable, so ``ok`` is False and
    ``error`` carries the structured failure -- which is exactly the case
    worth pinning: a failing skill is still a 200 carrying the envelope, not
    an HTTP error."""
    resp = client.post(
        DISPATCH_PATH_TEMPLATE.format(skill_id="data_qa.metric_query"),
        json={
            "args": {
                "entity": "MARINE_SALES_PLANNING_V",
                "metrics": ["GP"],
                "period": {"start": "2026-04-01", "end": "2026-05-01"},
            },
            "identity": _SALES_IDENTITY,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"ok", "parts", "proof", "artifacts", "error"}
    assert isinstance(body["ok"], bool)
    assert isinstance(body["parts"], list)


def test_a_skills_result_is_passed_through_untouched():
    """The envelope is a serialization, not a transformation: whatever the
    skill returned is what the caller reads. Asserted against a hand-built
    registry so the expected value is written here rather than derived from
    whatever a real skill happens to produce today."""
    parts = [text_part("hello from the probe")]
    app = _app()
    app.state.skill_registry = _registry_returning(
        SkillResult(ok=True, parts=parts, proof=["ontology:probe"])
    )
    resp = TestClient(app, headers=_TOKEN_HEADERS).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id=_PROBE_SKILL_ID),
        json={"args": {}, "identity": _SALES_IDENTITY},
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "ok": True,
        "parts": parts,
        "proof": ["ontology:probe"],
        "artifacts": [],
        "error": None,
    }


# ---------------------------------------------------------------------------
# the data-client factory (Phase 16 Task 3, R24 follow-up): an unsupported
# backend is a 501 raised at construction, before dispatch ever runs
# ---------------------------------------------------------------------------


def test_dispatch_on_the_snowflake_backend_runs_the_skill_with_the_factory_client(monkeypatch):
    """``probe.identity`` is registered here (it is not in ``_app()``'s
    default registry). ``data_backend="snowflake"`` now builds a real (lazy,
    unconnected) ``SnowflakeDataClient`` through the factory, so the skill runs
    and ``seen`` holds the request; the fake ``_default_connect`` proves
    nothing connected."""
    from poseidon.core.data.factory import reset_data_client_cache
    def fake_connect(**kwargs):
        raise AssertionError("dispatching the probe skill must not connect")

    monkeypatch.setattr("poseidon.core.data.snowflake_client._default_connect", fake_connect)
    reset_data_client_cache()
    try:
        seen: list[object] = []
        app = _app(
            data_backend="snowflake",
            snowflake_account="test-account",
            snowflake_warehouse="TEST_WH",
            snowflake_user="test-user",
            snowflake_role=None,
            snowflake_host=None,
            snowflake_authenticator="externalbrowser",
            snowflake_token_file=None,
        )
        app.state.skill_registry = _registry_recording(seen)
        resp = TestClient(app, headers=_TOKEN_HEADERS).post(
            DISPATCH_PATH_TEMPLATE.format(skill_id=_PROBE_SKILL_ID),
            json={"args": {}, "identity": _SALES_IDENTITY},
        )
    finally:
        reset_data_client_cache()
    assert resp.status_code == 200
    assert len(seen) == 1


# ---------------------------------------------------------------------------
# identity: the body's, never the middleware's
# ---------------------------------------------------------------------------


def test_the_body_identity_reaches_the_skill_not_the_middleware_user():
    """**The load-bearing property of this whole module.** ``app.py``'s
    identity middleware resolves ``request.state.user`` for every request,
    this one included -- but on this route that user is the web tier's own
    connection, not the person asking. The ``X-Dev-User: alice`` header below
    makes the two provably different (``dev|alice`` vs the body's
    ``sf|CAROL``): the skill must see the body's."""
    seen: list[object] = []
    app = _app()
    app.state.skill_registry = _registry_recording(seen)
    resp = TestClient(app, headers=_TOKEN_HEADERS).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id=_PROBE_SKILL_ID),
        json={
            "args": {},
            "identity": {"sub": "sf|CAROL", "roles": ["Poseidon:Analyst"]},
        },
        headers={"X-Dev-User": "alice"},
    )
    assert resp.status_code == 200
    (user,) = seen
    assert user.sub == "sf|CAROL"
    assert user.roles == ("Poseidon:Analyst",)
    # Not the middleware's -- neither its act-as sub nor its default one.
    assert user.sub not in ("dev|alice", DISABLED_DEFAULT_USER.sub)
    assert user.roles != DISABLED_DEFAULT_USER.roles


def test_roles_default_to_empty_and_are_a_tuple():
    """``roles`` is optional on the wire (a caller with no roles sends none)
    but ``UserContext.roles`` is a ``tuple[str, ...]``, so the conversion has
    to happen here -- a list would make the frozen identity mutable through
    its own field."""
    seen: list[object] = []
    app = _app()
    app.state.skill_registry = _registry_recording(seen)
    resp = TestClient(app, headers=_TOKEN_HEADERS).post(
        DISPATCH_PATH_TEMPLATE.format(skill_id=_PROBE_SKILL_ID),
        json={"args": {}, "identity": {"sub": "dev|nobody"}},
    )
    assert resp.status_code == 200
    (user,) = seen
    assert user.roles == ()
    assert user.email is None and user.name is None


# ---------------------------------------------------------------------------
# probe-skill scaffolding -- a hand-built SkillRegistry, no filesystem walk
# (mirrors test_emit_seam_loop_events.py's own no-discovery construction)
# ---------------------------------------------------------------------------

_PROBE_SKILL_ID = "probe.identity"


class _NoArgs(BaseModel):
    """Every probe skill here takes no arguments."""


def _registry(fn) -> SkillRegistry:
    return SkillRegistry(
        skills={
            _PROBE_SKILL_ID: RegisteredSkill(
                skill_id=_PROBE_SKILL_ID,
                args_model=_NoArgs,
                fn=fn,
                description="A probe skill for the internal dispatch tests -- never a real one.",
            )
        }
    )


def _registry_returning(result: SkillResult) -> SkillRegistry:
    def _run(_ctx: SkillContext, _args: _NoArgs) -> SkillResult:
        return result

    return _registry(_run)


def _registry_recording(seen: list[object]) -> SkillRegistry:
    def _run(ctx: SkillContext, _args: _NoArgs) -> SkillResult:
        seen.append(ctx.user)
        return SkillResult(ok=True)

    return _registry(_run)
