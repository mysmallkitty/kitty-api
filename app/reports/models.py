from enum import Enum

from tortoise import fields
from tortoise.models import Model


class ReportTargetType(str, Enum):
    MAP = "map"
    USER = "user"
    CHAT = "chat"


class ReportStatus(str, Enum):
    OPEN = "open"
    REVIEWING = "reviewing"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class Report(Model):
    id = fields.IntField(pk=True)

    reporter = fields.ForeignKeyField(
        "models.User", related_name="reports_made", index=True
    )
    target_type = fields.CharEnumField(ReportTargetType, index=True)

    map = fields.ForeignKeyField("models.Map", related_name="reports", null=True)
    reported_user = fields.ForeignKeyField(
        "models.User", related_name="reports_received", null=True
    )

    reason = fields.CharField(max_length=50, index=True)
    detail = fields.TextField(default="")
    chat_snapshot = fields.JSONField(null=True)

    status = fields.CharEnumField(
        ReportStatus,
        default=ReportStatus.OPEN,
        index=True,
    )
    moderator_note = fields.TextField(null=True)
    resolved_by = fields.ForeignKeyField(
        "models.User", related_name="reports_resolved", null=True
    )
    resolved_at = fields.DatetimeField(null=True)

    created_at = fields.DatetimeField(auto_now_add=True, index=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "report"
        indexes = (
            ("reporter_id", "status"),
            ("target_type", "status"),
        )
