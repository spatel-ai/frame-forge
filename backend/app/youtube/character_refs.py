"""Reference pictures for a Character Studio video: checked and saved in the job's own folder.

The customer uploads one main picture and more views or poses of the same character. Each file is
checked, re-encoded as PNG and saved as `<job folder>/character/character-<pose>.png`, the naming
`character_images.py` reads. A file that cannot be used is an error naming that picture: a video
made with a picture quietly missing would be worse than no video.

An upload is never trusted: the size is limited while reading, the extension must be an allowed
one, and the file is accepted only if Pillow can decode it as PNG, JPEG or WebP. The browser's MIME
type is ignored. The customer's file name is used for the extension check only; it is never part
of a path, stored or logged.

`ReferenceFetcher` downloads a picture from a public link. Character Studio took links before it
took uploads; the app does not use it now. What it guards against (server-side request forgery):
- http and https only, default ports, no login in the address, no redirect followed unchecked;
- every address the host name resolves to must be public, and the connection goes to that checked
  address, so the name cannot point somewhere else a moment later;
- size and time limits apply while reading, before anything is decoded.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

import httpx
from PIL import Image, ImageOps

from ..core.errors import ApiError
from .character_images import CHARACTER_DIR_NAME, MAIN_POSE

CHARACTER = "character"  # the file name prefix; never the customer's text
MAX_REFERENCES = 8  # besides the main picture
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_SIDE_PX = 200
MAX_SIDE_PX = 6000
STORED_SIDE_PX = 1600  # the page is 1920x1080, so more would only slow the render
MAX_REDIRECTS = 3
FETCH_SECONDS = 20.0
_FORMATS = {"PNG", "JPEG", "WEBP"}
_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp", "application/octet-stream", ""}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_FILLER = {"view", "pose", "image", "picture", "photo", "the", "a", "of", "expression"}


class ReferenceProblem(ValueError):
    """A picture that cannot be used. The message is written for the customer."""


@dataclass(frozen=True)
class CleanImage:
    png: bytes
    width: int
    height: int
    transparent: bool


# ---- Fetching ---------------------------------------------------------------------------------


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:  # an IPv6-only network's way to an IPv4 site
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip.sixtofour is not None:
            return False
    return ip.is_global and not ip.is_multicast


def _parse(link: str) -> httpx.URL:
    try:
        url = httpx.URL(link)
    except (httpx.InvalidURL, ValueError, TypeError):
        raise ReferenceProblem("This is not a valid link.") from None
    if url.scheme not in ("http", "https") or not url.host:
        raise ReferenceProblem("Use a full link that starts with https://.")
    if url.userinfo:
        raise ReferenceProblem("Use a link without a user name or password in it.")
    return url


class ReferenceFetcher:
    """Downloads one public picture. `allow_hosts` ("host:port") is for the local demo and the
    tests, whose pictures are on this machine; the app itself never sets it."""

    def __init__(
        self,
        *,
        allow_hosts: Sequence[str] = (),
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._allow = frozenset(allow_hosts)
        self._transport = transport

    def _addresses(self, url: httpx.URL) -> list[str]:
        """The checked addresses to connect to, in the system's order of preference."""
        port = url.port or (443 if url.scheme == "https" else 80)
        allowed = f"{url.host}:{port}" in self._allow
        if not allowed and url.port is not None:  # httpx drops the scheme's own default port
            raise ReferenceProblem("Use a normal web link without a port number.")
        try:
            found = socket.getaddrinfo(url.host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise ReferenceProblem(
                "We could not find that website. Check the link and try again."
            ) from None
        addresses = [str(info[4][0]).split("%")[0] for info in found]
        if not addresses or not (allowed or all(_is_public(a) for a in addresses)):
            raise ReferenceProblem("This link does not point to a public website.")
        # Two of each kind: a network may have only IPv6 or only IPv4.
        unique = list(dict.fromkeys(addresses))
        tried = [a for a in unique if ":" in a][:2] + [a for a in unique if ":" not in a][:2]
        return sorted(tried, key=unique.index)

    def _open(self, client: httpx.Client, url: httpx.URL) -> httpx.Response:
        """The answer from the first address that accepts a connection."""
        addresses = self._addresses(url)
        for i, address in enumerate(addresses):
            request = client.build_request(
                "GET",
                url.copy_with(host=address),
                headers={
                    "Host": url.netloc.decode("ascii"),
                    "User-Agent": "Mozilla/5.0 (compatible; image-fetch)",
                    "Accept": "image/png,image/jpeg,image/webp",
                    "Accept-Encoding": "identity",
                },
                # The certificate is still checked against the name, not the address.
                extensions={"sni_hostname": url.host},
            )
            try:
                return client.send(request, stream=True)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if i == len(addresses) - 1:
                    raise
        raise AssertionError("unreachable")

    def fetch(self, link: str) -> bytes:
        deadline = time.monotonic() + FETCH_SECONDS
        url = _parse(link)
        with httpx.Client(
            timeout=httpx.Timeout(8.0, connect=3.0),
            follow_redirects=False,
            trust_env=False,  # a proxy would connect for us and undo the address check
            transport=self._transport,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                try:
                    response = self._open(client, url)
                    try:
                        if response.has_redirect_location:
                            url = _parse(str(url.join(response.headers["location"])))
                            continue
                        return self._read(response, deadline)
                    finally:
                        response.close()
                except httpx.TimeoutException:
                    raise ReferenceProblem(
                        "The website took too long to send this picture. Try again or use "
                        "another link."
                    ) from None
                except (httpx.HTTPError, httpx.InvalidURL):
                    raise ReferenceProblem(
                        "We could not download this picture. Check that the link opens in a "
                        "browser without logging in."
                    ) from None
        raise ReferenceProblem("This link redirects too many times. Use the picture's own link.")

    @staticmethod
    def _read(response: httpx.Response, deadline: float) -> bytes:
        if response.status_code != 200:
            raise ReferenceProblem(
                f"The website did not give us this picture (error {response.status_code}). Check "
                "that the link opens in a browser without logging in."
            )
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind not in _TYPES:
            raise ReferenceProblem(
                "This link does not open a PNG, JPEG or WebP picture. Use the picture's own link, "
                "not the page it is on."
            )
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ReferenceProblem("The website sent this picture in a form we cannot read.")
        too_big = f"This picture is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB."
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_IMAGE_BYTES:
            raise ReferenceProblem(too_big)
        data = bytearray()
        for chunk in response.iter_raw():
            data += chunk
            if len(data) > MAX_IMAGE_BYTES:
                raise ReferenceProblem(too_big)
            if time.monotonic() > deadline:
                raise ReferenceProblem("The website took too long to send this picture.")
        return bytes(data)


# ---- Checking and storing -----------------------------------------------------------------------


@dataclass(frozen=True)
class PictureFile:
    """One upload: its name (for the extension only) and its content, not read yet."""

    name: str
    file: BinaryIO


def read_upload(picture: PictureFile) -> bytes:
    """The content of an upload, refused by extension and size before anything is decoded."""
    if Path(picture.name).suffix.lower() not in _EXTENSIONS:
        raise ReferenceProblem("Use a PNG, JPG, JPEG or WebP picture.")
    # One byte past the limit, so an oversized file is refused without loading all of it.
    raw = picture.file.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ReferenceProblem(
            f"This picture is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB."
        )
    if not raw:
        raise ReferenceProblem("This file is empty.")
    return raw


def clean_reference(raw: bytes) -> CleanImage:
    """Verify an upload and re-encode it as PNG (customer rule 5). Transparent margins are cut
    off, so the picture's bottom edge is the character's feet: Claude places it by that edge."""
    unreadable = "This file is not a readable PNG, JPEG or WebP picture."
    try:
        image = Image.open(BytesIO(raw))
        kind, size = image.format, image.size
    except Exception:
        raise ReferenceProblem(unreadable) from None
    if kind not in _FORMATS:
        raise ReferenceProblem("Use a PNG, JPEG or WebP picture.")
    # Checked before decoding, so an oversized picture is never expanded in memory.
    if min(size) < MIN_SIDE_PX or max(size) > MAX_SIDE_PX:
        raise ReferenceProblem(
            f"The picture must be between {MIN_SIDE_PX} and {MAX_SIDE_PX} pixels on each side. "
            f"This one is {size[0]} x {size[1]}."
        )
    try:
        image.load()
        upright = ImageOps.exif_transpose(image).convert("RGBA")
        alpha = upright.getchannel("A")
        box = alpha.point(lambda a: 255 if a > 8 else 0).getbbox()
        if box is None:
            raise ReferenceProblem("This picture is empty: every part of it is see-through.")
        transparent = any(alpha.histogram()[:250])
        picture = upright.crop(box) if transparent else upright.convert("RGB")
        picture.thumbnail((STORED_SIDE_PX, STORED_SIDE_PX))
        out = BytesIO()
        Image.frombytes(picture.mode, picture.size, picture.tobytes()).save(out, "PNG")
        return CleanImage(out.getvalue(), picture.width, picture.height, transparent)
    except ReferenceProblem:
        raise
    except Exception:
        raise ReferenceProblem(unreadable) from None


def pose_name(label: str, taken: set[str]) -> str:
    """A safe, unique file-name part for a label: "Front view" -> "front". It is also the only
    form of the label Claude is given."""
    words = re.findall(r"[a-z0-9]+", label.lower())
    base = (
        "-".join(([w for w in words if w not in _FILLER] or words)[:4])[:40].strip("-") or "extra"
    )
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return name


def store_references(
    job_dir: Path, main: PictureFile, references: Sequence[tuple[PictureFile, str]]
) -> dict[str, Any]:
    """Check and save every picture; returns the record kept in the job's `plan_json`.

    `references` is (picture, label) pairs. All pictures are checked, and the 422 names every bad
    one: `main_image` or `reference_images.<index>`. Nothing is written unless all of them work.
    """
    fields = ["main_image", *(f"reference_images.{i}" for i in range(len(references)))]

    def load(picture: PictureFile) -> CleanImage | ReferenceProblem:
        try:
            return clean_reference(read_upload(picture))
        except ReferenceProblem as exc:
            return exc

    # Two at a time: a decoded 6000 x 6000 picture takes about 150 MB.
    with ThreadPoolExecutor(max_workers=2) as pool:
        loaded = list(pool.map(load, [main, *(picture for picture, _ in references)]))
    problems = {
        f: str(r) for f, r in zip(fields, loaded, strict=True) if isinstance(r, ReferenceProblem)
    }
    if problems:
        raise ApiError(
            422,
            "We could not use every picture. Replace the ones marked below and try again.",
            "reference_image_invalid",
            problems,
        )

    folder = job_dir / CHARACTER_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    record: list[dict[str, Any]] = []
    labels = ["Main character", *(label for _, label in references)]
    for i, image in enumerate(loaded):
        assert isinstance(image, CleanImage)
        pose = MAIN_POSE if i == 0 else pose_name(labels[i], taken)
        taken.add(pose)
        (folder / f"{CHARACTER}-{pose}.png").write_bytes(image.png)
        record.append(
            {
                "label": labels[i],
                "pose": pose,
                "main": i == 0,
                "width": image.width,
                "height": image.height,
                "transparent": image.transparent,
            }
        )
    return {
        "references": record,
        "rights_confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
