"""Enter sandbox credentials locally, without shell history or terminal echo."""

import getpass
import os
import re
import subprocess
import tempfile
import warnings
from pathlib import Path


def main() -> None:
    if not os.isatty(0):
        raise SystemExit("Run this command interactively in the local Terminal.")
    path = Path(".env.r2")
    subprocess.run(["git", "check-ignore", "-q", str(path)], check=True)
    if path.is_symlink():
        raise SystemExit("Expected a regular local configuration file.")
    original = path.read_text()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        access = getpass.getpass("R2 access key ID: ")
        secret = getpass.getpass("R2 secret access key: ")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", k) for k in (access, secret)):
        raise SystemExit("Invalid credential format.")
    fd, name = tempfile.mkstemp(prefix=".env.r2.", dir=".")
    pending = Path(name)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(
                re.sub(
                    r"^R2_ACCESS_KEY_ID=.*$",
                    "R2_ACCESS_KEY_ID=" + access,
                    re.sub(
                        r"^R2_SECRET_ACCESS_KEY=.*$",
                        "R2_SECRET_ACCESS_KEY=" + secret,
                        original,
                        flags=re.MULTILINE,
                    ),
                    flags=re.MULTILINE,
                )
            )
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    print("R2 credentials saved locally.")


if __name__ == "__main__":
    main()
