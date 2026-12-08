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

# FastMCP 1.x reads transport_security from its Settings during app creation.
app = mcp.streamable_http_app()


@app.route("/health", methods=["GET"])
async def health(_request):
    return JSONResponse({"ok": True, "service": "mcp-workspace-for-models"})


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
