# Continue this DevCrew task in another LLM session

When the current LLM reports that its usage is exhausted, fill in this prompt with the latest project state. Copy the completed prompt into a new session and attach or reopen the latest project files. Use another account only if you are authorized to do so and the provider's terms permit it.

```text
Continue this software task using the DevCrew engineering workflow in TEAM.md.

## Goal
[User's original request]

## Acceptance criteria and decisions
[What the result must do, plus important choices and assumptions]

## Completed so far
[Concrete work already finished]

## Current project state
[Repository/branch or folder location, relevant files changed, and whether changes are saved/committed]

## Checks actually run
[Commands/checks and exact result, or “None run”]

## Remaining work
[Specific next steps, known issues, and any blockers]

Start by inspecting the attached/current files and confirming the state before editing. Continue from the existing work; do not recreate completed work. Do not claim checks passed unless you run them. Do not expose or request secrets, credentials, hidden reasoning, or unrelated private context.
```

