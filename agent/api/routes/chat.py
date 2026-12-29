"""In-game chat: what the console printed, and messages sent as "Server"."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...minecraft.chat import say
from ..deps import CanReadConsole, CanSendChat, Server, audit
from ..models import Open

router = APIRouter()


class ChatRequest(BaseModel):
    message: str = Field(max_length=220)


class ChatMessage(Open):
    seq: int = Field(description="Counts up per message; separate from the console's")
    ts: float
    kind: str = Field(description="player, server or action")
    name: str | None = Field(None, description="Who said it; null for the server")
    text: str


class ChatLog(Open):
    messages: list[ChatMessage]
    running: bool = Field(description="Whether a message can be sent now")
    kept: int = Field(description="How many messages the agent holds")


class ChatSent(Open):
    result: str = Field(description="SENT: it appears in the chat once the server prints it")
    detail: str
    message: str = Field(description="The text that was sent, trimmed")


@router.get("/chat", response_model=ChatLog)
async def chat_log(principal: CanReadConsole, ctx: Server, lines: int = 100) -> dict[str, Any]:
    """The recent chat this server's console printed. Live messages arrive
    on the websocket as "chat" events."""
    return {
        "messages": [m.to_dict() for m in ctx.chat.tail(max(1, min(lines, 400)))],
        "running": ctx.server.running and ctx.server.state.value == "ONLINE",
        "kept": len(ctx.chat),
    }


@router.post("/chat", response_model=ChatSent)
async def send_chat(
    payload: ChatRequest, request: Request, principal: CanSendChat, ctx: Server
) -> dict[str, Any]:
    """Say something to everyone in the game, as "Server"."""
    message = await say(ctx.server, payload.message)
    audit(ctx, request, "chat_send", detail=message[:200])
    return {
        "result": "SENT",
        "detail": "The message went to the server console. It appears in the chat once "
        "the server prints it.",
        "message": message,
    }
