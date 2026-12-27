"""The web UI's pages. The server is for this machine only: `main.py` listens on 127.0.0.1,
and the `Host` header is checked — otherwise a site open in the same browser could read the
pages by pointing its own name at 127.0.0.1 (DNS rebinding).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from orchestrator.cascade import affected_steps
from orchestrator.pipeline import STATUS_UNKNOWN, STEP_DEPENDENCIES
from orchestrator.problem_paths import (
    ProblemPathError,
    is_problem_dir,
    parse_problem_address,
    problem_address,
)
from orchestrator.problem_state import LlmState, collect_llm_state
from orchestrator.web import views
from orchestrator.web.reports import parse_report, report_files

_WEB_DIR = Path(__file__).resolve().parent
_ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
# Everything comes from this server, and nothing is embedded elsewhere. The pages show the
# current state, so the browser doesn't keep them.
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def create_app(*, base_dir: Path, prompts_dir: Path, templates_dir: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_ALLOWED_HOSTS)
    app.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")
    pages = Jinja2Templates(directory=_WEB_DIR / "templates")

    @app.middleware("http")
    async def add_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(_HEADERS)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def error_page(request: Request, exc: StarletteHTTPException):
        return pages.TemplateResponse(
            request, "error.html", {"message": exc.detail}, status_code=exc.status_code
        )

    def find_problem(address: str) -> tuple[Path, str]:
        """(the root directory, the path in it) of an existing problem, otherwise a 404.
        The address is checked by the same code as in the console, so `..` can't pass."""
        try:
            root, path = parse_problem_address(address)
        except ProblemPathError as exc:
            raise HTTPException(404, str(exc)) from exc
        problems_dir = Path(base_dir) / root
        if not is_problem_dir(problems_dir / path):
            raise HTTPException(404, f"no problem {address}")
        return problems_dir, path

    def llm_state(problems_dir: Path, path: str) -> LlmState:
        return collect_llm_state(
            path, prompts_dir=prompts_dir, problems_dir=problems_dir, templates_dir=templates_dir
        )

    # The handlers are `def`, not `async def`: they read files and compute hashes, FastAPI
    # runs them in threads.
    @app.get("/", response_class=HTMLResponse)
    def problem_list(request: Request):
        return pages.TemplateResponse(
            request, "problems.html", {"groups": views.problem_groups(base_dir)}
        )

    @app.get("/summary/{address:path}", response_class=HTMLResponse)
    def problem_summary(request: Request, address: str):
        """The badges of one problem of the list, loaded after the list itself."""
        problems_dir, path = find_problem(address)
        if views.has_old_layout(problems_dir / path):
            llm = views.Summary(
                views.TONE_NONE, "old layout", "any console command on the problem moves its files"
            )
        else:
            llm = views.llm_summary(llm_state(problems_dir, path))
        return pages.TemplateResponse(
            request,
            "_summary.html",
            {"llm": llm, "polygon": views.polygon_summary(path, problems_dir)},
        )

    @app.get("/problem/{address:path}", response_class=HTMLResponse)
    def problem_page(request: Request, address: str):
        problems_dir, path = find_problem(address)
        reports = report_files(problems_dir / path)
        context = {
            "reports": reports,
            "other_reports": [r for name, r in reports.items() if name not in views.STEP_TITLES],
            "address": problem_address(problems_dir, path),
            "polygon": views.polygon_rows(path, problems_dir),
            "old_layout": views.has_old_layout(problems_dir / path),
        }
        if not context["old_layout"]:
            state = llm_state(problems_dir, path)
            context |= {
                "state": state,
                "summary": views.llm_summary(state),
                "attention": [
                    s for s in views.needs_attention(state.statuses) if s.state != STATUS_UNKNOWN
                ],
                "old_cache": views.old_cache_steps(state.statuses),
                "forecast": views.forecast_view(state),
                "steps": views.step_rows(state),
                "legend": views.STATE_LEGEND,
            }
        return pages.TemplateResponse(request, "problem.html", context)

    @app.get("/step/{address:path}", response_class=HTMLResponse)
    def step_page(request: Request, address: str, name: str):
        problems_dir, path = find_problem(address)
        state = llm_state(problems_dir, path)
        row = next((row for row in views.step_rows(state) if row.name == name), None)
        if row is None:
            raise HTTPException(404, f"no step {name} of {address}: {state.spec_error or ''}")
        status = next(status for status in state.statuses if status.step_name == name)
        direct, indirect = affected_steps(name)
        context = {
            "address": problem_address(problems_dir, path),
            "step": row,
            "meaning": views.STATE_LEGEND[row.state][1],
            "report": report_files(problems_dir / path).get(name),
            "changes": views.change_views(status),
            "sources": STEP_DEPENDENCIES.get(name, ()),
            "direct": direct,
            "indirect": indirect,
        }
        return pages.TemplateResponse(request, "step.html", context)

    @app.get("/report/{address:path}", response_class=HTMLResponse)
    def report_page(request: Request, address: str, name: str):
        problems_dir, path = find_problem(address)
        report = report_files(problems_dir / path).get(name)
        if report is None:
            raise HTTPException(404, f"no report {name} of {address}")
        context = {
            "address": problem_address(problems_dir, path),
            "report": report,
            "blocks": parse_report(report.path.read_text(encoding="utf-8", errors="replace")),
        }
        return pages.TemplateResponse(request, "report.html", context)

    return app
