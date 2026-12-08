import asyncio
import io
import os
import re
import secrets
import shlex
import shutil
import tempfile
import zipfile
import tarfile
from pathlib import Path
from urllib.parse import quote

import asyncssh
import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

REPOSITORY = "unisocsu/mcp-workspace-for-models"
WORKFLOW_FILE = os.getenv("WORKFLOW_FILE", "workspace.yml")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
MCP_AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
DEV_TUNNEL_ID = os.getenv("DEV_TUNNEL_ID", "")
DEV_TUNNEL_CONNECT_TOKEN = os.getenv("DEV_TUNNEL_CONNECT_TOKEN", "")
SSH_PRIVATE_KEY = os.getenv("SSH_PRIVATE_KEY", "")
API = "https://api.github.com"

transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[
        "mcp-workspace-for-models.onrender.com",
        "mcp-workspace-for-models.onrender.com:*",
    ],
)

mcp = FastMCP(
    "MCP Workspace for Models",
    stateless_http=True,
    json_response=True,
    transport_security=transport_security,
)

_tunnel_lock = asyncio.Lock()
_tunnel_process = None
_tunnel_reader_task = None
_tunnel_ready = asyncio.Event()
_tunnel_local_port = None
_tunnel_error = None
_ssh_key_path = None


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


async def install_devtunnel_cli() -> str:
    """Download Microsoft's official Linux x64 CLI directly, without sudo or OS packages."""
    install_dir = Path.home() / ".local" / "bin"
    install_dir.mkdir(parents=True, exist_ok=True)
    target = install_dir / "devtunnel"
    archive_path = Path(tempfile.gettempdir()) / "devtunnel-linux-x64.download"

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(120, connect=20),
            follow_redirects=True,
        ) as client:
            response = await client.get("https://aka.ms/TunnelsCliDownload/linux-x64")
            response.raise_for_status()
            archive_path.write_bytes(response.content)

        executable_bytes = None
        if zipfile.is_zipfile(archive_path):
            with zipfile.ZipFile(archive_path) as archive:
                candidates = [
                    name for name in archive.namelist()
                    if Path(name).name == "devtunnel" and not name.endswith("/")
                ]
                if candidates:
                    executable_bytes = archive.read(candidates[0])
        elif tarfile.is_tarfile(archive_path):
            with tarfile.open(archive_path, "r:*") as archive:
                candidates = [
                    member for member in archive.getmembers()
                    if member.isfile() and Path(member.name).name == "devtunnel"
                ]
                if candidates:
                    stream = archive.extractfile(candidates[0])
                    if stream:
                        executable_bytes = stream.read()
        else:
            raw = archive_path.read_bytes()
            if raw.startswith(b"\\x7fELF"):
                executable_bytes = raw

        if not executable_bytes or not executable_bytes.startswith(b"\\x7fELF"):
            raise RuntimeError(
                "Microsoft's Linux x64 download did not contain a recognizable devtunnel ELF executable."
            )

        temporary_target = target.with_suffix(".tmp")
        temporary_target.write_bytes(executable_bytes)
        os.chmod(temporary_target, 0o755)
        temporary_target.replace(target)
        return str(target)
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            raise
        raise RuntimeError(
            f"Could not install Dev Tunnels CLI from Microsoft's official Linux x64 download: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    finally:
        try:
            archive_path.unlink(missing_ok=True)
        except OSError:
            pass


def find_devtunnel_binary() -> str:
    found = shutil.which("devtunnel")
    if found:
        return found
    home = Path.home()
    candidates = [
        home / "bin" / "devtunnel",
        home / ".local" / "bin" / "devtunnel",
        home / ".devtunnel" / "devtunnel",
        home / ".devtunnels" / "bin" / "devtunnel",
        Path("/usr/local/bin/devtunnel"),
        Path("/opt/render/project/bin/devtunnel"),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    for root in (home / "bin", home / ".local", home / ".devtunnels", Path("/usr/local/bin"), Path("/opt/render")):
        if root.exists():
            try:
                for candidate in root.rglob("devtunnel"):
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
            except (OSError, PermissionError):
                pass
    raise RuntimeError("Dev Tunnels CLI is not installed. Check the Render build log.")


async def _read_tunnel_output():
    global _tunnel_local_port, _tunnel_error
    try:
        while True:
            line = await _tunnel_process.stdout.readline()
            if not line:
                break
            decoded = line.decode("utf-8", errors="replace").strip()
            match = re.search(r"127\.0\.0\.1:(\d+)\s+to host port 22", decoded)
            if match:
                _tunnel_local_port = int(match.group(1))
                _tunnel_ready.set()
            if "Connected to tunnel:" in decoded and _tunnel_local_port:
                _tunnel_ready.set()
        if _tunnel_process.returncode is not None and not _tunnel_ready.is_set():
            _tunnel_error = f"Dev Tunnel client exited with code {_tunnel_process.returncode}"
    except Exception as exc:
        _tunnel_error = f"Could not read Dev Tunnel client output: {type(exc).__name__}"


async def ensure_tunnel():
    global _tunnel_process, _tunnel_reader_task, _tunnel_local_port, _ssh_key_path, _tunnel_error
    if not (DEV_TUNNEL_ID and DEV_TUNNEL_CONNECT_TOKEN and SSH_PRIVATE_KEY):
        raise RuntimeError(
            "Persistent SSH is not configured. Set DEV_TUNNEL_ID, "
            "DEV_TUNNEL_CONNECT_TOKEN, and SSH_PRIVATE_KEY on Render."
        )
    async with _tunnel_lock:
        if _tunnel_process and _tunnel_process.returncode is None and _tunnel_local_port:
            return _tunnel_local_port

        if _tunnel_process and _tunnel_process.returncode is None:
            _tunnel_process.terminate()
            try:
                await asyncio.wait_for(_tunnel_process.wait(), timeout=5)
            except asyncio.TimeoutError:
                _tunnel_process.kill()
                await _tunnel_process.wait()

        _tunnel_ready.clear()
        _tunnel_local_port = None
        _tunnel_error = None

        if not _ssh_key_path or not Path(_ssh_key_path).exists():
            handle = tempfile.NamedTemporaryFile(
                mode="w", prefix="mcp-workspace-ssh-", delete=False
            )
            try:
                handle.write(SSH_PRIVATE_KEY.strip() + "\n")
                handle.flush()
                os.chmod(handle.name, 0o600)
                _ssh_key_path = handle.name
            finally:
                handle.close()

        try:
            binary = find_devtunnel_binary()
        except RuntimeError:
            binary = await install_devtunnel_cli()
        _tunnel_process = await asyncio.create_subprocess_exec(
            binary, "connect", DEV_TUNNEL_ID,
            "--access-token", DEV_TUNNEL_CONNECT_TOKEN,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        _tunnel_reader_task = asyncio.create_task(_read_tunnel_output())

        try:
            await asyncio.wait_for(_tunnel_ready.wait(), timeout=45)
        except asyncio.TimeoutError:
            detail = _tunnel_error or "No forwarded localhost port for tunnel port 22 appeared within 45 seconds."
            raise RuntimeError(f"Dev Tunnel connection failed: {detail}")
        if not _tunnel_local_port:
            raise RuntimeError("Dev Tunnel connected but did not report a forwarded SSH port.")
        return _tunnel_local_port


async def run_persistent_ssh(command: str) -> dict:
    if len(command) > 40000:
        raise ValueError("command exceeds 40,000 characters")
    port = await ensure_tunnel()
    remote_command = "bash -lc " + shlex.quote(command)
    try:
        async with asyncssh.connect(
            "127.0.0.1",
            port=port,
            username="runner",
            client_keys=[_ssh_key_path],
            known_hosts=None,
            login_timeout=25,
        ) as connection:
            result = await connection.run(remote_command, check=False, timeout=300)
    except (OSError, asyncssh.Error, asyncio.TimeoutError) as exc:
        raise RuntimeError(f"SSH connection/command failed: {type(exc).__name__}: {exc}") from exc
    return {
        "state": "completed",
        "transport": "persistent_ssh",
        "tunnel_id": DEV_TUNNEL_ID,
        "exit_code": result.exit_status,
        "stdout": result.stdout[:100000],
        "stderr": result.stderr[:30000],
    }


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
    """Run a Bash command on the active persistent GitHub Actions runner over the private Dev Tunnel. If SSH is not configured, dispatch a temporary workflow."""
    check_password(password)
    if DEV_TUNNEL_ID and DEV_TUNNEL_CONNECT_TOKEN and SSH_PRIVATE_KEY:
        return await run_persistent_ssh(command)
    return await dispatch(task_name(task_id), command=command, enable_ssh=enable_ssh)


@mcp.tool()
async def browser_open(url: str, password: str, task_id: str = "") -> dict:
    """Open an HTTP(S) URL in headless Chromium on the runner."""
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
    """Get status, conclusion, and GitHub URL for a workspace task."""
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
    """Retrieve a completed workspace task's result artifact."""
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
        artifact = next((item for item in artifacts if item.get("name") == f"mcp-result-{task}"), None)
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
    return {
        "task_id": task,
        "state": run.get("conclusion"),
        "result": result[:100000],
        "run_url": run.get("html_url"),
    }


app = mcp.streamable_http_app()


@app.route("/health", methods=["GET"])
async def health(_request):
    return JSONResponse({
        "ok": True,
        "service": "mcp-workspace-for-models",
        "persistent_ssh_configured": bool(
            DEV_TUNNEL_ID and DEV_TUNNEL_CONNECT_TOKEN and SSH_PRIVATE_KEY
        ),
    })


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
