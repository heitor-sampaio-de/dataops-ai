"""Loopback-only TLS entry point for disposable Phase 6.6 validation."""

import argparse
import socket
from contextlib import closing

import uvicorn

from apps.api.main import create_app
from dataops_ai.config.settings import Settings


def bind_loopback(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", port))
        listener.listen(32)
        host, actual_port = listener.getsockname()
        if host != "127.0.0.1" or (port != 0 and actual_port != port):
            raise RuntimeError("Unexpected disposable API listener.")
    except BaseException:
        listener.close()
        raise
    return listener


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    settings = Settings()
    if (
        settings.api_host != "127.0.0.1"
        or settings.db_host != "127.0.0.1"
        or settings.db_port == 5432
        or not settings.health_ingestion_enabled
        or not settings.health_synthetic_only
        or settings.api_public_health
        or settings.playground_enabled
    ):
        parser.error("Use isolated loopback settings and a synthetic-only API.")
    config = uvicorn.Config(
        create_app(settings),
        host="127.0.0.1",
        port=settings.api_port,
        ssl_certfile=args.cert,
        ssl_keyfile=args.key,
        access_log=False,
        proxy_headers=False,
        limit_concurrency=32,
    )
    with closing(bind_loopback(settings.api_port)) as listener:
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
