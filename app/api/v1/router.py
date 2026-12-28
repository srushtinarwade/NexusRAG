from fastapi import APIRouter

from app.api.v1.collections import router as collections_router
from app.api.v1.ingestion import router as ingestion_router
from app.api.v1.search import router as search_router

router = APIRouter(prefix="/v1")
router.include_router(collections_router)
router.include_router(ingestion_router)
router.include_router(search_router)

