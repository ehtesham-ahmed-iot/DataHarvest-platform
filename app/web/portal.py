from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

portal_router = APIRouter(include_in_schema=False)


@portal_router.get("/", response_class=HTMLResponse)
def monitoring_portal(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "dashboard.html")
