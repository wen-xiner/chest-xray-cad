"""v1 路由聚合。"""

from fastapi import APIRouter

from app.api.v1 import admin, analyses, auth, images, model_versions, reports, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(images.router)
api_router.include_router(analyses.router)
api_router.include_router(reports.router)
api_router.include_router(users.router)
api_router.include_router(admin.router)
api_router.include_router(model_versions.router)
