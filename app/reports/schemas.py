from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from app.reports.models import ReportStatus, ReportTargetType


class ReportCreateRequest(BaseModel):
    target_type: ReportTargetType
    target_id: Optional[int] = None
    reason: str = Field(..., min_length=1, max_length=50)
    detail: str = Field("", max_length=2000)

    map_id: Optional[int] = None
    reported_user_id: Optional[int] = None
    match_text: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def validate_target(self):
        if self.target_type == ReportTargetType.MAP:
            if self.target_id is None:
                raise ValueError("target_id is required for map reports")
        elif self.target_type == ReportTargetType.USER:
            if self.target_id is None:
                raise ValueError("target_id is required for user reports")
        elif self.target_type == ReportTargetType.CHAT:
            if self.map_id is None:
                raise ValueError("map_id is required for chat reports")
        return self


class ReportOut(BaseModel):
    id: int
    reporter_id: int
    target_type: ReportTargetType

    map_id: int | None = None
    reported_user_id: int | None = None

    reason: str
    detail: str
    chat_snapshot: list[dict] | None = None

    status: ReportStatus
    moderator_note: str | None = None
    resolved_by_id: int | None = None
    resolved_at: datetime | None = None

    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ReportCreateResponse(BaseModel):
    id: int
    status: ReportStatus

    model_config = {"from_attributes": True}
