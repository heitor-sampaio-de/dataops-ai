"""Launch the existing API only after read-only dependency checks."""

import argparse
import os
import stat
from uuid import UUID

from dataops_ai.config.settings import Settings
from dataops_ai.resilience import recovery_allowed
from ops.recovery import ROOT, coordinate, listener, stages


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", required=True)
    parser.add_argument("--volume-uuid", type=UUID, required=True)
    args = parser.parse_args()
    args.check_only = True
    args.tailnet = ""
    os.umask(0o077)
    for name in (".env", ".env.playground"):
        env_file = ROOT / name
        try:
            info = env_file.lstat()
        except FileNotFoundError:
            if name == ".env.playground":
                continue
            return 1
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            return 1
    if not recovery_allowed():
        return 1
    config = Settings()
    if config.api_host != "127.0.0.1" or config.api_port != 8000:
        return 1
    if not config.api_auth_enabled or config.api_public_health or listener("8000"):
        return 1
    dependencies = [
        stage
        for stage in stages(args, config)
        if stage.name in {"session", "docker", "bindings", "postgres"}
    ]
    if not coordinate(dependencies, lambda *_args, **_fields: None):
        return 1
    if listener("8000"):
        return 1
    if not recovery_allowed():
        return 1
    python = str(ROOT / ".venv/bin/python")
    os.execv(python, [python, "-m", "apps.api.server"])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
