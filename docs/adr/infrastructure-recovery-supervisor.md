# Infrastructure recovery supervisor

Status — Supervisor and FastAPI LaunchAgents installed and verified. Cold-boot
qualification awaits separate approval.

## Dependency order and audit states

```text
Console user → APFS guard → Docker daemon → binding and policy validation
  → PostgreSQL → Airflow → guarded Ollama → FastAPI → readiness
  → 12 security checks and READ_ONLY tools → Serve configuration → private HTTPS
```

A run writes `started`, per-stage `ready`, `retry`, `blocked` or
`exhausted`, and a final `recovered` or `degraded`. A nonblocking
file lock suppresses concurrent work. Shell probes have 5-second timeouts,
explicit startup actions have 10-second timeouts, security validation
has a 30-second timeout, and HTTP uses 3-second I/O timeouts. Retriable
stages have fixed attempt limits and exponential backoff capped at 8
seconds plus up to 0.5 seconds of jitter. Storage identity and unexpected
listeners block the run immediately. Each start is attempted at most
once per invocation. The LaunchAgent template runs once per load with no
KeepAlive. A failed unattended run attempts a user-session notification.

The audit in `~/Library/Logs/DataOpsRecovery/events.jsonl` uses UTC,
a versioned event ID, stage timestamps, retry counts, elapsed durations,
stable failure codes and final state. The security stage records pass or
failure without dumping check output. Rotation replaces the single previous
segment once the current segment reaches 256 KiB at the start of a run.
The directory is owner-only. The audit excludes command output, HTTP
payloads and credentials. It has no dependency on Incident Memory.

## Existing services and manual unlock

FileVault and encrypted APFS may require interactive unlock. Power recovery
and user login are separate steps. If the encrypted SSD has not mounted at
the expected path, unlock it through macOS and rerun the supervisor. Neither
the script nor the LaunchAgent stores or retrieves a recovery password.

The existing Ollama LaunchAgent keeps ownership of the Ollama process and
its own mount guard. Docker's existing `unless-stopped` policies may start
both containers when the daemon becomes ready. The supervisor validates
bindings before requesting any additional starts and gates API startup on
dependency health. This is an ordered readiness check. Docker and Ollama
can start independently.

The installed FastAPI LaunchAgent retains the label
`local.dataops.api-recovery`. The supervisor accepts an existing listener and
otherwise uses only the installed definition. If the API job is already
loaded, it can request a non-replacing kickstart. A concurrent login bootstrap
can register the same label only once. The API launcher validates its
dependencies independently before binding and exits if port 8000 is occupied.
Neither job uses KeepAlive.

## Installation and rollback after approval

1. Verify the intended checkout and existing Python environment. Substitute
   the absolute repo path, console account, APFS UUID and private HTTPS origin
   in `ops/local.dataops.recovery.plist.example`. Lint the rendered file
   with `plutil -lint` and confirm that its PATH resolves Docker and Tailscale.
2. Run the equivalent supervisor command with `--check-only` in the
   operator's session and observe all stages. After separate approval,
   install the rendered plist in `~/Library/LaunchAgents` and bootstrap
   it once with `launchctl bootstrap gui/$(id -u) /absolute/path/to/plist`.
3. To roll back, boot out the supervisor label from that GUI domain and
   move the plist out of LaunchAgents. The supervisor does not own the
   existing Docker or Ollama jobs. The separate temporary API job can
   continue serving. Resume the established manual startup procedure.

For a later approved reboot qualification, capture the current container
IDs and start times, DAG run counts, migration revision, readiness and security
baseline. Use a normal macOS reboot in a maintenance window. Confirm FileVault
login and unlock the external volume if required. Verify that the supervisor
blocks safely before unlock, then rerun after unlock and confirm one API
listener, preserved history, 12 passing security checks and private HTTPS.
Use the same audit stages to identify a failure before attempting a repair.

## APFS ownership and remaining gates

The external volume reports Owners Disabled. The preflight can validate
effective modes, ownership as presented to the service user, and filesystem
identity. With ownership ignored, these checks do not establish isolation
from a second local account. A separate maintenance proposal is to test read
and traverse as a non-service account using disposable files and no secrets,
record UID/GID and ACLs, and verify the service account's access. With
separate approval and a rollback plan, enable ownership enforcement using
supported macOS volume controls, then repeat the positive and negative
access tests and the Ollama and lake preflights. Leave the current setting
in place until that review is complete.

Independent encrypted recovery, post-boot startup qualification and any
Phase 6.6 deployment remain outside this change.

## Installed checkpoint

The supervisor plist is installed at
`~/Library/LaunchAgents/local.dataops.recovery.plist` with mode 0600.
The GUI domain loaded it once. RunAtLoad finished in 3.705 seconds
with exit 0. The FastAPI and Ollama PIDs and the existing Docker
container start timestamps matched before and after.

After manually unlocking the expected external volume, trigger one retry
from the operator session:

```sh
launchctl kickstart "gui/$(id -u)/local.dataops.recovery"
tail -20 "$HOME/Library/Logs/DataOpsRecovery/events.jsonl"
```

A missing or wrong volume blocks at the storage stage. The job exits
after recording the failure. It does not poll indefinitely or create a
replacement volume path. The synthetic notification exercise submitted
one message naming the dependency. OS acceptance of the notification
command does not verify that the user saw a banner.

The persistent `local.dataops.api.plist.example` was rendered with the
operator's repository path, account, UUID and private log path. The rendered
plist lives in the operator's LaunchAgents directory with mode 0600. The
launcher verifies owner-only environment files, loopback and authentication
settings and checks dependencies before executing the stable API module.
The existing redacted application output goes to a mode-0600 local log.

During cutover, boot out the old API job, then wait for both the launchd
label and port 8000 to clear before bootstrapping the persistent definition.
The first attempt returned launchd error 5 and was rolled back to a healthy
temporary API. The corrected attempt measured 1.772 seconds from the unload
request to the first successful authenticated readiness probe. The first
attempt's downtime was not independently measured.

For rollback, boot out the persistent API, wait for label and port
release, and move the plist out of LaunchAgents. Restore the previous
temporary job directly from the repository's Python environment:

```sh
launchctl submit -l local.dataops.api-recovery -- /bin/zsh -c \
  'cd "$1" && exec "$2" -m apps.api.server' dataops-api "$PWD" "$PWD/.venv/bin/python"
```

Run that command from the stable repository checkout. Recheck authenticated
local and private readiness and all security checks. The supervisor does not
submit temporary jobs.

The ownership probe confirmed operator read/write on a disposable mode-0600
file under an owner-only directory on DataOpsLake. Only one regular local
account was found, leaving the cross-account negative test incomplete.
For a future ownership maintenance window, inventory effective owner, group,
modes and ACLs before changing enforcement. Test the Docker bind with a
disposable container mapping the intended runtime UID, test the existing
Ollama guard and synthetic inference, and test read/write on disposable
RustFS paths with its non-root UID. Verify service account read/traverse
and that an independent account cannot traverse the test directory. If
access regresses, restore the prior Ignore Ownership setting and repeat
the same checks. No recursive permission changes are part of the plan.

### Operator-approved reboot checklist

1. Arrange console access and confirm the operator can unlock the Mac and
   DataOpsLake. Record authenticated local and private `/ready`, all 12
   security checks, the mount UUID, Git SHA, container start times,
   PostgreSQL revision and Airflow counts. The baseline is
   `0006_memory_permissions` and 100 runs across four DAGs.
2. Once separately approved, use a normal macOS restart. Unlock FileVault
   at the console and enter the operator session. Record the new boot time
   and the first supervisor event ID and start time.
3. If the external drive is still locked, verify the storage-stage block in
   the audit, unlock it in macOS, confirm the expected UUID, and run the
   manual kickstart above. If Docker auto-resumes its existing containers,
   record that separately from supervisor-requested starts.
4. Record per-stage timings and verify a single API and Ollama listener.
   Check PostgreSQL logs for recovery completion if applicable, connect
   read-only and compare revision and Incident Memory counts. Check all
   Airflow health components, DAG history and unfinished task states.
   Verify local and private HTTPS readiness, TLS, Funnel disabled and all
   12 security checks.
5. If validation fails, record the degraded stage, boot out only the
   supervisor if needed, and use the established manual recovery procedure.
   Keep the original databases and volumes. Mark the cold-boot qualification
   pending until the complete checklist passes.

### Timing and independent client check

Record the restart request, the first authenticated console login and
the moment DataOpsLake becomes available with the expected UUID. If the
supervisor blocked before unlock, record when the operator invokes kickstart.
Separately report human unlock/login wait, the final successful event's
duration, and elapsed time from restart request to service readiness.
The JSONL duration excludes time before its own event starts.

From the trusted MacBook, verify the private Tailscale hostname resolves
over the tailnet, that HTTPS validates the certificate and hostname, and
that authenticated `/ready` returns HTTP 200 with database and Ollama
dependencies OK. Use the existing authenticated client and credential
handling. Run the authenticated check in addition to any unauthenticated
reachability probe.

### Controlled reboot qualification — 2026-12-04

The normal reboot was requested at 09:35:59 Brasília time. The kernel boot
timestamp was 09:36:37.676. The operator logged in at the console. The
individual FileVault and APFS unlock durations were not observed.
DataOpsLake was available on the supervisor's first storage probe.

The supervisor started at 09:39:45.117 and recorded recovery at
09:40:06.653 after 21.536 seconds. Total elapsed time from reboot request
to recovery was about 4 minutes 8 seconds. The supervisor requested Docker
startup, PostgreSQL and Airflow resumed in their existing containers,
and Ollama and the persistent FastAPI job came up through launchd.
PostgreSQL reported a clean shutdown checkpoint and preserved its revision
and data counts. Airflow preserved four DAGs, 100 runs and 363 task
instances. All 12 security checks passed.

The first API cutover attempt was rolled back successfully as described
above. The synthetic notification was accepted by macOS, with visual
banner delivery unconfirmed. The reboot qualification used authenticated
private HTTPS from the Mac Mini. The operator confirmed authenticated application access from the MacBook
over private Tailscale HTTPS. The previous MacBook test confirmed valid TLS,
hostname verification and a response latency of 49.276 ms. An authenticated
HTTP 200 from `/ready` was independently observed on the Mac Mini only.
The operator accepted the MacBook application access as sufficient for
this checkpoint.

This establishes controlled reboot recovery with operator login. Cold-boot
qualification, independent encrypted disaster recovery, and cross-account
APFS ownership isolation remain pending.
