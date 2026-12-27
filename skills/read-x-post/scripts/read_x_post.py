"""Print the full text of public X (Twitter) posts, given their links or IDs.

Reads each post from FxTwitter (an unofficial mirror: full text, the author's
thread, quoted posts, X Articles) and falls back to X's official oEmbed, which
gives only the opening. Only post IDs are sent. Every line written by a poster
is printed with a leading "| ", so it cannot be mistaken for a field line.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import email.message
import http.client
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

THREAD_URL = "https://api.fxtwitter.com/2/thread/{id}"
STATUS_URL = "https://api.fxtwitter.com/2/status/{id}"
OEMBED_URL = "https://publish.x.com/oembed?omit_script=1&url=https://x.com/i/status/{id}"
USER_AGENT = "read-x-post"
TIMEOUT_SECONDS = 30
MAX_INPUTS = 20
MAX_CONNECTIONS = 4
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_ARTICLE_REFETCHES = 10
MAX_IMAGES = 20
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_REDIRECTS = 5
MAX_UNSUPPORTED_CHARS = 300
IMAGE_HOST = "pbs.twimg.com"
IMAGE_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
POST_HOSTS = {prefix + host for host in ("x.com", "twitter.com") for prefix in ("", "www.", "mobile.")}
POST_ID = re.compile(r"[0-9]{1,20}")
POST_PATH = re.compile(r"/(?:i/web|[A-Za-z0-9_]+)/status/([0-9]{1,20})(?:/.*)?")
ARTICLE_PATH = re.compile(r"/[A-Za-z0-9_]+/article/.*")
HEADINGS = {"header-one": 1, "header-two": 2, "header-three": 3,
            "header-four": 4, "header-five": 5, "header-six": 6}
OEMBED_INCOMPLETE = "opening only; no images, quotes, articles, or thread"
ARTICLE_INCOMPLETE = "article preview only"
POST_INCOMPLETE = "some posts could not be read"
PART_INCOMPLETE = "some parts are not supported"


class BadInput(Exception):
    """An input is not a post link or ID."""


class FetchError(Exception):
    """A request failed; the message says why."""


# --- input -------------------------------------------------------------------

def parse_post_id(value: str) -> str:
    """Return the post ID in a link or a bare ID, or raise BadInput."""
    if POST_ID.fullmatch(value):
        return value
    try:
        url = urllib.parse.urlsplit(value)
    except ValueError as exc:
        raise BadInput(f"not a valid URL ({exc})") from exc
    if url.scheme not in ("http", "https") or url.netloc.lower() not in POST_HOSTS:
        raise BadInput("not a link to a post on x.com or twitter.com, nor a post ID")
    match = POST_PATH.fullmatch(url.path)
    if match:
        return match.group(1)
    if ARTICLE_PATH.fullmatch(url.path):
        raise BadInput("an article link has no post ID; pass the link of the post that carries the article")
    raise BadInput("the link does not point to a post (/<user>/status/<id>)")


def parse_inputs(values: list[str]) -> tuple[list[str], list[str]]:
    """Return the unique post IDs in order, and an error line for each bad input."""
    if not values:
        return [], [f"error: bad-input: no input: pass 1 to {MAX_INPUTS} post links or IDs"]
    if len(values) > MAX_INPUTS:
        return [], [f"error: bad-input: {len(values)} inputs: pass at most {MAX_INPUTS}"]
    ids: dict[str, None] = {}
    errors = []
    for value in values:
        try:
            ids[parse_post_id(value)] = None
        except BadInput as exc:
            errors.append(f"error: bad-input: {one_line(value)}: {exc}")
    return list(ids), errors


# --- HTTP --------------------------------------------------------------------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Report a redirect as its status, so that the caller decides whether to follow it."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


OPENER = urllib.request.build_opener(NoRedirect)


@dataclasses.dataclass
class Response:
    status: int
    headers: email.message.Message
    body: bytes


def http_get(url: str, max_bytes: int) -> Response:
    """GET a URL without following redirects; raise FetchError when no complete response arrives."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with OPENER.open(request, timeout=TIMEOUT_SECONDS) as reply:
            body = reply.read(max_bytes + 1)
            response = Response(reply.status, reply.headers, body)
    except urllib.error.HTTPError as exc:
        exc.close()
        return Response(exc.code, exc.headers, b"")
    except TimeoutError as exc:
        raise FetchError(f"timed out after {TIMEOUT_SECONDS}s") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise FetchError(f"timed out after {TIMEOUT_SECONDS}s") from exc
        raise FetchError(one_line(str(exc.reason))) from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise FetchError(one_line(f"{type(exc).__name__}: {exc}")) from exc
    if len(body) > max_bytes:
        raise FetchError(f"larger than {max_bytes // (1024 * 1024)} MB")
    # A connection closed early yields a short body without an exception.
    length = response.headers.get("Content-Length", "")
    if length.isdecimal() and len(body) < int(length):
        raise FetchError("the response was cut off")
    return response


def get_json(url: str) -> dict:
    response = http_get(url, MAX_RESPONSE_BYTES)
    if response.status != 200:
        raise FetchError(f"HTTP {response.status}")
    try:
        data = json.loads(response.body)
    except (ValueError, RecursionError) as exc:
        raise FetchError("not valid JSON") from exc
    if not isinstance(data, dict):
        raise FetchError("unexpected JSON")
    return data


# --- untrusted values --------------------------------------------------------

def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def as_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def clean_lines(text: str) -> list[str]:
    """Split at every kind of line break and drop the other control characters."""
    lines = text.splitlines() or [""]
    return ["".join(c for c in line if c == "\t" or not (ord(c) < 32 or 127 <= ord(c) < 160)) for line in lines]


def one_line(text: str) -> str:
    return " ".join(clean_lines(text)).strip()


def quoted(text: str) -> list[str]:
    """Poster-written text, every line marked."""
    return [f"| {line}" for line in clean_lines(text)]


# --- images ------------------------------------------------------------------

def is_image_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() == IMAGE_HOST


def fetch_image(url: str) -> tuple[bytes, str]:
    """Return the image and its file extension; raise FetchError unless it is allowed."""
    for _ in range(MAX_IMAGE_REDIRECTS + 1):
        if not is_image_url(url):
            raise FetchError(f"not on https://{IMAGE_HOST}/")
        response = http_get(url, MAX_IMAGE_BYTES)
        location = response.headers.get("Location")
        if response.status in (301, 302, 303, 307, 308) and location:
            try:
                url = urllib.parse.urljoin(url, location)
            except ValueError as exc:
                raise FetchError("invalid redirect") from exc
            continue
        if response.status != 200:
            raise FetchError(f"HTTP {response.status}")
        extension = IMAGE_EXTENSIONS.get(response.headers.get_content_type())
        if extension is None:
            raise FetchError(f"not an image ({one_line(response.headers.get_content_type())})")
        return response.body, extension
    raise FetchError("too many redirects")


def write_replacing(path: Path, body: bytes) -> None:
    """Write a file by replacing its name, so that a link there never redirects the write."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(body)
        os.replace(temporary, path)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise


class ImageSaver:
    """Save the images of one requested post, when a directory is given."""

    def __init__(self, post_id: str, directory: Path | None) -> None:
        self.post_id = post_id
        self.directory = directory
        self.results: dict[str, str] = {}  # one line per image tried, also the failed ones

    def lines(self, url: str) -> list[str]:
        """The `image:` line, and what became of saving it."""
        lines = [f"image: {one_line(url)}"]
        if self.directory is None:
            return lines
        if url not in self.results:
            if len(self.results) >= MAX_IMAGES:
                return [*lines, f"not-saved: more than {MAX_IMAGES} images"]
            self.results[url] = self.save(url, self.directory, len(self.results) + 1)
        return [*lines, self.results[url]]

    def save(self, url: str, directory: Path, number: int) -> str:
        try:
            body, extension = fetch_image(url)
            directory.mkdir(parents=True, exist_ok=True)
            path = directory.resolve() / f"{self.post_id}-{number:02d}.{extension}"
            write_replacing(path, body)
        except (FetchError, OSError) as exc:
            return f"not-saved: {one_line(str(exc))}"
        return f"saved: {path}"


# --- rendering ---------------------------------------------------------------

class Renderer:
    """Turn the posts of one FxTwitter response into output lines."""

    def __init__(self, images: ImageSaver) -> None:
        self.images = images
        self.incomplete: list[str] = []

    def mark_incomplete(self, reason: str) -> None:
        if reason not in self.incomplete:
            self.incomplete.append(reason)

    def unsupported(self, kind: str, data: Any) -> str:
        """Show that something was left out, and mark the output as incomplete."""
        if kind != "DIVIDER":  # a ruled line carries no content
            self.mark_incomplete(PART_INCOMPLETE)
        dumped = json.dumps(data, ensure_ascii=False)[:MAX_UNSUPPORTED_CHARS]
        return f"| [unsupported {one_line(kind) or 'item'}: {one_line(dumped)}]"

    def thread(self, posts: list[Any], linked_id: str) -> list[str]:
        lines = []
        for number, post in enumerate(posts, 1):
            post = as_dict(post)
            label = f"post {number}/{len(posts)}"
            linked = " (linked)" if len(posts) == 1 or post.get("id") == linked_id else ""
            lines += [f"--- {label}{linked}", *self.post(post)]
            quote = post.get("quote")
            if quote:
                quote = as_dict(quote)
                lines += [f"--- quoted by {label}", *self.post(quote)]
                nested = one_line(as_str(as_dict(quote.get("quote")).get("url")))
                if nested:
                    lines.append(f"quote: {nested}")
        return lines

    def post(self, post: dict) -> list[str]:
        lines = header_lines(post)
        text = post.get("text")
        if isinstance(text, str):
            lines += ["text:", *quoted(text)]
        else:
            self.mark_incomplete(POST_INCOMPLETE)
            lines.append("error: this post could not be read")
        for item in as_list(as_dict(post.get("media")).get("all")):
            lines += self.media(as_dict(item))
        if post.get("article"):
            lines += self.article(as_dict(post["article"]))
        return lines

    def media(self, item: dict) -> list[str]:
        kind, url = as_str(item.get("type")), as_str(item.get("url"))
        if kind == "photo" and url:
            lines = self.images.lines(url)
        elif kind in ("video", "gif") and url:
            lines = [f"video: {one_line(url)}"]
        else:
            return [self.unsupported(kind, item)]
        alt = as_str(item.get("altText"))
        return [*lines, "alt:", *quoted(alt)] if alt else lines

    def article(self, article: dict) -> list[str]:
        lines = [f"article: {one_line(as_str(article.get('title'))) or '(no title)'}"]
        cover = image_url(article.get("cover_media"))
        if cover:
            lines += self.images.lines(cover)
        blocks = article_blocks(article)
        if not blocks:
            self.mark_incomplete(ARTICLE_INCOMPLETE)
            return lines + quoted(as_str(article.get("preview_text")))
        entities = {str(e.get("key")): as_dict(e.get("value"))
                    for e in map(as_dict, as_list(as_dict(article.get("content")).get("entityMap")))}
        pictures = {str(m.get("media_id")): image_url(m)
                    for m in map(as_dict, as_list(article.get("media_entities")))}
        for block in map(as_dict, blocks):
            lines += self.block(block, entities, pictures)
        return lines

    def block(self, block: dict, entities: dict[str, dict], pictures: dict[str, str]) -> list[str]:
        kind, text = as_str(block.get("type")), as_str(block.get("text"))
        used = [entities.get(str(as_dict(r).get("key")), {}) for r in as_list(block.get("entityRanges"))]
        if kind == "atomic":
            if not used:
                return [self.unsupported(kind, block)]
            return [line for entity in used for line in self.entity(entity, pictures)]
        if kind in HEADINGS:
            lines = quoted(f"{'#' * HEADINGS[kind]} {one_line(text)}")
        elif kind == "blockquote":
            lines = [f"| > {line}" for line in clean_lines(text)]
        else:
            lines = quoted(text)
        for entity in used:
            url = one_line(as_str(as_dict(entity.get("data")).get("url")))
            if entity.get("type") == "LINK" and url:
                lines.append(f"link: {url}")
        return lines

    def entity(self, entity: dict, pictures: dict[str, str]) -> list[str]:
        kind, data = as_str(entity.get("type")), as_dict(entity.get("data"))
        if kind == "MARKDOWN" and isinstance(data.get("markdown"), str):
            return quoted(data["markdown"])
        items = as_list(data.get("mediaItems"))
        if kind == "MEDIA" and items:
            lines = []
            for item in items:
                url = pictures.get(str(as_dict(item).get("mediaId")))
                lines += self.images.lines(url) if url else [self.unsupported(kind, item)]
            return lines
        return [self.unsupported(kind, entity.get("data"))]


def header_lines(post: dict) -> list[str]:
    """The field lines about a post and its author; fields without a value are left out."""
    author = as_dict(post.get("author"))
    handle, name = one_line(as_str(author.get("screen_name"))), one_line(as_str(author.get("name")))
    counts = [f"{key} {post[key]}" for key in ("likes", "views") if type(post.get(key)) is int]
    fields = {
        "url": one_line(as_str(post.get("url"))),
        "author": " ".join(part for part in (handle and f"@{handle}", name and f"({name})") if part),
        "bio": one_line(as_str(author.get("description"))),
        "posted": local_time(post.get("created_timestamp")),
        "stats": ", ".join(counts),
    }
    return [f"{key}: {value}" for key, value in fields.items() if value]


def local_time(timestamp: Any) -> str:
    if type(timestamp) is not int:
        return ""
    try:
        moment = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return ""
    return moment.isoformat(timespec="seconds")


def article_blocks(article: dict) -> list:
    return as_list(as_dict(article.get("content")).get("blocks"))


def image_url(media: Any) -> str:
    return as_str(as_dict(as_dict(media).get("media_info")).get("original_img_url"))


# --- sources -----------------------------------------------------------------

def fill_articles(posts: list[Any]) -> None:
    """Fetch the articles that came without their body.

    The thread endpoint returns the full article of the requested post, but
    leaves the body of a quoted post's article empty.
    """
    fetched: dict[str, dict] = {}
    for post in map(as_dict, posts):
        for holder in (post, as_dict(post.get("quote"))):
            article, post_id = as_dict(holder.get("article")), as_str(holder.get("id"))
            if not article or article_blocks(article) or not POST_ID.fullmatch(post_id):
                continue
            if post_id not in fetched:
                if len(fetched) >= MAX_ARTICLE_REFETCHES:
                    continue
                try:
                    reply = get_json(STATUS_URL.format(id=post_id))
                except FetchError:
                    reply = {}
                fetched[post_id] = as_dict(as_dict(reply.get("status")).get("article"))
            if article_blocks(fetched[post_id]):
                holder["article"] = fetched[post_id]


def read_fxtwitter(post_id: str, directory: Path | None) -> list[str]:
    data = get_json(THREAD_URL.format(id=post_id))
    status = as_dict(data.get("status"))
    if not isinstance(status.get("text"), str):
        raise FetchError("the response has no post text")
    posts = as_list(data.get("thread"))
    if not any(as_dict(post).get("id") == post_id for post in posts):
        posts = [status]
    fill_articles(posts)
    renderer = Renderer(ImageSaver(post_id, directory))
    lines = renderer.thread(posts, post_id)
    complete = f"no ({'; '.join(renderer.incomplete)})" if renderer.incomplete else "yes"
    return ["source: fxtwitter", f"complete: {complete}", *lines]


class FirstParagraph(HTMLParser):
    """Collect the text of the first <p>, which holds the post in an oEmbed blockquote."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.state = "before"

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "p" and self.state == "before":
            self.state = "inside"
        elif tag == "br" and self.state == "inside":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "p" and self.state == "inside":
            self.state = "after"

    def handle_data(self, data: str) -> None:
        if self.state == "inside":
            self.parts.append(data)


def read_oembed(post_id: str) -> list[str]:
    data = get_json(OEMBED_URL.format(id=post_id))
    paragraph = FirstParagraph()
    paragraph.feed(as_str(data.get("html")))
    paragraph.close()
    if paragraph.state == "before":
        raise FetchError("the response has no post text")
    post = {"url": data.get("url"), "author": {
        "screen_name": as_str(data.get("author_url")).rstrip("/").rpartition("/")[2],
        "name": data.get("author_name")}}
    return ["source: oembed", f"complete: no ({OEMBED_INCOMPLETE})", "--- post 1/1 (linked)",
            *header_lines(post), "text:", *quoted("".join(paragraph.parts))]


def read_post(post_id: str, directory: Path | None) -> tuple[bool, list[str]]:
    """Return whether the post was read, and its output lines."""
    title = f"=== {post_id}"
    try:
        return True, [title, *read_fxtwitter(post_id, directory)]
    except FetchError as exc:
        fxtwitter_error = str(exc)
    try:
        return True, [title, *read_oembed(post_id)]
    except FetchError as exc:
        oembed_error = str(exc)
    if oembed_error == "HTTP 404":
        return False, [title, "error: not-found: the post was deleted, is not public, or the ID is wrong"]
    return False, [title, f"error: fetch-failed: fxtwitter: {fxtwitter_error}; oembed: {oembed_error}"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("posts", nargs="*", metavar="URL-or-ID", help=f"links or IDs of 1 to {MAX_INPUTS} posts")
    parser.add_argument("--save-images", type=Path, metavar="DIR", help="also save the images into this directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    post_ids, errors = parse_inputs(args.posts)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2
    all_read = True
    # Each worker makes one request at a time, so this also limits the connections.
    with ThreadPoolExecutor(max_workers=MAX_CONNECTIONS) as pool:
        for read, lines in pool.map(lambda post_id: read_post(post_id, args.save_images), post_ids):
            print("\n".join(lines), flush=True)
            all_read = all_read and read
    return 0 if all_read else 1


if __name__ == "__main__":
    sys.exit(main())
