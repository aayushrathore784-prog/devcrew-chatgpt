from __future__ import annotations

import asyncio
import os
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier


class OIDCTokenVerifier(TokenVerifier):
    """Verify OAuth access tokens issued by the configured OIDC provider."""

    def __init__(self) -> None:
        self.issuer = os.environ["OIDC_ISSUER"].rstrip("/") + "/"
        self.audience = os.environ["OIDC_AUDIENCE"]
        self.jwks = jwt.PyJWKClient(os.environ["OIDC_JWKS_URL"], cache_jwk_set=True)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims: dict[str, Any] = await asyncio.to_thread(self._decode, token)
            scope_claim = claims.get("scope", claims.get("scp", ""))
            if isinstance(scope_claim, str):
                scopes = scope_claim.split()
            elif isinstance(scope_claim, list):
                scopes = [str(value) for value in scope_claim]
            else:
                return None
            if not claims.get("sub"):
                return None
            return AccessToken(
                token=token,
                client_id=str(claims.get("azp", claims.get("client_id", "oidc-client"))),
                scopes=scopes,
                expires_at=int(claims["exp"]),
                subject=str(claims["sub"]),
                resource=self.audience,
                claims=claims,
            )
        except Exception:
            return None

    def _decode(self, token: str) -> dict[str, Any]:
        signing_key = self.jwks.get_signing_key_from_jwt(token).key
        return jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )

