"""Downloads files from the web into a chat's folder (download_file).

Same rule as WebFetch: only public addresses. Every URL in a redirect chain
is checked, and the resolver used for connecting drops private addresses
too, so a host cannot switch to an internal address after the check.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp
from aiohttp.abc import ResolveResult
from aiohttp.resolver import ThreadedResolver

from .filebox import ChatFolder, safe_filename
from .webguard import blocked_reason

MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = aiohttp.ClientTimeout(total=60, connect=10)
CHUNK = 64 * 1024
REDIRECT_CODES = {301, 302, 303, 307, 308}
NAME_SUFFIX_RE = re.compile(r"^(.*?)(\.[^.]{1,10})?$")


class DownloadError(Exception):
    pass


class PublicResolver(ThreadedResolver):
    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        results = [
            r for r in await super().resolve(host, port, family)
            if ipaddress.ip_address(r["host"].split("%", 1)[0]).is_global
        ]
        if not results:
            raise OSError("the host points to a private or local address")
        return results


def _filename(response: aiohttp.ClientResponse, url: str) -> str:
    header = response.headers.get("Content-Disposition")
    if header:
        message = Message()
        message["content-disposition"] = header
        name = message.get_filename()
        if name:
            return safe_filename(name)
    return safe_filename(unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "download")


def _save(directory: Path, name: str, raw: bytes) -> Path:
    """Blocking. Never overwrites an earlier download with the same name."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _free_path(directory, name)
    path.write_bytes(raw)
    return path


def _free_path(folder: Path, name: str) -> Path:
    path = folder / name
    stem, suffix = NAME_SUFFIX_RE.match(name).groups()  # type: ignore[union-attr]
    number = 2
    while path.exists():
        path = folder / f"{stem} ({number}){suffix or ''}"
        number += 1
    return path


async def download(url: str, folder: ChatFolder) -> tuple[Path, int, str]:
    """Saves the file under folder/downloads; returns path, size and content type."""
    connector = aiohttp.TCPConnector(resolver=PublicResolver(), use_dns_cache=False)
    async with aiohttp.ClientSession(
        connector=connector, timeout=TIMEOUT, trust_env=False
    ) as session:
        for _ in range(MAX_REDIRECTS + 1):
            reason = await blocked_reason(url)
            if reason is not None:
                raise DownloadError(reason)
            try:
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in REDIRECT_CODES and "Location" in response.headers:
                        url = urljoin(url, response.headers["Location"])
                        continue
                    if response.status != 200:
                        raise DownloadError(f"the server answered HTTP {response.status}")
                    if (response.content_length or 0) > MAX_DOWNLOAD_BYTES:
                        raise DownloadError("the file is larger than 25 MB")
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(CHUNK):
                        data += chunk
                        if len(data) > MAX_DOWNLOAD_BYTES:
                            raise DownloadError("the file is larger than 25 MB")
                    name = _filename(response, url)
                    kind = response.headers.get("Content-Type", "").split(";")[0].strip()
            except (aiohttp.ClientError, OSError, TimeoutError) as exc:
                raise DownloadError(str(exc) or type(exc).__name__) from exc
            path = await asyncio.to_thread(_save, folder.path / "downloads", name, bytes(data))
            return path, len(data), kind
    raise DownloadError("too many redirects")
