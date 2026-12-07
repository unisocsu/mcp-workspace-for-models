# Security

This repository is public. Never commit secrets, private keys, passwords, private data, or sensitive command output.

The MCP Bash tool executes arbitrary commands on a temporary GitHub-hosted runner. Protect the Render Bearer token and restrict the GitHub fine-grained token to this repository.

Microsoft Dev Tunnels is optional and must remain private (do not enable anonymous access). SSH password authentication is disabled; only the public key configured in the repository secret is accepted. The tunnel host token is exposed only to the tunnel-hosting step, not the arbitrary Bash step.

The runner is temporary. This is not a permanent server.
