"""Explicit local operator reopen after a successful authenticated R2 probe."""

import os

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2Config, R2ObjectStore, qualification_state
from dataops_ai.resilience import StateUnavailable


def main() -> int:
    try:
        state = qualification_state(Settings())
        config = R2Config.load()
        store = R2ObjectStore(
            config, config.client(), os.environ["DATAOPS_R2_NAMESPACE"], state
        )
        store.recover()
    except (StateUnavailable, StorageUnavailable, ValueError, OSError, KeyError):
        print("R2 recovery could not be verified.")
        return 1
    print("R2 circuit reopened after authenticated probe.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
