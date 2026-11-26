from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)
WEB = Path(__file__).resolve().parent.parent / "web"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(
        WEB / "index.html", media_type="text/html", headers=SECURITY_HEADERS
    )


@router.get("/ui/{asset}")
async def assets(asset: Literal["app.css", "app.js"]) -> FileResponse:
    media_type = "text/css" if asset == "app.css" else "text/javascript"
    return FileResponse(WEB / asset, media_type=media_type, headers=SECURITY_HEADERS)
