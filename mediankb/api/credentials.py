"""Console-managed API credentials (encrypted at rest in SQLite)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from ..core.providers import PROVIDERS
from ..errors import ServiceError
from ..schemas import CredentialIn, CredentialList, CredentialOut
from ..services import credentials as service
from .deps import get_session

router = APIRouter(tags=["credentials"])


def _credential_out(row) -> CredentialOut:  # type: ignore[no-untyped-def]
    return CredentialOut(
        provider=row.provider,
        api_key_env=row.api_key_env,
        hint=row.hint,
        configured=True,
        create_time=row.create_time,
        update_time=row.update_time,
    )


@router.get("/credentials", response_model=CredentialList)
def list_credentials(session: Session = Depends(get_session)):
    items = [_credential_out(row) for row in service.list_all(session)]
    return {"items": items, "total": len(items)}


@router.put("/credentials/{provider}", response_model=CredentialOut)
def set_credential(
    provider: str,
    payload: CredentialIn,
    request: Request,
    session: Session = Depends(get_session),
):
    info = PROVIDERS.get(provider)
    if info is None:
        raise ServiceError(404, f"未知的模型厂商：{provider}", "provider_not_found")
    if not info.api_key_env:
        raise ServiceError(400, f"厂商 {provider} 不需要 API 密钥", "credential_not_required")
    row = service.upsert(
        session, provider, payload.api_key, info.api_key_env,
        key_path=getattr(request.app.state, "credential_key_path", None),
    )
    return _credential_out(row)


@router.delete("/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential(provider: str, session: Session = Depends(get_session)):
    if not service.remove(session, provider):
        raise ServiceError(404, f"未找到 {provider} 的密钥配置", "credential_not_found")
