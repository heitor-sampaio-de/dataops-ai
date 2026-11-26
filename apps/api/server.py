import sys

import uvicorn

from dataops_ai.config.settings import Settings


def main() -> None:
    config = Settings()
    development = sys.argv[1:] == ["--dev"]
    uvicorn.run(
        "apps.api.main:app",
        host=config.api_host,
        port=config.api_port,
        reload=development,
        workers=1,
        access_log=False,
        proxy_headers=False,
        limit_concurrency=None if development else 32,
        timeout_keep_alive=5,
    )


if __name__ == "__main__":
    main()
