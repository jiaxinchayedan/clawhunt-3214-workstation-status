"""审计 SDK 对接点。

审计 SDK 属其他工单，本单使用 AuditStub 接口桩。
真实 SDK 就绪后，用环境变量 AUDIT_SDK_FACTORY（形如 "pkg.module:create_client"）
替换 get_audit_client() 的返回实现，签名保持一致即可（见 README 对接点）。
"""
from __future__ import annotations

import importlib
import os
from typing import Any, Protocol

from sqlalchemy.orm import Session


class AuditClient(Protocol):
    def record_audit(
        self,
        *,
        event: str,
        org_id: str,
        site_id: str,
        actor_id: str,
        resource_type: str,
        resource_id: str,
        payload: dict[str, Any],
        session: Session,
    ) -> None: ...


class AuditStub:
    """接口桩：只记录调用，不落库、不外发。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def record_audit(
        self,
        *,
        event: str,
        org_id: str,
        site_id: str,
        actor_id: str,
        resource_type: str,
        resource_id: str,
        payload: dict[str, Any],
        session: Session,
    ) -> None:
        self.calls.append(
            {
                "event": event,
                "org_id": org_id,
                "site_id": site_id,
                "actor_id": actor_id,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "payload": payload,
            }
        )

    @property
    def call_count(self) -> int:
        return len(self.calls)


_stub = AuditStub()


def get_audit_client() -> AuditClient:
    factory = os.environ.get("AUDIT_SDK_FACTORY")
    if not factory:
        return _stub
    module_name, _, attr = factory.partition(":")
    module = importlib.import_module(module_name)
    return getattr(module, attr)()
