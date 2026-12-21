"""Model configuration routes (category-aware, with API URL + encrypted key)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from ..core.providers import MODEL_CATEGORIES, RUNTIME_CATEGORIES
from ..schemas import (
    ModelCategoryList,
    ModelConfigIn,
    ModelConfigList,
    ModelConfigOut,
    ModelConfigUpdate,
)
from ..services import model_configs as service
from .deps import get_session

router = APIRouter(tags=["model-configs"])


def _invalidate(app) -> None:
    cache = getattr(app.state, "runtime_cache", None)
    if cache is not None:
        cache.clear()


def _key_path(request: Request):
    return getattr(request.app.state, "credential_key_path", None)


@router.get("/model-categories", response_model=ModelCategoryList)
def list_categories():
    items = [
        {"key": key, "label": label, "runtime": key in RUNTIME_CATEGORIES}
        for key, label in MODEL_CATEGORIES.items()
    ]
    return {"items": items, "total": len(items)}


@router.get("/model-configs", response_model=ModelConfigList)
def list_model_configs(
    category: str | None = Query(default=None),
    session: Session = Depends(get_session),
):
    rows = service.list_configs(session, category)
    return {"items": [service.to_dict(row) for row in rows], "total": len(rows)}


@router.post("/model-configs", response_model=ModelConfigOut, status_code=status.HTTP_201_CREATED)
def create_model_config(
    payload: ModelConfigIn,
    request: Request,
    session: Session = Depends(get_session),
):
    row = service.create_config(session, payload, key_path=_key_path(request))
    _invalidate(request.app)
    return service.to_dict(row)


@router.get("/model-configs/{config_id}", response_model=ModelConfigOut)
def get_model_config(config_id: str, session: Session = Depends(get_session)):
    return service.to_dict(service.get_config(session, config_id))


@router.patch("/model-configs/{config_id}", response_model=ModelConfigOut)
def update_model_config(
    config_id: str,
    payload: ModelConfigUpdate,
    request: Request,
    session: Session = Depends(get_session),
):
    row = service.get_config(session, config_id)
    row = service.update_config(session, row, payload, key_path=_key_path(request))
    _invalidate(request.app)
    return service.to_dict(row)


@router.delete("/model-configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_model_config(
    config_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    service.delete_config(session, service.get_config(session, config_id))
    _invalidate(request.app)
