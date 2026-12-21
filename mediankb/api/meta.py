"""Meta routes: service capabilities and database counters."""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..config import APP_NAME, VERSION, Settings
from ..core.embeddings import Embedder
from ..core.providers import PROVIDERS, public_provider
from ..schemas import MetaOut, ProviderList
from ..services import knowledge as service
from ..services import model_configs as model_config_service
from .deps import get_embedder, get_session, get_settings

router = APIRouter(tags=["meta"])


def _key_is_set(api_key_env: str | None) -> bool:
    """Report only presence, never the secret itself."""
    return bool(api_key_env and os.environ.get(api_key_env, "").strip())


@router.get("/meta", response_model=MetaOut)
def meta(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(get_embedder),
):
    active_llm = model_config_service.active_config(session, "llm")
    active_embedding = model_config_service.active_config(session, "embedding")
    if active_llm is not None:
        llm_configured = True
        llm_model = active_llm.model_name
        llm_provider = active_llm.provider
    else:
        llm_configured = settings.llm_configured
        llm_model = (settings.resolved_llm or {}).get("model")
        llm_provider = (settings.resolved_llm or {}).get("provider")
    return MetaOut(
        name=APP_NAME,
        version=VERSION,
        api_prefix="/api",
        embedder=embedder.name,
        embedder_kind=active_embedding.provider if active_embedding is not None else settings.embedder_kind,
        embedding_model=embedder.name,
        embed_provider=active_embedding.provider if active_embedding is not None else settings.embed_provider,
        llm_configured=llm_configured,
        llm_model=llm_model,
        llm_provider=llm_provider,
        sample_docs_dir=str(settings.sample_docs_dir),
        max_upload_mb=settings.max_upload_mb,
        stats=service.database_stats(session),
    )


@router.get("/providers", response_model=ProviderList)
def providers(request: Request):
    """List registered model vendors; secrets are never included."""
    store = getattr(request.app.state, "credentials", None)
    def is_set(env: str | None) -> bool:
        return store.is_set(env) if store is not None else _key_is_set(env)
    items = [
        public_provider(info, key_is_set=is_set(info.api_key_env))
        for info in PROVIDERS.values()
    ]
    return {"items": items, "total": len(items)}


@router.get("/health")
def health():
    return {"status": "ok"}
