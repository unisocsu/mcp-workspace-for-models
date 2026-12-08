import io
import os
import re
import secrets
import zipfile
from urllib.parse import quote

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

REPOSITORY = "unisocsu/mcp-workspace-for-models"
WORKFLOW_FILE = os.getenv("WORKFLOW_FILE", "workspace.yml")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
# Reuse the existing Render secret as the password required for every
# operation that can execute work or reveal task information.
MCP_AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
API = "https://api.github.com"

mcp = FastMCP("MCP Workspace for Models", stateless_http=True, json_response=True)


def check_password(password: str):
    if not MCP_AUTH_TOKEN:
        raise RuntimeError("MCP_AUTH_TOKEN is not configured on Render")
    if not password or not secrets.compare_digest(password, MCP_AUTH_TOKEN):
        raise PermissionError("Incorrect password. No operation was performed.")


def gh_headers():
    if not GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is not configured on Render")
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def task_name(task_id: str) -> str:
    value = task_id or ("task-" + secrets.token_hex(6))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
        raise ValueError("task_id must be 1-48 characters: letters, digits, _ or -")
    return value


async def dispatch(task_id: str, command: str = "", browser_url: str = "", enable_ssh: bool = False):
    if len(command) > 40000:
        raise ValueError("command exceeds 40,000 characters")
    if browser_url and not browser_url.startswith(("http://", "https://")):
        raise ValueError("browser_url must start with http:// or https://")
    endpoint = f"{API}/repos/{REPOSITORY}/actions/workflows/{quote(WORKFLOW_FILE)}/dispatches"
    payload = {
        "ref": "main",
        "inputs": {
            "task_id": task_id,
            "command": command,
            "browser_url": browser_url,
            "enable_ssh": "true" if enable_ssh else "false",
        },
    }
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(endpoint, headers=gh_headers(), json=payload)
    if response.status_code not in (200, 201, 204):
        raise RuntimeError(f"GitHub dispatch failed ({response.status_code}): {response.text[:1200]}")
    return {
        "task_id": task_id,
        "state": "dispatched",
        "message": "Workflow dispatched. Use job_status(task_id, password) to follow it.",
    }


@mcp.tool()
async def bash(command: str, password: str, task_id: str = "", enable_ssh: bool = False) -> dict:
    """Run a Bash command on the temporary GitHub Actions Linux runner. Requires the Render execution password. This is full code execution; use trusted commands only."""
    check_password(password)
    return await dispatch(task_name(task_id), command=command, enable_ssh=enable_ssh)


@mcp.tool()
async def browser_open(url: str, password: str, task_id: str = "") -> dict:
    """Open an HTTP(S) URL in headless Chromium on the runner. Requires the Render execution password."""
    check_password(password)
    return await dispatch(task_name(task_id), browser_url=url)


async def find_run(task_id: str):
    endpoint = f"{API}/repos/{REPOSITORY}/actions/workflows/{quote(WORKFLOW_FILE)}/runs?event=workflow_dispatch&per_page=100"
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(endpoint, headers=gh_headers())
        response.raise_for_status()
    expected = f"MCP-{task_id}"
    matches = [
        run for run in response.json().get("workflow_runs", [])
        if run.get("display_title") == expected or run.get("name") == expected
    ]
    matches.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return matches[0] if matches else None


@mcp.tool()
async def job_status(task_id: str, password: str) -> dict:
    """Get the status, conclusion, and GitHub URL for a workspace task. Requires the Render execution password."""
    check_password(password)
    task = task_name(task_id)
    run = await find_run(task)
    if not run:
        return {"task_id": task, "state": "queued_or_not_found"}
    return {
        "task_id": task,
        "state": run.get("status"),
        "conclusion": run.get("conclusion"),
        "run_id": run.get("id"),
        "html_url": run.get("html_url"),
        "created_at": run.get("created_at"),
    }


@mcp.tool()
async def job_result(task_id: str, password: str) -> dict:
    """Retrieve the result artifact after a workspace task completes. Requires the Render execution password."""
    check_password(password)
    task = task_name(task_id)
    run = await find_run(task)
    if not run:
        return {"task_id": task, "state": "not_found"}
    if run.get("status") != "completed":
        return {"task_id": task, "state": run.get("status"), "message": "Task is still running."}

    endpoint = f"{API}/repos/{REPOSITORY}/actions/runs/{run['id']}/artifacts"
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        response = await client.get(endpoint, headers=gh_headers())
        response.raise_for_status()
        artifacts = response.json().get("artifacts", [])
        artifact = next((a for a in artifacts if a.get("name") == f"mcp-result-{task}"), None)
        if not artifact:
            return {"task_id": task, "state": run.get("conclusion"), "message": "No result artifact found."}
        download_url = f"{API}/repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip"
        download = await client.get(download_url, headers=gh_headers())
        download.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        entry = next((name for name in archive.namelist() if name.endswith("result.txt")), None)
        if not entry:
            return {"task_id": task, "state": run.get("conclusion"), "message": "Artifact has no result.txt"}
        result = archive.read(entry).decode("utf-8", errors="replace")
    return {"task_id": task, "state": run.get("conclusion"), "result": result[:100000], "run_url": run.get("html_url")}


# Render terminates TLS and forwards requests with this public Host header.
# Keep DNS-rebinding protection enabled, but explicitly trust this service hostname.
transport_security = TransportSecuritySettings(
    allowed_hosts=[
        "mcp-workspace-for-models.onrender.com",
        "mcp-workspace-for-models.onrender.com:*",
    ],
)
# FastMCP 1.x does not expose transport_security on its convenience
# wrapper; its underlying low-level Server does.
app = mcp._mcp_server.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=transport_security,
)


@app.route("/health", methods=["GET"])
async def health(_request):
    return JSONResponse({"ok": True, "service": "mcp-workspace-for-models"})


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
