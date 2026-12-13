"""空间单元工位数对接点。

空间单元与楼层接口属其他工单，本单用固定夹具数据提供「单元工位数」。
真实接口就绪后，用环境变量 UNIT_CAPACITY_FACTORY（形如 "pkg.module:create_provider"）替换。
夹具可用环境变量 UNIT_CAPACITY_FIXTURE 覆盖，内容为 JSON：{"<unit_id>": <工位数>}。
"""
from __future__ import annotations

import importlib
import json
import os
from typing import Protocol

# 虚构夹具数据，不对应任何真实场地
DEFAULT_FIXTURE: dict[str, int] = {
    "unit-demo-001": 12,
    "unit-demo-002": 3,
}


class UnitCapacityProvider(Protocol):
    def get_workstation_count(self, unit_id: str) -> int | None: ...


class FixtureUnitCapacityProvider:
    def __init__(self, fixture: dict[str, int] | None = None) -> None:
        self.fixture = dict(DEFAULT_FIXTURE if fixture is None else fixture)

    def get_workstation_count(self, unit_id: str) -> int | None:
        return self.fixture.get(unit_id)


def get_unit_capacity_provider() -> UnitCapacityProvider:
    factory = os.environ.get("UNIT_CAPACITY_FACTORY")
    if factory:
        module_name, _, attr = factory.partition(":")
        module = importlib.import_module(module_name)
        return getattr(module, attr)()
    raw = os.environ.get("UNIT_CAPACITY_FIXTURE")
    if raw:
        return FixtureUnitCapacityProvider({str(k): int(v) for k, v in json.loads(raw).items()})
    return FixtureUnitCapacityProvider()
