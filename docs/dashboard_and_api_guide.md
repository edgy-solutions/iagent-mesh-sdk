# DevEx Hub: Dashboard & API-Layer Authorization (DRAFT)

> **Status: draft.** The pattern was approved for write-up on 2026-11-21, and the question of how
> a dashboard login becomes a mesh token was ruled on 2026-12-12 (§3). **Nothing here has run
> against a real dashboard, API layer or realm yet**; §3 lists what that leaves unproven.

A notebook cell (see [`jupyter_guide.md`](jupyter_guide.md)) runs once, for one person, in one
process the person themselves started — its `CallerIdentity` resolves once and the cell is done.
A dashboard or an API layer is a long-lived, multi-tenant *server*: many people's requests pass
through the same running process, often concurrently. This guide is for that second route — an
IDE-based service author building a dashboard panel or a REST route, not someone prototyping in a
notebook cell.

## 1. One decision point, unchanged

Everything here composes with the notebook pattern rather than replacing it:

- **One decider.** Topaz decides RLS/column masking on every per-user data read; nothing in this
  guide introduces a second decider.
- **One opaque subject.** `CallerIdentity.authz_id` / `current_caller()` is the *only* channel a
  per-user read may key on — never parsed, carried verbatim end to end.
- **Fail closed, not fall back.** `require_authz_id()` refuses an unresolved caller rather than
  falling back to the tool's own service identity.
- **Declare your posture.** `caller: CallerIdentity` parameter, or `current_caller()` plus
  `@app.execute(caller_scoped=True)`, or an explicit `caller_scoped=False` — see
  [`jupyter_guide.md` §3](jupyter_guide.md#3-the-anatomy-of-a-domain-node-a-conceptual-look).
- **The bridge is documentation, not code the SDK owns.** `CortexDataClient` lives in dag-tools;
  the SDK states the contract without depending on the package that consumes it. The contract is
  two arguments together: `jwt_token=caller.require_bearer_for_relay()`, which proves the person,
  and `originator_email=caller.require_authz_id()`, which names the same person. Never the second
  alone.
- **Whose token is sent (architect, 2026-12-13).** This holds for API layers, notebooks, mesh tools
  and dashboards alike:

  | Who is acting | What it sends | What it may read |
  | --- | --- | --- |
  | Anything acting for a signed-in person | that person's own token | what that person may read |
  | A service acting as itself, with no person | its own service identity | only what that service is entitled to |
  | A service that sends its own token and only *names* a person | **refused** | nothing |

This is not a new mechanism to build. `make_transport_auth_dependency()` and `current_caller()`
already give every mesh node mounted as a FastAPI app a *per-request* caller: the `ContextVar` is
set inside Starlette's own per-request copied context, which is why two concurrent requests
through one process already read two different callers today. A dashboard or an API layer is,
for this purpose, simply another FastAPI-mounted surface — the pattern is "mount the same
dependency, resolve the same way, per route," not a parallel identity stack built to fit a
dashboard's shape.

## 2. Pattern for an API layer

An API layer is a mesh node (or a set of them) reached directly over HTTP/REST instead of only
through Engine O / the supervisor. Nothing about "directly" changes the authorization contract:

```python
from dag_tools.cortex_data.client import CortexDataClient
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from iagent_mesh.transport_auth import CallerIdentity, make_transport_auth_dependency

app = FastAPI()
auth = make_transport_auth_dependency(component="sample-api")

@app.exception_handler(PermissionError)
async def not_signed_in(request, exc):
    return JSONResponse({"detail": "sign in again"}, status_code=401)

@app.get("/v1/items")
async def list_items(caller: CallerIdentity = Depends(auth)):
    client = CortexDataClient(
        jwt_token=caller.require_bearer_for_relay(),
        originator_email=caller.require_authz_id(),
    )
    ...
```

This is the notebook guide's §3 block, mounted at an HTTP route instead of invoked by the
supervisor. The declaration table there applies unchanged. There is no second auth stack and no
API-key concept that bypasses `verify_bearer`: an API consumer authenticates with the same bearer a
mesh caller would carry, checked against the same `MESH_JWT_ACCEPTED_ISSUERS` / `AUDIENCES`.

**Pass both arguments.** `require_bearer_for_relay()` raises unless the token was verified and is
still live. `require_authz_id()` alone does not prove that: with no verification key configured it
returns a name from a token nobody checked.

**The exception handler is needed.** Both calls raise `PermissionError`, and nothing in the SDK
turns that into an HTTP answer, so without the handler the consumer sees a 500. Python also raises
`PermissionError` for a file it may not open. If your routes read files, catch it around these two
calls instead of for the whole app.

**If the token that arrives is a service's,** the caller *is* that service, and the read gets that
service's entitlements. Do not then take a person's name from the request body, a query parameter or
a header. That is the refused row of the table in §1.

**A service acting as itself** (a scheduled job, for example) has no caller to ask. Build its client
outside any request, with the service's own credentials and no person named:
`CortexDataClient(service_identity=True)`. Inside a request, current dag-tools fills in the
request's caller by itself, which would send the service's token with a person's name. Do not set
`CORTEX_USER_TOKEN` in that process either: it outranks `service_identity=True`, and the read would
name that person.

**A gateway running `enforce` refuses every service token today, even one that names nobody.** A
service reading as itself works only under `observe`, until dag-tools connects its delegate list.

## 3. Pattern for a dashboard tool

A person signs in to a dashboard and their browser holds a cookie. The mesh does not accept
cookies. It accepts a signed access token whose issuer and audience are on the deployment's
accepted lists (`MESH_JWT_ACCEPTED_ISSUERS`, `MESH_JWT_ACCEPTED_AUDIENCES`).

**The rule (architect, 2026-12-12): the dashboard signs people in through the mesh's own Keycloak
realm, keeps the access token on its server side, and sends that token with each request.** There
is no exchange step.

The token is made out to the mesh, not to the dashboard or to any one engine. Sending it to a mesh
service is the use it was issued for.

### Setting it up

1. **Register the dashboard as its own client in the realm.** Make it a confidential client, with
   exact redirect addresses and PKCE. Give it an audience mapper, so its access tokens carry an audience already on the accepted lists of the services it calls. The data
   gateway keeps its own lists. Do not add a new audience to the lists for each dashboard.
2. **Put the person's token on each request the dashboard serves.** Two ways:
   - A sign-in proxy in front of the dashboard holds the session and sets `Authorization: Bearer ...`
     on every request it forwards. `Depends(auth)` then works unchanged.
   - The dashboard runs the login itself. The request then arrives with only a cookie, so the
     dashboard's own middleware must look up the session's token and set the header before
     `Depends(auth)` runs. The SDK has no helper for this.
3. **Configure verification in the dashboard's process:**

   | Setting | Value |
   | --- | --- |
   | `REQUIRE_TRANSPORT_AUTH` | `true` |
   | `MESH_JWT_JWKS_URL` | the realm's key address (or a static key in `MESH_JWT_PUBLIC_KEY`) |
   | `MESH_JWT_ACCEPTED_ISSUERS` | comma-separated list |
   | `MESH_JWT_ACCEPTED_AUDIENCES` | comma-separated list |
   | `USER_ENTITLEMENT_CLAIM` | the claim that names the person; default `email` |

   With `REQUIRE_TRANSPORT_AUTH` on, a missing key or an empty list refuses **everyone**. That is
   the settings being wrong, not the posture. Fix the setting; do not turn the posture off.
4. **Do not set `MESH_DEV_TOKEN`, `CORTEX_CLIENT_ID` or `CORTEX_CLIENT_SECRET` in that process.**
   `CortexDataClient` treats an empty `jwt_token` as a missing one and falls back to those, in that
   order. With none of them set, a missing token fails. With any of them set, it silently becomes a
   read as somebody else.
5. **Build the data client inside the request, with that person's token:**

```python
# imports, `app` and the PermissionError handler as in §2
auth = make_transport_auth_dependency(component="sample-dashboard")

@app.get("/panels/sample-metric")
async def sample_metric_panel(caller: CallerIdentity = Depends(auth)):
    client = CortexDataClient(
        jwt_token=caller.require_bearer_for_relay(),
        originator_email=caller.require_authz_id(),
    )
    lf = client.get_dataframe(SAMPLE_DATASET_URN)
    ...
```

**Pass `jwt_token`.** Without it, `CortexDataClient` uses whatever credentials the process has and
only names the person in a header. That is an asserted person, not a verified one, and it is refused
(§1).

**Take `originator_email` only from `caller.require_authz_id()`.** Never from a form field, a query
parameter or the session. Whether the gateway would catch a wrong name depends on a setting,
`GATEWAY_IDENTITY_POSTURE`:

- `enforce`: the gateway reads the person from the token, and refuses if the header names anyone else.
- `observe`, **the default**: the header names the person, even when it disagrees with a verified
  token. Nothing is refused for that.

Ask which posture your gateway runs before you rely on it.

**Never build one client at startup and share it between viewers.** Every viewer would then read as
whoever, or whatever, that client was built for. This is the service-identity defect from the
notebook guide's §3, and a long-lived dashboard process makes it easier to fall into.

**Never share a cached result between viewers either.** A dashboard framework's result cache, keyed
by the query alone, shows one person's rows to the next person, and every call to the gateway still
looks correct. Include the person (`caller.require_authz_id()`) in the cache key, or turn the cache
off.

### When a token is refused

- **Send the person to sign in again.** With `REQUIRE_TRANSPORT_AUTH` on, `Depends(auth)` answers
  401 when there is no token, and 403 when the token is expired, from another issuer or otherwise
  invalid. `PermissionError` from the two `require_` calls becomes 401 through the handler in §2.
  Treat all of these as "not signed in", and never print the token.
- **Do not loop.** If the request is still refused straight after a new sign-in, stop and show an
  error. The fault is then in the settings or the realm, not in the session.
- **Clear the panel.** Data already on screen or in a cache must not stay up as if it were current.
- **Scheduled refreshes, emailed reports and cache warm-up have no signed-in person.** This pattern
  does not cover them. Do not give the dashboard a service identity to make them work; ask for a
  ruling.

### The session

- **The refresh token is the longer-lived credential.** Hold it on the server under the same rule as
  the access token. Do not request offline access. Revoke it at sign-out.
- **The cookie now stands for the person.** Make it an opaque id, with `HttpOnly`, `Secure`,
  `SameSite` and an expiry. Protect every route that changes something against cross-site requests.

### Five conditions

Each has a check you can run against your own dashboard.

1. **Use the access token only, and hold it on the server.** Never use the ID token. Never put a
   token in browser storage, a log or a URL.
   *Check:* open the browser's developer tools on a signed-in page. No storage entry, page source,
   URL or response holds a token. Search the dashboard's log for `eyJ`: no hits.
2. **Renew the token when it is used.** If renewal fails, the person signs in again; the dashboard
   never falls back to its own service identity. A long-lived connection (a websocket, for example)
   must re-check expiry itself, because its header was read only once, when it connected.
   *Check:* end the person's session in the realm and wait for the access token to expire. The next
   request asks for sign-in, and the gateway's log shows no read by a service account. Repeat with a
   websocket left open.
3. **Run with `REQUIRE_TRANSPORT_AUTH` on.** The default posture refuses nothing. With no
   verification key configured it even fills in `authz_id` from an unverified token, and
   `require_authz_id()` does not catch that.
   *Check:* call a panel with no token: 401. Call it with a token from another issuer: 403.
4. **Check that the dashboard client's tokens carry the claim that names the person.** Which claim
   that is differs by deployment (`USER_ENTITLEMENT_CLAIM`). If it is `email`, the realm must not let
   people change their own address without verifying it. The SDK does not read `email_verified`, so
   such a person could rename themselves to someone else.
   *Check:* sign in as two people with different grants and open the same panel, the second within
   the first's cache lifetime. The rows differ, and the gateway records each person's own id.
5. **Keep the access token's lifetime short.** The realm sets it, not the dashboard.
   *Check:* compare `exp` with `iat` in a test person's token and note only the difference. Never
   paste the token anywhere.

### Accepted exposure: one token reaches every engine

A token made out to the shared audience works at **every** engine that accepts that audience, not
only the ones the dashboard calls. **A compromised dashboard can act as its signed-in users,
anywhere on the mesh those users may go, until their tokens expire.** This exposure is accepted and
recorded, not solved.

How long that is: the fleet's realm template gives an access token **one hour**, and a session 8
hours idle and 24 hours at most. A live realm may differ; nobody has checked one for this guide.

- A stolen access token works until it expires. **Signing out, or disabling the person, does not stop
  it.** The SDK checks signature, issuer, audience and expiry, and asks the realm nothing.
- The lifetime does not help while an attacker still controls the dashboard and can renew tokens.

### When this pattern does not fit

- **The dashboard's users sign in to a different realm.** This is still open (ADR-0060, question B).
  Such a dashboard needs its own ruling before it is built.
- **The dashboard's token must not be valid at the mesh directly**, for example because an outside
  party runs it. Exchanging the token (RFC 8693) is reserved for this case. It is not built.
- **The dashboard calls as a service and names the person in a field.** Refused. It replaces a
  verified person with an asserted one.
- **Nobody is signed in** (schedules, emailed reports). See "When a token is refused" above.

### Not yet run

This section comes from reading code and rulings. None of the following has been tried against a
real dashboard or realm:

- signing in through the realm, and the audience mapper putting the accepted audience in the token;
- the person's claim appearing in a dashboard client's tokens;
- either way of getting the token onto the request, through a proxy or the dashboard's middleware;
- renewal, failed renewal, and expiry on a long-lived connection;
- the panel above reading data through a gateway that enforces verified identity;
- a service reading as itself. A gateway running `enforce` refuses every service token today (§2).

One known gap against condition 1. When the broker returns no password, `CortexDataClient` uses the
token it was given as the database password. For Postgres it puts it into the connection string,
which is a token in a URL. For ClickHouse it passes it as the password argument. Until that changes
in dag-tools, check that the broker returns credentials for every source your dashboard reads.

## 4. Relaying onward from a panel or route

If a dashboard panel or an API-layer route itself needs to call *another* registered provider on
the caller's behalf within the same request, it reaches for
[`caller.require_bearer_for_relay()`](../iagent_mesh/transport_auth.py) rather than a
dashboard-specific mechanism. This guide's job is getting a correct, per-request
`CallerIdentity` onto a dashboard/API route at all; `require_bearer_for_relay()`'s job is what a
handler does with it when it must relay onward.

**Nothing checks the relay target.** Relay only to a fixed, configured address of a registered
provider, never to an address that came from the request. Use the token for that one request, and
never log or store it.

## 5. Open questions, recorded rather than decided

1. **A dashboard whose users sign in to a different realm** (ADR-0060, question B). It needs its own
   ruling before it is built; see §3.
2. **Does an API layer need its own `component=` convention** for
   `make_transport_auth_dependency`, distinct from a mesh node's, so the exempt-probe-path gauge
   and the posture logs can tell "API layer" traffic apart from "mesh node" traffic? Likely yes,
   unproven until a first real API layer exists to check it against.
