from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.common.ratelimit import rate_limit_user
from app.maps.models import Map
from app.records.redis_services import chat_buffer_service
from app.reports.models import Report, ReportStatus, ReportTargetType
from app.reports.schemas import ReportCreateRequest, ReportOut
from app.user.models import User
from app.user.service.token import get_current_user

router = APIRouter(
    prefix="/api/v1/reports",
    tags=["reports"],
    responses={404: {"description": "Not found"}},
)


def _filter_chat_snapshot(
    messages: list[dict], reported_user_id: int | None, match_text: str | None
) -> list[dict]:
    filtered = messages
    if reported_user_id is not None:
        filtered = [
            msg for msg in filtered if str(msg.get("user_id")) == str(reported_user_id)
        ]
    if match_text:
        term = match_text.lower()
        filtered = [msg for msg in filtered if term in str(msg.get("text", "")).lower()]
    return filtered


async def _validate_duplicate_open_report(
    reporter_id: int,
    payload: ReportCreateRequest,
    map_obj: Map | None,
    reported_user: User | None,
):
    query = Report.filter(
        reporter_id=reporter_id,
        target_type=payload.target_type,
        reason=payload.reason,
        status__in=[ReportStatus.OPEN, ReportStatus.REVIEWING],
    )
    if payload.target_type == ReportTargetType.MAP:
        query = query.filter(map_id=map_obj.id if map_obj else None)
    elif payload.target_type == ReportTargetType.USER:
        query = query.filter(
            reported_user_id=reported_user.id if reported_user else None
        )
    else:
        query = query.filter(
            map_id=payload.map_id,
            reported_user_id=payload.reported_user_id,
        )
    if await query.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate open report exists",
        )


@router.post(
    "/",
    response_model=ReportOut,
    status_code=201,
    dependencies=[
        Depends(rate_limit_user("report_create_minute", 10, 60)),
        Depends(rate_limit_user("report_create_day", 50, 86400)),
    ],
)
async def create_report(
    payload: ReportCreateRequest,
    current_user: User = Depends(get_current_user),
):
    map_obj = None
    reported_user = None
    chat_snapshot = None

    if payload.target_type == ReportTargetType.MAP:
        map_obj = await Map.get_or_none(id=payload.target_id)
        if not map_obj:
            raise HTTPException(status_code=404, detail="Map not found")
    elif payload.target_type == ReportTargetType.USER:
        reported_user = await User.get_or_none(id=payload.target_id)
        if not reported_user:
            raise HTTPException(status_code=404, detail="User not found")
    else:
        map_obj = await Map.get_or_none(id=payload.map_id)
        if not map_obj:
            raise HTTPException(status_code=404, detail="Map not found")
        if payload.reported_user_id is not None:
            reported_user = await User.get_or_none(id=payload.reported_user_id)
            if not reported_user:
                raise HTTPException(status_code=404, detail="Reported user not found")
        recent_messages = await chat_buffer_service.get_messages(payload.map_id)
        filtered = _filter_chat_snapshot(
            recent_messages, payload.reported_user_id, payload.match_text
        )
        # Keep payload bounded even if Redis list limit is increased later.
        chat_snapshot = filtered[-100:]

    await _validate_duplicate_open_report(
        reporter_id=current_user.id,
        payload=payload,
        map_obj=map_obj,
        reported_user=reported_user,
    )

    report = await Report.create(
        reporter=current_user,
        target_type=payload.target_type,
        map=map_obj,
        reported_user=reported_user,
        reason=payload.reason,
        detail=payload.detail,
        chat_snapshot=chat_snapshot if chat_snapshot is not None else None,
    )
    return report


@router.get("/me", response_model=list[ReportOut])
async def get_my_reports(
    limit: int = Query(20, gt=0, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
):
    reports = (
        await Report.filter(reporter_id=current_user.id)
        .order_by("-id")
        .offset(offset)
        .limit(limit)
    )
    return reports
