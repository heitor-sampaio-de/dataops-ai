# Ollama model storage on DataOpsLake

The Mac Mini launches Ollama through the user LaunchAgent
`local.dataops.ollama-external`. The original Homebrew service
`sh.brew.ollama` is disabled and its plist is retained for rollback.
The new agent retains the existing inference environment and sets
`OLLAMA_HOST=127.0.0.1:11434` and
`OLLAMA_MODELS=/Volumes/DataOpsLake/dataops-ai/ollama/models`.

The launcher at `~/Library/Application Support/DataOps AI/ollama-external-start`
validates the APFS mount and UUID, encryption, same-device paths, ownership
and directory permissions before exec. It refuses a missing or incorrect
path without creating a model directory. Verify it with `--check` using the
two environment variables above. An unlock rehearsal is still pending.

## Rollback

1. Boot out `gui/$(id -u)/local.dataops.ollama-external` and disable that
   service with `launchctl disable` to prevent duplicate listeners.
2. If the original model tree was removed, recreate it from the verified
   SSD copy after checking internal capacity. Preserve relative symlinks
   and verify manifests and blobs before starting Ollama. If the external
   volume cannot be read, re-pull the three public model tags into the
   internal store after starting the original service. Verify installed
   manifest digests against the migration inventory. Tags can change.
3. Enable `gui/$(id -u)/sh.brew.ollama` and bootstrap
   `~/Library/LaunchAgents/sh.brew.ollama.plist` in that GUI domain.
   Verify the loopback listener, Ollama model inference and DataOps readiness.

The active models were public registry releases. Full manifest SHA-256
digests at cutover follow.

| Model | SHA-256 |
| --- | --- |
| llama3.1:8b | `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e` |
| qwen2.5:7b | `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` |
| qwen2.5:3b | `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` |

## Validation and cleanup

The launch agent preserved all three model digests after restart. Copy
verification covered 37 entries, including relative manifest links and
content-addressed blobs. Registry manifests matched the active digests and
all three models completed inference. The guard refused an incorrect storage
configuration during a dry check. A physical disconnect was not exercised.

Original model cleanup removed 25 files and links totaling 10.742 GiB of
allocated blocks and the emptied model directories. Exact paths are in
`/Volumes/DataOpsLake/dataops-ai/ollama/internal-model-removal.log`.
Other Ollama files were preserved. The interrupted Grype download artifact
`query-tmp/rustfs-grype-cache/db/grype-db-download2056678995/vulnerability.db`
was removed from the external SSD. Updater caches with running processes and
Homebrew software outside the cache were retained.
