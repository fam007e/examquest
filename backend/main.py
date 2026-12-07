"""
Main FastAPI server for the Exam Paper Downloader.
Provides API endpoints for fetching boards, levels, subjects, and papers.
Updated for asynchronous operations and aiohttp session management.

Configuration (environment variables):
    EXAMQUEST_HOST          Bind address when run directly (default 127.0.0.1)
    EXAMQUEST_CORS_ORIGINS  Comma-separated allowed origins
                            (default http://localhost:5173,http://127.0.0.1:5173)
    EXAMQUEST_CACHE_FILE    Subject cache location (default subject_cache.json)
    EXAMQUEST_CACHE_TTL     Subject cache lifetime in seconds (default 86400)
"""
import asyncio
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Optional

import aiohttp
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pypdf.errors import PyPdfError
from starlette.background import BackgroundTask

try:
    from backend.scraper_service import ExamScraperService
except ImportError:
    from scraper_service import ExamScraperService

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CACHE_FILE = os.environ.get("EXAMQUEST_CACHE_FILE", "subject_cache.json")
CACHE_TTL_SECONDS = int(os.environ.get("EXAMQUEST_CACHE_TTL", str(24 * 3600)))
DOWNLOAD_RETENTION_SECONDS = 24 * 3600
MAX_MERGE_PAPERS = 50
DEFAULT_CORS_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"

BOARDS = [
    {
        "id": "xtremepapers_caie",
        "name": "Cambridge (CAIE) - Xtremepapers",
        "source": "xtremepapers",
        "board": "CAIE"
    },
    {
        "id": "xtremepapers_edexcel",
        "name": "Edexcel - Xtremepapers",
        "source": "xtremepapers",
        "board": "Edexcel"
    },
    {
        "id": "pastpapers_co_caie",
        "name": "Cambridge (CAIE) - PastPapers.co (Latest)",
        "source": "pastpapers_co",
        "board": "CAIE"
    },
]
LEVELS = {
    "CAIE": ["IGCSE", "O Level", "A Level"],
    "Edexcel": ["International GCSE", "Advanced Level"],
}
_BOARD_BY_ID = {b["id"]: b for b in BOARDS}
_VALID_SOURCES = {(b["source"], b["board"]) for b in BOARDS}

service = ExamScraperService()


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    """Manage the lifecycle of the aiohttp ClientSession and clean stale downloads."""
    removed = await asyncio.to_thread(service.purge_old_downloads, DOWNLOAD_RETENTION_SECONDS)
    if removed:
        logger.info("Removed %d stale files from temp_downloads", removed)
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=20)) as session:
        fastapi_app.state.session = session
        yield

app = FastAPI(title="Exam Paper Downloader API", lifespan=lifespan)

# Only the local frontend may call this API from a browser. A wildcard origin would let any
# website you visit drive this local service. Override with EXAMQUEST_CORS_ORIGINS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in os.environ.get("EXAMQUEST_CORS_ORIGINS", DEFAULT_CORS_ORIGINS).split(",")
        if o.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

_cache_file_lock = threading.Lock()
_scrape_locks: dict = {}


class PaperRef(BaseModel):
    """A paper selected for merging."""
    url: str = Field(max_length=2048)
    name: str = Field(default="paper.pdf", max_length=255)


class MergeRequest(BaseModel):
    """Request body for /merge."""
    papers: list[PaperRef] = Field(min_length=1, max_length=MAX_MERGE_PAPERS)
    output_name: Optional[str] = Field(default=None, max_length=255)


def _read_cache() -> dict:
    """Read the whole cache file. Caller must hold _cache_file_lock."""
    try:
        with open(CACHE_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def cache_get(key: str):
    """Return the cached value for key, or None if missing or older than the TTL."""
    with _cache_file_lock:
        entry = _read_cache().get(key)
    if isinstance(entry, dict) and time.time() - entry.get("ts", 0) < CACHE_TTL_SECONDS:
        return entry.get("data")
    return None


def cache_set(key: str, data) -> None:
    """Store a value in the cache using an atomic write (temp file + rename)."""
    with _cache_file_lock:
        cache = _read_cache()
        cache[key] = {"ts": time.time(), "data": data}
        directory = os.path.dirname(os.path.abspath(CACHE_FILE))
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(cache, f)
            os.replace(tmp_path, CACHE_FILE)
        except OSError as e:
            logger.warning("Could not write subject cache: %s", e)
            if tmp_path:
                with suppress(OSError):
                    os.remove(tmp_path)


def _safe_filename(name: Optional[str], default: str = "paper.pdf") -> str:
    """Reduce a client-supplied name to a harmless .pdf file name."""
    base = os.path.basename((name or "").replace("\\", "/"))
    stem = re.sub(r'[^\w.\- ]', '_', re.sub(r'\.pdf$', '', base, flags=re.IGNORECASE))
    stem = stem.strip(" .")[:100]
    return f"{stem}.pdf" if stem else default


def _remove_quietly(path: str) -> None:
    """Delete a temporary file, ignoring errors."""
    with suppress(OSError):
        os.remove(path)


def _validate_selection(source: str, board: str, level: Optional[str] = None) -> None:
    """Reject source/board/level combinations the service does not offer."""
    if (source, board) not in _VALID_SOURCES:
        raise HTTPException(status_code=400, detail="Unsupported source/board combination")
    if level is not None and level not in LEVELS[board]:
        raise HTTPException(status_code=400, detail="Unsupported level for this board")


@app.get("/boards")
async def get_boards():
    """Return a list of supported examination boards and sources."""
    return BOARDS


@app.get("/levels/{board_id}")
async def get_levels(board_id: str):
    """Return available levels for a specific board."""
    board = _BOARD_BY_ID.get(board_id)
    if board is None:
        raise HTTPException(status_code=404, detail="Unknown board")
    return LEVELS[board["board"]]


@app.get("/subjects")
async def get_subjects(request: Request, source: str, board: str, level: str):
    """Fetch subjects based on source, board, and level."""
    _validate_selection(source, board, level)
    cache_key = f"{source}_{board}_{level}"

    cached = await asyncio.to_thread(cache_get, cache_key)
    if cached is not None:
        return cached

    # One scrape per key at a time: concurrent identical requests wait for the first
    # one and then hit the cache instead of hammering the source site again.
    lock = _scrape_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        cached = await asyncio.to_thread(cache_get, cache_key)
        if cached is not None:
            return cached

        session = request.app.state.session
        if source == 'xtremepapers':
            subjects = await service.get_xtremepapers_subjects(session, board, level)
        else:
            subjects = await service.get_pastpapers_co_subjects(session, level)

        if not subjects:
            raise HTTPException(status_code=404, detail="No subjects found")

        # Transform dict to list for easier frontend consumption
        subject_list = [{"name": name, "url": url} for name, url in subjects.items()]
        await asyncio.to_thread(cache_set, cache_key, subject_list)
        return subject_list


@app.get("/papers")
async def get_papers(request: Request, subject_url: str, board: str, source: str):
    """Fetch PDF links for a specific subject."""
    _validate_selection(source, board)
    if not service.get_safe_url(subject_url):
        raise HTTPException(status_code=400, detail="Untrusted URL")

    session = request.app.state.session
    papers = await service.get_pdfs(session, subject_url, board, source)
    if not papers:
        raise HTTPException(status_code=404, detail="No papers found")

    # Categorize papers
    return [
        {
            "name": filename,
            "url": url,
            "type": service.categorize_pdf(filename, board)
        }
        for filename, url in papers.items()
    ]


@app.get("/download")
async def download_file(request: Request, url: str, filename: str = "paper.pdf"):
    """Download a specific paper."""
    # Strict reconstruction from constant prefix
    safe_url = service.get_safe_url(url)
    if not safe_url:
        raise HTTPException(status_code=400, detail="Untrusted URL")

    session = request.app.state.session
    try:
        # download_paper returns a safe path derived from a hash
        path = await service.download_paper(session, safe_url, filename)
    except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.error("Download failed: %s", e, exc_info=True)
        raise HTTPException(
            status_code=502, detail="Could not download the paper from the source site"
        ) from e

    return FileResponse(path, media_type="application/pdf", filename=_safe_filename(filename))


@app.post("/merge")
async def merge_papers(request: Request, data: MergeRequest):
    """Merge multiple papers into a single PDF."""
    session = request.app.state.session

    trusted = {}  # safe URL -> display name; a dict de-duplicates while keeping order
    for paper in data.papers:
        safe_url = service.get_safe_url(paper.url)
        if safe_url:
            trusted.setdefault(safe_url, paper.name)
    if not trusted:
        raise HTTPException(status_code=400, detail="No valid papers to merge")

    try:
        downloaded_paths = await asyncio.gather(
            *(service.download_paper(session, url, name) for url, name in trusted.items())
        )
    except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.error("Merge download failed: %s", e, exc_info=True)
        raise HTTPException(
            status_code=502, detail="Could not download one or more papers from the source site"
        ) from e

    # Generate an opaque output name
    output_path = service.get_safe_path(f"merged_{uuid.uuid4().hex}.pdf")
    try:
        await asyncio.to_thread(service.merge_pdfs, list(downloaded_paths), output_path)
    except (PyPdfError, OSError, ValueError) as e:
        logger.error("Merge failed: %s", e, exc_info=True)
        _remove_quietly(output_path)
        raise HTTPException(
            status_code=422, detail="One of the downloaded files could not be merged"
        ) from e

    return FileResponse(
        output_path,
        media_type="application/pdf",
        filename=_safe_filename(data.output_name, "merged_papers.pdf"),
        background=BackgroundTask(_remove_quietly, output_path),
    )

if __name__ == "__main__":
    uvicorn.run(app, host=os.environ.get("EXAMQUEST_HOST", "127.0.0.1"), port=8000)
