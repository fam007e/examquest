"""API tests. The scraper is stubbed, so no network access is needed."""
# pylint: disable=missing-function-docstring,redefined-outer-name,protected-access
import os

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from backend import main

TRUSTED = "https://pastpapers.co/caie/igcse/Physics/5054_s23_qp_21.pdf"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "CACHE_FILE", str(tmp_path / "cache.json"))
    main._scrape_locks.clear()
    with TestClient(main.app) as test_client:
        yield test_client


def _make_pdf(path, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=100)
    with open(path, "wb") as f:
        writer.write(f)


def test_boards_and_levels(client):
    boards = client.get("/boards").json()
    assert {b["id"] for b in boards} == {
        "xtremepapers_caie", "xtremepapers_edexcel", "pastpapers_co_caie"
    }
    assert client.get("/levels/xtremepapers_caie").json() == ["IGCSE", "O Level", "A Level"]
    assert client.get("/levels/xtremepapers_edexcel").json() == [
        "International GCSE", "Advanced Level"
    ]
    assert client.get("/levels/nope").status_code == 404


def test_cors_rejects_foreign_origin(client):
    ok = client.get("/boards", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/boards", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


@pytest.mark.parametrize("params", [
    {"source": "bogus", "board": "CAIE", "level": "IGCSE"},
    {"source": "xtremepapers", "board": "../x", "level": "IGCSE"},
    {"source": "xtremepapers", "board": "CAIE", "level": "Not A Level"},
    {"source": "pastpapers_co", "board": "Edexcel", "level": "IGCSE"},
])
def test_subjects_rejects_invalid_selection(client, params):
    assert client.get("/subjects", params=params).status_code == 400


def test_subjects_scrapes_once_then_uses_cache(client, monkeypatch):
    calls = []

    async def fake_subjects(_session, _board, _level):
        calls.append(1)
        return {"Physics (5054)": "https://papers.xtremepape.rs/x/"}

    monkeypatch.setattr(main.service, "get_xtremepapers_subjects", fake_subjects)
    params = {"source": "xtremepapers", "board": "CAIE", "level": "IGCSE"}
    first = client.get("/subjects", params=params)
    second = client.get("/subjects", params=params)
    assert first.status_code == 200
    assert first.json() == second.json() == [
        {"name": "Physics (5054)", "url": "https://papers.xtremepape.rs/x/"}
    ]
    assert len(calls) == 1


def test_subjects_cache_expires(client, monkeypatch):
    calls = []

    async def fake_subjects(_session, _board, _level):
        calls.append(1)
        return {"Physics": "https://papers.xtremepape.rs/x/"}

    monkeypatch.setattr(main.service, "get_xtremepapers_subjects", fake_subjects)
    monkeypatch.setattr(main, "CACHE_TTL_SECONDS", -1)
    params = {"source": "xtremepapers", "board": "CAIE", "level": "IGCSE"}
    client.get("/subjects", params=params)
    client.get("/subjects", params=params)
    assert len(calls) == 2


def test_subjects_404_when_nothing_found(client, monkeypatch):
    async def fake_subjects(_session, _board, _level):
        return {}

    monkeypatch.setattr(main.service, "get_xtremepapers_subjects", fake_subjects)
    response = client.get(
        "/subjects", params={"source": "xtremepapers", "board": "CAIE", "level": "IGCSE"}
    )
    assert response.status_code == 404


def test_corrupt_cache_file_is_ignored(client, monkeypatch, tmp_path):
    (tmp_path / "cache.json").write_text("{not json", encoding="utf-8")

    async def fake_subjects(_session, _board, _level):
        return {"Physics": "https://papers.xtremepape.rs/x/"}

    monkeypatch.setattr(main.service, "get_xtremepapers_subjects", fake_subjects)
    response = client.get(
        "/subjects", params={"source": "xtremepapers", "board": "CAIE", "level": "IGCSE"}
    )
    assert response.status_code == 200


def test_papers_rejects_untrusted_subject_url(client):
    response = client.get(
        "/papers",
        params={"subject_url": "https://evil.example/x", "board": "CAIE", "source": "xtremepapers"},
    )
    assert response.status_code == 400


def test_papers_are_categorized(client, monkeypatch):
    async def fake_pdfs(_session, _url, _board, _source):
        return {"5054_s23_qp_21.pdf": TRUSTED, "5054_s23_ms_21.pdf": TRUSTED + "2"}

    monkeypatch.setattr(main.service, "get_pdfs", fake_pdfs)
    response = client.get(
        "/papers",
        params={
            "subject_url": "https://pastpapers.co/caie/igcse/Physics",
            "board": "CAIE",
            "source": "pastpapers_co",
        },
    )
    assert [p["type"] for p in response.json()] == ["qp_2", "ms_2"]


def test_download_rejects_untrusted_url(client):
    response = client.get(
        "/download", params={"url": "https://evil.example/a.pdf", "filename": "a"}
    )
    assert response.status_code == 400


def test_download_upstream_failure_is_502(client, monkeypatch):
    async def fail(_session, _url, _filename):
        raise RuntimeError("boom")

    monkeypatch.setattr(main.service, "download_paper", fail)
    response = client.get("/download", params={"url": TRUSTED, "filename": "a.pdf"})
    assert response.status_code == 502


def test_download_sanitizes_filename(client, monkeypatch):
    async def fake_download(_session, _url, _filename):
        path = main.service.get_safe_path("fake.pdf")
        _make_pdf(path)
        return path

    monkeypatch.setattr(main.service, "download_paper", fake_download)
    response = client.get("/download", params={"url": TRUSTED, "filename": "../../etc/pass wd\"x"})
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert "/" not in disposition and ".." not in disposition
    assert response.headers["content-type"] == "application/pdf"


def test_merge_empty_list_is_rejected(client):
    assert client.post("/merge", json={"papers": []}).status_code == 422


def test_merge_too_many_papers_is_rejected(client):
    papers = [
        {"url": TRUSTED + str(i), "name": f"{i}.pdf"}
        for i in range(main.MAX_MERGE_PAPERS + 1)
    ]
    assert client.post("/merge", json={"papers": papers}).status_code == 422


def test_merge_untrusted_only_is_400_not_500(client):
    response = client.post(
        "/merge", json={"papers": [{"url": "https://evil.example/a.pdf", "name": "a.pdf"}]}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "No valid papers to merge"


def test_merge_download_failure_is_502(client, monkeypatch):
    async def fail(_session, _url, _filename):
        raise RuntimeError("boom")

    monkeypatch.setattr(main.service, "download_paper", fail)
    response = client.post("/merge", json={"papers": [{"url": TRUSTED, "name": "a.pdf"}]})
    assert response.status_code == 502


def test_merge_success_dedupes_and_cleans_up(client, monkeypatch):
    seen = []

    async def fake_download(_session, url, _filename):
        seen.append(url)
        path = main.service.get_safe_path(f"in{len(seen)}.pdf")
        _make_pdf(path, pages=2)
        return path

    monkeypatch.setattr(main.service, "download_paper", fake_download)
    papers = [
        {"url": TRUSTED, "name": "a.pdf"},
        {"url": TRUSTED, "name": "dup.pdf"},
        {"url": TRUSTED + "2", "name": "b.pdf"},
        {"url": "https://evil.example/c.pdf", "name": "c.pdf"},
    ]
    response = client.post("/merge", json={"papers": papers, "output_name": "My Merge"})

    assert response.status_code == 200
    assert len(seen) == 2  # duplicate and untrusted entries were dropped
    assert "My%20Merge.pdf" in response.headers["content-disposition"]
    out = main.service.get_safe_path("check.pdf")
    with open(out, "wb") as f:
        f.write(response.content)
    assert len(PdfReader(out).pages) == 4
    # the generated merged_*.pdf is removed once the response has been sent
    downloads_dir = os.path.dirname(main.service.get_safe_path("x.pdf"))
    leftovers = [n for n in os.listdir(downloads_dir) if n.startswith("merged_")]
    assert not leftovers


def test_safe_filename():
    assert main._safe_filename("../../a b.PDF") == "a b.pdf"
    assert main._safe_filename("") == "paper.pdf"
    assert main._safe_filename(None, "m.pdf") == "m.pdf"
    assert main._safe_filename("???") == "___.pdf"
    assert len(main._safe_filename("x" * 500)) <= 104
