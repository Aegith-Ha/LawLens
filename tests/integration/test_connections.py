"""원격 Milvus · PostgreSQL 연결 확인 (읽기만 한다). 실행: uv run pytest -m integration

이 PC 에서 Docker 를 켜지 않는다 (CLAUDE.md). 실패하면 .env 의 MILVUS_URI · DATABASE_URL 과
원격 서버 상태를 확인한다.
"""

import pytest
from sqlalchemy import text

from lawlens.core.database import get_engine
from lawlens.core.milvus import get_milvus_client
from lawlens.core.milvus_schema import LAW_COLLECTION

pytestmark = pytest.mark.integration


def test_milvus_has_law_collection() -> None:
    assert get_milvus_client().has_collection(LAW_COLLECTION)


def test_postgres_has_law_versions() -> None:
    with get_engine().connect() as conn:
        assert conn.execute(text("select count(*) from law_version")).scalar_one() > 0
