"""Local operator command. This module does not start or stop services."""

import argparse
import os
import time
from pathlib import Path

from dataops_ai.config.settings import Settings
from dataops_ai.lake.operations import RUSTFS_OUTAGE, bounded_probe, probe_rustfs
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.startup import start_storage
from dataops_ai.resilience import StateUnavailable, read_state, transition


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("enable", "disable", "status", "recover"))
    parser.add_argument(
        "--reason",
        choices=("storage_incident", "planned_maintenance", "recovery_validation"),
    )
    parser.add_argument("--restart-rustfs", type=Path, metavar="ISOLATED_RUNTIME")
    args = parser.parse_args()
    if args.restart_rustfs and args.action != "recover":
        parser.error("--restart-rustfs is valid only with recover")
    if args.action != "status" and not args.reason:
        parser.error("--reason is required to update maintenance state")
    try:
        if args.action == "status":
            state = read_state()
        elif args.action == "recover":
            settings = Settings()
            if settings.lake_volume_uuid is None:
                parser.error("Recovery requires a configured volume identity")
            before = read_state()
            endpoint = os.environ.get("DATAOPS_LAKE_S3_ENDPOINT")
            if (
                before.failure_code == RUSTFS_OUTAGE or args.restart_rustfs
            ) and not endpoint:
                parser.error("Recovery requires the configured RustFS endpoint")
            attempt = transition("recovering", args.reason)
            try:
                bounded_probe(settings.lake_volume_uuid, settings.lake_mount)
                if args.restart_rustfs:
                    start_storage(
                        settings.lake_volume_uuid,
                        settings.lake_mount,
                        args.restart_rustfs,
                        recovery_attempt=attempt.history[-1].timestamp,
                    )
                if endpoint:
                    attempts = 3 if args.restart_rustfs else 1
                    for retry in range(attempts):
                        try:
                            probe_rustfs(endpoint, os.environ.get("DATAOPS_LAKE_S3_CA"))
                            break
                        except StorageUnavailable as exc:
                            if exc.code != RUSTFS_OUTAGE or retry + 1 == attempts:
                                raise
                            time.sleep(1)
            except (OSError, StateUnavailable, StorageUnavailable) as exc:
                code = (
                    exc.code
                    if isinstance(exc, StorageUnavailable)
                    else (before.failure_code or "recovery_probe_failed")
                )
                transition("fault", args.reason, failure_code=code)
                raise
            state = transition(
                "reopen", args.reason, observed_at=attempt.history[-1].timestamp
            )
        else:
            state = transition(args.action, args.reason)
    except (OSError, StateUnavailable, StorageUnavailable):
        print("Maintenance state unavailable. Automated recovery remains blocked.")
        return 1
    print(state.model_dump_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
