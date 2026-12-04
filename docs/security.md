# Phase 2 deployment security

## Trust boundaries

```mermaid
flowchart LR
  subgraph Clients["Approved tailnet clients"]
    Mac["MacBook"]
    Phone["iPhone"]
  end
  subgraph Mini["Mac Mini"]
    Serve["Tailscale Serve · HTTPS 443"]
    API["DataOps API · loopback 8000"]
    Registry["Registered typed read-only tools"]
    DB["PostgreSQL · loopback 5432"]
    LLM["Ollama · loopback 11434"]
  end
  Mac --> Serve
  Phone --> Serve
  Serve --> API
  API --> Registry
  API --> DB
  API --> LLM
```

Use Tailscale Serve with a loopback target. Keep Funnel, router forwarding,
and UPnP mappings for DataOps disabled. Use the [remote access guide](remote-access.md)
for device setup. A wildcard bind listens on Wi-Fi and Ethernet as well as
the tailnet, so it is inappropriate for this deployment. Neither the UI nor
remote API clients connect directly to PostgreSQL, Ollama, or Docker.

Enable Tailscale [device approval](https://tailscale.com/docs/features/access-control/device-management/device-approval).
Use [grants](https://tailscale.com/docs/features/access-control/grants) to allow
only the intended operator and devices to reach the Mac Mini on TCP 443. A
dedicated destination tag such as `tag:dataops-server` can simplify the rule.
Restrict source devices with a supported posture check or specific device
addresses where practical. Test the policy with a device that should be denied.
Grants are additive, so review broad allow rules that could still match.
Keep subnet routing and exit-node advertisement disabled for this workload.

Keep the macOS [firewall](https://support.apple.com/guide/mac-help/mh34041/mac)
enabled and review allowed incoming apps. Tailscale handles the remote
connection. Python, Docker's PostgreSQL published port, and Ollama require
no inbound LAN exception. Review AirPlay Receiver, Remote Login, and other
Sharing options separately. If SSH administration is needed, restrict it to
approved devices, use public keys, disable passwords where practical, and
deny root login. Tailscale SSH is an option on supported host variants.
Firewall, SSH, router, and tailnet policy changes are owner-managed.

## Authentication and browser sessions

Set `DATAOPS_API_AUTH_ENABLED=true`, leave `DATAOPS_API_PUBLIC_HEALTH=false`,
and generate the bearer token locally with `openssl rand -hex 32`. Store it
only in the Mac Mini's `.env` (mode `0600`) and an approved password manager.
Send it in an Authorization header. URLs, browser storage, and logs are
unsuitable for secrets. Use HTTPS outside loopback.

The UI submits the token once to create a 30-minute browser session. The
server stores a digest of the opaque session ticket in memory. The browser
gets a host-only, HttpOnly, SameSite=Strict cookie. HTTPS uses a Secure
`__Host-` cookie. A distinct non-Secure cookie is available for loopback HTTP
testing. Lock revokes the server-side ticket. The server requires an exact
same-origin Origin and a custom header for cookie-authenticated mutations.
The CLI continues using bearer authentication. Browser sessions and limiter
state reset on restart.

CORS is off by default. If a bearer-authenticated browser client genuinely
needs cross-origin access, list its exact HTTPS origins (or loopback
development origins) in `DATAOPS_ALLOWED_ORIGINS`, comma-separated. CORS
never authorizes cross-origin cookies. The UI serves scripts and styles from
its own origin with framing blocked. It disables camera, microphone, and
geolocation permissions and omits referrers. HSTS is not emitted by the
backend because it serves plain HTTP locally and does not trust forwarded
scheme headers. Interactive API documentation is restricted to local
development with authentication disabled.

The single worker permits 12 chat requests across both chat endpoints in
a rolling minute. Eight authentication failures in a rolling minute trigger
a temporary `429` for new bearer attempts. Existing browser sessions remain
usable. Limits are shared because the proxy is intentionally not trusted
to supply client IP addresses. A tailnet peer can temporarily exhaust a
budget. A blocked request does not extend the window. Request bodies are
limited to 48 KiB, messages to 8,000 characters, and titles to 120 characters.

## Authorization and tool isolation

The authenticated token grants access to this single-operator instance and
its shared conversation history. There is no per-device application identity.
The registry validates tool parameters and permits only `READ_ONLY` execution.
`LOW_RISK_WRITE`, `HIGH_RISK_WRITE`, and `DESTRUCTIVE` return an approval-required
failure before a handler runs. There is no write approval executor in Phase 2.
Approval requests, grants, and denials must become explicit audit events when
the approval workflow is authorized and implemented.

The two built-in tools accept empty argument objects. The model has no shell,
code interpreter, arbitrary SQL, filesystem writes, or Docker socket access.
Database writes use typed SQLAlchemy operations with bound parameters.
Future integrations must start with read-only credentials. Use read-only IAM
roles for AWS, read-only database roles, viewer or equivalent access for Airflow,
and read-only repository permissions for GitHub. Introduce write privileges
only for an explicitly approved action with the smallest required scope.

## Audit, backups, and response

Run `uv run dataops security-check` locally from the checkout. It returns
nonzero if a check fails. It checks configuration, visible listeners,
Tailscale Serve and Funnel state, live API auth, development docs, Git
tracking, and file permissions. This is a point-in-time host check. It
cannot inspect router rules, prove token entropy, or validate the tailnet's
effective grants from another device.

Inspect structured auth success/failure, CSRF rejection, rate limiting, and
tool start/finish or approval-required events. Events include request IDs and,
for chat turns, session and assistant-message IDs. Tool events include risk.
Credentials, request bodies, tool outputs, and reasoning are omitted.
Avoid debug mode and access logs that record URL query strings.

Conversation backups contain private data. Use encrypted PostgreSQL backups
with restricted access, retain only what is necessary, and test restoration
off the serving instance. Keep Ollama model files, Docker volumes, transcripts,
logs, and runtime credentials out of Git. Treat the development database password
as a placeholder. Use a unique runtime password and change the actual database
role before updating the application settings.

If a token is exposed, disable Serve if necessary, generate a fresh token,
replace it in `.env`, restart the API to invalidate browser sessions, and verify
that the previous token receives `401`. Review auth and chat audit events,
revise tailnet access as needed, and rotate other credentials if their
exposure is suspected. A secret committed to Git requires revocation before
repository cleanup.

Run a dependency audit on locked production requirements and scan the exact
PostgreSQL image digest after changes. The browser code has no package
dependencies. The PostgreSQL service uses a versioned image, a loopback port,
and a named volume, with no privileged mode, host bind mount, or Docker socket.

## Threat model

| Threat | Preventive controls | Remaining risk | Future improvement |
| --- | --- | --- | --- |
| Unauthorized remote access | Tailnet HTTPS and bearer auth | Misconfigured grants or stolen device | Device posture and denial tests |
| Stolen API token | High entropy, one-time browser submission, rotation | A valid token grants instance-wide access | Per-operator identity and revocation |
| Malicious prompts and input | Size limits and typed requests | Harmful or misleading text output | Add domain-specific evaluation |
| Prompt injection in external data | Current agent has no external data tools | Future connectors may introduce untrusted text | Treat retrieved text as data and enforce policy outside the model |
| Model requests unauthorized tools | Registry risk gate and typed tool list | Future code could bypass the registry | Require authorization tests for each new tool |
| SQL injection | Typed ORM queries and bound parameters | Future raw SQL adapters | Read-only roles and constrained query interfaces |
| Command injection | Agent has no command execution path | Future native integrations may introduce subprocesses | Review adapters and avoid shell interpolation |
| Dependency compromise | Locked Python dependencies and image scans | Known scans miss zero-days and malicious releases | Review provenance and automate update checks |
| Accidental secret logging | Structured allowlisted metadata and redaction tests | Operators may paste secrets into chats | Add stricter operational retention policies |
| PostgreSQL exposure | Loopback Docker publication | Local processes can reach the database | Unique role credentials and stricter local isolation |
| Ollama exposure | Loopback listener | A compromised local process can invoke Ollama | Separate execution identity or network isolation |
| Docker socket exposure | No socket mounts or agent tool | Local Docker operators retain broad authority | Isolate administrative access |
| Lateral movement | Tailnet grants, host firewall, no app port forwarding | A compromised Mac still reaches its LAN | Put the host on a restricted VLAN where feasible |

The PostgreSQL image build applies Alpine fixes for OpenSSL and libxml2
while tracking PostgreSQL 17. To refresh the base and security packages,
use `docker compose build --pull --no-cache postgres`, scan the result, then
use `docker compose up -d --no-build --wait postgres`. Preserve the existing
named volume and verify readiness after recreating the container.

## Screen Sharing for headless administration

Keep macOS Screen Sharing enabled. On the trusted MacBook, connect in Apple's
Screen Sharing app using `vnc://<mac-mini-tailnet-hostname>` (or the Mac Mini's
Tailscale IP). Open and verify a second connection over Tailscale before
changing access controls. Keep a working session or local recovery access
until the new connection has been verified after the changes.

1. On the Mac Mini, open **System Settings → General → Sharing → Screen Sharing**.
   Set **Allow access for** to **Only these users**. Add and verify the intended
   named macOS administrator before removing broad group entries such as
   **Administrators**. Use a strong, unique password for the named account.
   Turn off **Anyone may request permission to control screen** and
   **VNC viewers may control screen with password**. Use Apple's Screen Sharing
   client and sign in as the approved macOS user.
2. Keep the macOS application firewall enabled. Its app and service rules do
   not distinguish an ordinary LAN client from a Tailscale client by source
   subnet or interface. Blocking Screen Sharing there can break administration.
   Keep an app-wide block off unless you have a separately verified access path.
3. In the Tailscale admin console, approve the trusted MacBook and set a grant
   from that device to the Mac Mini for `tcp:5900`. Use host aliases backed by
   the devices' Tailscale IPs, or a supported device-specific posture selector.
   Review all existing grants and ACLs for broader rules that also permit the
   port. Rules are additive. Preserve the separate DataOps HTTPS grant. Test
   the policy with the approved and a nonapproved source before applying it,
   then verify from actual devices.
4. Apple's Screen Sharing settings provide no supported per-interface bind.
   For LAN isolation, use supported network controls such as a management VLAN
   and a rule denying TCP 5900 from other segments. An inter-VLAN rule alone
   cannot block a peer on the same segment. Keep router port forwards, UPnP
   mappings, public IPv6 inbound rules for this port, and Tailscale Funnel off.
   No router forwarding is needed for native Screen Sharing over Tailscale.

### Screen Sharing acceptance

Verify an approved user can open a fresh session from the MacBook over
Tailscale and an unapproved macOS user is denied. Verify another tailnet
device cannot reach TCP 5900. Check TCP 5900 from an ordinary LAN device and
record whether it connects. Review inbound IPv4 and IPv6 policies and forwarding
mappings on the router, then verify from outside both the LAN and tailnet.
Keep the finding open until these checks are recorded. Where ordinary LAN
reachability remains, treat the relevant segment as a trusted management
network, keep named-account authentication and the firewall enabled, and
document the remaining risk from compromised or unauthorized LAN peers.

References: [Apple Screen Sharing settings](https://support.apple.com/guide/mac-help/mh11848/mac),
[macOS firewall settings](https://support.apple.com/guide/mac-help/mh11783/mac),
and [Tailscale grants syntax](https://tailscale.com/docs/reference/syntax/grants).

## Playground isolation

Airflow publishes only on `127.0.0.1:8081`. PostgreSQL remains available only
on host loopback and the private Compose network. The API uses a dedicated
Airflow Viewer and a PostgreSQL metadata reader whose queries are fixed,
parameterized, read-only, limited and time-bounded. Keep generated
`.env.playground*` and `.playground-runtime/` files out of Git. Operator
credentials are local and kept out of the tool catalog. See
[Playground](playground.md) for the operator boundary.


## Investigation boundary

Investigation steps go through the same typed read-only registry and risk gate.
The model can choose a metadata inspection category for an allowlisted
Playground relation. The investigator has no write, trigger, shell, or
arbitrary SQL tools. Authenticated application routes persist bounded reports
in the application database. The evidence path limits log excerpts and
redacts known credential patterns before any excerpts reach the model or
storage. See [Incident investigations](investigations.md).

## Phase 6.6 mobile boundary

Mobile device tokens are distinct from the operator token and are accepted only
on an exact middleware allowlist. Enrollment-code creation and revocation remain
operator operations. Enrollment codes are HMAC-verified, short-lived,
single-use, and consumed in the same transaction that creates the device.
Device bearer verifiers—not plaintext tokens—are stored in PostgreSQL. Dataset
scope, expiry, revocation, checksum, device identity, batch identity, and
synthetic-only mode are checked before durable acceptance.

The iOS queue uses `completeUntilFirstUserAuthentication`, is excluded from
backup, and keeps credentials in a device-only Keychain item. Logs and agent
tools expose status, counts, timing, and correlation identifiers only. They do
not expose samples, queue payloads, tokens, enrollment codes, or unrestricted
metadata. Raw health records never enter Incident Memory or LLM evidence. See
[Mobile health](mobile-health.md) for deletion and retention limitations.
