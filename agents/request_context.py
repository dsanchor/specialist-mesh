from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import Any

from azure.ai.agentserver.core import get_request_context

FOUNDRY_CALL_ID_HEADER = "x-agent-foundry-call-id"
FOUNDRY_USER_ID_HEADER = "x-agent-user-id"
_PLATFORM_IDENTITY_HEADERS = frozenset(
    {
        FOUNDRY_CALL_ID_HEADER,
        FOUNDRY_USER_ID_HEADER,
    }
)


def platform_client_kwargs(
    client_kwargs: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    effective = dict(client_kwargs) if client_kwargs is not None else {}
    supplied_headers = effective.get("extra_headers")
    if supplied_headers is not None and not isinstance(supplied_headers, Mapping):
        raise TypeError("client_kwargs['extra_headers'] must be a mapping.")

    headers = dict(supplied_headers or {})
    _remove_untrusted_identity_headers(headers)
    headers.update(_trusted_platform_headers())
    if headers:
        effective["extra_headers"] = headers
    else:
        effective.pop("extra_headers", None)
    return effective or None


def apply_platform_headers(headers: MutableMapping[str, str]) -> None:
    _remove_untrusted_identity_headers(headers)
    headers.update(_trusted_platform_headers())


def _trusted_platform_headers() -> dict[str, str]:
    return {
        name: value
        for name, value in get_request_context().platform_headers().items()
        if name.casefold() == FOUNDRY_CALL_ID_HEADER
    }


def _remove_untrusted_identity_headers(headers: MutableMapping[str, Any]) -> None:
    for name in tuple(headers):
        if name.casefold() in _PLATFORM_IDENTITY_HEADERS:
            del headers[name]
