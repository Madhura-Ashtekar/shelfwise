"""Request bodies. Pydantic rejects unknown fields and wrong types before any handler runs."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(Strict):
    # Deliberately loose: the lookup is exact-match, so validation only bounds the input.
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=1, max_length=256)


class SignupRequest(Strict):
    company_name: str = Field(min_length=2, max_length=80)
    full_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=256)


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: str
    tenant_id: UUID
    tenant_name: str


class TransitionRequest(Strict):
    action: Literal["approve", "reject", "send", "cancel", "receive"]
    version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1000)


class LineUpdate(Strict):
    line_id: UUID
    quantity: int = Field(gt=0, le=1_000_000)


class UpdateLinesRequest(Strict):
    version: int = Field(ge=1)
    lines: list[LineUpdate] = Field(min_length=1, max_length=50)


FeedbackReason = Literal[
    "wrong_quantity", "unneeded_order", "missed_product", "missed_context", "unclear_rationale", "false_alarm",
    "too_slow",
]  # fmt: skip


class RunFeedbackRequest(Strict):
    rating: Literal["up", "down"]
    reasons: list[FeedbackReason] = Field(default_factory=list, max_length=7)
    comment: str = Field(default="", max_length=2000)
