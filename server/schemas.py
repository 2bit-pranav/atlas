"""Request bodies of the API, as Pydantic models."""


from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class CreateChat(BaseModel):
    title: str = ""


class RenameChat(BaseModel):
    title: str


class SendMessage(BaseModel):
    text: str = ""
    files: list[dict[str, Any]] = Field(default_factory=list)
    #: Quoted passages {"file", "path", "quote"}: the former preview panel made them; older turns keep them.
    refs: list[dict[str, Any]] = Field(default_factory=list)
    thinking: bool | None = None


class RetryTurn(BaseModel):
    thinking: bool | None = None


class EditTurn(BaseModel):
    text: str
    files: list[dict[str, Any]] | None = None
    refs: list[dict[str, Any]] | None = None
    thinking: bool | None = None


class SelectTurn(BaseModel):
    delta: int = 0


class Answer(BaseModel):
    allow: bool
    scope: Literal["once", "chat"] = "once"


__all__ = ["Answer", "CreateChat", "EditTurn", "RenameChat", "RetryTurn", "SelectTurn", "SendMessage"]
