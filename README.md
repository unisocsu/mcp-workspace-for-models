# MCP Workspace for Models

A shared Linux workspace controlled by Gemini, ChatGPT, and Claude through a remote MCP server.

## Architecture
- **Render** hosts a public Streamable HTTP MCP server.
- **GitHub Actions** runs commands on an ephemeral Ubuntu runner.
- **Microsoft Dev Tunnels** optionally publishes SSH privately; SSH is opt-in and requires user-created tunnel credentials.

The MCP endpoint is public so clients can discover and list tools without OAuth. Every tool that executes work or reveals task information requires the execution password configured in Render.

The runner checks out the `workspace` branch (falling back to `main` on first use), executes the requested task, and commits workspace changes to `workspace`.

> **This repository is public.** Workspace commits and workflow metadata are public. Never store secrets, private keys, passwords, personal data, or sensitive command output here.

## MCP tools
- `bash(command, password, task_id?, enable_ssh?)`
- `browser_open(url, password, task_id?)`
- `job_status(task_id, password)`
- `job_result(task_id, password)`

All four tools require the Render execution password. The MCP server does not require an HTTP Authorization header, so clients can connect without OAuth. The password is checked before dispatching work or returning task details.

**Password handling:** keep the password in a private secret manager or another protected local configuration. Do not put it in this public repository, a public Skill, source code, or logs. A password included as a tool argument may appear in the model conversation or client logs; only use this design with a client/account you trust. Rate limiting and additional abuse protections should be added before treating this as a hardened public service.

Bash is full code execution. Only connect trusted model accounts and use the execution password carefully.

## Deploy to Render
Create a Web Service from this repository. Render can use `render.yaml`. Configure:
- `MCP_AUTH_TOKEN`: reuse the existing Render secret as the execution password. Do not change its value if it is already set.
- `GITHUB_TOKEN`: a fine-grained token restricted to this repository, with **Actions: Read and write** permission. No Contents permission is needed for the Render token.

MCP endpoint: `https://YOUR-SERVICE.onrender.com/mcp`. Health: `/health`.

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
python -m server.main
```
