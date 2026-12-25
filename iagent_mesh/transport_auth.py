"""Transport auth for mesh tools — verify-if-present now, require later.

WHAT THIS REPLACES, and why it is not "adding auth to a fleet that had none".
`MeshTool`'s /execute handler already carried a check:

    if not auth_header and not os.getenv("LOCAL_DEV"):
        raise HTTPException(403, "Missing Topaz Ticket")

That is PRESENCE-ONLY. It refuses an absent header and accepts ANY value present —
`Authorization: Bearer anything` passes. A presence check is not authentication; it is a
gate that a manifest counts as present while it verifies nothing. CLOSED IN 0.2.0 (68e28c0)
by this module.

It was the third instance of that class in this arc, and the other two are recorded here with
their real status so this paragraph cannot read as a list of live holes:

  * `core/authz.py` importable-but-never-applied — CLOSED. Retired rather than repaired
    (invincible-agent 4500f2a, 2026-08-07): the module a manifest told everyone to adopt was
    deleted, because a gate nobody applies is worse than an absent one.
  * the DA read path deferring to a gateway keyed on a payload field — STILL OPEN, tracked as
    ``[[da-sends-no-user-token]]``. Engine DA takes its read subject from an unauthenticated
    request field rather than from a verified token, so the read is per-user in shape only.
    Named here because this SDK now offers the alternative — `CallerIdentity` on the handler,
    `require_authz_id()` at the read — which is what that item converges on.

THE POSTURE IS DECLARED AND ANNOUNCED, NEVER IMPLIED
    OBSERVE  (default) — validate any token that arrives, record the outcome, REFUSE NOTHING.
    REQUIRE            — a valid token is mandatory; missing or invalid is 401/403.

**The default is OBSERVE TODAY and the flip to REQUIRE is planned, tracked as
``[[transport-flip]]``.** Its stated precondition is not a date but a reading: every caller
enumerated and minting, corroborated by the gauge below. So the "refuses nothing" above is a
declared, instrumented, time-boxed posture with a named owner — not an oversight.

Default is OBSERVE **because this ships to every engine at once**. The retroactive-inheritance
property that makes an SDK the right place for a cross-cutting obligation is exactly what makes
a refusing default dangerous: it would deny every token-less caller fleet-wide on the next
rebuild — the empty-caller incident shipped as a library bump. Callers migrate first; the flag
flips after.

WHY ITS OWN FLAG, not `ENABLE_AGENTIC_AUTH`. That flag gates two Topaz ASKS (catalog can_view,
per-chunk can_read). It was found on 2026-08-07 to gate no JWT verification at all — the
verification function existed and was applied nowhere. THAT GAP IS CLOSED: verification lives
in this module (`verify_bearer`) and is applied at every engine as an app-level dependency
(SDK 0.2.0 / invincible-agent fb82af6). What remains is the flag's own flip, tracked as
``[[agentic-auth-flip]]`` and blocked on ``[[transport-flip]]``.

Overloading `ENABLE_AGENTIC_AUTH` to also mean "require JWTs" would recreate the three-jobs
hazard on a flag whose blast radius was just corrected downward. These are different
enforcement layers with different caller-readiness gates, so they stay independently flippable.

READING THE MIGRATION RATHER THAN ASSERTING IT. In OBSERVE mode every request logs its caller
posture, so "all callers migrated" stops being an enumeration someone vouches for and becomes a
gauge: the flip is ready when the unverified-caller count reads zero. `transport auth: OBSERVE
(default)` is also a pre-positioned assertion — after the contract phase it is a string the
system must never emit.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
from contextvars import ContextVar
from typing import Any, Optional

# MODULE-LEVEL on purpose, and GUARDED — these are not in tension, they are the same
# requirement stated twice.
#
# MODULE-LEVEL: this file uses `from __future__ import annotations`, so every annotation is a
# STRING that FastAPI resolves via typing.get_type_hints() against MODULE GLOBALS. Importing
# Request inside the factory made it a local, the string "Request" did not resolve, and FastAPI
# fell back to treating the parameter as a QUERY param — every request 422'd with
# {'loc': ['query','request']}. A dependency that 422s on every call is a fleet-wide outage
# shipped as a library bump; the OBSERVE-serves tests caught it.
#
# GUARDED: `CallerIdentity` and `current_caller()` — the entire CLIENT surface of this module —
# touch no fastapi symbol. Only the server-side dependency factory does. Leaving this import
# unguarded made `import iagent_mesh` require a web framework, so a consumer that installed the
# SDK for the client surface alone could not import it at all.
#
# THE INVARIANT THAT MAKES BOTH TRUE AT ONCE: `Request` stays a MODULE GLOBAL on both branches.
# The guard REBINDS the name, it does not MOVE it. Do not "simplify" this into a function-local
# import inside the factory — that is exactly the change that caused the 422 outage above, and
# `from __future__ import annotations` is what makes that fail rather than what makes it safe.
try:
    from fastapi import HTTPException, Request
except ImportError as _exc:  # the client surface below needs neither
    HTTPException = None
    Request = None
    _FASTAPI_MISSING = getattr(_exc, "name", None) or "fastapi"
else:
    _FASTAPI_MISSING = None

logger = logging.getLogger("iagent_mesh.transport_auth")

POSTURE_OBSERVE = "OBSERVE"
POSTURE_REQUIRE = "REQUIRE"


def _raw_posture() -> Optional[str]:
    return os.getenv("REQUIRE_TRANSPORT_AUTH")


def resolve_posture() -> str:
    raw = _raw_posture()
    return POSTURE_REQUIRE if (raw or "").lower() in ("true", "1", "yes") else POSTURE_OBSERVE


def posture_line(component: str = "mesh-tool") -> str:
    """The startup announcement. Names the SOURCE as well as the state, per the
    admitted_by pattern: after the contract phase `OBSERVE (default)` must be impossible,
    and a line that cannot tell "nobody configured this" from "someone chose this" cannot
    demonstrate that."""
    src = "explicit config" if _raw_posture() is not None else "default"
    return f"transport auth: {resolve_posture()} ({src}) [{component}]"


_PKG_LOGGER = logging.getLogger("iagent_mesh")
_AUTOCONFIG_MARK = "_iagent_mesh_gauge_handler"


def _emits_info(lg: logging.Logger) -> bool:
    """Would an INFO record on `lg` actually reach a handler?

    Two independent ways to emit nothing, and both must be checked: the record can be
    filtered by EFFECTIVE LEVEL before dispatch, or it can pass the level and find NO
    HANDLER anywhere on the propagation chain (falling to `logging.lastResort`, which is
    itself WARNING). Checking one and not the other is how this bug survived review.
    """
    if lg.getEffectiveLevel() > logging.INFO:
        return False
    cur: Optional[logging.Logger] = lg
    while cur:
        if cur.handlers:
            return True
        cur = cur.parent if cur.propagate else None
    return False


def ensure_gauge_visible() -> bool:
    """Make this package's INFO records visible IF AND ONLY IF they would otherwise vanish.

    WHY THIS EXISTS. `make_transport_auth_dependency` logs one line per request, and its own
    docstring calls that "what turns the migration into a gauge instead of a claim". It was
    still a claim: no mesh engine configures logging, so the record fell through to
    `logging.lastResort` (WARNING) and was DISCARDED. Twelve services announced `OBSERVE` at
    startup and then observed nothing — and the contract flip's precondition is "the
    unverified-caller count reads zero", which a silent gauge satisfies perfectly and falsely.
    ZERO-BECAUSE-SILENT AND ZERO-BECAUSE-CLEAN ARE THE TWO STATES THE INSTRUMENT EXISTS TO
    SEPARATE. Python's logging defaults are the `uv sync --frozen` shape: a system instructed
    by default to be silent about a disagreement it should be loud about.

    ADDITIVE AND DEFERENTIAL, which is the whole contract of this function:

    * If the records already emit, do NOTHING. An app that configured logging owns its
      configuration, and a second handler here would DOUBLE-EMIT into every properly
      configured deployment — trading a silent gauge for a duplicated one.
    * If they are filtered only by LEVEL while handlers exist upstream, lower the level on
      THIS PACKAGE'S logger and stop. No handler is added, so nothing duplicates.
    * Only when no handler exists anywhere on the chain is one attached — and it attaches to
      the `iagent_mesh` namespace, NEVER to root. The SDK earns the right to make ITS OWN
      records visible; it does not get to reconfigure the host's logging. Same boundary as
      everywhere else: the shim owns its obligation, never the app's.

    Idempotent. Set ``IAGENT_MESH_LOG_AUTOCONFIG=0`` to disable — which exists so the gauge's
    own witness can be BROKEN ON PURPOSE and shown to go dark, because a leg of a litany that
    has never gone red is not yet a check.

    Returns True if this call changed anything.
    """
    if os.getenv("IAGENT_MESH_LOG_AUTOCONFIG", "1").lower() in ("0", "false", "no"):
        return False
    if _emits_info(logger):
        return False

    changed = False
    if _PKG_LOGGER.getEffectiveLevel() > logging.INFO:
        _PKG_LOGGER.setLevel(logging.INFO)
        changed = True

    # Re-check: lowering the level may be sufficient when the host has handlers upstream.
    if _emits_info(logger):
        return changed

    if not any(getattr(h, _AUTOCONFIG_MARK, False) for h in _PKG_LOGGER.handlers):
        h = logging.StreamHandler(sys.stdout)
        h.setLevel(logging.INFO)
        h.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        setattr(h, _AUTOCONFIG_MARK, True)
        _PKG_LOGGER.addHandler(h)
        changed = True
    return changed


def docs_enabled() -> bool:
    """API documentation routes are OFF unless explicitly opted in (`IAGENT_MESH_DOCS=1`)."""
    return os.getenv("IAGENT_MESH_DOCS", "0").lower() in ("1", "true", "yes")


def app_docs_kwargs() -> dict:
    """FastAPI kwargs that disable `/docs`, `/redoc` and `/openapi.json` in deployment.

    WHY DISABLE RATHER THAN GATE — three arguments, and the middle one is decisive.

    * Deployed pods have no human readers. A route that serves nobody in production is
      deny-by-default's easiest case.
    * A gate here would admit NO LEGITIMATE TRAFFIC EVER: an authenticated *service* has no use
      for `/redoc`. A gate whose correct steady state is 100% denial is a disable wearing a
      dependency's cost.
    * The disclosure is reconnaissance-grade. `/openapi.json` enumerates the full verb surface
      of every engine, unauthenticated — knowing WHAT CAN BE DONE to a system is the map an
      attacker draws first, and it is the operation-dimension disclosure the SPO authz work
      already identified as its own risk axis.

    WHY THIS IS A KWARGS HELPER AND NOT A FACTORY. The SDK owns ONE app factory, but the ten
    platform engines construct `FastAPI(...)` themselves. A factory-only fix would protect the
    scaffolded engines and leave the fleet exposed — coverage decided by which construction path
    a service happened to use, which is the same shape as "fleet-wide meant ten because of a
    glob". So the POLICY lives here (one place decides) and every construction site applies it;
    a route-census assertion in the consumer's suite enforces that they all do.

    MEASURED, not theorised — **FIXED IN 0.4.0; the exposure below is HISTORY, not current
    behaviour.** Under REQUIRE on a live pod, `/openapi.json`, `/docs` and `/redoc` all returned
    200 UNAUTHENTICATED, because FastAPI registers them via Starlette's `add_route` — so
    app-level `dependencies=` never applies to them. Closed by this function (SDK 0.2.3,
    f24fdfd): the routes are not registered at all unless `IAGENT_MESH_DOCS=1` is set
    deliberately, and a route-census assertion in the consumer's suite holds every construction
    site to it.

    Docs were the KNOWN member of that class. Any FUTURE mount or `add_route` bypasses app-level
    dependencies the same way, so the class is open even though this instance is closed — which
    is why the census, not this function, is the durable control.
    """
    if docs_enabled():
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


def docs_line() -> str:
    src = "explicit config" if os.getenv("IAGENT_MESH_DOCS") is not None else "default"
    return f"api docs: {'ENABLED' if docs_enabled() else 'DISABLED'} ({src})"


def announce(component: str = "mesh-tool") -> str:
    # Before the announcement, so a service that announces OBSERVE is a service whose gauge
    # can actually be read. Announcing a posture whose evidence channel is dark is the exact
    # gate-with-paperwork shape this package exists to refuse.
    ensure_gauge_visible()
    line = posture_line(component)
    print(line, flush=True)
    # Announced next to the posture, so a production pod with docs ON declares its own anomaly
    # in the same breath as its enforcement stance — the pre-positioned-string pattern.
    print(docs_line(), flush=True)
    return line


def caller_for_log(caller: "CallerIdentity") -> str:
    """How the caller line names a caller: never a person's account in clear.

    * no ``authz_id``, or an empty one: ``none``, the migration gauge's value, as before;
    * a VERIFIED service (``svc:<name>``): the name in clear. An operator needs it, and it is not
      a person's data;
    * anything else, a person's account or an unverified claim (which the caller typed and which
      may be a person's account under a ``svc:`` prefix): ``sha8=`` and the first 8 hex of the
      sha256 of its text. That is enough to match two lines, never the account (saf, 2026-12-24:
      the log-line rule covers every line a process writes, the SDK's included).

    The hash is the one invincible-agent's ``sha8`` computes, so an SDK line and an engine line
    for one caller carry the same value. ``str()`` because an unverified claim need not be a string.
    """
    who = caller.authz_id
    if not who:
        return "none"
    if caller.verified and isinstance(who, str) and who.startswith("svc:"):
        return who
    text = who if isinstance(who, str) else str(who)
    return "sha8=" + hashlib.sha256(text.encode("utf-8", "backslashreplace")).hexdigest()[:8]


#: The ``X-Auth-Status`` values the caller line prints as they are. The header is caller-asserted
#: free text, so anything else is printed as ``mint-failed:other`` (a mint failure of a type not
#: listed) or ``other``. These are the types a mint in this SDK or invincible-agent can raise:
#: ``ServiceTokenError`` (the token endpoint unreachable or refusing), ``KeyError`` (a setting
#: missing), ``JSONDecodeError`` (a reply that is not JSON) and ``ModuleNotFoundError`` (no httpx).
CLAIMED_STATUSES = frozenset({
    "mint-failed:ServiceTokenError",
    "mint-failed:KeyError",
    "mint-failed:JSONDecodeError",
    "mint-failed:ModuleNotFoundError",
})


def claimed_for_log(value: str) -> str:
    """How the caller line prints a claimed ``X-Auth-Status``: a listed value, or a closed fallback."""
    if value in CLAIMED_STATUSES:
        return value
    return "mint-failed:other" if value.startswith("mint-failed:") else "other"


def route_for_log(request: Any) -> str:
    """How the caller line names the request's path: the matched route's TEMPLATE
    (``/items/{item_id}``), never the path as sent, which can carry an identifier. ``unmatched``
    when no route is in scope."""
    path = getattr(request.scope.get("route"), "path", None)
    return path if isinstance(path, str) and path else "unmatched"


class CallerIdentity:
    """The verified (or unverified) caller of a mesh request.

    `authz_id` is the mint-contract subject — `svc:<name>` for a service, the
    USER_ENTITLEMENT_CLAIM value for a human. It is the ONLY field an authorization
    decision may key on; `raw` exists for logging and nothing else.
    """

    __slots__ = ("authz_id", "verified", "reason", "raw", "_relay_bearer")

    def __init__(
        self,
        authz_id: Optional[str],
        verified: bool,
        reason: str,
        raw: Any = None,
        _relay_bearer: Optional[str] = None,
    ):
        self.authz_id = authz_id
        self.verified = verified
        self.reason = reason
        self.raw = raw
        # Leading underscore: not a public attribute. Read it only through
        # `require_bearer_for_relay()`, never directly — see that method's docstring for why.
        self._relay_bearer = _relay_bearer

    def __repr__(self) -> str:
        # A logging aid, so it names the caller the way the caller line does.
        who = caller_for_log(self)
        return f"<caller {who} verified={self.verified} ({self.reason})>"

    def require_bearer_for_relay(self) -> str:
        """The caller's own verified bearer, to relay to ANOTHER registered provider endpoint
        for THIS request only — or a loud refusal.

        The durable form of a ruling first built Engine-O-specific: a provider that
        cannot answer its own request in-process may relay "the person's own verified bearer,
        captured from the request it received" to another registered provider, under four
        conditions — relayed only to a registered endpoint, for that one request; never logged;
        never stored; an expired token is refused as an expired session, never served as an
        anonymous answer in its place.

        `.raw` holds decoded CLAIMS, never the encoded token — by design, since a logged claims
        dict is a far smaller exposure than a logged bearer. Relaying the credential itself means
        keeping a SECOND thing alive, under tighter rules than the first: this accessor is that
        second thing's only legal exit.

        Refuses (`PermissionError`, reason named) when: the caller never verified (OBSERVE-
        admitted or absent — relaying an unverified token just moves the presence-check-wearing-
        authentication's-clothes defect one hop downstream, onto a provider that will treat it as
        trustworthy); or the token has since expired (checked again HERE, not only at mint time —
        time passes between request receipt and a downstream call). Each is a different caller
        problem, and collapsing them into one unresolved `None` is the defect `require_authz_id()`
        already exists to refuse.

        What this accessor does NOT do, left to the calling tool: check the relay target against
        a "registered provider endpoints" registry (the predicate graph registers what a tool
        *offers*, not what it may *call* — no such registry exists in this SDK yet); build the
        outbound request (`headers={"Authorization": f"Bearer {caller.require_bearer_for_relay()}"}`
        stays the calling tool's own code, same split `CortexDataClient(originator_email=...)`
        already has for `authz_id`); or declare a tool's relay posture the way `caller_scoped` is
        declared (open question, not decided here).
        """
        if not self.verified or self._relay_bearer is None:
            raise PermissionError(
                f"no verified bearer to relay ({self.reason}) — this caller has no live person "
                "token for this request. If there is genuinely no live token, route through "
                "declared delegation instead of inventing a relay for one."
            )
        if _bearer_is_expired(self._relay_bearer):
            raise PermissionError(
                "verified bearer has expired since this request began — refuse this relay as "
                "an expired session, never serve an anonymous answer in its place."
            )
        return self._relay_bearer

    def require_authz_id(self) -> str:
        """The subject to authorize a DOWNSTREAM READ as — or a loud refusal.

        THIS IS THE FAIL-CLOSED ACCESSOR, and the distinction from `.authz_id` is the whole
        point. `.authz_id` is `Optional[str]` and legal to LOG; passing it straight into a data
        read is how an unresolved caller becomes a SILENT SERVICE READ:

            CortexDataClient(originator_email=caller.authz_id)   # None -> reads as the service

        `None` there does not fail. It falls back to the process's own identity, rows come back,
        nothing errors, and every user of the agent reads with the service's entitlements — the
        confused deputy, arriving with no symptom. Under OBSERVE (the default posture) an
        unauthenticated caller yields exactly that `None`, so this is the ORDINARY case, not an
        exotic one.

        So the read path gets an accessor that CANNOT return `None`:

            CortexDataClient(
                jwt_token=caller.require_bearer_for_relay(),
                originator_email=caller.require_authz_id(),
            )

        Pass both. This accessor NAMES the person and does not prove the token was verified: with
        no verification key configured it returns an unverified name. A service that sends its own
        token and only names a person is refused (architect, 2026-12-13);
        :meth:`require_bearer_for_relay` is what proves the person.

        Raises `PermissionError` naming the reason — "absent", "invalid: ...", "no 'email' claim"
        — because which of those it was decides whether the fix is a caller that never minted, a
        broken key, or a claim misconfigured for this deployment.
        """
        if not self.authz_id:
            raise PermissionError(
                f"caller identity unresolved ({self.reason}) — refusing to authorize a read. "
                "Reading as the service identity here would grant this caller the SERVICE's "
                "entitlements; if that is genuinely intended, say so explicitly rather than "
                "letting an unresolved caller decide it."
            )
        return self.authz_id


#: The request's caller, readable without threading a parameter through every frame.
#:
#: WHY A CONTEXTVAR AND NOT `request.state`. A helper three frames below the handler — the exact
#: place a `CortexDataClient` actually gets built — has no `Request`. Passing one down purely to
#: carry identity is the plumbing that does not get done, and the fallback when it is not done is
#: the silent service read. `default=None` means "no request in scope" (notebook, pipeline, test),
#: which is a DIFFERENT state from "in a request whose caller did not resolve" — the first may
#: legitimately fall back to a process identity, the second must never.
_CURRENT_CALLER: "ContextVar[Optional[CallerIdentity]]" = ContextVar(
    "iagent_mesh_current_caller", default=None
)


def current_caller() -> Optional[CallerIdentity]:
    """The caller of the request in scope, or `None` when not inside one.

    `None` means NO REQUEST — never "a request by nobody". A request whose caller did not
    resolve returns a `CallerIdentity` with `authz_id=None`, so a reader can tell the two apart
    and fail closed on the second. Collapsing them is what lets an agent-pod read fall through
    to a notebook-shaped env fallback.
    """
    return _CURRENT_CALLER.get()


def _entitlement_claim() -> str:
    return os.getenv("USER_ENTITLEMENT_CLAIM", "email")


def _accepted_list(env_var: str) -> list:
    """Comma-separated, parsed the way the BFF parses its own accepted lists: split, strip, drop
    blanks. An empty result is not "unconfigured, allow anything" — callers of this helper must
    refuse rather than skip the check it backs."""
    raw = os.getenv(env_var, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


_jwks_clients: dict = {}


def _jwks_client_for(jwks_url: str):
    """One `jwt.PyJWKClient` per URL, kept for the life of the process.

    A client built fresh per call has an empty JWK-set cache every time, so every verification
    became an HTTP GET to the realm's certs endpoint — on the event loop, since
    `make_transport_auth_dependency`'s `transport_auth` is `async def` and calls `verify_bearer`
    (this function's caller) directly, with no `run_in_threadpool`. Reusing one client per URL
    lets PyJWKClient's OWN cache (and its refetch-once-on-an-unknown-`kid`) do its job: flagged by
    Lane 1's review of d5ab283e
    (sessions/2026-11-11-packet-to-ca-from-lane-01-v0-9-20-review-two-changes-then-ask-chris-to-
    merge-now.md). Running the first, cold fetch off the loop too was offered as optional; not
    done here — the caching fix already turns "every request" into "once per JWK-set lifespan
    (plus a rate-limited refetch on a rotated key)", which is the blocking frequency that matters.
    """
    import jwt  # PyJWT

    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = jwt.PyJWKClient(jwks_url)
        _jwks_clients[jwks_url] = client
    return client


def _clear_jwks_client_cache() -> None:
    """Test-only: drop every cached `PyJWKClient`. A test that monkeypatches `jwt.PyJWKClient`
    calls this first (via the `_clean_env` fixture in `tests/test_transport_auth.py`) so its
    stub class cannot leak into a later test that reuses the same URL string. Production code
    never calls this — the cache is meant to outlive a single request."""
    _jwks_clients.clear()


def verify_bearer(token: Optional[str]) -> CallerIdentity:
    """Validate a bearer token and extract the mint-contract subject.

    SIGNATURE VERIFICATION IS THE POINT and it is NOT optional in REQUIRE mode: a decode
    without signature checking is the presence-check defect wearing a JWT's clothes. When no
    verification key is configured the token is reported UNVERIFIED with the reason named —
    never silently trusted — and under REQUIRE it is refused. Admitting it is the OBSERVE
    posture, tracked as ``[[transport-flip]]``, not a gap in this function.

    WHAT AN UNVERIFIED CALLER MEANS TODAY, stated plainly rather than left to inference. Under
    the default OBSERVE posture an unverified caller is ADMITTED — that is what OBSERVE means,
    and it is the migration state tracked as ``[[transport-flip]]``. Under REQUIRE the same
    caller is refused (401 absent / 403 unverifiable). The subject it reports is legal to LOG
    and illegal to AUTHORIZE on, which is why the read path goes through
    `CallerIdentity.require_authz_id()` rather than `.authz_id`.

    WHICH GATEWAY IS WHICH — the distinction matters and is easy to get backwards. The USER-PLANE
    gateway (cortex-bff, `src/iagent/gateway.py`) DOES verify: live JWKS, `algorithms=["RS256"]`
    pinned, signature checking on, probed with a forged/legitimate pair. The still-open instance
    is the dag-tools CENTRAL GATEWAY on the data plane, which decodes with signature checking
    off, so the read subject it authorizes on is asserted rather than proven — tracked as
    ``[[dag-tools-gateway-unverified-subject]]``, blocked on the OBSERVE reading and on
    ``[[da-sends-no-user-token]]``. This module's verification does not fix that hop; it is what
    makes fixing it possible.

    v0.9.20 ([[transport-flip]]'s sibling gap, flagged by an external audit): the verified branch
    below used to decode with no `issuer`/`audience` check at all and accepted `RS256` or `HS256`
    interchangeably — a token signed with the RSA PUBLIC key, used as an HMAC secret, verified
    clean. Now it is `RS256` only, and `iss`/`aud` are checked against configured LISTS
    (`MESH_JWT_ACCEPTED_ISSUERS` / `MESH_JWT_ACCEPTED_AUDIENCES`), mirroring
    `mcp_server/bff_tools.py`'s `TokenVerifier`. An empty accepted-list is a refusal, never a
    fall-through to "unconfigured means allow". `MESH_JWT_JWKS_URL`, when set, resolves the
    signing key per-token via `jwt.PyJWKClient` and takes precedence over the static
    `MESH_JWT_PUBLIC_KEY`/`KEYCLOAK_PUBLIC_KEY`; the static key stays as the fallback path when no
    JWKS URL is configured. Both paths get the same three checks.

    v0.9.20, revised after Lane 1's review of d5ab283e: the JWKS client is cached one-per-URL
    (`_jwks_client_for`) rather than rebuilt per call, so it is not making a network round-trip
    on the event loop for every single request. `pyjwt` is also now floored at 2.9.0, excluding
    2.10.0 — see the pyproject.toml comment for why.
    """
    if not token:
        return CallerIdentity(None, False, "absent")

    try:
        import jwt  # PyJWT
    except ImportError:  # pragma: no cover — environment without PyJWT
        return CallerIdentity(None, False, "pyjwt-missing")

    jwks_url = os.getenv("MESH_JWT_JWKS_URL")
    key = os.getenv("MESH_JWT_PUBLIC_KEY") or os.getenv("KEYCLOAK_PUBLIC_KEY")

    if not jwks_url and not key:
        # Honest-unverified: we can read who it CLAIMS to be, and we say so. This value is
        # illegal to authorize on, and the caller line logs it only as `sha8=` (see
        # `caller_for_log`): it is caller-typed and may be a person's account. REQUIRE mode
        # refuses it below, and admitting it meanwhile is the OBSERVE posture tracked as
        # [[transport-flip]].
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except Exception as exc:  # noqa: BLE001
            return CallerIdentity(None, False, f"undecodable: {type(exc).__name__}")
        return CallerIdentity(claims.get(_entitlement_claim()), False, "no-verification-key")

    issuers = _accepted_list("MESH_JWT_ACCEPTED_ISSUERS")
    audiences = _accepted_list("MESH_JWT_ACCEPTED_AUDIENCES")
    if not issuers:
        return CallerIdentity(None, False, "no accepted issuers configured")
    if not audiences:
        return CallerIdentity(None, False, "no accepted audiences configured")

    try:
        if jwks_url:
            # One client per URL (see `_jwks_client_for`), not a fresh one per call — a fresh
            # client has an empty cache every time, which made every verification a blocking
            # network round-trip to the realm's certs endpoint.
            signing_key = _jwks_client_for(jwks_url).get_signing_key_from_jwt(token)
            resolved_key = signing_key.key
        else:
            resolved_key = key
        claims = jwt.decode(
            token, resolved_key, algorithms=["RS256"],
            issuer=issuers, audience=audiences,
            options={"require": ["exp", "iss", "aud"]},
        )
    except Exception as exc:  # noqa: BLE001
        return CallerIdentity(None, False, f"invalid: {type(exc).__name__}")

    subject = claims.get(_entitlement_claim())
    if not subject:
        return CallerIdentity(None, False, f"no {_entitlement_claim()!r} claim")
    # `_relay_bearer` carries the raw token itself, not just its decoded claims — see
    # `CallerIdentity.require_bearer_for_relay()`. Set ONLY on this verified branch, never on
    # the OBSERVE-admitted-but-unverified branches above: relaying an unverified token just
    # moves the presence-check defect one hop downstream.
    return CallerIdentity(subject, True, "verified", raw=claims, _relay_bearer=token)


def _bearer_is_expired(token: str) -> bool:
    """Re-check `exp` at call time, no network round-trip. The token was already
    signature-verified once this request (`verify_bearer`); re-verifying only costs a JWKS
    round-trip for no new information — decoding without verification is sufficient to read a
    claim that was itself already proven genuine this request. An undecodable token (should not
    happen — it was decoded once already to get here) is treated as expired: fail closed, not
    open, on a code path a relay depends on.
    `verify_signature: False` below is not a weak gate — the signature check is already closed
    by `verify_bearer`'s own JWKS-backed verification earlier this same request; this call only
    rereads a claim from an already-trusted token."""
    import jwt  # PyJWT
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except Exception:  # noqa: BLE001
        return True
    exp = claims.get("exp")
    if exp is None:
        return True
    return time.time() >= exp


def _bearer_from(header: Optional[str]) -> Optional[str]:
    if not header:
        return None
    parts = header.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return header.strip() or None


# Paths the KUBELET reaches, never the mesh. Exempt from enforcement AND from the gauge.
#
# WHY THIS IS A SAFETY FEATURE, NOT A HOLE. `transport_auth` is applied as an app-level
# dependency, so it covers `/health`. The kubelet sends no bearer token and never will. Under
# REQUIRE every liveness probe would 401, every pod would be marked unhealthy, and the fleet
# would restart itself into a cluster-wide outage — CAUSED BY THE SECURITY CONTROL, not by an
# attacker. Measured at day zero: 549 gauge lines across ten services, essentially all probes.
#
# The second reason is the gauge's arithmetic. Probe traffic dominates by ~10:1, so an
# unverified count that includes it CAN NEVER REACH ZERO — making the contract flip's own
# precondition unsatisfiable, and an unsatisfiable precondition is one that eventually gets
# waived by someone who decides the number "doesn't really count". Exempting probes is what
# turns "reads zero" into a reachable target rather than a formality.
#
# Health endpoints are the KUBELET'S CONTRACT, not the mesh's: they expose liveness, not
# gated content. Everything else stays gated.
#
# EXACT MATCH, never prefix. A prefix rule would exempt `/health-records` — the shape where an
# operational convenience quietly becomes a data leak.
#
# `/ping` is deliberately NOT here. It is not a kubelet convention, and including it broke a
# rule this set exists to uphold: the SDK's own suite serves `/ping` as its ordinary gated
# route, so exempting it would have made
# `test_OBSERVE_serves_a_request_with_no_token_at_all` pass TRIVIALLY — a false green in the
# tests that prove the dependency enforces at all. An exemption list must be short enough that
# every entry is a kubelet path and nothing else.
DEFAULT_EXEMPT_PATHS = ("/health", "/healthz", "/livez", "/readyz")


def _configured_exempt_paths() -> tuple:
    """`TRANSPORT_AUTH_EXEMPT_PATHS` (comma-separated) REPLACES the default set.

    Services differ (`mesh-registrar` probes `/v1/healthz`), and an operator must be able to
    correct a probe path without a code change and a rebuild — the alternative is an outage
    waiting on a release. Replaces rather than extends, so the effective set is always exactly
    what is configured and never a union nobody can read off one value.
    """
    raw = os.getenv("TRANSPORT_AUTH_EXEMPT_PATHS")
    if raw is None:
        return DEFAULT_EXEMPT_PATHS
    return tuple(p.strip() for p in raw.split(",") if p.strip())


def make_transport_auth_dependency(component: str = "mesh-tool", exempt_paths=None):
    """FastAPI dependency implementing the posture. Returns a `CallerIdentity`.

    OBSERVE: never raises. Every non-exempt request logs its posture, which is what turns the
    migration into a gauge instead of a claim.
    REQUIRE: 401 when absent, 403 when present-but-invalid — a deliberate distinction, because
    "you sent nothing" and "you sent something I could not trust" are different operator
    problems and collapsing them costs an incident's first hour.

    `exempt_paths` overrides both the default set and the env var, for a service whose probe
    path is a fixed fact of its own code rather than a deployment choice.

    ALSO PUBLISHES the caller to `_CURRENT_CALLER` so code below the handler can read it without
    a `Request`. FastAPI DISCARDS an app-level dependency's return value — it is not injectable
    into a route and never reaches `request.state` — so for the ten engines that mount this at
    app level the contextvar is the ONLY way the computed identity survives at all. It was being
    resolved, logged, and thrown away one frame before anyone could use it.
    """
    if _FASTAPI_MISSING is not None:
        raise ModuleNotFoundError(
            f"make_transport_auth_dependency() builds a FastAPI dependency, which needs "
            f"{_FASTAPI_MISSING!r} — and it is not installed. This is the SERVER half of "
            f"iagent_mesh.transport_auth. The CLIENT half (CallerIdentity, current_caller) "
            f"imports and works WITHOUT a web framework, on purpose, so that a consumer using "
            f"the SDK to read a request-scoped caller is not made to install a web server to do "
            f"it. Install the server stack to build dependencies: pip install fastapi. "
            f"(NOTE: fastapi is still a HARD dependency of iagent-mesh as of this version, so "
            f"reaching this error means an install is BROKEN rather than deliberately slim. The "
            f"guard is here so that moving fastapi behind a `[server]` extra later is a safe "
            f"packaging change instead of a silent one.)"
        )

    async def transport_auth(request: Request) -> CallerIdentity:
        path = request.url.path
        exempt = tuple(exempt_paths) if exempt_paths is not None else _configured_exempt_paths()
        if path in exempt:
            # DEBUG, not INFO: exempt traffic must not enter the gauge, or the count it feeds
            # can never reach zero. Still logged, because a probe path silently swallowing
            # requests is its own debugging problem — and because `exempt=` in the line is what
            # lets an operator confirm the exemption is doing what they think.
            logger.debug("caller: exempt (probe path) posture=%s path=%s exempt=true",
                         resolve_posture(), path)
            probe_caller = CallerIdentity(None, False, "exempt-probe-path")
            _CURRENT_CALLER.set(probe_caller)
            return probe_caller

        caller = verify_bearer(_bearer_from(request.headers.get("Authorization")))
        posture = resolve_posture()

        # Published BEFORE the REQUIRE branch below can raise, so a handler that never runs is
        # not the reason the var is unset — and so the value is in scope for anything the
        # framework runs after the dependency (including the exception path's logging).
        #
        # No token is taken to reset. Starlette runs each request in its own copied context, so
        # this write is request-scoped ALREADY and cannot leak into the next request; a manual
        # reset here would only be theatre. The property is pinned by a test that runs two
        # requests with different callers through one app.
        _CURRENT_CALLER.set(caller)

        # GAUGE DISCRIMINANT. `caller: none` has two causes — a caller that never minted, and
        # one whose mint FAILED — and they mean opposite things for migration readiness. The
        # caller may state which via X-Auth-Status. That header is DIAGNOSTIC ONLY: it is
        # caller-asserted, unverifiable, and never reaches an authorization decision. Logged
        # as `claimed:` so no reader mistakes it for a verified fact.
        detail = caller.reason
        if caller.reason == "absent":
            claimed = request.headers.get("X-Auth-Status")
            detail = (f"absent, claimed:{claimed_for_log(claimed)}" if claimed
                      else "absent, no mint attempted")

        logger.info("caller: %s (%s) posture=%s path=%s",
                    caller_for_log(caller), detail, posture, route_for_log(request))

        if posture == POSTURE_REQUIRE:
            if caller.reason == "absent":
                raise HTTPException(status_code=401, detail="transport auth required")
            if not caller.verified:
                raise HTTPException(status_code=403,
                                    detail=f"transport auth failed: {caller.reason}")
        return caller

    return transport_auth
