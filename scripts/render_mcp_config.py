from __future__ import annotations

import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        os.environ.setdefault(key.strip(), value)


load_dotenv(ROOT / ".env")
required = [
    "MCP_URL", "OIDC_AUTHORIZATION_URL", "OIDC_TOKEN_URL", "OIDC_CLIENT_ID",
    "OIDC_REQUIRED_SCOPE",
]
missing = [key for key in required if not os.environ.get(key, "").strip()]
if missing:
    raise SystemExit("Set these deployment variables first: " + ", ".join(missing))

url = os.environ["MCP_URL"].strip()
authorization_url = os.environ["OIDC_AUTHORIZATION_URL"].strip()
token_url = os.environ["OIDC_TOKEN_URL"].strip()
client_id = os.environ["OIDC_CLIENT_ID"].strip()
scope = os.environ["OIDC_REQUIRED_SCOPE"].strip()
for label, value in (("MCP_URL", url), ("OIDC_AUTHORIZATION_URL", authorization_url), ("OIDC_TOKEN_URL", token_url)):
    if not value.startswith("https://") or "REPLACE-WITH" in value:
        raise SystemExit(f"{label} must be a configured HTTPS URL")

manifest = {
    "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
    "mcpServers": {
        "devcrew": {
            "type": "streamable-http",
            "url": url,
            "extensions": {
                "com.openai": {
                    "auth": {
                        "type": "oauth",
                        "authorizationUrl": authorization_url,
                        "tokenUrl": token_url,
                        "client": {
                            "mode": "provided",
                            "clientId": client_id,
                            "tokenEndpointAuthMethod": "none",
                        },
                        "baseScopes": [scope],
                    }
                }
            },
        }
    },
}
out = ROOT / "plugin" / "mcp.json"
out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(f"Wrote {out}")

