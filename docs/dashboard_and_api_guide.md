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
  the SDK states the contract (`originator_email=caller.require_authz_id()`) without depending on
  the package that consumes it.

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
from fastapi import FastAPI, Depends
from iagent_mesh.transport_auth import make_transport_auth_dependency, CallerIdentity

app = FastAPI()
auth = make_transport_auth_dependency(component="sample-api")

@app.get("/v1/items")
async def list_items(caller: CallerIdentity = Depends(auth)):
    client = CortexDataClient(originator_email=caller.require_authz_id())
    ...
```

This is the notebook pattern's §3 block, verbatim, mounted at an HTTP route instead of invoked by
the supervisor. The declaration table applies unchanged. No second auth stack, no API-key concept
that bypasses `verify_bearer` — an API consumer authenticates with the same bearer a mesh caller
would carry, checked against the same `MESH_JWT_ACCEPTED_ISSUERS` / `AUDIENCES`.

## 3. Pattern for a dashboard tool

A person signs in to a dashboard and their browser holds a cookie. The mesh does not accept
cookies. It accepts a signed access token whose issuer and audience are on the deployment's
accepted lists (`MESH_JWT_ACCEPTED_ISSUERS`, `MESH_JWT_ACCEPTED_AUDIENCES`).

**The rule (architect, 2026-12-12): the dashboard signs people in through the mesh's own Keycloak
realm, keeps the access token on its server side, and sends that token with each request.** There
is no exchange step.

This does not conflict with the rule that a resource server never passes a token on. A resource
server receives a token made out to itself. A dashboard is the client the person signed in to,
and its token is made out to the mesh from the start.

### Setting it up

1. **Register the dashboard as its own client in the realm.** Give it an audience mapper, so its
   access tokens carry an audience already on the accepted lists of the services it calls. The data
   gateway keeps its own lists. Do not add a new audience to the lists for each dashboard.
2. **Put the person's token on each request the dashboard serves.** Two ways:
   - A sign-in proxy in front of the dashboard holds the session and sets `Authorization: Bearer ...`
     on every request it forwards. `Depends(auth)` then works unchanged.
   - The dashboard runs the login itself. The request then arrives with only a cookie, so the
     dashboard's own middleware must look up the session's token and set the header before
     `Depends(auth)` runs. The SDK has no helper for this.
3. **Build the data client inside the request, with that person's token:**

```python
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

**Pass `jwt_token`.** Without it, `CortexDataClient` uses the dashboard's own service credentials
and only names the person in a header. That is an asserted person, not a verified one, and it is
refused for dashboards (see below). With it, an enforcing gateway reads the person from the token
and refuses the request if `originator_email` names anyone else.

**Never build one client at startup and share it between viewers.** Every viewer would then read as
whoever, or whatever, that client was built for. This is the service-identity defect from the
notebook guide's §3, and a long-lived dashboard process makes it easier to fall into.

### Five conditions

1. **Use the access token only, and hold it on the server.** Never use the ID token. Never put a
   token in browser storage, a log or a URL.
2. **Renew the token when it is used.** If renewal fails, the person signs in again; the dashboard
   never falls back to its own service identity. A long-lived connection (a websocket, for example)
   must re-check expiry itself, because its header was read only once, when it connected.
3. **Run with `REQUIRE_TRANSPORT_AUTH` on.** The default posture refuses nothing. With no
   verification key configured it even fills in `authz_id` from an unverified token, and
   `require_authz_id()` does not catch that.
4. **Check that the dashboard client's tokens carry the claim that names the person.** Which claim
   that is differs by deployment (`USER_ENTITLEMENT_CLAIM`).
5. **Keep the access token's lifetime short.** The realm sets it, not the dashboard.

### Accepted exposure: one token reaches every engine

A token made out to the shared audience works at **every** engine that accepts that audience, not
only the ones the dashboard calls. **A compromised dashboard can act as its signed-in users,
anywhere on the mesh those users may go, until their tokens expire.** This exposure is accepted and
recorded, not solved. The short lifetime in condition 5 limits how long a stolen token works. It
does not help while an attacker still controls the dashboard and can renew tokens.

### When this pattern does not fit

- **The dashboard's users sign in to a different realm.** This is still open (ADR-0060, question B).
  Such a dashboard needs its own ruling before it is built.
- **The dashboard's token must not be valid at the mesh directly**, for example because an outside
  party runs it. Exchanging the token (RFC 8693) is reserved for this case. It is not built.
- **The dashboard calls as a service and names the person in a field.** Refused. It replaces a
  verified person with an asserted one.

### Not yet run

This section comes from reading code and rulings. None of the following has been tried against a
real dashboard or realm:

- signing in through the realm, and the audience mapper putting the accepted audience in the token;
- the person's claim appearing in a dashboard client's tokens;
- either way of getting the token onto the request, through a proxy or the dashboard's middleware;
- renewal, failed renewal, and expiry on a long-lived connection;
- the panel above reading data through a gateway that enforces verified identity.

One known gap against condition 1: for Postgres sources, when the broker returns no password,
`CortexDataClient` puts the token it was given into the database connection string as the password.
That is a token in a URL. Until that changes in dag-tools, confirm that the broker returns
credentials for the Postgres sources your dashboard reads.

## 4. Relaying onward from a panel or route

If a dashboard panel or an API-layer route itself needs to call *another* registered provider on
the caller's behalf within the same request, it reaches for
[`caller.require_bearer_for_relay()`](../iagent_mesh/transport_auth.py) rather than a
dashboard-specific mechanism. This guide's job is getting a correct, per-request
`CallerIdentity` onto a dashboard/API route at all; `require_bearer_for_relay()`'s job is what a
handler does with it when it must relay onward.

## 5. Open questions, recorded rather than decided

1. **A dashboard whose users sign in to a different realm** (ADR-0060, question B). It needs its own
   ruling before it is built; see §3.
2. **Does an API layer need its own `component=` convention** for
   `make_transport_auth_dependency`, distinct from a mesh node's, so the exempt-probe-path gauge
   and the posture logs can tell "API layer" traffic apart from "mesh node" traffic? Likely yes,
   unproven until a first real API layer exists to check it against.
