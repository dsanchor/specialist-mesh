from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def hash_password(password: str, salt: bytes | None = None) -> str:
    password_salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=password_salt,
        n=2**14,
        r=8,
        p=1,
        dklen=64,
    )
    encoded_salt = base64.urlsafe_b64encode(password_salt).decode()
    encoded_hash = base64.urlsafe_b64encode(derived).decode()
    return f"{encoded_salt}${encoded_hash}"


def verify_password(password: str, encoded: str) -> bool:
    salt_text, expected_text = encoded.split("$", 1)
    actual = hash_password(
        password,
        base64.urlsafe_b64decode(salt_text.encode()),
    )
    return hmac.compare_digest(actual, encoded) and bool(expected_text)


class UserRecord(BaseModel):
    user_id: str
    email: str
    display_name: str
    status: Literal["active", "disabled"] = "active"
    created_at: str = Field(default_factory=timestamp)


class CreateUserRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1)
    new_password: str = Field(min_length=12, max_length=256)


class DisableUserRequest(BaseModel):
    reason: str = Field(default="Disabled by administrator", min_length=1, max_length=500)


class UserPermissionsResponse(BaseModel):
    user_id: str
    roles: list[str]
    permissions: list[str]
    retrieved_at: str = Field(default_factory=timestamp)


class UserDetailsResponse(UserRecord):
    roles: list[str]


class ResetPasswordResponse(BaseModel):
    user_id: str
    status: Literal["reset_initiated"]
    delivery: Literal["out_of_band_demo"]
    reset_at: str = Field(default_factory=timestamp)


class IAMStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.users: dict[str, UserRecord] = {}
        self.password_hashes: dict[str, str] = {}
        self.user_roles: dict[str, set[str]] = {}
        self.role_permissions: dict[str, list[str]] = {
            "admin": ["users:create", "users:disable", "roles:assign", "roles:revoke"],
            "billing-admin": ["billing:read", "billing:write", "billing:refund"],
            "support": ["tickets:read", "tickets:write"],
            "reader": ["knowledge:read"],
        }
        self._seed()

    def _seed(self) -> None:
        samples = [
            (
                UserRecord(
                    user_id="user_jdoe",
                    email="john.doe@acme.com",
                    display_name="John Doe",
                ),
                "Acm3S3cur3-Demo!",
            ),
            (
                UserRecord(
                    user_id="user_asmith",
                    email="alice.smith@acme.com",
                    display_name="Alice Smith",
                ),
                "Al1c3Pass-Demo!",
            ),
            (
                UserRecord(
                    user_id="user_bwayne",
                    email="bruce@wayne-ent.com",
                    display_name="Bruce Wayne",
                ),
                "B4tC4v3-Demo!",
            ),
            (
                UserRecord(
                    user_id="user_ckent",
                    email="clark.kent@globex.com",
                    display_name="Clark Kent",
                ),
                "Krypt0n1te-Demo!",
            ),
            (
                UserRecord(
                    user_id="user_dprince",
                    email="diana.prince@globex.com",
                    display_name="Diana Prince",
                    status="disabled",
                ),
                "Th3m1sc1ra-Demo!",
            ),
        ]
        for user, password in samples:
            self.users[user.user_id] = user
            self.password_hashes[user.user_id] = hash_password(password)

        self.user_roles.update(
            {
                "user_jdoe": {"admin", "billing-admin"},
                "user_asmith": {"support", "reader"},
                "user_bwayne": {"admin"},
                "user_ckent": {"reader", "support"},
                "user_dprince": {"reader"},
            }
        )


STORE = IAMStore()
TOOL_API_KEY_HEADER = APIKeyHeader(name="X-Tool-Key", auto_error=False)
mcp_server = MCPServer(
    "iam-tools",
    description="Synthetic read and approved-write IAM operations.",
)
mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    host="0.0.0.0",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_http_app.router.lifespan_context(mcp_http_app):
        yield


async def require_tool_api_key(
    api_key: Annotated[str | None, Depends(TOOL_API_KEY_HEADER)],
) -> None:
    expected = os.environ.get("TOOL_API_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TOOL_API_KEY is not configured.",
        )
    if not api_key or not hmac.compare_digest(api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Tool-Key.",
        )


app = FastAPI(
    title="IAM Tools REST Service",
    version="2.0.0",
    description="Synthetic IAM operations exposed to Foundry through an OpenAPI toolbox.",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
protected = APIRouter(dependencies=[Depends(require_tool_api_key)])


@app.get("/health", tags=["Health"], operation_id="healthCheck")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "iam-tools"}


@protected.get(
    "/users/{user_id}",
    response_model=UserDetailsResponse,
    tags=["Users"],
    operation_id="getUser",
)
async def get_user(user_id: str) -> UserDetailsResponse:
    with STORE.lock:
        user = _require_user(user_id)
        return UserDetailsResponse(
            **user.model_dump(),
            roles=sorted(STORE.user_roles.get(user_id, set())),
        )


@protected.get(
    "/users/{user_id}/permissions",
    response_model=UserPermissionsResponse,
    tags=["Permissions"],
    operation_id="getUserPermissions",
)
async def get_user_permissions(user_id: str) -> UserPermissionsResponse:
    with STORE.lock:
        _require_user(user_id)
        roles = STORE.user_roles.get(user_id, set())
        permissions = sorted(
            {permission for role in roles for permission in STORE.role_permissions.get(role, [])}
        )
        return UserPermissionsResponse(
            user_id=user_id,
            roles=sorted(roles),
            permissions=permissions,
        )


@protected.post(
    "/users",
    response_model=UserDetailsResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Users"],
    operation_id="createUser",
)
async def create_user(request: CreateUserRequest) -> UserDetailsResponse:
    with STORE.lock:
        if request.user_id in STORE.users:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"User {request.user_id} already exists.",
            )
        user = UserRecord(**request.model_dump())
        STORE.users[user.user_id] = user
        STORE.user_roles[user.user_id] = {"reader"}
        return UserDetailsResponse(**user.model_dump(), roles=["reader"])


@protected.post(
    "/users/{user_id}/reset-password",
    response_model=ResetPasswordResponse,
    tags=["Passwords"],
    operation_id="resetPassword",
)
async def reset_password(user_id: str) -> ResetPasswordResponse:
    with STORE.lock:
        _require_user(user_id)
        STORE.password_hashes[user_id] = hash_password(secrets.token_urlsafe(24))
        return ResetPasswordResponse(
            user_id=user_id,
            status="reset_initiated",
            delivery="out_of_band_demo",
        )


@protected.post(
    "/users/{user_id}/change-password",
    tags=["Passwords"],
    operation_id="changePassword",
)
async def change_password(
    user_id: str,
    request: ChangePasswordRequest,
) -> dict[str, str]:
    with STORE.lock:
        _require_user(user_id)
        encoded = STORE.password_hashes.get(user_id)
        if not encoded or not verify_password(request.old_password, encoded):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The current password does not match.",
            )
        if request.old_password == request.new_password:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The new password must differ from the current password.",
            )
        STORE.password_hashes[user_id] = hash_password(request.new_password)
        return {
            "user_id": user_id,
            "changed_at": timestamp(),
            "status": "password_updated",
        }


@protected.post(
    "/users/{user_id}/disable",
    tags=["Users"],
    operation_id="disableUser",
)
async def disable_user(
    user_id: str,
    request: DisableUserRequest,
) -> dict[str, str]:
    with STORE.lock:
        user = _require_user(user_id)
        user.status = "disabled"
        return {
            "user_id": user_id,
            "status": user.status,
            "reason": request.reason,
            "updated_at": timestamp(),
        }


@protected.post(
    "/users/{user_id}/enable",
    tags=["Users"],
    operation_id="enableUser",
)
async def enable_user(user_id: str) -> dict[str, str]:
    with STORE.lock:
        user = _require_user(user_id)
        user.status = "active"
        return {
            "user_id": user_id,
            "status": user.status,
            "updated_at": timestamp(),
        }


@protected.post(
    "/users/{user_id}/roles/{role}",
    tags=["Roles"],
    operation_id="assignRole",
)
async def assign_role(user_id: str, role: str) -> dict[str, str | list[str]]:
    with STORE.lock:
        _require_user(user_id)
        _require_role(role)
        roles = STORE.user_roles.setdefault(user_id, set())
        roles.add(role)
        return {
            "user_id": user_id,
            "roles": sorted(roles),
            "updated_at": timestamp(),
        }


@protected.delete(
    "/users/{user_id}/roles/{role}",
    tags=["Roles"],
    operation_id="revokeRole",
)
async def revoke_role(user_id: str, role: str) -> dict[str, str | list[str]]:
    with STORE.lock:
        _require_user(user_id)
        _require_role(role)
        roles = STORE.user_roles.setdefault(user_id, set())
        roles.discard(role)
        return {
            "user_id": user_id,
            "roles": sorted(roles),
            "updated_at": timestamp(),
        }


@mcp_server.tool(
    name="getUser",
    description="Get a synthetic user profile.",
)
async def get_user_tool(user_id: str) -> dict[str, object]:
    return (await get_user(user_id)).model_dump(mode="json")


@mcp_server.tool(
    name="getUserPermissions",
    description="Read a synthetic user's effective roles and permissions.",
)
async def get_user_permissions_tool(user_id: str) -> dict[str, object]:
    return (await get_user_permissions(user_id)).model_dump(mode="json")


@mcp_server.tool(
    name="createUser",
    description="Create a synthetic user. This sensitive write requires approval.",
)
async def create_user_tool(
    user_id: str,
    email: str,
    display_name: str,
) -> dict[str, object]:
    return (
        await create_user(
            CreateUserRequest(
                user_id=user_id,
                email=email,
                display_name=display_name,
            )
        )
    ).model_dump(mode="json")


@mcp_server.tool(
    name="resetPassword",
    description="Start an out-of-band synthetic password reset after approval.",
)
async def reset_password_tool(user_id: str) -> dict[str, object]:
    return (await reset_password(user_id)).model_dump(mode="json")


@mcp_server.tool(
    name="disableUser",
    description="Disable a synthetic user. This sensitive write requires approval.",
)
async def disable_user_tool(
    user_id: str,
    reason: str = "Disabled by administrator",
) -> dict[str, str]:
    return await disable_user(
        user_id,
        DisableUserRequest(reason=reason),
    )


@mcp_server.tool(
    name="enableUser",
    description="Enable a synthetic user. This sensitive write requires approval.",
)
async def enable_user_tool(user_id: str) -> dict[str, str]:
    return await enable_user(user_id)


@mcp_server.tool(
    name="assignRole",
    description="Assign a synthetic role. This sensitive write requires approval.",
)
async def assign_role_tool(user_id: str, role: str) -> dict[str, object]:
    return dict(await assign_role(user_id, role))


@mcp_server.tool(
    name="revokeRole",
    description="Revoke a synthetic role. This sensitive write requires approval.",
)
async def revoke_role_tool(user_id: str, role: str) -> dict[str, object]:
    return dict(await revoke_role(user_id, role))


app.include_router(protected)


@app.middleware("http")
async def add_correlation_id(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID") or uuid4().hex
    if request.url.path == "/mcp":
        expected = os.environ.get("TOOL_API_KEY", "")
        provided = request.headers.get("X-Tool-Key")
        if not expected:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": "TOOL_API_KEY is not configured."},
                headers={"X-Correlation-ID": correlation_id},
            )
        if not provided or not hmac.compare_digest(provided, expected):
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Invalid or missing X-Tool-Key."},
                headers={"X-Correlation-ID": correlation_id},
            )
    response: Response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    return response


app.mount("/", mcp_http_app)


def _require_user(user_id: str) -> UserRecord:
    user = STORE.users.get(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=f"User {user_id} not found.")
    return user


def _require_role(role: str) -> None:
    if role not in STORE.role_permissions:
        allowed = ", ".join(sorted(STORE.role_permissions))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Role {role!r} is not recognized. Allowed roles: {allowed}.",
        )


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8090")),
    )
