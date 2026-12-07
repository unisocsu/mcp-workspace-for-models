# MCP Workspace for Models

A shared Linux workspace controlled by Gemini, ChatGPT, and Claude through a remote MCP server.

## Architecture
- **Render** hosts a Streamable HTTP MCP server. The free web service may sleep when idle.
- **GitHub Actions** runs commands on an ephemeral Ubuntu runner.
- **Microsoft Dev Tunnels** optionally publishes SSH privately; SSH is opt-in and requires user-created tunnel credentials.

The runner checks out the `workspace` branch (falling back to `main` on first use), executes the requested task, and commits workspace changes to `workspace`.

> **This repository is public.** Workspace commits and workflow metadata are public. Never store secrets, private keys, passwords, personal data, or sensitive command output here.

## MCP tools
- `bash(command, task_id?, enable_ssh?)`
- `browser_open(url, task_id?)`
- `job_status(task_id)`
- `job_result(task_id)`

Bash is full code execution. Only connect trusted model accounts and protect the MCP bearer token.

## Deploy to Render
Create a Web Service from this repository. Render can use `render.yaml`. Configure:
- `MCP_AUTH_TOKEN`: a long random Bearer token.
- `GITHUB_TOKEN`: a fine-grained token restricted to this repository, with **Actions: Read and write** permission. No Contents permission is needed for the Render token.
- `GITHUB_REPOSITORY`: `unisocsu/mcp-workspace-for-models`.

MCP endpoint: `https://YOUR-SERVICE.onrender.com/mcp`. Health: `/health`.

**Client authentication note:** this first version uses a static Bearer token. Gemini CLI supports custom HTTP headers. It also works with MCP clients that let you configure an Authorization header. ChatGPT's custom MCP connector flow and Claude's hosted remote connectors expect OAuth-based authentication; full one-click compatibility with those clients is a follow-up item, not yet implemented. Do not disable authentication to work around this.

## Configure Microsoft Dev Tunnels (optional SSH)
On a trusted computer, install the Microsoft Dev Tunnels CLI and sign in with the Microsoft or GitHub account that will own the tunnel:

```bash
curl -sL https://aka.ms/DevTunnelCliInstall | bash
devtunnel user login
devtunnel create mcp-workspace-ssh --expiration 30d
devtunnel port create mcp-workspace-ssh -p 22
devtunnel token mcp-workspace-ssh --scopes host
```

Save the tunnel ID as repository variable `DEV_TUNNEL_ID`, and the generated host token as repository secret `DEV_TUNNEL_HOST_TOKEN`. Host tokens are time-limited (currently up to 24 hours), so renew the secret when it expires. Do not enable anonymous access.

Generate an SSH key pair on your client computer. Save the **public** key as repository secret `SSH_AUTHORIZED_KEY`; keep the private key on your own computer. Call the MCP `bash` tool with `enable_ssh=true` to start a temporary SSH session. The workflow summary gives the tunnel ID. On the client, sign in to Dev Tunnels with the same account, run `devtunnel connect TUNNEL_ID`, then connect to the forwarded local port using SSH and your private key. Password authentication is disabled.

SSH keeps a GitHub runner occupied and consumes Actions minutes. The workflow limits the session to approximately 5 hours.

## Local development
```bash
python -m pip install -r server/requirements.txt
export MCP_AUTH_TOKEN='change-me'
export GITHUB_TOKEN='your-fine-grained-token'
export GITHUB_REPOSITORY='unisocsu/mcp-workspace-for-models'
python -m server.main
```
