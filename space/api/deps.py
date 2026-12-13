"""请求上下文依赖：当前用户、组织、站点。

鉴权中间件属其他工单；本单从请求头读取，测试中直接传虚构值。
真实环境请把 get_current_user_id 替换为统一鉴权依赖（见 README 对接点）。
"""
from __future__ import annotations

from fastapi import Header, HTTPException


def _require(value: str | None, name: str) -> str:
    if not value:
        raise HTTPException(status_code=400, detail={"code": f"MISSING_{name}"})
    return value


def get_current_user_id(x_user_id: str | None = Header(default=None)) -> str:
    return _require(x_user_id, "X_USER_ID")


def get_org_id(x_org_id: str | None = Header(default=None)) -> str:
    return _require(x_org_id, "X_ORG_ID")


def get_site_id(x_site_id: str | None = Header(default=None)) -> str:
    return _require(x_site_id, "X_SITE_ID")
