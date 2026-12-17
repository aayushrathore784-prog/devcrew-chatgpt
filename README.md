# DevCrew: an AI engineering team

[**Download the source ZIP**](https://github.com/aayushrathore784-prog/devcrew-chatgpt/archive/refs/heads/main.zip) · [Browse the repository](https://github.com/aayushrathore784-prog/devcrew-chatgpt)

The repository is public. The archive contains the full source, including hidden assistant instruction files.

DevCrew gives a coding LLM a practical engineering-team workflow: product owner, architect, implementer, QA engineer, and code reviewer. Download this repository, open it in an AI coding tool, and ask it to build or change software. The model follows the shared instructions in [`TEAM.md`](TEAM.md) and works with the repository files and tools available in that environment.

## Use with your LLM

1. Download or clone this repository and open the folder in your coding assistant (for example, Claude Code, Gemini CLI, GitHub Copilot, Cursor, Windsurf, or another tool that reads repository instructions).
2. Ask for the software you want. The included `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`, `.cursor/rules/devcrew.mdc`, and `.windsurfrules` point those assistants to the same `TEAM.md` workflow.
3. For a chat-only LLM that cannot open a repository, upload `TEAM.md` and the relevant project files, then ask it to work through the roles. It can only edit or test files if that chat environment provides those capabilities.

The role instructions work across models; the tools and autonomy depend on the LLM product. If the platform has real subagents, the instructions allow it to delegate. Otherwise the model works through the roles in sequence and must not pretend it used separate agents. This local workflow does not require a DevCrew account, hosted server, or separate model API key.

If an LLM account reaches its usage limit mid-task, DevCrew prepares a copy-ready handoff prompt with the task state and next steps so the user can continue in another session or another account they are authorized to use. See [`HANDOFF_PROMPT.md`](HANDOFF_PROMPT.md).

## Optional hosted ChatGPT team

This repository also includes an optional ChatGPT app with an authenticated hosted MCP service. It runs distinct API calls for the product owner, architect, implementer, QA engineer, repair engineer when needed, and reviewer. In ChatGPT and other MCP Apps compatible clients, starting a build opens an embedded visual dashboard showing team roles, the active stage, progress, and final QA/review status. Clients that do not render MCP Apps still use the tools normally. This mode requires hosting, OAuth, and an OpenAI API key, with API usage billed separately from a ChatGPT subscription.

## What the team does

Each build uses separate API calls with distinct roles:

1. **Product owner** turns the request into a scoped specification and acceptance criteria.
2. **Architect** chooses a structure and plans the files.
3. **Implementer** writes the project files.
4. **QA engineer** reviews the files against the brief and reports defects.
5. **Repair engineer** revises files when QA finds issues.
6. **Code reviewer** checks the final result and reports remaining risks.

The same model can serve each role, but each role receives its own instructions and work product. API usage is billed separately from a ChatGPT subscription. The model and per-build output-token cap are configurable.

The service performs static checks on Python, JSON, and YAML files. It does not execute generated project code or install project dependencies on the server. Download the project to run it in an environment you control.

Per-user defaults are five builds per 24 hours and 50 stored projects. Adjust these caps in the host environment as needed.

## Contents

- `TEAM.md` — portable engineering-team operating instructions for any repo-aware LLM.
- `HANDOFF_PROMPT.md` — continuation prompt template for switching LLM sessions or accounts.
- `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.github/`, `.cursor/`, `.windsurfrules` — instruction-file adapters for popular coding assistants.
- `server/` — authenticated MCP server and API agent pipeline.
- `plugin/` — ChatGPT plugin instructions and package manifest template.
- `server/team_dashboard.html` — embedded MCP Apps team progress dashboard.
- `compose.yaml` — single-instance container deployment.
- `.env.example` — required deployment settings.

## Deploy

This package contains a deployment scaffold, but it is not connected to a hosting account yet. A deployment needs:

- A container host with persistent storage and HTTPS (a small VPS with Docker Compose and a TLS reverse proxy is one option).
- An OpenAI API key with Responses API access. The key stays on the server and is never returned to ChatGPT.
- An OAuth 2.1 identity provider. Auth0 is the documented example below; an equivalent OIDC provider can be used if it supports the MCP OAuth resource flow and PKCE.
- A stable public MCP URL, such as `https://devcrew.example.com/mcp`.

Copy `.env.example` to `.env` and set every required value. Set `DATA_DIR=/data`. Do not commit `.env` or place API credentials in the plugin ZIP. Project files and briefs are stored in SQLite; use an encrypted persistent volume from your host.

For Auth0, create an API whose identifier is `OIDC_AUDIENCE`, enable the `devcrew:use` scope, and create a public/native OAuth client for ChatGPT. Configure the callback URL shown by ChatGPT when connecting the custom MCP server. Set `OIDC_ISSUER` to the tenant issuer ending in `/`, and `OIDC_JWKS_URL` to that tenant's JWKS endpoint. Also set the tenant's authorization and token endpoints and the public client ID. The service verifies token signature, issuer, audience, expiry, and scope for every MCP request.

Then run:

```powershell
docker compose up --build -d
```

Put a TLS reverse proxy in front of port 8000. Set `PUBLIC_BASE_URL` to the HTTPS origin (without `/mcp`) and `MCP_URL` to its `/mcp` endpoint. Keep one server replica: the first version uses a local SQLite database and in-process build jobs. Back up the persistent `/data` volume.

## Connect ChatGPT desktop (hosted mode)

1. Run `python scripts/render_mcp_config.py` to create `plugin/mcp.json` from your deployed URL and OAuth client settings.
2. Open this folder in ChatGPT desktop and restart the app.
3. Install DevCrew from the Plugins Directory's **DevCrew Local** marketplace and connect OAuth when prompted.
4. In a new chat, select `@DevCrew` and ask it to build something, for example: “Build a responsive habit tracker with local storage and a weekly progress view.”

The skill guides ChatGPT to start a build, follow the embedded dashboard, run static checks, and return a temporary download link. Project source and prompts are sent to the OpenAI API for the backend agents. The MCP service keeps project files partitioned by the authenticated user subject.

## Limits in this first version

- Builds use an asynchronous in-process queue and SQLite; deploy as one replica. Per-user build and project quotas limit storage and API usage.
- The app produces and reviews source files but does not run arbitrary generated code, run application test suites, install dependencies, or publish/deploy the result.
- An admin must configure the hosting account, TLS domain, OAuth provider, and API key. This package contains no credentials and has not been deployed.
- The Auth0 OAuth client must be configured for ChatGPT's callback URL and the `devcrew:use` scope. The configuration can differ for another identity provider.

For ChatGPT on the web, add the deployed `/mcp` URL as a custom MCP server in the Plugins directory and complete OAuth. Then ask ChatGPT to use DevCrew to build your project. The bundled local marketplace flow installs the reusable skill in ChatGPT desktop.

## License

Apache-2.0.

