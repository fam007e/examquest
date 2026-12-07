"""
Service for scraping exam papers from xtremepapers, papacambridge, and pastpapers.co.
Updated to use asynchronous requests with politeness techniques.
"""
import os
import json
import re
import asyncio
import random
import hashlib
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Dict, List
import posixpath
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import aiohttp
from bs4 import BeautifulSoup
from pypdf import PdfWriter

logger = logging.getLogger(__name__)

class ExamScraperService:
    """Service to handle scraping operations for different exam boards and sources."""

    BASE_URL = 'https://papers.xtremepape.rs/'

    MAX_REDIRECTS = 5
    MAX_PDF_BYTES = 100 * 1024 * 1024  # refuse anything larger than 100 MB
    MAX_CRAWL_DEPTH = 6  # recursion limit for pastpapers.co folder crawling
    REDIRECT_STATUSES = (301, 302, 303, 307, 308)

    USER_AGENTS = [
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
        'Mozilla/5.0 (X11; Linux x86_64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0'
    ]

    def __init__(self):
        # Limit concurrency to 5 requests at a time
        self.semaphore = asyncio.Semaphore(5)
        self._rand = random.SystemRandom()

    def _get_headers(self, url: str, referer: str = None) -> Dict[str, str]:
        """Return realistic headers to avoid bot detection."""
        parsed_url = urlparse(url)
        host = parsed_url.netloc

        if not referer:
            referer = 'https://www.google.com/'

        parsed_ref = urlparse(referer)

        # Determine Sec-Fetch-Site (same-origin, same-site, cross-site, none)
        host_parts = host.split('.')
        ref_parts = parsed_ref.netloc.split('.')

        base_domain = '.'.join(host_parts[-2:]) if len(host_parts) >= 2 else host
        ref_domain = '.'.join(ref_parts[-2:]) if len(ref_parts) >= 2 else parsed_ref.netloc

        if host == parsed_ref.netloc:
            fetch_site = 'same-origin'
        elif base_domain == ref_domain:
            fetch_site = 'same-site'
        elif not parsed_ref.netloc:
            fetch_site = 'none'
        else:
            fetch_site = 'cross-site'

        headers = {
            'User-Agent': self._rand.choice(self.USER_AGENTS),
            'Accept': (
                'text/html,application/xhtml+xml,application/xml;q=0.9,'
                'image/avif,image/webp,image/apng,*/*;q=0.8,'
                'application/signed-exchange;v=b3;q=0.7'
            ),
            'Accept-Language': 'en-US,en;q=0.9',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Referer': referer,
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': fetch_site,
            'Sec-Fetch-User': '?1',
            'Upgrade-Insecure-Requests': '1',
        }

        # Add Sec-Ch-Ua headers for Chrome
        ua = headers['User-Agent']
        if 'Chrome' in ua:
            headers.update({
                'sec-ch-ua': '"Chromium";v="125", "Not.A/Brand";v="24", "Google Chrome";v="125"',
                'sec-ch-ua-mobile': '?0',
                'sec-ch-ua-platform': (
                    '"Windows"' if 'Windows' in ua else
                    '"macOS"' if 'Macintosh' in ua else '"Linux"'
                )
            })

        return headers

    def get_safe_url(self, url: str) -> str:
        """Strictly validate and reconstruct the URL from trusted constants."""
        # Use a more flexible check for papacambridge to handle varied subdomains or paths
        trusted_map = {
            'papers.xtremepape.rs': 'https://papers.xtremepape.rs/',
            'pastpapers.papacambridge.com': 'https://pastpapers.papacambridge.com/',
            'papacambridge.com': 'https://papacambridge.com/',
            'pastpapers.co': 'https://pastpapers.co/'
        }

        parsed = urlparse(url)
        if parsed.netloc in trusted_map:
            # Reconstruct to ensure we use https and clean path
            base = trusted_map[parsed.netloc]
            path = parsed.path.lstrip('/')
            query = f"?{parsed.query}" if parsed.query else ""
            return f"{base.rstrip('/')}/{path}{query}"
        return ""

    def _is_trusted_url(self, url: str) -> bool:
        """Verify if the URL belongs to a trusted scraping domain strictly."""
        return bool(self.get_safe_url(url))

    def get_safe_path(self, filename: str) -> str:
        """Ensure the path is strictly within the temp_downloads directory."""
        # Force basename to prevent any directory traversal strings
        clean_name = os.path.basename(filename)
        base_dir = os.path.abspath('temp_downloads')
        os.makedirs(base_dir, exist_ok=True)

        target_path = os.path.abspath(os.path.join(base_dir, clean_name))

        # Check if the target path is still within base_dir exactly
        if os.path.commonpath([base_dir, target_path]) != base_dir:
            raise RuntimeError(f"Path traversal detected: {filename}")

        return target_path

    @asynccontextmanager
    async def _trusted_get(self, session: aiohttp.ClientSession, url: str,
                           headers: Dict[str, str], timeout: aiohttp.ClientTimeout):
        """GET a trusted URL, following redirects manually.

        aiohttp's automatic redirect handling would happily follow a redirect from an
        allowlisted host to any other host. Every hop is re-validated here instead.
        """
        current = url
        for _ in range(self.MAX_REDIRECTS + 1):
            async with session.get(current, headers=headers, timeout=timeout,
                                   allow_redirects=False) as response:
                location = response.headers.get('Location')
                if response.status in self.REDIRECT_STATUSES and location:
                    next_url = self.get_safe_url(urljoin(current, location))
                    if not next_url:
                        raise RuntimeError(f"Redirect to untrusted host blocked: {location}")
                    current = next_url
                    continue
                yield response
                return
        raise RuntimeError(f"Too many redirects for {url}")

    async def _fetch_html(self, session: aiohttp.ClientSession, url: str,
                          referer: str = None) -> str:
        """Wrapper for aiohttp GET requests with semaphore and jitter."""
        safe_url = self.get_safe_url(url)
        if not safe_url:
            logger.warning("Untrusted URL blocked: %s", url)
            return ""

        google = 'https://www.google.com/'
        if not referer:
            # Use the URL's parent as referer if not provided
            referer = urljoin(url, '.')
        referers = [referer] if referer == google else [referer, google]

        async with self.semaphore:
            # Random jitter between 0.5 and 2.0 seconds for better human-like behavior
            await asyncio.sleep(self._rand.uniform(0.5, 2.0))
            timeout = aiohttp.ClientTimeout(total=20)

            try:
                for attempt, ref in enumerate(referers):
                    if attempt:
                        await asyncio.sleep(1)
                    async with self._trusted_get(session, safe_url,
                                                 self._get_headers(safe_url, ref),
                                                 timeout) as response:
                        if response.status == 200:
                            return await response.text()
                        logger.warning("Failed to fetch %s: status %s", url, response.status)
                        if response.status != 403:
                            return ""
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as e:
                logger.warning("Request error for %s: %s", url, e)
        return ""

    # Folder names on xtremepapers that differ from the level names this app shows
    XTREMEPAPERS_LEVEL_DIRS = {('CAIE', 'A Level'): 'AS and A Level'}

    @staticmethod
    def _dirpath_of(url: str) -> str:
        """Normalised directory of an xtremepapers listing URL, e.g. 'CAIE/IGCSE'.

        Works for ``index.php?dirpath=./CAIE/IGCSE/&order=0``; the site root is ''.
        """
        raw = (parse_qs(urlparse(url).query).get('dirpath') or [''])[0]
        if raw.startswith('./'):
            raw = raw[2:]
        return raw.strip().strip('/')

    def _parse_xtremepapers_listing(self, soup: BeautifulSoup, page_url: str):
        """Return ({folder name: url}, {pdf name: url}) for the entries of one listing page.

        Deliberately independent of the page's CSS classes and label formatting (the site
        has been redesigned before): a folder is any link whose ``dirpath`` is exactly one
        level below this page, and a file is any .pdf link stored directly in this
        directory. Breadcrumbs, board tabs, "Parent folder" and promo badges point
        elsewhere and are therefore ignored.
        """
        here = self._dirpath_of(page_url)
        prefix = f'{here}/' if here else ''
        folders, files = {}, {}

        for link in soup.find_all('a', href=True):
            url = self.get_safe_url(urljoin(page_url, link['href']))
            if not url:
                continue
            parsed = urlparse(url)

            if 'dirpath=' in parsed.query:
                there = self._dirpath_of(url)
                rest = there[len(prefix):] if there.startswith(prefix) else ''
                if rest and '/' not in rest:
                    folders.setdefault(rest.strip('[]'), url)
            elif parsed.path.lower().endswith('.pdf'):
                path = unquote(parsed.path)
                if posixpath.dirname(path).strip('/') == here:
                    files.setdefault(posixpath.basename(path), url)

        return folders, files

    async def get_xtremepapers_subjects(self, session: aiohttp.ClientSession,
                                        exam_board: str,
                                        exam_level: str) -> Dict[str, str]:
        """Fetch subjects for the selected exam board and level from xtremepapers."""
        level_dir = self.XTREMEPAPERS_LEVEL_DIRS.get((exam_board, exam_level), exam_level)
        url = (f'{self.BASE_URL}index.php?dirpath='
               f'./{quote_plus(exam_board)}/{quote_plus(level_dir)}/&order=0')

        html = await self._fetch_html(session, url)
        if not html:
            return {}

        folders, _ = self._parse_xtremepapers_listing(BeautifulSoup(html, 'html.parser'), url)
        return folders

    async def get_papacambridge_subjects(self, session: aiohttp.ClientSession,
                                         exam_level: str) -> Dict[str, str]:
        """Fetch subjects from papacambridge."""
        level_map = {
            'O Level': 'o-level',
            'A Level': 'as-and-a-level',
            'AS and A Level': 'as-and-a-level',
            'IGCSE': 'igcse'
        }

        normalized_level = exam_level.replace('+', ' ')
        level_slug = level_map.get(normalized_level)
        if not level_slug:
            return {}

        url = (
            f'https://pastpapers.papacambridge.com/papers/caie/{level_slug}'
        )
        html = await self._fetch_html(session, url, 'https://papacambridge.com/past-papers/')
        if not html:
            return {}

        soup = BeautifulSoup(html, 'html.parser')
        return self._parse_pc_subjects(soup, url)

    def _parse_pc_subjects(self, soup: BeautifulSoup, base_url: str) -> Dict[str, str]:
        """Helper to parse subjects from papacambridge soup."""
        subjects = {}
        items = soup.find_all('div', class_='kt-widget4__item item-folder-type')
        for item in items:
            if 'adsbygoogle' in item.get('class', []):
                continue
            link = item.find('a')
            if not link:
                continue
            span = link.find('span', class_='wraptext')
            if not span:
                continue
            name = span.text.strip()
            if not name or name == '..':
                continue

            url = urljoin(base_url, link['href'])
            subjects[name] = url
        return subjects

    async def get_pdfs(self, session: aiohttp.ClientSession, subject_url: str,
                       exam_board: str, source: str) -> Dict[str, str]:
        """Fetch PDF links for the selected subject."""
        if source == 'papacambridge':
            return await self._get_papacambridge_pdfs(session, subject_url)

        if source == 'pastpapers_co':
            return await self._get_pastpapers_co_pdfs(session, subject_url)

        if exam_board == 'Edexcel':
            return await self._get_edexcel_pdfs(session, subject_url)

        return await self._get_pdfs_from_xtremepapers_page(session, subject_url)

    async def _get_edexcel_pdfs(self, session: aiohttp.ClientSession,
                                subject_url: str) -> Dict[str, str]:
        """Fetch PDF links for Edexcel subjects from xtremepapers."""
        html = await self._fetch_html(session, subject_url)
        if not html:
            return {}

        sessions, files = self._parse_xtremepapers_listing(
            BeautifulSoup(html, 'html.parser'), subject_url)

        results = await asyncio.gather(*(
            self._get_edexcel_year_details(session, year_url)
            for year_url in sessions.values()
        ))

        all_pdfs = dict(files)
        for r in results:
            all_pdfs.update(r)
        return all_pdfs

    # Edexcel session folders hold these subfolders; examiner reports are not downloaded.
    EDEXCEL_WANTED_FOLDERS = frozenset({'question-paper', 'mark-scheme'})

    async def _get_edexcel_year_details(self, session: aiohttp.ClientSession,
                                        year_url: str) -> Dict[str, str]:
        """Helper to fetch PDFs from an Edexcel session folder and its subfolders."""
        html = await self._fetch_html(session, year_url)
        if not html:
            return {}

        folders, pdfs = self._parse_xtremepapers_listing(
            BeautifulSoup(html, 'html.parser'), year_url)

        sub_tasks = [
            self._get_pdfs_from_xtremepapers_page(session, sub_url)
            for name, sub_url in folders.items()
            if name.lower() in self.EDEXCEL_WANTED_FOLDERS
        ]
        if sub_tasks:
            for sub_pdfs in await asyncio.gather(*sub_tasks):
                pdfs.update(sub_pdfs)

        return pdfs

    async def _get_pdfs_from_xtremepapers_page(self, session: aiohttp.ClientSession,
                                               url: str) -> Dict[str, str]:
        """Fetch all PDF links from a specific xtremepapers page."""
        html = await self._fetch_html(session, url)
        if not html:
            return {}
        _, files = self._parse_xtremepapers_listing(BeautifulSoup(html, 'html.parser'), url)
        return files

    async def _get_papacambridge_pdfs(self, session: aiohttp.ClientSession,
                                      subject_url: str) -> Dict[str, str]:
        """Fetch PDF links from papacambridge."""
        html = await self._fetch_html(session, subject_url)
        if not html:
            return {}

        soup = BeautifulSoup(html, 'html.parser')
        folders = soup.find_all('div', class_='kt-widget4__item item-folder-type')
        pdf_items = soup.find_all('div', class_='kt-widget4__item item-pdf-type')

        if folders and not pdf_items:
            # Parallel fetch years
            years = self._get_papacambridge_years_internal(soup, subject_url)
            tasks = [
                self._get_papacambridge_session_pdfs(session, y_url)
                for y_url in years.values()
            ]
            results = await asyncio.gather(*tasks)

            all_pdfs = {}
            for res in results:
                all_pdfs.update(res)
            return all_pdfs

        return await self._get_papacambridge_session_pdfs(session, subject_url)

    def _get_papacambridge_years_internal(self, soup: BeautifulSoup,
                                          base_url: str) -> Dict[str, str]:
        """Internal helper to parse year links from local soup."""
        years = {}
        year_items = soup.find_all('div',
                                   class_='kt-widget4__item item-folder-type')
        for item in year_items:
            if 'adsbygoogle' in item.get('class', []):
                continue
            link = item.find('a')
            if not link:
                continue
            year_span = link.find('span', class_='wraptext')
            if not year_span:
                continue
            name = year_span.text.strip()
            is_invalid = not name or name == '..'
            is_special = 'Solved' in name or 'Topical' in name
            if is_invalid or is_special:
                continue

            year_url = urljoin(base_url, link['href'])
            years[name] = year_url
        return years

    async def _get_papacambridge_session_pdfs(self, session: aiohttp.ClientSession,
                                              session_url: str) -> Dict[str, str]:
        """Fetch PDF links from a Papacambridge session page."""
        html = await self._fetch_html(session, session_url)
        if not html:
            return {}

        soup = BeautifulSoup(html, 'html.parser')
        pdfs = {}
        pdf_items = soup.find_all('div', class_='kt-widget4__item item-pdf-type')
        for item in pdf_items:
            # Try finding download_file.php link first
            dl_pattern = r'download_file\.php\?files=.*\.pdf'
            download_link = item.find('a', href=re.compile(dl_pattern))

            pdf_url = ""
            if download_link:
                match = re.search(r'files=(.*\.pdf)', download_link['href'])
                if match:
                    pdf_url = match.group(1)
            else:
                # Look for direct PDF links
                direct_link = item.find('a', href=re.compile(r'\.pdf$'))
                if direct_link:
                    pdf_url = direct_link['href']

            if pdf_url:
                pdf_url = urljoin(session_url, pdf_url)
                filename = os.path.basename(pdf_url)
                pdfs[filename] = pdf_url
        return pdfs


    def categorize_pdf(self, filename: str, exam_board: str) -> str:
        """Categorize the PDF with specific paper numbers."""
        filename_lower = filename.lower()
        result = 'misc'

        if exam_board == 'CAIE':
            num_match = re.search(r'_(?:qp|ms)_(\d)', filename_lower)
            paper_num = num_match.group(1) if num_match else ""

            if '_ms_' in filename_lower or 'mark_scheme' in filename_lower:
                result = f'ms_{paper_num}' if paper_num else 'ms'
            elif '_qp_' in filename_lower or 'question_paper' in filename_lower:
                result = f'qp_{paper_num}' if paper_num else 'qp'

        elif exam_board == 'Edexcel':
            result = self._categorize_edexcel(filename_lower)

        return result

    # Edexcel code names seen on xtremepapers: "4ph1-1p-rms-20240822.pdf" is a mark scheme
    # ("rms"), "pef" is the examiner report. Older/other files use words instead
    # ("Paper 1 Mark Scheme.pdf").
    _EDEXCEL_MS_TOKENS = frozenset({'rms', 'ms', 'msc'})
    _EDEXCEL_QP_TOKENS = frozenset({'que'})
    _EDEXCEL_MISC_TOKENS = frozenset({'pef', 'er'})

    @classmethod
    def _categorize_edexcel(cls, filename_lower: str) -> str:
        """Classify an Edexcel file name (already lower-cased).

        Matching is token based, so "ms" no longer matches inside "items" or "terms",
        while code names such as "rms" are recognised. Mark schemes are checked
        before paper numbers so "Paper 1 Mark Scheme" is not taken for a question paper.
        """
        tokens = set(re.split(r'[^a-z0-9]+', filename_lower))

        if 'examiner' in filename_lower or 'report' in filename_lower \
                or tokens & cls._EDEXCEL_MISC_TOKENS:
            return 'misc'

        # "Paper 1" (older files) or "Unit1(WAC11)" (A Level files)
        paper_match = re.search(r'(?:paper|unit)[ _-]?(\d)', filename_lower)
        if not paper_match:
            # Code-style names carry the paper as "1p", "1pr", "2p", "2pr"
            for token in re.split(r'[^a-z0-9]+', filename_lower):
                paper_match = re.fullmatch(r'(\d)(?:pr?|r)', token)
                if paper_match:
                    break
        paper_num = paper_match.group(1) if paper_match else ""

        if re.search(r'mark[ _-]?scheme', filename_lower) or tokens & cls._EDEXCEL_MS_TOKENS:
            return f'ms_{paper_num}' if paper_num else 'ms'
        if paper_num:
            return f'qp_{paper_num}'
        if 'question' in filename_lower or tokens & cls._EDEXCEL_QP_TOKENS:
            return 'qp'
        return 'misc'

    @staticmethod
    def _is_valid_cached_pdf(path: str) -> bool:
        """True if a previously downloaded file exists and is non-empty."""
        try:
            return os.path.getsize(path) > 0
        except OSError:
            return False

    async def download_paper(self, session: aiohttp.ClientSession, url: str, filename: str) -> str:
        """Download a paper securely using a hash for the local path.

        Files are cached by URL hash, validated to be PDFs, size-capped and written
        atomically (temp file + rename) so concurrent requests never see partial data.
        """
        safe_url = self.get_safe_url(url)
        if not safe_url:
            raise RuntimeError(f"Untrusted URL blocked: {url}")

        # Opaque filename from URL hash to break path injection data flow
        url_hash = hashlib.sha256(safe_url.encode()).hexdigest()
        path = self.get_safe_path(f"{url_hash}.pdf")
        if self._is_valid_cached_pdf(path):
            return path

        tmp_path = self.get_safe_path(f"{url_hash}.{uuid.uuid4().hex}.part")
        try:
            async with self.semaphore:
                timeout = aiohttp.ClientTimeout(total=60)
                async with self._trusted_get(session, safe_url,
                                             self._get_headers(safe_url), timeout) as response:
                    if response.status != 200:
                        raise RuntimeError(
                            f"Failed to download {filename}: Status {response.status}")

                    written = 0
                    with open(tmp_path, 'wb') as f:
                        async for chunk in response.content.iter_chunked(8192):
                            if written == 0 and b'%PDF' not in chunk[:1024]:
                                raise RuntimeError(
                                    f"{filename} is not a PDF (blocked or changed upstream?)")
                            written += len(chunk)
                            if written > self.MAX_PDF_BYTES:
                                raise RuntimeError(f"{filename} exceeds the size limit")
                            f.write(chunk)

            if written == 0:
                raise RuntimeError(f"{filename} was empty")
            os.replace(tmp_path, path)
            return path
        finally:
            with suppress(OSError):
                os.remove(tmp_path)

    def merge_pdfs(self, file_paths: List[str], output_path: str):
        """Merge multiple PDFs into one securely."""
        # Ensure output path is safe
        safe_output_path = self.get_safe_path(os.path.basename(output_path))
        merger = PdfWriter()
        base_dir = os.path.abspath('temp_downloads')

        try:
            for pdf in file_paths:
                # Only ever read from inside the downloads directory
                safe_pdf_path = os.path.join(base_dir, os.path.basename(pdf))
                if os.path.exists(safe_pdf_path):
                    merger.append(safe_pdf_path)

            with open(safe_output_path, 'wb') as f:
                merger.write(f)
        finally:
            merger.close()

    def purge_old_downloads(self, max_age_seconds: int) -> int:
        """Delete cached downloads/merges older than max_age_seconds. Returns count removed."""
        base_dir = os.path.abspath('temp_downloads')
        if not os.path.isdir(base_dir):
            return 0

        removed = 0
        cutoff = time.time() - max_age_seconds
        with os.scandir(base_dir) as entries:
            for entry in entries:
                try:
                    if entry.is_file() and entry.stat().st_mtime < cutoff:
                        os.remove(entry.path)
                        removed += 1
                except OSError:
                    continue
        return removed

    async def get_pastpapers_co_subjects(self, session: aiohttp.ClientSession,
                                         exam_level: str) -> Dict[str, str]:
        """Fetch subjects from pastpapers.co."""
        level_map = {
            'O Level': 'o-level',
            'A Level': 'a-level',
            'IGCSE': 'igcse'
        }
        level_slug = level_map.get(exam_level, 'igcse')
        url = f'https://pastpapers.co/caie/{level_slug}'

        html = await self._fetch_html(session, url)
        if not html:
            return {}

        entries = self._extract_nextjs_data(html)
        subjects = {}
        for entry in entries:
            name = entry.get('name')
            rel_path = entry.get('relPath')
            if entry.get('isDir') and name and rel_path:
                subjects[name] = f'https://pastpapers.co/caie/{rel_path}'
        return subjects

    async def _get_pastpapers_co_pdfs(self, session: aiohttp.ClientSession,
                                      subject_url: str, depth: int = 0) -> Dict[str, str]:
        """Recursively fetch PDF links from pastpapers.co folders."""
        if depth > self.MAX_CRAWL_DEPTH:
            logger.warning("Crawl depth limit reached at %s", subject_url)
            return {}

        html = await self._fetch_html(session, subject_url)
        if not html:
            return {}

        entries = self._extract_nextjs_data(html)
        pdfs = {}
        tasks = []

        for entry in entries:
            name = entry.get('name')
            rel_path = entry.get('relPath')
            if not name or not rel_path:
                continue
            if entry.get('isDir'):
                sub_url = f'https://pastpapers.co/caie/{rel_path}'
                tasks.append(self._get_pastpapers_co_pdfs(session, sub_url, depth + 1))
            elif name.lower().endswith('.pdf'):
                pdfs[name] = f'https://pastpapers.co/caie/{rel_path}'

        if tasks:
            results = await asyncio.gather(*tasks)
            for res in results:
                pdfs.update(res)

        return pdfs

    def _parse_entries_from_payload(self, clean_p: str) -> List[dict]:
        """Helper to extract entries array from a single clean payload string."""
        idx = clean_p.find('"entries":[')
        if idx == -1:
            return []
        start = idx + 10  # Index of the first '['

        # Simple state machine to find matching closing bracket while skipping string literals
        in_string = False
        escaped = False
        bracket_count = 0

        for i in range(start, len(clean_p)):
            char = clean_p[i]

            if escaped:
                escaped = False
                continue

            if char == '\\':
                escaped = True
                continue

            if char == '"':
                in_string = not in_string
                continue

            if not in_string:
                if char == '[':
                    bracket_count += 1
                elif char == ']':
                    bracket_count -= 1
                    if bracket_count == 0:
                        json_str = clean_p[start : i + 1]
                        try:
                            return json.loads(json_str)
                        except json.JSONDecodeError:
                            return []
        return []

    def _extract_nextjs_data(self, html: str) -> List[dict]:
        """Extract the entries array from Next.js self.__next_f.push payloads."""
        entries = []
        patterns = re.findall(
            r"self\.__next_f\.push\(\s*\[\s*\d+\s*,\s*(['\"])(.*?)\1\s*\]\s*\)",
            html,
            re.DOTALL,
        )
        for _, p in patterns:
            # Next.js escapes: \" -> " and \\ -> \
            clean_p = p.replace('\\"', '"').replace('\\\\', '\\').replace('\\n', '')

            if '"entries":[' in clean_p:
                try:
                    entries.extend(self._parse_entries_from_payload(clean_p))
                except (json.JSONDecodeError, ValueError):
                    continue
        return entries
