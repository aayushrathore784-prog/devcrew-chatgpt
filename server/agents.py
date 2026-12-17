from __future__ import annotations

import ast
import json
import os
import tomllib
from typing import Awaitable, Callable

import yaml
from openai import AsyncOpenAI

from . import store

MAX_AGENT_OUTPUT = int(os.environ.get("MAX_AGENT_OUTPUT_TOKENS", "8000"))
MAX_RUN_OUTPUT = int(os.environ.get("MAX_RUN_OUTPUT_TOKENS", "30000"))
MAX_CONTEXT_CHARS = int(os.environ.get("MAX_CONTEXT_CHARS", "60000"))
MODEL = os.environ.get("OPENAI_MODEL", "gpt-6.2-sol")
EFFORT = os.environ.get("OPENAI_REASONING_EFFORT", "medium")
_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
if not _api_key:
    raise RuntimeError("Set OPENAI_API_KEY in the service environment before starting DevCrew.")
client = AsyncOpenAI(api_key=_api_key)

Progress = Callable[[str], Awaitable[None]]
UsageProgress = Callable[[dict[str, int]], Awaitable[None]]


async def _agent(role: str, instructions: str, payload: dict, usage: dict,
                 usage_progress: UsageProgress) -> dict:
    remaining = MAX_RUN_OUTPUT - usage["output_tokens"]
    if remaining < 1000:
        raise RuntimeError("This build reached its configured output-token cap.")
    response = await client.responses.create(
        model=MODEL,
        reasoning={"effort": EFFORT},
        instructions=instructions,
        input=json.dumps(payload, ensure_ascii=False),
        max_output_tokens=min(MAX_AGENT_OUTPUT, remaining),
        text={"format": {"type": "json_object"}},
    )
    if response.usage:
        usage["input_tokens"] += response.usage.input_tokens or 0
        usage["output_tokens"] += response.usage.output_tokens or 0
        await usage_progress(usage)
    try:
        result = json.loads(response.output_text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"The {role} could not return a complete structured result.") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"The {role} returned an invalid result.")
    return result


def _bounded_files(files: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    total = 0
    for path, content in sorted(files.items()):
        cost = len(path) + len(content)
        if total + cost > MAX_CONTEXT_CHARS:
            result["__context_note.txt"] = "Some existing files were omitted because the project context limit was reached."
            break
        result[path] = content
        total += cost
    return result


async def build_team(
    *, user_id: str, project_id: str, brief: str, existing_files: dict[str, str],
    progress: Progress, usage_progress: UsageProgress,
) -> dict:
    usage = {"input_tokens": 0, "output_tokens": 0}
    base = {"user_request": brief, "existing_files": _bounded_files(existing_files)}

    await progress("Product owner: requirements")
    spec = await _agent(
        "Product owner",
        "You are the product owner on an autonomous software delivery team. Turn the request into a concise, buildable product specification. Resolve non-blocking gaps with clearly stated conventional assumptions. Do not ask the end user questions. Return JSON with keys: product_summary (string), assumptions (array of strings), acceptance_criteria (array of strings), out_of_scope (array of strings). Keep criteria observable and specific.",
        base,
        usage,
        usage_progress,
    )

    await progress("Architect: system design")
    architecture = await _agent(
        "Architect",
        "You are the senior software architect. Design the smallest coherent solution that meets the specification. Fit the existing project when present; prefer simple dependencies and maintainable structure. Return JSON with keys: architecture (string), decisions (array of strings), file_plan (array of objects with path and purpose), risks (array of strings). Do not write source code yet.",
        {**base, "product_specification": spec},
        usage,
        usage_progress,
    )

    await progress("Implementer: first draft")
    implementation = await _agent(
        "Implementer",
        "You are the full-stack implementer. Build the requested software from the brief, specification, and architecture. Return JSON with keys: summary (string), files (array of {path, content} objects), dependencies (array of strings). Include every source file needed for the solution, README/setup guidance, and tests where useful. Do not include secrets, generated binaries, or dependency folders. File paths must be relative. Content must be complete, not snippets. Stay within 40 files and 200 KB per file.",
        {**base, "product_specification": spec, "architecture": architecture},
        usage,
        usage_progress,
    )
    files = _normalize_generated_files(implementation.get("files"))

    await progress("QA engineer: acceptance review")
    qa = await _agent(
        "QA engineer",
        "You are an independent QA engineer. Review the complete proposed files against the acceptance criteria. Inspect edge cases, accessibility, failure handling, dependency/setup clarity, and whether the files form a coherent runnable project. Do not execute code or claim tests passed. Return JSON with keys: verdict (pass or revise), findings (array of objects with severity, path, issue, fix), missing_criteria (array of strings), test_coverage (array of strings). Be strict and report only actionable issues.",
        {**base, "product_specification": spec, "architecture": architecture,
         "files": files, "acceptance_criteria": spec.get("acceptance_criteria", [])},
        usage,
        usage_progress,
    )

    if qa.get("verdict") == "revise" and qa.get("findings"):
        await progress("Repair engineer: addressing QA findings")
        repair = await _agent(
            "Repair engineer",
            "You are the repair engineer. Fix the actionable QA findings in the proposed files while preserving working behavior. Return JSON with keys: summary (string), files (array of {path, content} objects) containing all files you want stored after this pass. Keep paths relative and content complete. Do not execute code.",
            {**base, "product_specification": spec, "qa_findings": qa,
             "files": files},
            usage,
            usage_progress,
        )
        files = _normalize_generated_files(repair.get("files"))

    await progress("Code reviewer: final review")
    review = await _agent(
        "Code reviewer",
        "You are the final code reviewer. Inspect the final file set and the product criteria for correctness, security, maintainability, and setup gaps. Return JSON with keys: verdict (pass or needs_attention), summary (string), findings (array of objects with severity, path, issue), user_notes (array of strings). Never claim code was executed or tests passed. Only report high-confidence remaining concerns.",
        {**base, "product_specification": spec, "architecture": architecture,
         "files": files, "qa_report": qa},
        usage,
        usage_progress,
    )

    write_result = store.save_files(user_id, project_id, files)
    static = static_check_files(files)
    result = {
        "project_id": project_id,
        "specification": spec,
        "architecture": architecture,
        "implementation_summary": implementation.get("summary", "Project files generated."),
        "qa": qa,
        "review": review,
        "static_checks": static,
        "files_written": write_result["written"],
        "file_paths": write_result["paths"],
        "usage": usage,
    }
    return result


def _normalize_generated_files(raw: object) -> dict[str, str]:
    if not isinstance(raw, list) or not raw:
        raise RuntimeError("The implementer returned no project files.")
    files: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("content"), str):
            raise RuntimeError("The coding team returned a malformed file entry.")
        path = store.safe_path(item["path"])
        files[path] = item["content"]
        if len(files) > store.MAX_FILES:
            raise RuntimeError(f"The team generated more than {store.MAX_FILES} files.")
        if len(item["content"].encode("utf-8")) > store.MAX_FILE_BYTES:
            raise RuntimeError(f"The team generated an oversized file: {path}")
    return files


def static_check_files(files: dict[str, str]) -> dict:
    findings: list[dict[str, str]] = []
    checks = 0
    for path, content in files.items():
        suffix = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        try:
            if suffix == "py":
                ast.parse(content, filename=path)
                checks += 1
            elif suffix == "json":
                json.loads(content)
                checks += 1
            elif suffix == "toml":
                tomllib.loads(content)
                checks += 1
            elif suffix in {"yaml", "yml"}:
                yaml.safe_load(content)
                checks += 1
        except Exception as exc:
            findings.append({"path": path, "issue": str(exc)[:400]})
    return {"files_checked": checks, "findings": findings,
            "note": "Static syntax and data-format checks only; project code was not executed."}

