import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment contract -- docs/architecture/07-infrastructure.md section 6.

    Startup crashes on any missing or malformed value: no half-configured
    server ever accepts traffic.
    """

    # POSEIDON_ENV_FILE selects the dotenv to read; set it to "" to read none.
    # Containers bind-mount the repo, so a host `backend/.env` would otherwise
    # shadow the environment the orchestrator passes in -- compose sets it empty.
    model_config = SettingsConfigDict(
        env_file=os.getenv("POSEIDON_ENV_FILE", ".env"), extra="ignore"
    )

    deploy_mode: Literal["local", "spcs", "ec2"] = "local"
    database_url: str
    data_backend: Literal["synthetic", "snowflake"] = "synthetic"
    identity_mode: Literal["disabled", "auth0", "spcs_ingress"] = "disabled"
    auth0_domain: str | None = None
    auth0_audience: str | None = None
    auth0_client_id: str | None = None
    # Phase 9 Task 3 (doc 05 section 2, decision D22): spcs_ingress's own
    # role allowlist -- the "config choice, recorded per environment" doc
    # 05 section 2 calls for (the alternative it names but this task does
    # NOT implement is a live Snowflake-role lookup at login). Comma-
    # separated in a real .env/compose file -- the same ergonomic string
    # shape cors_allow_origins already uses, split by this field's own
    # split_spcs_sales_users validator below; a Python list literal (a
    # test's direct keyword override) passes through unchanged. "*" is a
    # real, meaningful member (Global Constraints: "* = everyone gets
    # Poseidon:Sales"), so unlike cors_allow_origins there is no
    # wildcard-rejecting validator for this field. Defaults to an empty
    # list: the fail-closed choice -- an operator must explicitly name at
    # least one user (or "*") before ANY spcs_ingress identity is granted
    # Poseidon:Sales; core/identity_spcs.py's SpcsIngressProvider resolves
    # an unconfigured allowlist as "authenticated, role-less" rather than
    # a boot error, since an empty allowlist is a valid, if inert,
    # environment, not a misconfiguration.
    spcs_sales_users: list[str] = []
    # Phase 15 Task 7 (PLACEHOLDER -- Carlos is waiting on the Snowflake
    # stored-procedure code; see core/email_source.py's own module
    # docstring). In spcs_ingress mode Sf-Context-Current-User carries a
    # bare username and identity_spcs.py leaves email/name as None -- the
    # email is assumed today to come from Entra (the SSO in front of
    # Snowflake), never resolved by this app. This switch names a second,
    # configurable source: a Snowflake stored procedure that maps the
    # username to an email. "entra" (the default) is zero behaviour
    # change; "snowflake_proc" resolves through email_source.resolve_email,
    # whose stub RAISES rather than calling Snowflake -- the follow-up task
    # fills it in once the real procedure exists. NOT wired into
    # identity_spcs.py yet (this task's own explicit scope limit).
    identity_email_source: Literal["entra", "snowflake_proc"] = "entra"
    # The fully qualified procedure name (e.g. "DB.SCHEMA.GET_USER_EMAIL")
    # the snowflake_proc source will call once it is real. Required when
    # identity_email_source="snowflake_proc" -- enforced below by
    # snowflake_email_proc_required_when_selected -- so a misconfigured
    # deploy dies at boot, not at first login. Empty/unset otherwise: no
    # other source reads this field.
    snowflake_email_proc: str | None = None
    llm_profile: Literal["bedrock", "cortex", "anthropic"] = "bedrock"
    # Phase 17 PR C (spec 9.1/9.2, D68): credentials for the two new
    # providers. All optional: both providers construct without credentials
    # or network, and each names what is missing in its own pinned error at
    # call time. Inside SPCS the Cortex token is a FILE
    # (/snowflake/session/token) the provider reads at call time, so there
    # is deliberately no boot validator for cortex; SPCS also sets
    # SNOWFLAKE_HOST, which cortex_account_url falls back to.
    anthropic_api_key: str | None = None
    snowflake_account_url: str | None = None
    snowflake_host: str | None = None
    snowflake_cortex_token: str | None = None
    snowflake_cortex_token_type: (
        Literal["OAUTH", "KEYPAIR_JWT", "PROGRAMMATIC_ACCESS_TOKEN"] | None
    ) = None
    # Phase 19 data client (D87): the Snowflake connection for
    # data_backend="snowflake". All optional at field level; the boot
    # validator snowflake_data_backend_requires_connection below enforces what
    # the chosen backend needs. The password is never a field: sign-in is
    # external browser (default), a programmatic access token (file or env),
    # or OAuth.
    snowflake_account: str | None = None
    snowflake_user: str | None = None
    snowflake_role: str | None = None
    snowflake_warehouse: str | None = None
    snowflake_authenticator: Literal["externalbrowser", "programmatic_access_token", "oauth"] = (
        "externalbrowser"
    )
    snowflake_token: SecretStr | None = None
    snowflake_token_file: Path | None = None
    snowflake_statement_timeout_seconds: int = 120
    llm_mode: Literal["stub", "live"] = "stub"
    # Phase 5 (doc 03 sections 1-2): LLM role routing. ``None`` defers to the
    # packaged default resolved by the LLM layer itself
    # (core/llm/roles.py's DEFAULT_MODELS_PATH) -- this file stays a pure
    # environment contract with no filesystem knowledge of its own.
    models_path: Path | None = None
    prompts_dir: Path | None = None
    # Agent loop iteration cap (doc 03 section 3): generous enough for a
    # data_qa/research tool chain, finite so a self-correction loop can't
    # spin forever.
    agent_max_iterations: int = 10
    # Phase 7 Task 1 (doc 02 section 7, decision D23): read by
    # ToolServerRegistry (poseidon/mcp/registry.py) to resolve the research
    # tool's transport -- "direct" (the in-house REST adapter, default) or
    # "mcp" (the MCP-transport client). Both fields predate this task
    # (scaffolded in the initial commit); the transports themselves ship in
    # Task 2 (direct) and Task 3 (mcp).
    tool_transport_perplexity: Literal["direct", "mcp"] = "direct"
    perplexity_api_key: str | None = None
    memory_max_chars: int = 8000
    memory_keep_versions: int = 20
    # Phase 13 Task 4 (doc 05 section 5, decision D31): how long a
    # conversation must sit untouched before poseidon.scripts.memory_worker
    # will claim its memory_outbox row and distill it. This is THE trigger
    # for background distillation -- decision D31 chose an explicit idle
    # threshold served by a durable queue over an in-process debounce timer
    # precisely because "the conversation ended" is not an event the server
    # ever receives; only inactivity is observable, and only a durable row
    # survives the restart a debounce timer would lose every pending
    # distillation to. The value is a real trade-off, not a formality: too
    # short and the worker distills a conversation the user is still in the
    # middle of (burning a model call on half a thought, and writing a
    # memory version the very next turn invalidates); too long and a
    # preference the user stated this morning is not in their prompt this
    # afternoon. 30 is doc 05 section 5's own named default -- long enough
    # that a coffee break does not trip it, short enough that a single
    # working session's preferences are remembered by the next one.
    memory_idle_minutes: int = 30
    # Phase 13 Task 4: how many failed distillation attempts a memory_outbox
    # row absorbs before the worker gives up and moves it to status='failed'
    # (retaining last_error for inspection -- doc 05 section 5: "never
    # silently dropped"). A ceiling has to exist at all because the retry
    # path is otherwise unbounded: a row whose conversation reliably breaks
    # the distiller -- a prompt-length edge case, a model that answers
    # non-JSON every single time -- would otherwise be re-claimed on every
    # poll forever, spending a model call each cycle for an answer that
    # never lands. 5 is this plan's own choice (doc 05 section 5 names the
    # ladder but not the number): generous enough to ride out a transient
    # provider outage or a deploy-window blip across several polls, small
    # enough that a genuinely poisoned row stops costing money within an
    # hour or two rather than indefinitely. A `failed` row is terminal only
    # until the conversation sees another turn -- ConversationOutbox.touch
    # fully re-arms it (status back to 'pending', attempts back to 0), so
    # this ceiling never permanently disqualifies a live conversation.
    memory_max_attempts: int = 5
    # Phase 6 Task 4: which chat HTTP surface poseidon.api.app.create_app mounts.
    # "mock" is the default so every existing env/test keeps today's scripted
    # demo (mock_chat.py) with zero config changes; an operator opts into the
    # real execute_turn pipeline (live_chat.py) by setting CHAT_MODE=live.
    chat_mode: Literal["mock", "live"] = "mock"
    # Phase 9 Task 2 (doc 05 section 2): the chat-send POST's token-bucket
    # rate limit, keyed by sub (api/auth.py's ChatRateLimiter). ``None``
    # (the unset default) resolves MODE-DEPENDENTLY -- see
    # effective_rate_limit_chat_per_minute below -- rather than a plain
    # numeric default, so "0 = off, and OFF in disabled mode by default"
    # (Global Constraints) can hold at once: 0 in identity_mode="disabled"
    # (no existing dev/test flow is ever rate-limited by surprise), 30 in
    # every other mode. An operator's EXPLICIT override -- including 0,
    # which always means off -- is honored in every mode, not only auth0/
    # spcs_ingress: a judgment call (disclosed in this task's report)
    # favoring one flexible mechanism over a rigid "disabled mode never
    # rate-limits, full stop" rule that would make local rate-limit testing
    # impossible.
    rate_limit_chat_per_minute: int | None = None
    # Phase 9 Task 2: explicit CORS allowlist. Defaults to the Vite dev
    # origin so localhost:5173 keeps working with zero configuration.
    cors_allow_origins: list[str] = ["http://localhost:5173"]
    # Phase 10 Task 1, round-0 correction (doc 05 section 4, decision D28's
    # "runtime enforcement on privileged DSNs" amendment): the role
    # poseidon.core.db.rls_transaction additionally SET LOCAL ROLEs to,
    # immediately after set_config, on every RLS-scoped transaction. Exists
    # because a Postgres superuser (or any BYPASSRLS role) unconditionally
    # bypasses row-level security -- FORCE ROW LEVEL SECURITY cannot touch
    # it -- and this project's own local compose Postgres image bootstraps
    # its DATABASE_URL role as exactly that (POSTGRES_USER becomes the
    # cluster superuser by the official image's own convention; discovered
    # in Task 1's RLS test suite, see poseidon.core.db's module docstring
    # for the full story). Defaults to "poseidon_app" -- migration 0004's
    # own non-owner, non-BYPASSRLS role -- so RLS is enforced by the
    # runtime connection itself, not only by tests written against it.
    # ``None`` disables the SET ROLE entirely: a real deploy whose
    # DATABASE_URL already authenticates as a properly non-privileged role
    # (doc 05 section 4's expected shape) needs no role switch, and SET
    # ROLE to a role the connection has no membership in would itself
    # raise a permissions error on every single request -- an operator
    # running a non-privileged DSN sets this empty/None rather than have
    # every chat request fail closed on a permissions error instead of an
    # RLS filter.
    database_app_role: str | None = "poseidon_app"
    # Phase 16 Task 1 (spec section 5.2): the shared secret every route under
    # api/internal.py requires in the X-Poseidon-Internal-Token header. No
    # default on purpose -- unset means the internal routes answer 503 to
    # every caller rather than letting one through. Compose injects a dev
    # value into `backend`; the Next.js app reads the SAME variable name.
    #
    # P16-R4: this ``Settings`` class has no ``env_prefix``, so pydantic-
    # settings would otherwise bind this field to the env var ``INTERNAL_
    # TOKEN`` (the field name, uppercased) rather than ``POSEIDON_INTERNAL_
    # TOKEN`` -- silently leaving the field ``None`` (and every internal
    # route 503ing forever) even with the intended variable set.
    #
    # Final review: an ``AliasChoices("internal_token", "POSEIDON_INTERNAL_
    # TOKEN")`` here previously let a GENERIC ``INTERNAL_TOKEN`` env var bind
    # first (and alone) -- pydantic-settings tries aliases in the order
    # given, and env vars always outrank a Python-default kwarg, so a
    # coincidental ``INTERNAL_TOKEN`` in the environment would silently win
    # over the intended ``POSEIDON_INTERNAL_TOKEN``. The single explicit
    # ``validation_alias`` below makes ``POSEIDON_INTERNAL_TOKEN`` the ONLY
    # env name this field binds to.
    #
    # Deliberately NOT ``model_config``'s ``populate_by_name=True``: in
    # pydantic-settings 2.14.2, ``EnvSettingsSource._extract_field_info``
    # adds a field's OWN name as a second env-var candidate whenever
    # ``populate_by_name`` is set -- for EVERY field, not just this one's
    # ``__init__`` kwargs -- which would silently re-admit ``INTERNAL_TOKEN``
    # as a working alias for this field's environment lookup and reopen
    # exactly the bug this fix closes. ``__init__`` below instead maps a
    # direct ``internal_token=`` kwarg (every existing test's construction)
    # onto the real alias name before delegating to ``BaseSettings``, so the
    # env source is never given a reason to look at the field's own name.
    internal_token: str | None = Field(
        default=None,
        validation_alias="POSEIDON_INTERNAL_TOKEN",
    )

    def __init__(self, **values: object) -> None:
        if "internal_token" in values:
            values.setdefault("POSEIDON_INTERNAL_TOKEN", values.pop("internal_token"))
        super().__init__(**values)

    # Phase 11 Task 4 (doc 06 observability): the threshold poseidon.scripts.
    # cost_rollup's --spike-check mode reads to flag a turn_run row whose
    # input_tokens + output_tokens exceeds it -- a config choice, recorded
    # per environment, the same "0 = off" shape rate_limit_chat_per_minute's
    # own effective_rate_limit_chat_per_minute property already uses
    # elsewhere in this file. Defaults to 0 (off): an un-configured operator
    # gets a script that runs and says so plainly (a "disabled" line, never
    # a silent zero-results roll-up that reads as "nothing ever spikes"),
    # rather than an arbitrary numeric guess this file would otherwise have
    # to invent with no environment-specific basis for picking it.
    token_spike_threshold: int = 0
    # Phase 14 Task 5 (doc 07 section 2): the directory of BUILT SPA assets
    # (a Vite `dist`) that poseidon.api.app.create_app serves from "/" when
    # this is set -- the single-origin production shape, one container
    # answering both the API and the frontend so there is no second static
    # host, no cross-origin preflight, and no CORS allowlist entry for the
    # app's own UI. ``None`` (the default) mounts NOTHING: local development
    # keeps serving the frontend from Vite's own dev server through its
    # `/api` proxy (frontend/vite.config.ts), which is what gives hot module
    # reload, and every existing test in this suite keeps the app shape it
    # was written against. Typed ``str``, not ``Path``: it is a container-
    # absolute path handed straight to Starlette's StaticFiles (which
    # accepts either) and is never joined, walked, or compared here -- a
    # Path would add filesystem semantics this file deliberately has none
    # of. NOT validated for existence at boot, unlike the fail-fast
    # discipline this file's own docstring pins for malformed values:
    # StaticFiles itself raises at mount time if the directory is missing
    # (its own check_dir=True default), which is the SAME boot-time failure
    # a validator here would produce, only with the more accurate error --
    # so duplicating it would just be a second place to keep in sync.
    static_dir: str | None = None

    @field_validator("database_url")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be blank")
        return v

    @field_validator("database_app_role", mode="before")
    @classmethod
    def blank_database_app_role_means_none(cls, v: object) -> object:
        """An empty string is the ergonomic way to write "unset" in a
        ``.env``/compose file (``DATABASE_APP_ROLE=``) -- pydantic would
        otherwise happily accept the literal empty string as this field's
        value (a valid ``str``, just not a valid Postgres role name), which
        would turn a deliberate opt-out into a crash on the first real
        ``rls_transaction`` call (``core.db``'s ``_validate_app_role``
        rejects the empty string) instead of simply resolving to ``None``
        the way an operator setting it blank almost certainly means.
        """
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("internal_token", mode="before")
    @classmethod
    def blank_internal_token_means_none(cls, v: object) -> object:
        """``POSEIDON_INTERNAL_TOKEN=`` in a compose file means unset, the
        same way ``DATABASE_APP_ROLE=`` does (validator above)."""
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def split_cors_origins(cls, v: object) -> object:
        """Env vars (and dotenv values) are always plain strings -- a
        comma-separated ``CORS_ALLOW_ORIGINS=http://a,http://b`` is the
        ergonomic shape for a real ``.env``/compose file, far simpler to
        author than a JSON array literal. A value that is already a list
        (this field's own Python-literal default, or a direct keyword
        override from a test) passes through unchanged.
        """
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @field_validator("cors_allow_origins")
    @classmethod
    def no_wildcard_cors_origin(cls, v: list[str]) -> list[str]:
        """Global Constraints: "never * with credentials". Starlette's own
        CORSMiddleware technically works around a literal "*" origin by
        reflecting the caller's actual Origin header back when
        allow_credentials is True (verified by reading its source) --
        which defeats the allowlist's whole purpose (ANY origin is then
        treated as allowed) even though it avoids the literal browser-side
        "*"-plus-credentials rejection. Rejected here, at boot, rather than
        trusted to never be misconfigured later -- the same fail-fast
        discipline this file's own docstring pins for every other
        malformed value.
        """
        if "*" in v:
            raise ValueError(
                "cors_allow_origins must not contain '*' -- this app always "
                "sends credentials (api/app.py's CORSMiddleware wiring)"
            )
        return v

    @field_validator("spcs_sales_users", mode="before")
    @classmethod
    def split_spcs_sales_users(cls, v: object) -> object:
        """The identical ergonomic string-to-list parse ``split_cors_
        origins`` above already established for env vars (always plain
        strings) -- kept as this field's OWN validator, matching this
        file's one-validator-per-field convention, rather than extracting
        a shared helper neither field asked for. Unlike CORS's origin
        allowlist, "*" is a valid, meaningful member here (Global
        Constraints: "* = everyone gets Poseidon:Sales" -- doc 05 section
        2's "config choice, recorded per environment"), so there is no
        wildcard-rejecting counterpart to ``no_wildcard_cors_origin``
        above for this field.
        """
        if isinstance(v, str):
            return [name.strip() for name in v.split(",") if name.strip()]
        return v

    @model_validator(mode="after")
    def auth0_fields_required_in_auth0_mode(self) -> "Settings":
        if self.identity_mode == "auth0":
            missing = [
                name
                for name in ("auth0_domain", "auth0_audience", "auth0_client_id")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(f"identity_mode=auth0 requires: {', '.join(missing)}")
        return self

    @model_validator(mode="after")
    def snowflake_email_proc_required_when_selected(self) -> "Settings":
        if self.identity_email_source == "snowflake_proc" and not self.snowflake_email_proc:
            raise ValueError(
                "identity_email_source=snowflake_proc requires snowflake_email_proc"
            )
        return self

    @model_validator(mode="after")
    def anthropic_key_required_when_live(self) -> "Settings":
        if (
            self.llm_mode == "live"
            and self.llm_profile == "anthropic"
            and not self.anthropic_api_key
        ):
            raise ValueError(
                "llm_profile=anthropic with llm_mode=live requires anthropic_api_key "
                "(ANTHROPIC_API_KEY)"
            )
        return self

    @model_validator(mode="after")
    def snowflake_data_backend_requires_connection(self) -> "Settings":
        if self.data_backend == "snowflake":
            missing = [
                n
                for n, v in (
                    ("SNOWFLAKE_ACCOUNT", self.snowflake_account),
                    ("SNOWFLAKE_WAREHOUSE", self.snowflake_warehouse),
                )
                if not v
            ]
            if self.snowflake_authenticator != "oauth" and not self.snowflake_user:
                missing.append("SNOWFLAKE_USER")
            if missing:
                raise ValueError("data_backend=snowflake requires " + ", ".join(missing))
        return self

    @property
    def cortex_account_url(self) -> str | None:
        """Where the Cortex provider sends requests: the explicit
        ``snowflake_account_url``, else the SPCS-provided ``snowflake_host``
        as an https URL, else ``None`` (the provider names what is missing)."""
        if self.snowflake_account_url:
            return self.snowflake_account_url
        if self.snowflake_host:
            return f"https://{self.snowflake_host}"
        return None

    @property
    def effective_rate_limit_chat_per_minute(self) -> int:
        """Resolves ``rate_limit_chat_per_minute``'s mode-dependent default
        -- see that field's own comment for the judgment call this method
        implements. An explicit value (including 0) always wins; ``None``
        (unset) resolves to 0 in ``disabled`` mode, 30 otherwise.
        """
        if self.rate_limit_chat_per_minute is not None:
            return self.rate_limit_chat_per_minute
        return 0 if self.identity_mode == "disabled" else 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
