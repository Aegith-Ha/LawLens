"""Milvus 연결."""

from pymilvus import MilvusClient

from lawlens.core.config import Settings, get_settings


def get_milvus_client(settings: Settings | None = None) -> MilvusClient:
    s = settings or get_settings()
    return MilvusClient(uri=s.milvus_uri, token=s.milvus_token, db_name=s.milvus_db_name)
