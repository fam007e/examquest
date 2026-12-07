"""Unit tests for the pure logic in ExamScraperService."""
# pylint: disable=missing-function-docstring,protected-access,redefined-outer-name
import asyncio

import pytest

from backend.scraper_service import ExamScraperService


@pytest.fixture
def service():
    return ExamScraperService()


@pytest.mark.parametrize("filename,expected", [
    ("5054_s23_qp_21.pdf", "qp_2"),
    ("5054_w22_ms_42.pdf", "ms_4"),
    ("5054_s23_in_52.pdf", "misc"),
    ("5054_s23_er.pdf", "misc"),
    ("9701_m21_qp_12.pdf", "qp_1"),
    ("Some_Mark_Scheme.pdf", "ms"),
])
def test_categorize_caie(service, filename, expected):
    assert service.categorize_pdf(filename, "CAIE") == expected


@pytest.mark.parametrize("filename,expected", [
    ("Paper 1 Question Paper.pdf", "qp_1"),
    ("Paper 2R.pdf", "qp_2"),
    ("Paper 1 Mark Scheme.pdf", "ms_1"),
    ("Paper 2R Mark Scheme.pdf", "ms_2"),
    ("Mark Scheme.pdf", "ms"),
    ("June 2019 MS.pdf", "ms"),
    ("Question Paper.pdf", "qp"),
    # "ms" used to match inside ordinary words
    ("June 2019 Items Booklet.pdf", "misc"),
    ("Terms and Forms.pdf", "misc"),
    ("Paper 1 Examiners Report.pdf", "misc"),
    # Real xtremepapers names (seen on the 2024 Jun Physics Mark-scheme page)
    ("4ph1-1p-rms-20240822.pdf", "ms_1"),
    ("4ph1-1pr-rms-20240822.pdf", "ms_1"),
    ("4ph1-2p-rms-20240822.pdf", "ms_2"),
    ("4ph1-2pr-rms-20240822.pdf", "ms_2"),
    ("4ph1-1p-que-20240515.pdf", "qp_1"),
    ("4ph1-2pr-que-20240515.pdf", "qp_2"),
    ("4ph1-1p-pef-20240822.pdf", "misc"),
])
def test_categorize_edexcel(service, filename, expected):
    assert service.categorize_pdf(filename, "Edexcel") == expected


def test_unknown_board_is_misc(service):
    assert service.categorize_pdf("anything.pdf", "Other") == "misc"


@pytest.mark.parametrize("url,expected", [
    ("https://pastpapers.co/caie/igcse/Physics?x=1",
     "https://pastpapers.co/caie/igcse/Physics?x=1"),
    ("http://papers.xtremepape.rs/a/b.pdf", "https://papers.xtremepape.rs/a/b.pdf"),
    ("https://evil.example/a.pdf", ""),
    ("https://pastpapers.co.evil.example/a.pdf", ""),
    ("https://pastpapers.co@evil.example/a.pdf", ""),
    ("https://evil.example/https://pastpapers.co/a.pdf", ""),
    ("//evil.example/a.pdf", ""),
    ("file:///etc/passwd", ""),
    ("", ""),
])
def test_get_safe_url(service, url, expected):
    assert service.get_safe_url(url) == expected


def test_get_safe_path_stays_inside_temp_dir(service, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = service.get_safe_path("../../etc/passwd")
    assert path.startswith(str(tmp_path / "temp_downloads"))
    assert path.endswith("passwd")


def test_extract_nextjs_data(service):
    html = (
        '<script>self.__next_f.push([1,"{\\"entries\\":[{\\"name\\":\\"Physics\\",'
        '\\"isDir\\":true,\\"relPath\\":\\"igcse/Physics\\"}]}"])</script>'
    )
    assert service._extract_nextjs_data(html) == [
        {"name": "Physics", "isDir": True, "relPath": "igcse/Physics"}
    ]


def test_extract_nextjs_data_without_entries(service):
    assert service._extract_nextjs_data("<html></html>") == []


def test_edexcel_year_page_is_fetched_once(service, monkeypatch):
    year = "https://papers.xtremepape.rs/index.php?dirpath=./Edexcel/IGCSE/Physics/2019/"
    qp = "https://papers.xtremepape.rs/index.php?dirpath=./Edexcel/IGCSE/Physics/2019/qp/"
    pages = {
        year: (
            '<a class="directory" href="index.php?dirpath=./Edexcel/IGCSE/Physics/2019/qp/">'
            '[Question-paper]</a><a class="file" href="x/Paper 1.pdf">Paper 1.pdf</a>'
        ),
        qp: '<a class="file" href="x/Paper 2.pdf">Paper 2.pdf</a>',
    }
    calls = []

    async def fake_fetch(_session, url, referer=None):  # pylint: disable=unused-argument
        calls.append(url)
        return pages.get(url, "")

    monkeypatch.setattr(service, "_fetch_html", fake_fetch)
    result = asyncio.run(service._get_edexcel_year_details(None, year))

    assert set(result) == {"Paper 1.pdf", "Paper 2.pdf"}
    assert calls.count(year) == 1
    assert calls.count(qp) == 1


def test_pastpapers_co_skips_entries_missing_fields(service, monkeypatch):
    entries = [
        {"name": None, "relPath": "a", "isDir": False},
        {"name": "ok.pdf", "relPath": None, "isDir": False},
        {"name": "good.pdf", "relPath": "igcse/good.pdf", "isDir": False},
    ]

    async def fake_fetch(_session, _url, referer=None):  # pylint: disable=unused-argument
        return "<html></html>"

    monkeypatch.setattr(service, "_fetch_html", fake_fetch)
    monkeypatch.setattr(service, "_extract_nextjs_data", lambda _html: entries)
    result = asyncio.run(service._get_pastpapers_co_pdfs(None, "https://pastpapers.co/caie/x"))
    assert result == {"good.pdf": "https://pastpapers.co/caie/igcse/good.pdf"}


def test_purge_old_downloads(service, tmp_path, monkeypatch):
    import os  # pylint: disable=import-outside-toplevel
    monkeypatch.chdir(tmp_path)
    old = service.get_safe_path("old.pdf")
    new = service.get_safe_path("new.pdf")
    for p in (old, new):
        with open(p, "wb") as f:
            f.write(b"%PDF-1.4")
    os.utime(old, (1, 1))
    assert service.purge_old_downloads(3600) == 1
    assert not os.path.exists(old)
    assert os.path.exists(new)
