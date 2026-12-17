"""검색 · 대화 · 관리자 화면과 공통 파일."""

import re

import pytest
from fastapi.testclient import TestClient

from lawlens.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    ("path", "other"),
    [("/", "/admin"), ("/", "/chat"), ("/chat", "/"), ("/chat", "/admin"), ("/admin", "/")],
)
def test_pages_link_each_other_and_shared_files_exist(path: str, other: str) -> None:
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert f'href="{other}"' in r.text
    shared = re.findall(r'(?:href|src)="(/static/[^"]+)"', r.text)
    assert len(shared) == 2
    assert all(client.get(s).status_code == 200 for s in shared)


@pytest.mark.parametrize("name", ["none.css", "index.html", "chat.html", "..%2Fweb.py"])
def test_only_shared_files_are_served(name: str) -> None:
    assert client.get(f"/static/{name}").status_code == 404
