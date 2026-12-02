# Docker Desktop external storage migration

**Status** — Deferred pending an independent encrypted rollback destination. Scope is Phase 6.1 through 6.5.

## Pre-migration baseline

- Internal APFS Data volume has 10 GiB free, below the 12 GiB critical floor. Docker.raw resides at `~/Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw`. It occupies 4.7 GiB physically and has a 228 GiB logical size.
- The destination is `/Volumes/DataOpsLake/dataops-ai/docker`. The external APFS volume is encrypted, has about 3.6 TiB free, and has UUID `F6061CCE-FA5C-40E2-8C40-038FDDD354C2`. The destination and cache directories were checked against the expected device and owner-only permissions. Consent is required before stopping services. No live disconnect or unlock test was performed.
- Inventory includes two running containers, five distinct images across six listed references, and three Docker volumes. PostgreSQL uses `dataops-ai_postgres_data` at `/var/lib/postgresql/data`. Airflow uses `dataops-ai_airflow_logs` at `/opt/airflow/logs`, with separate DAG and credential bind mounts.
- PostgreSQL has the application, Airflow and Playground databases. The application database is at `0006_memory_permissions` and held one investigation, zero memory incidents and zero memory occurrences. Airflow metadata held 100 runs across four DAGs, and the Airflow API returned history for all four. Authenticated API readiness and Incident Memory listing returned HTTP 200. Readiness confirmed PostgreSQL and Ollama connectivity. The security check passed all 12 checks.

## Backup and cutover

Logical backups are in `/Volumes/DataOpsLake/dataops-ai/migration-backups/`. The three PostgreSQL custom archives decoded successfully with pg_restore, the role export excludes password hashes, the Airflow log archive was readable, and all five SHA-256 checks passed. The database snapshots were taken separately and Airflow was live while its logs were archived. A database restore rehearsal into an isolated instance, recovery from independent encrypted media, and full APFS unlock recovery remain pending. Backups on the destination SSD share its failure domain.

1. Confirm the maintenance window and independent encrypted backup destination. Record full container, image and volume identities, exact bind mappings, Docker Desktop version and disk image settings. Recheck readiness and capture final backups. Preserve the runtime configuration securely, including access to the existing credentials for logical recovery.
2. After approval, quiesce workloads gracefully and fully stop Docker Desktop. Make and verify a separate cold copy of Docker.raw before attempting relocation. Preserve sparse allocation if the backup medium permits it and budget sufficient space for the logical size otherwise. Preserve the cold copy through validation and rollback readiness. Docker documents that the VM disk must be backed up with Docker Desktop fully stopped. [Docker Desktop backup and restore](https://docs.docker.com/desktop/settings-and-maintenance/backup-and-restore/)
3. With the external UUID, mount, encryption and destination revalidated, reopen Docker Desktop and use **Settings → Resources → Advanced → Disk image location → Browse → Apply**. Abort if the chosen directory already contains an unexpected image. Keep the independent cold copy intact and use the supported relocation control. [Docker Desktop for Mac FAQ](https://docs.docker.com/desktop/troubleshoot-and-support/faqs/macfaqs/)
4. Verify physical disk backing on the external APFS volume, Docker context and original identities before starting workloads. An empty or different inventory is a hard stop. Validate PostgreSQL connectivity and database integrity, Alembic head, Airflow history, Incident Memory, API/Ollama connectivity, restart persistence, regression and security checks. Measure actual reclaimed storage before any RustFS build.
5. Gate managed startup on the expected APFS UUID, mount point, encryption and the relocated image's actual device, then check the Docker inventory before starting Compose. Evaluate disabling launch at login using supported Docker Desktop settings during the maintenance window. Missing-volume behavior requires a separate isolated test. Avoid disconnecting or forcibly unmounting the live volume. The existing Lake preflight does not automatically guard Docker Desktop startup.

Reserve **30–60 minutes for initial cutover and smoke checks**, subject to cold-copy throughput, external drive availability, and Docker restart behavior. Regression checks and a restore rehearsal can require additional time. PostgreSQL and Airflow will be unavailable during the stop and relocation. API readiness will fail while PostgreSQL is offline. Native Ollama can remain running. The maximum estimated immediate internal gain is about **4.7 GiB**, for roughly **14–15 GiB free** once APFS releases the blocks. Snapshots and host writes can reduce that gain.

If validation fails, stop workloads and Docker Desktop before restoring the verified cold image to the original path or switching back through the supported disk image setting as appropriate. Verify its identity and rerun the baseline checks before resuming. The logical dumps and role export support a separate recovery path with credentials supplied from their secure source.

## External caches

Use command-scoped configuration only after validating the external volume and directory. Bind the host cache directory into a container if the scanner runs in Docker. Point temporary extraction and inspection files to the external volume as well. Configure one bounded build or scan at a time, record before and after physical usage, and preserve the 12 GiB internal floor. Existing caches were retained.

| Tool | Supported setting | External directory relative to `/Volumes/DataOpsLake/dataops-ai` |
| --- | --- | --- |
| Grype | `GRYPE_DB_CACHE_DIR` | `caches/grype` |
| Trivy | `--cache-dir` | `caches/trivy` |
| uv | `UV_CACHE_DIR` | `caches/uv` |
| Build exports and scratch | Explicit output path and `TMPDIR` where supported | `build-artifacts` |
| Image inspection | Explicit download/extraction path | `image-inspection` |

Docker's builder layer cache remains inside the Docker VM disk until supported relocation. A local export directory only controls the exported output.
