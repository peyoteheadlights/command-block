"""Request-scoped dependencies: identity, rate limiting, audit helpers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from ..core import AgentCore, ServerContext
from ..security import permissions as P
from ..security.auth import Principal


def get_core(request: Request) -> AgentCore:
    core = getattr(request.app.state, "core", None)
    if core is None:  # pragma: no cover
        raise HTTPException(status_code=503, detail="The agent is still starting")
    return core


Core = Annotated[AgentCore, Depends(get_core)]


def get_server(request: Request, core: Core) -> ServerContext:
    """The ServerContext a per-server route acts on.

    Under /api/servers/{server_id}/... it is that server, or a 404. The
    unprefixed routes kept from before there were several servers act on
    the first server in config.yaml.
    """
    server_id = request.path_params.get("server_id")
    if server_id is None:
        return core.default
    ctx = core.servers.get(server_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail=f"There is no server with the id '{server_id}'")
    return ctx


Server = Annotated[ServerContext, Depends(get_server)]


def mark_alias(request: Request, response: Response) -> None:
    """Added to the unprefixed per-server routes, which are kept for one
    release as aliases for the first server."""
    core = getattr(request.app.state, "core", None)
    response.headers["Deprecation"] = "true"
    if core is not None:
        response.headers["Link"] = (
            f'</api/servers/{core.config.default_server_id}>; rel="successor-version"'
        )


def client_ip(request: Request) -> str:
    core = getattr(request.app.state, "core", None)
    if core and core.config.network.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


async def require_auth(request: Request, core: Core) -> Principal:
    # An AuthError raised here is turned into a 401/429 by its handler.
    ip = client_ip(request)
    core.auth.api_rate.check(f"api:{ip}")
    principal = core.auth.authenticate(bearer_token(request), source_ip=ip)
    # The same limit again per account, so one helper on many devices (or
    # many addresses) can't use more than an account's share.
    core.auth.api_rate.check(f"user:{principal.user}")
    request.state.principal = principal
    request.state.client_ip = ip
    return principal


SignedIn = Annotated[Principal, Depends(require_auth)]


async def server_access(request: Request, principal: SignedIn, core: Core) -> None:
    """Added to every per-server route: a moderator gets a 403 for servers
    they can't see, and the route's permission is then checked on this
    server (require reads it). The unprefixed aliases act on the
    first server, so that is the server checked for them."""
    server_id = request.path_params.get("server_id") or core.config.default_server_id
    P.check_server(principal, server_id)
    request.state.server_id = server_id


@cache
def require(permission: str) -> Callable[..., Awaitable[Principal]]:
    """A route dependency: sign-in, then the named permission.

    The same function object is returned for the same permission, and it
    carries ``.permission`` so the test can read what each route declared.
    """
    if permission not in P.ALL:
        raise ValueError(f"{permission!r} isn't a permission this app has.")

    async def dependency(request: Request, principal: SignedIn) -> Principal:
        # A per-server route's server, set by server_access, which runs
        # first: the permission is checked on that server.
        P.check(principal, permission, getattr(request.state, "server_id", None))
        return principal

    dependency.permission = permission  # type: ignore[attr-defined]
    dependency.__name__ = f"require_{permission.replace('.', '_')}"
    return dependency


# What a route asks for: ``principal: CanViewServer`` is the signed-in account,
# refused unless it holds that permission.
CanUseAccount = Annotated[Principal, Depends(require(P.ACCOUNT))]
CanViewServer = Annotated[Principal, Depends(require(P.SERVER_VIEW))]
CanReadConsole = Annotated[Principal, Depends(require(P.CONSOLE_READ))]
CanControlServer = Annotated[Principal, Depends(require(P.SERVER_CONTROL))]
CanDiagnoseServer = Annotated[Principal, Depends(require(P.SERVER_DIAGNOSE))]
CanUseMicrosoft = Annotated[Principal, Depends(require(P.MICROSOFT_ACCOUNT))]
CanSendCommands = Annotated[Principal, Depends(require(P.CONSOLE_SEND))]
CanManagePlayers = Annotated[Principal, Depends(require(P.PLAYERS_MANAGE))]
CanSendChat = Annotated[Principal, Depends(require(P.CHAT_SEND))]
CanManageMods = Annotated[Principal, Depends(require(P.MODS_MANAGE))]
CanDeepScan = Annotated[Principal, Depends(require(P.DEEP_SCAN))]
CanCreateBackups = Annotated[Principal, Depends(require(P.BACKUPS_CREATE))]
CanDownloadBackups = Annotated[Principal, Depends(require(P.BACKUPS_DOWNLOAD))]
CanRestoreBackups = Annotated[Principal, Depends(require(P.BACKUPS_RESTORE))]
CanDeleteBackups = Annotated[Principal, Depends(require(P.BACKUPS_DELETE))]
CanManageSchedules = Annotated[Principal, Depends(require(P.SCHEDULES_MANAGE))]
CanViewSettings = Annotated[Principal, Depends(require(P.SETTINGS_VIEW))]
CanChangeGameSettings = Annotated[Principal, Depends(require(P.SETTINGS_GAME))]
CanChangeServerSettings = Annotated[Principal, Depends(require(P.SETTINGS_SERVER))]
CanChangePcSettings = Annotated[Principal, Depends(require(P.PC_SETTINGS))]
CanManageServers = Annotated[Principal, Depends(require(P.SERVERS_MANAGE))]
CanViewSecurity = Annotated[Principal, Depends(require(P.SECURITY_VIEW))]
CanManageSecurity = Annotated[Principal, Depends(require(P.SECURITY_MANAGE))]
CanViewSystem = Annotated[Principal, Depends(require(P.SYSTEM_VIEW))]
CanManageUsers = Annotated[Principal, Depends(require(P.USERS_MANAGE))]
CanBrowseFiles = Annotated[Principal, Depends(require(P.FILES_BROWSE))]
CanReplaceWorld = Annotated[Principal, Depends(require(P.WORLD_REPLACE))]
CanExportData = Annotated[Principal, Depends(require(P.DATA_EXPORT))]
CanMakeHelpFile = Annotated[Principal, Depends(require(P.HELP_BUNDLE))]
CanAnswerSupport = Annotated[Principal, Depends(require(P.SUPPORT_ASK))]
CanManageQuests = Annotated[Principal, Depends(require(P.QUESTS_MANAGE))]
CanManageDiscord = Annotated[Principal, Depends(require(P.DISCORD_MANAGE))]
CanUpdateApp = Annotated[Principal, Depends(require(P.APP_UPDATE))]
CanStartAgent = Annotated[Principal, Depends(require(P.AGENT_START))]


def audit(
    owner: AgentCore | ServerContext,
    request: Request,
    action: str,
    target: str | None = None,
    result: str = "ok",
    detail: str | None = None,
) -> None:
    """Record an action in the audit log. ``owner`` is the AgentCore for
    agent-wide actions, or a ServerContext, whose entries name the server."""
    principal = getattr(request.state, "principal", None)
    # The request has its own entry now; the catch-all in main.py adds none.
    request.state.audited = True
    owner.db.audit(
        action,
        user=principal.user if principal else None,
        target=target,
        result=result,
        detail=detail,
        source_ip=getattr(request.state, "client_ip", None),
    )
