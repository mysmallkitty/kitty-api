import time
from collections import defaultdict
from typing import Dict

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from jose import JWTError
from tortoise.expressions import F
from tortoise.transactions import in_transaction

from app.common.ratelimit import get_client_ip_ws, limiter
from app.maps.models import Map
from app.play.manager import manager
from app.play.schemas import ErrorResponse, SessionStarted
from app.records.models import Stat
from app.records.redis_services import global_stats_service
from app.user.models import User
from app.user.service.token import decode_token


async def verify_websocket_token(token: str):
    try:
        token_config = decode_token(token, expected_type="access")
        user = await User.get_or_none(id=token_config.id)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid token")
        return user
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token")


async def handle_session_end(session_id: str):
    session = manager.get_session(session_id)
    if not session or (session.deaths == 0 and not session.is_cleared):
        return

    await global_stats_service.record_deaths(session.deaths)

    async with in_transaction():
        if not session.is_cleared:
            stat, _ = await Stat.get_or_create(
                user_id=session.user_id, map_id=session.map_id
            )
            stat.deaths += session.deaths
            await stat.save()

        # session.deaths ?? user, map ? total deaths ??
        await Map.filter(id=session.map_id).update(
            total_deaths=F("total_deaths") + session.deaths
        )

        await User.filter(id=session.user_id).update(
            total_deaths=F("total_deaths") + session.deaths
        )


async def websocket_game_handler(websocket: WebSocket, map_id: int, token: str):
    await websocket.accept()

    client_ip = get_client_ip_ws(websocket)
    ip_ok = await limiter.enforce_ws(
        "ws_connect_ip",
        f"ip:{client_ip}",
        limit=20,
        window_seconds=60,
        websocket=websocket,
    )
    if not ip_ok:
        return
    try:
        # ? í° ê²€ì¦?
        user = await verify_websocket_token(token)
    except HTTPException:
        await websocket.send_json(
            ErrorResponse(message="Authentication failed").model_dump()
        )
        await websocket.close(code=1008)
        return

    user_ok = await limiter.enforce_ws(
        "ws_connect_user",
        f"user:{user.id}",
        limit=10,
        window_seconds=60,
        websocket=websocket,
    )
    if not user_ok:
        return
    # ë§?ì¡´ì¬ ?•ì¸
    map_obj = await Map.get_or_none(id=map_id)
    if not map_obj:
        await websocket.send_json(ErrorResponse(message="Map not found").model_dump())
        await websocket.close(code=1008)
        return
    # ?¸ì…˜ ?ì„±
    session_id = f"{user.id}_{map_id}_{int(time.time() * 1000)}"
    await manager.connect(websocket, session_id, map_id, user.id)

    try:
        # ë§??œì‘?˜ë©´ attemtps ì¦ê? (user, map)
        async with in_transaction():
            stat, _ = await Stat.get_or_create(user_id=user.id, map_id=map_id)
            stat.attempts += 1
            await stat.save()

            await Map.filter(id=map_id).update(total_attempts=F("total_attempts") + 1)
            await User.filter(id=user.id).update(total_attempts=F("total_attempts") + 1)

        # ?œì‘ ?•ì¸ ?„ì†¡
        await websocket.send_json(
            SessionStarted(session_id=session_id, map_id=map_id).model_dump()
        )

        # ë©”ì‹œì§€ ?˜ì‹  ë£¨í”„
        while True:
            data = await websocket.receive_json()
            await manager.dispatch(websocket, session_id, data)

    except WebSocketDisconnect:
        # ?°ê²° ì¢…ë£Œ - ?°ìŠ¤ ì¹´ìš´??DB ?€??
        await handle_session_end(session_id)

    except Exception as e:
        # ?ˆì™¸ ë°œìƒ ?œì—???¸ì…˜ ?€??
        await handle_session_end(session_id)
        raise e

    finally:
        # ?¸ì…˜ ?•ë¦¬
        await manager.disconnect(session_id)






