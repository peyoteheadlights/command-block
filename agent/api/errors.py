"""How domain errors become HTTP responses.

Managers raise their own errors (ServerError, BackupError, ...). Routes let
them propagate; the handlers registered here turn each into a JSON error with
the right status code, so route code does not repeat try/except blocks.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import requestid
from ..addons import AddonError
from ..backups.hold import HoldError
from ..backups.manager import BackupError
from ..bringin import BringInError
from ..changes import ChangeError
from ..characters import CharactersError
from ..cleanup import CleanupError
from ..coins import CoinsError
from ..colors import ColorError
from ..config import ConfigError
from ..configfiles import ConfigFileError, FileChanged
from ..consolefriends import ConsoleFriendsError
from ..core import AgentCore, ServerContext, UnknownServer
from ..crossplay import CrossplayError
from ..ddns import DdnsError
from ..discord.links import LinkError
from ..downloads import DownloadError
from ..duplicate import DuplicateError
from ..filebrowse import BrowseError
from ..gamerules import GameRuleError
from ..guides import GuideError
from ..jobs import JobConflict, JobNotFound
from ..leaderboards import BoardError
from ..memory import MemoryLimitError
from ..minecraft.chat import ChatError
from ..minecraft.commands import CommandError
from ..minecraft.playeractions import PlayerActionError
from ..minecraft.process import ServerError
from ..minecraft.properties import FormError, PropertiesError
from ..modpackread import ModpackError
from ..mods.dependencies import DependencyError
from ..mods.manager import ModError
from ..mods.sources import SourceError
from ..modswap import SwapError
from ..playerguide import GuideError as PlayerGuideError
from ..playit import PlayitError
from ..protection import ProtectionError
from ..quests import QuestError
from ..rented import PanelError
from ..roleplay import RoleplayError
from ..roleplay_extras import ExtrasError
from ..safechange import SafeChangeError
from ..scheduler.scheduler import NeedsConfirmation, ScheduleError
from ..seasons import SeasonError
from ..security.auth import AccountError, AuthError
from ..security.paths import PathSafetyError
from ..servertypes import UnknownServerType
from ..servertypes.bedrock import BedrockError
from ..servertypes.install import InstallError
from ..servertypes.versions import VersionError
from ..startrequests import StartRequestError
from ..store import StoreError
from ..tailscale_share import ShareError
from ..tailscale_watch import MoveRefused
from ..transfer import TransferError
from ..waterdog import WaterdogError
from ..whitelist import WhitelistError
from ..worldimport import WorldImportError
from ..worldundo import WorldUndoError
from ..yourpcs import PcError
from .deps import audit

# The default status for each domain error.
ERROR_STATUS: dict[type[Exception], int] = {
    ServerError: 409,  # the server is in the wrong state for this
    CommandError: 400,
    BackupError: 400,
    ModError: 400,
    DependencyError: 400,
    ScheduleError: 400,
    NeedsConfirmation: 409,  # the apps ask "are you sure?" and save again
    PathSafetyError: 400,
    SourceError: 502,  # the add-on site failed, not the request
    UnknownServer: 404,
    JobNotFound: 404,
    JobConflict: 409,  # another change is already running on that server
    SafeChangeError: 400,
    ConfigError: 400,
    UnknownServerType: 400,
    VersionError: 502,  # the official source could not be read, or has no such version
    DownloadError: 502,  # the download failed, not the request
    InstallError: 400,
    CrossplayError: 400,
    PlayerActionError: 400,
    PropertiesError: 400,
    DuplicateError: 400,
    ModpackError: 400,
    ChatError: 400,
    WorldUndoError: 409,  # the server has to be off first
    ChangeError: 409,  # nothing to undo or redo now
    WorldImportError: 400,
    SeasonError: 400,
    CleanupError: 400,
    MemoryLimitError: 400,
    TransferError: 400,
    AddonError: 400,
    BedrockError: 400,
    HoldError: 409,  # the running server didn't get its files ready to copy
    WhitelistError: 400,
    BringInError: 400,
    GuideError: 400,
    ConfigFileError: 400,
    FileChanged: 409,  # the file changed on the PC since it was opened
    ProtectionError: 400,
    StoreError: 400,
    AccountError: 400,
    PcError: 409,
    BrowseError: 400,
    ColorError: 400,
    LinkError: 400,
    StartRequestError: 404,  # nobody is asking for a start any more
    ConsoleFriendsError: 409,
    GameRuleError: 409,
    PlayitError: 409,
    WaterdogError: 409,
    DdnsError: 400,
    MoveRefused: 409,
    ShareError: 400,
    PanelError: 502,  # the host's panel failed, not the request
    QuestError: 400,
    CharactersError: 400,
    CoinsError: 400,
    BoardError: 400,
    ExtrasError: 400,
    PlayerGuideError: 400,
    RoleplayError: 400,
    SwapError: 400,
}
DOMAIN_ERRORS: tuple[type[Exception], ...] = tuple(ERROR_STATUS)


def error_response(
    request: Request, status: int, content: dict, headers: dict[str, str] | None = None
) -> JSONResponse:
    """A JSON error answer carrying this request's ID (agent/requestid.py)."""
    rid = getattr(request.state, "request_id", None) or requestid.current.get()
    if rid:
        content = {**content, "request_id": rid}
        headers = {**(headers or {}), requestid.HEADER: rid}
    return JSONResponse(status_code=status, content=content, headers=headers)


async def _http_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    return error_response(
        request, exc.status_code, {"detail": exc.detail}, getattr(exc, "headers", None)
    )


async def _validation_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return error_response(request, 422, {"detail": jsonable_encoder(exc.errors())})


Handler = Callable[[Request, Exception], Coroutine[Any, Any, JSONResponse]]


def _status_handler(status: int) -> Handler:
    async def handler(request: Request, exc: Exception) -> JSONResponse:
        return error_response(request, status, {"detail": str(exc)})

    return handler


async def _auth_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AuthError)
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return error_response(request, exc.status, {"detail": exc.message}, headers)


async def _form_handler(request: Request, exc: Exception) -> JSONResponse:
    """A form with several refused values: each one's reason, by key."""
    assert isinstance(exc, FormError)
    return error_response(request, 400, {"detail": str(exc), "problems": exc.problems})


def _file_handler(status: int) -> Handler:
    """A settings file that was refused: the line it is about, when known."""

    async def handler(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ConfigFileError)
        return error_response(request, status, {"detail": str(exc), "line": exc.line})

    return handler


def register_error_handlers(app: FastAPI) -> None:
    for exc_type, status in ERROR_STATUS.items():
        app.add_exception_handler(exc_type, _status_handler(status))
    for exc_type in (ConfigFileError, FileChanged):
        app.add_exception_handler(exc_type, _file_handler(ERROR_STATUS[exc_type]))
    app.add_exception_handler(StarletteHTTPException, _http_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(FormError, _form_handler)
    app.add_exception_handler(AuthError, _auth_handler)


@contextmanager
def respond_as(status: int) -> Iterator[None]:
    """Report any domain error raised inside the block with this status,
    for routes where the default does not fit (a lookup that means 404)."""
    try:
        yield
    except JobConflict:
        raise  # always 409: the request was fine, the timing was not
    except DOMAIN_ERRORS as exc:
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@contextmanager
def audit_failure(
    owner: AgentCore | ServerContext,
    request: Request,
    action: str,
    target: str | None = None,
    result: str = "failed",
) -> Iterator[None]:
    """Record a domain error raised inside the block in the audit log, then
    let it propagate to its handler."""
    try:
        yield
    except DOMAIN_ERRORS as exc:
        audit(owner, request, action, target=target, result=result, detail=str(exc))
        raise
