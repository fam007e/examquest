"""Unit tests for the pure logic in ExamScraperService."""
# pylint: disable=missing-function-docstring,protected-access,redefined-outer-name
import asyncio

import pytest
from bs4 import BeautifulSoup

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
    # A Level files are named by unit, e.g. Questionpaper-Unit1(WAC11)-June2025.pdf
    ("Questionpaper-Unit1(WAC11)-June2025.pdf", "qp_1"),
    ("Questionpaper-Unit2(WAC12)-June2025.pdf", "qp_2"),
    ("Markscheme-Unit1(WAC11)-June2025.pdf", "ms_1"),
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


BASE = "https://papers.xtremepape.rs/"
SESSION = BASE + "index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/&order=0"

# Modelled on the redesigned site: breadcrumbs, board tabs, a "Parent folder" row,
# promo badges and an ad link surround the real entries, and folder labels have no brackets.
SESSION_PAGE = """
<nav><a href="/">Home</a><a href="/index.php">Papers</a>
  <a href="index.php?dirpath=./CAIE/&order=0">CAIE</a>
  <a href="index.php?dirpath=./Edexcel/&order=0">Edexcel</a></nav>
<div class="crumbs">
  <a href="index.php?dirpath=./Edexcel/Advanced+Level/&order=0">Advanced Level</a>
  <a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/&order=0">Accounting</a></div>
<a href="https://prepare.xtremepape.rs/">Try Free Prep</a>
<a href="native-ad.php">ad</a>
<table>
 <tr><td><a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/&order=0">Parent folder</a></td></tr>
 <tr><td><a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/Examiner-report/&order=0">Examiner-report</a></td></tr>
 <tr><td><a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/Mark-scheme/&order=0">Mark-scheme</a>
   <a href="https://prepare.xtremepape.rs/papers/1">Learn with XP Prepare!</a></td></tr>
 <tr><td><a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/Question-paper/&order=0">Question-paper</a></td></tr>
</table>
"""

QP_PAGE = """
<a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/&order=0">2025 Jun</a>
<a href="/Edexcel/Advanced%20Level/Accounting/2025%20Jun/Question-paper/Questionpaper-Unit1%28WAC11%29-June2025.pdf">
  Questionpaper-Unit1(WAC11)-June2025.pdf <span>Solutions</span></a>
<a href="/Edexcel/Advanced%20Level/Accounting/2025%20Jun/Question-paper/Questionpaper-Unit2%28WAC12%29-June2025.pdf">x</a>
<a href="/Edexcel/Advanced%20Level/Accounting/2025%20Jun/Mark-scheme/elsewhere.pdf">other folder</a>
<a href="https://evil.example/Edexcel/x.pdf">offsite</a>
"""


def test_listing_ignores_navigation_badges_and_ads(service):
    soup = BeautifulSoup(SESSION_PAGE, "html.parser")
    folders, files = service._parse_xtremepapers_listing(soup, SESSION)
    assert set(folders) == {"Examiner-report", "Mark-scheme", "Question-paper"}
    assert files == {}


def test_listing_files_use_href_name_and_stay_in_folder(service):
    page_url = BASE + (
        "index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/Question-paper/&order=0")
    folders, files = service._parse_xtremepapers_listing(
        BeautifulSoup(QP_PAGE, "html.parser"), page_url)
    assert folders == {}
    # names come from the URL, so badges inside the link never leak into the file name
    assert set(files) == {
        "Questionpaper-Unit1(WAC11)-June2025.pdf",
        "Questionpaper-Unit2(WAC12)-June2025.pdf",
    }
    assert all(u.startswith(BASE) for u in files.values())


def test_listing_still_understands_the_old_markup(service):
    html = (
        '<a class="directory" href="index.php?dirpath=./CAIE/IGCSE/Biology+%280610%29/&order=0">'
        '[Biology (0610)]</a><a class="directory" href="index.php?dirpath=./CAIE/&order=0">[..]</a>'
        '<a class="file" href="CAIE/IGCSE/0610_s23_qp_21.pdf">0610_s23_qp_21.pdf</a>'
    )
    url = BASE + "index.php?dirpath=./CAIE/IGCSE/&order=0"
    folders, _ = service._parse_xtremepapers_listing(BeautifulSoup(html, "html.parser"), url)
    assert list(folders) == ["Biology (0610)"]


@pytest.mark.parametrize("board,level,expected", [
    ("CAIE", "IGCSE", "dirpath=./CAIE/IGCSE/"),
    ("CAIE", "O Level", "dirpath=./CAIE/O+Level/"),
    ("CAIE", "A Level", "dirpath=./CAIE/AS+and+A+Level/"),  # folder is not called "A Level"
    ("Edexcel", "Advanced Level", "dirpath=./Edexcel/Advanced+Level/"),
    ("Edexcel", "International GCSE", "dirpath=./Edexcel/International+GCSE/"),
])
def test_subject_listing_url(service, monkeypatch, board, level, expected):
    seen = []

    async def fake_fetch(_session, url, referer=None):  # pylint: disable=unused-argument
        seen.append(url)
        return ""

    monkeypatch.setattr(service, "_fetch_html", fake_fetch)
    asyncio.run(service.get_xtremepapers_subjects(None, board, level))
    assert expected in seen[0]


def test_edexcel_crawl_fetches_each_page_once_and_skips_examiner_reports(service, monkeypatch):
    subject = BASE + "index.php?dirpath=./Edexcel/Advanced+Level/Accounting/&order=0"
    pages = {
        subject: (
            '<a href="index.php?dirpath=./Edexcel/Advanced+Level/Accounting/2025+Jun/&order=0">'
            "2025 Jun</a>"
        ),
        SESSION: SESSION_PAGE,
    }
    calls = []

    async def fake_fetch(_session, url, referer=None):  # pylint: disable=unused-argument
        calls.append(url)
        if "Question-paper" in url:
            return QP_PAGE
        return pages.get(url, "")

    monkeypatch.setattr(service, "_fetch_html", fake_fetch)
    result = asyncio.run(service._get_edexcel_pdfs(None, subject))

    assert set(result) == {
        "Questionpaper-Unit1(WAC11)-June2025.pdf",
        "Questionpaper-Unit2(WAC12)-June2025.pdf",
    }
    assert len(calls) == len(set(calls))  # nothing fetched twice
    assert not any("Examiner-report" in c for c in calls)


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
