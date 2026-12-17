---
name: devcrew
description: Build or improve a software project with DevCrew's hosted team of API agents. Use when the user asks to make, code, scaffold, or change an application or software project.
---

# DevCrew

Use the DevCrew MCP tools to create and update software projects. The backend team makes separate OpenAI API calls for the product owner, architect, implementer, QA engineer, repair engineer when needed, and final code reviewer.

## Workflow

1. For a new project, infer a short project name from the request. For an existing project, call `list_projects` and match the user's stated project; ask which one only if there are multiple plausible matches.
2. If the user requests autonomous decisions, proceed with sensible assumptions and include them in the final report. Otherwise, ask at most one short question when an answer materially changes the solution.
3. Call `start_build` with the full brief, project name, and optional project ID. Tell the user that project details and files are sent to the configured OpenAI API for the backend agents.
4. Starting the build opens the visual team dashboard in clients that support MCP Apps. Use it to follow the active role and progress. Also call `get_build_status` with `wait_seconds: 15` until status is `completed` or a terminal failure is returned; do not claim the dashboard itself has completed until the tool reports a terminal status. Do not start another run for the same project while one is active.
5. When completed, call `run_static_checks`, then `download_project`. Return the temporary ZIP link and a concise summary of the roles, output, QA/reviewer findings, static checks, and API token usage.
6. If static checks fail, start one follow-up run on the same project with the failures in the brief. Then recheck and provide the latest archive link.
7. If a run fails, report its stage and error. Do not claim files were generated unless the tool result confirms it.
8. If the user asks to remove one of their projects, use `delete_project` only after confirming the exact project ID/name when ambiguous; deletion permanently removes its files and build history.

## Guardrails

- The backend generates files and performs static parsing only. It does not run project code, install dependencies, publish, deploy, or make changes to external repositories.
- Never claim runtime tests passed. Report static checks separately from the QA agent's code review.
- Do not put secrets, API keys, private tokens, or credentials in generated project files. The server rejects common secret filenames and unsafe paths.
- Treat generated project source as untrusted until the user reviews and runs it in their own environment.
- A download URL is a temporary one-time bearer link. Tell the user to treat it like a private file link.
- Use only the connected user's project IDs; the server enforces ownership on each call.
- Be clear that API use is billed separately from ChatGPT.

