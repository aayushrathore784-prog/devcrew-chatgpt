from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
import uvicorn

from . import agents, store
from .auth import OIDCTokenVerifier


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


APP_ENV = os.environ.get("APP_ENV", "production").lower()
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
MCP_URL = os.environ.get("MCP_URL", PUBLIC_BASE_URL + "/mcp").rstrip("/")
OAUTH_SCOPE = os.environ.get("OIDC_REQUIRED_SCOPE", "devcrew:use")
SECURITY_META = {"securitySchemes": [{"type": "oauth2", "scopes": [OAUTH_SCOPE]}]} if APP_ENV == "production" else {"securitySchemes": [{"type": "noauth"}]}
TEAM_UI_URI = "ui://devcrew/team-dashboard.html"
MAX_ACTIVE = max(1, int(os.environ.get("MAX_ACTIVE_BUILDS", "2")))
build_slots = asyncio.Semaphore(MAX_ACTIVE)
active_tasks: set[asyncio.Task] = set()

if APP_ENV == "production":
    if not PUBLIC_BASE_URL.startswith("https://") or not MCP_URL.startswith("https://"):
        raise RuntimeError("Production requires HTTPS PUBLIC_BASE_URL and MCP_URL values.")
    issuer = _required("OIDC_ISSUER").rstrip("/") + "/"
    _required("OIDC_AUDIENCE")
    auth_settings = AuthSettings(
        issuer_url=issuer,
        resource_server_url=MCP_URL,
        required_scopes=[OAUTH_SCOPE],
        validate_token_resource=False,
    )
    token_verifier = OIDCTokenVerifier()
elif APP_ENV == "development":
    auth_settings = None
    token_verifier = None
else:
    raise RuntimeError("APP_ENV must be either 'production' or 'development'.")

if "OPENAI_API_KEY" not in os.environ:
    raise RuntimeError("Set OPENAI_API_KEY in the service environment before starting DevCrew.")

host = urlparse(PUBLIC_BASE_URL).hostname or "localhost"
port = urlparse(PUBLIC_BASE_URL).port
host_rule = f"{host}:{port}" if port else host
transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[host_rule],
    allowed_origins=[],
)

mcp = FastMCP(
    "DevCrew",
    instructions=(
        "Use start_build for a new app or to improve one of the connected user's projects. "
        "A backend team runs product, architecture, implementation, QA, repair, and review roles. "
        "Wait for get_build_status to report completion before retrieving files. "
        "Generated code is never executed on this server."
    ),
    port=int(os.environ.get("PORT", "8000")),
    stateless_http=True,
    json_response=True,
    auth=auth_settings,
    token_verifier=token_verifier,
)
store.init_db()


@mcp.resource(
    TEAM_UI_URI,
    name="DevCrew live team dashboard",
    description="A visual view of the coding team roles and current build progress.",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": True}},
)
def team_dashboard() -> str:
    return (Path(__file__).parent / "team_dashboard.html").read_text(encoding="utf-8")


def _user_id() -> str:
    token = get_access_token()
    if token and token.subject:
        return store.owner_id(token.subject)
    if APP_ENV != "production":
        return store.owner_id("local-development")
    raise RuntimeError("The authenticated account has no subject claim.")


async def _run_build(user_id: str, project_id: str, run_id: str, brief: str) -> None:
    async with build_slots:
        store.update_run(run_id, status="running", stage="Starting coding team")

        async def progress(stage: str) -> None:
            store.update_run(run_id, stage=stage)

        async def usage_progress(usage: dict[str, int]) -> None:
            store.update_run(run_id, input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"])

        try:
            existing = store.files_for(user_id, project_id)
            result = await agents.build_team(
                user_id=user_id,
                project_id=project_id,
                brief=brief,
                existing_files=existing,
                progress=progress,
                usage_progress=usage_progress,
            )
            result_json = json.dumps(result, ensure_ascii=False)
            usage = result["usage"]
            store.update_run(
                run_id, status="completed", stage="Complete", result=result_json,
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
            )
        except Exception as exc:
            store.update_run(run_id, status="failed", stage="Stopped", error=str(exc)[:1200])


def _schedule_build(user_id: str, project_id: str, run_id: str, brief: str) -> None:
    task = asyncio.create_task(_run_build(user_id, project_id, run_id, brief))
    active_tasks.add(task)
    task.add_done_callback(active_tasks.discard)


@mcp.tool(
    title="Start a coding team build",
    description="Use this to have the DevCrew backend team plan, implement, QA, repair, and review a software project. Returns immediately with a run ID; poll get_build_status until complete.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    meta={**SECURITY_META, "ui": {"resourceUri": TEAM_UI_URI}},
)
async def start_build(
    brief: Annotated[str, "What software to build or change. Include constraints and preferred stack if known."],
    project_name: Annotated[str, "Short project name, used for the generated ZIP filename."],
    project_id: Annotated[str | None, "Existing DevCrew project ID to update; leave blank to create a new project."] = None,
) -> dict:
    user_id = _user_id()
    brief = brief.strip()
    project_name = project_name.strip()
    if not brief or len(brief) > 10000:
        raise ValueError("Brief must contain 1 to 10,000 characters.")
    if not project_name:
        raise ValueError("Project name is required.")
    if project_id:
        project = store.project_row(user_id, project_id)
        project_id = project["id"]
    else:
        project_id = store.create_project(user_id, project_name, brief)
    run_id = store.create_run(user_id, project_id)
    _schedule_build(user_id, project_id, run_id, brief)
    return {"project_id": project_id, "run_id": run_id, "status": "queued",
            "message": "The team has started. Call get_build_status with this run ID and wait_seconds=15 to follow progress."}


@mcp.tool(
    title="Check build progress",
    description="Use this to check a DevCrew run. A wait of up to 15 seconds avoids rapid polling while the API agents work.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def get_build_status(
    run_id: Annotated[str, "Run ID returned by start_build."],
    wait_seconds: Annotated[int, "Wait for a status update, from 0 to 15 seconds."] = 0,
) -> dict:
    user_id = _user_id()
    if wait_seconds < 0 or wait_seconds > 15:
        raise ValueError("wait_seconds must be between 0 and 15.")
    started = time.monotonic()
    while True:
        row = store.get_run(user_id, run_id)
        if row is None:
            raise ValueError("Build run not found for this connected account.")
        if row["status"] not in {"queued", "running"} or wait_seconds == 0 or time.monotonic() - started >= wait_seconds:
            result = None
            if row["result"]:
                result = json.loads(row["result"])
            return {"run_id": row["id"], "project_id": row["project_id"], "status": row["status"],
                    "stage": row["stage"], "error": row["error"] or None, "result": result,
                    "usage": {"input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"]}}
        await asyncio.sleep(min(2, wait_seconds))


@mcp.tool(
    title="List my projects",
    description="Use this to find existing projects owned by the connected ChatGPT account.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def list_projects() -> dict:
    return {"projects": store.list_projects(_user_id())}


@mcp.tool(
    title="Delete a project",
    description="Use only when the user explicitly asks to remove a DevCrew project. Permanently deletes its source files, build history, and download links.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    meta=SECURITY_META,
)
async def delete_project(
    project_id: Annotated[str, "DevCrew project ID to permanently delete."],
) -> dict:
    store.delete_project(_user_id(), project_id)
    return {"project_id": project_id, "deleted": True}


@mcp.tool(
    title="List project files",
    description="Use this after a build completes to see its generated file paths.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def list_project_files(
    project_id: Annotated[str, "DevCrew project ID."],
) -> dict:
    files = store.files_for(_user_id(), project_id)
    return {"project_id": project_id, "files": [{"path": path, "bytes": len(content.encode("utf-8"))} for path, content in files.items()]}


@mcp.tool(
    title="Read project files",
    description="Use this to inspect a few generated files or prepare a follow-up build.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def read_project_files(
    project_id: Annotated[str, "DevCrew project ID."],
    paths: Annotated[list[str], "Relative file paths to read, up to 10 per call."],
) -> dict:
    if len(paths) > 10:
        raise ValueError("Read at most 10 files per call.")
    files = store.files_for(_user_id(), project_id)
    selected = {}
    for raw_path in paths:
        path = store.safe_path(raw_path)
        if path not in files:
            raise ValueError(f"File not found: {path}")
        selected[path] = files[path]
    return {"project_id": project_id, "files": [{"path": path, "content": content} for path, content in selected.items()]}


@mcp.tool(
    title="Run static checks",
    description="Use after a build to validate Python syntax and JSON, TOML, and YAML formats. This does not run project code.",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def run_static_checks(
    project_id: Annotated[str, "DevCrew project ID."],
) -> dict:
    files = store.files_for(_user_id(), project_id)
    return {"project_id": project_id, **agents.static_check_files(files)}


@mcp.tool(
    title="Download project ZIP",
    description="Use after a build completes to create a one-time, 15-minute download link for the user's project archive.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    meta=SECURITY_META,
)
async def download_project(
    project_id: Annotated[str, "DevCrew project ID."],
) -> dict:
    base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError("Set PUBLIC_BASE_URL to the public HTTPS origin before creating download links.")
    token, expires = store.mint_download(_user_id(), project_id)
    return {"project_id": project_id, "url": f"{base}/download/{token}", "expires_at_unix": int(expires),
            "note": "The URL is a temporary bearer link. Anyone holding it can download the archive once before expiry."}


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> Response:
    return JSONResponse({"status": "ok", "service": "devcrew-mcp"})


@mcp.custom_route("/download/{token}", methods=["GET"])
async def download(request: Request) -> Response:
    content = store.download_zip(request.path_params["token"])
    if content is None:
        return JSONResponse({"error": "This download link has expired or has already been used."}, status_code=404)
    archive, name = content
    filename = "".join(char for char in name if char.isalnum() or char in "-_ ").strip() or "devcrew-project"
    return StreamingResponse(
        iter([archive]), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename[:80]}.zip"',
                 "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=transport_security,
)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), workers=1)

