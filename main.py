import os
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from tortoise import Tortoise

import settings
from app.admin import admin
from app.admin.app import admin_app
from app.maps.router import router as maps_router
from app.play.router import router as play_router
from app.records.redis_services import ccu_service, ranking_service
from app.records.router import router as records_router
from app.reports.router import router as reports_router
from app.user.router import router as user_router

FIX_RANK_FLAG = "--fix_rank"
FIX_RANK_ON_STARTUP = False
if FIX_RANK_FLAG in sys.argv:
    FIX_RANK_ON_STARTUP = True
    sys.argv = [arg for arg in sys.argv if arg != FIX_RANK_FLAG]

if os.getenv("FIX_RANK_ON_STARTUP", "").lower() in ("1", "true", "yes", "y"):
    FIX_RANK_ON_STARTUP = True

ROUTERS = [
    user_router,
    maps_router,
    records_router,
    reports_router,
    play_router,
]


async def lifespan(app: FastAPI):
    await Tortoise.init(config=settings.TORTOISE_ORM)
    if FIX_RANK_ON_STARTUP:
        await ranking_service.rebuild_leaderboard(recompute_pp=True)
    ccu_service.start_cleanup()
    yield
    await Tortoise.close_connections()


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 라우터 등록
for router in ROUTERS:
    app.include_router(router)

# 어드민 라우터 마운트
app.mount("/admin", admin_app)


# 헬스체크 엔드포인트
@app.get("/health")
async def health_check(request: Request):
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(
        "main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG_MODE
    )
