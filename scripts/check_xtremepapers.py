"""Live smoke test for the xtremepapers scraping. Needs network access.

Run from the repository root:

    python scripts/check_xtremepapers.py

It walks the same paths the app does (levels, subjects, papers), prints what the parser
found and which files could not be classified, and exits non-zero if a step finds
nothing. Use it after a site redesign to see quickly whether the scraper still works.
The Edexcel step crawls every session of one subject, so it takes about a minute.
"""
import asyncio
import os
import sys
from collections import Counter

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.scraper_service import ExamScraperService  # pylint: disable=wrong-import-position

SUBJECT_CHECKS = [
    # (board, level, subject name must contain)
    ("CAIE", "IGCSE", "Physics"),
    ("CAIE", "A Level", "Accounting"),
    ("Edexcel", "Advanced Level", "Accounting"),
    ("Edexcel", "International GCSE", "Physics"),
]


async def check(service, session, board, level, wanted):
    """Run one subject-list plus paper-list check. Returns True when both found data."""
    label = f"{board} / {level}"
    subjects = await service.get_xtremepapers_subjects(session, board, level)
    print(f"\n== {label}: {len(subjects)} subjects")
    if not subjects:
        print("   FAIL: no subjects found")
        return False
    print("   e.g.", ", ".join(list(subjects)[:4]))

    name = next((n for n in subjects if wanted.lower() in n.lower()), None)
    if name is None:
        print(f"   FAIL: no subject containing {wanted!r}")
        return False

    papers = await service.get_pdfs(session, subjects[name], board, "xtremepapers")
    kinds = Counter(service.categorize_pdf(p, board).split("_")[0] for p in papers)
    print(f"   {name}: {len(papers)} PDFs, by type: {dict(kinds)}")
    misc = [p for p in papers if service.categorize_pdf(p, board) == "misc"]
    if misc:
        print("   unclassified examples:", ", ".join(misc[:5]))
    if not papers:
        print("   FAIL: no PDFs found")
        return False
    return True


async def main():
    """Run every check and return a process exit code."""
    service = ExamScraperService()
    async with aiohttp.ClientSession() as session:
        results = [await check(service, session, *c) for c in SUBJECT_CHECKS]
    print("\nALL OK" if all(results) else "\nSOME CHECKS FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
