"""Async MCP client wrapper with PrivateKeyJWTOAuthProvider and bearer support."""

from __future__ import annotations

import json
from typing import Any, Protocol

from fastmcp import Client
from fastmcp.client.auth import BearerAuth, PrivateKeyJWTOAuthProvider, SignedJWTParameters
from fastmcp.client.transports import StreamableHttpTransport

from .config import EndpointConfig, SyncConfig, read_private_key_strict

AUTH_ERROR_MARKERS = (
    "session_expired",
    "unauthenticated",
    "not_connected",
    "unauthorized",
    "401",
    "403",
    "invalid_token",
    "oauth",
    "reconnect",
)


class MCPToolError(RuntimeError):
    """Raised when an MCP tool call fails or returns an error payload."""

    def __init__(self, message: str, *, auth_expired: bool = False) -> None:
        super().__init__(message)
        self.auth_expired = auth_expired


class MCPCaller(Protocol):
    async def call(self, endpoint: EndpointConfig, tool: str, arguments: dict[str, Any]) -> Any: ...


def _looks_like_auth_error(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in AUTH_ERROR_MARKERS)


def _extract_result_payload(result: Any) -> Any:
    """Normalize a FastMCP CallToolResult into a Python dict/list/scalar."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured.keys()) == {"result"}:
            return structured["result"]
        return structured
    data = getattr(result, "data", None)
    if data is not None:
        return data
    content = getattr(result, "content", None) or []
    texts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            texts.append(text)
    joined = "\n".join(texts).strip()
    if not joined:
        return {}
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return {"text": joined}


class FastMCPCaller:
    """Calls streamable HTTP MCP endpoints using private_key_jwt or bearer auth."""

    def __init__(self, config: SyncConfig) -> None:
        self._config = config
        self._private_key_pem: str | None = None

    def _build_auth(self, endpoint: EndpointConfig) -> Any:
        if self._config.auth_mode == "bearer":
            assert self._config.bearer_token is not None
            return BearerAuth(token=self._config.bearer_token)

        assert self._config.client_id is not None
        assert self._config.oidc_issuer is not None
        assert self._config.private_key_file is not None
        if self._private_key_pem is None:
            self._private_key_pem = read_private_key_strict(self._config.private_key_file)
        params = SignedJWTParameters(
            issuer=self._config.client_id,
            subject=self._config.client_id,
            signing_key=self._private_key_pem,
            lifetime_seconds=60,
        )
        return PrivateKeyJWTOAuthProvider(
            mcp_url=endpoint.url,
            client_id=self._config.client_id,
            issuer=self._config.oidc_issuer,
            scopes=[endpoint.scope],
            assertion_provider=params.create_assertion_provider(),
        )

    async def call(self, endpoint: EndpointConfig, tool: str, arguments: dict[str, Any]) -> Any:
        auth = self._build_auth(endpoint)
        transport = StreamableHttpTransport(url=endpoint.url, auth=auth)
        try:
            async with Client(transport, timeout=self._config.request_timeout_s) as client:
                result = await client.call_tool(tool, arguments, raise_on_error=False)
        except Exception as exc:
            msg = f"{tool} transport error: {type(exc).__name__}"
            raise MCPToolError(msg, auth_expired=_looks_like_auth_error(f"{type(exc).__name__} {exc}")) from exc

        payload = _extract_result_payload(result)
        is_error = bool(getattr(result, "is_error", False))
        if is_error:
            detail = payload if isinstance(payload, str) else json.dumps(payload, default=str)[:300]
            raise MCPToolError(f"{tool} returned error: {detail}", auth_expired=_looks_like_auth_error(detail))

        if isinstance(payload, dict) and payload.get("error"):
            err_code = str(payload.get("error"))
            raise MCPToolError(f"{tool} error: {err_code}", auth_expired=_looks_like_auth_error(err_code))

        return payload
