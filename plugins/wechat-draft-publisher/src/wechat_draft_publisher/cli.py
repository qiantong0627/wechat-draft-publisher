#!/usr/bin/env python3
"""Save Markdown articles to a WeChat Official Account draft box.

This tool intentionally omits publication endpoints. The user must review and
publish drafts manually in the WeChat Official Account admin console.
"""

from __future__ import annotations

import argparse
import getpass
import json
import mimetypes
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import markdown
    import requests
    import yaml
    from bs4 import BeautifulSoup, Comment
    from PIL import Image
except ImportError as exc:  # pragma: no cover - only used on unprepared machines
    raise SystemExit(
        "Missing dependency. Install with: "
        "python3 -m pip install requests markdown pyyaml beautifulsoup4 pillow"
    ) from exc


API_BASE = "https://api.weixin.qq.com"
CONFIG_DIR = Path(
    os.environ.get("WECHAT_DRAFT_CONFIG_DIR", "~/.config/wechat-draft-publisher")
).expanduser()
CONFIG_FILE = CONFIG_DIR / "config.json"
TOKEN_FILE = CONFIG_DIR / "stable_token.json"
DEFAULT_ARCHIVE_DIR = Path(
    os.environ.get(
        "WECHAT_DRAFT_ARCHIVE_DIR",
        "~/.local/share/wechat-draft-publisher/receipts",
    )
).expanduser()
BODY_IMAGE_MAX_BYTES = 1024 * 1024
COVER_IMAGE_MAX_BYTES = 10 * 1024 * 1024
CONTENT_MAX_BYTES = 1024 * 1024
CONTENT_MAX_CHARS = 20_000
OFFICIAL_IMAGE_HOST_SUFFIXES = (".qpic.cn", ".qq.com", ".weixin.qq.com")
RETRY_TOKEN_ERROR_CODES = {40014, 42001}
IPV4_PATTERN = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
DEFAULT_HYBRID_SELECTORS = (".cover", ".framework", ".timeline", "table")


class WeChatDraftError(RuntimeError):
    """Base error for predictable CLI failures."""


class WeChatAPIError(WeChatDraftError):
    """WeChat returned a JSON error response."""

    def __init__(self, message: str, errcode: int | None = None):
        super().__init__(message)
        self.errcode = errcode


@dataclass
class ArticleSource:
    markdown_path: Path
    metadata: dict[str, Any]
    body: str


@dataclass
class PreparedArticle:
    title: str
    author: str
    digest: str
    content: str
    content_source_url: str
    thumb_media_id: str
    need_open_comment: int
    only_fans_can_comment: int
    pic_crop_235_1: str
    pic_crop_1_1: str

    def to_api_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "article_type": "news",
            "title": self.title,
            "author": self.author,
            "digest": self.digest,
            "content": self.content,
            "content_source_url": self.content_source_url,
            "thumb_media_id": self.thumb_media_id,
            "need_open_comment": self.need_open_comment,
            "only_fans_can_comment": self.only_fans_can_comment,
        }
        if self.pic_crop_235_1:
            payload["pic_crop_235_1"] = self.pic_crop_235_1
        if self.pic_crop_1_1:
            payload["pic_crop_1_1"] = self.pic_crop_1_1
        return payload


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(stat.S_IRWXU)


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
    temp_path = path.with_suffix(f"{path.suffix}.tmp")
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temp_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    temp_path.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise WeChatDraftError(
            f"Missing configuration: {path}. Run the configure command first."
        ) from exc
    except json.JSONDecodeError as exc:
        raise WeChatDraftError(f"Invalid JSON file: {path}") from exc


def load_config() -> dict[str, Any]:
    config = read_json(CONFIG_FILE)
    if not config.get("appid") or not config.get("appsecret"):
        raise WeChatDraftError(
            f"Configuration is incomplete: {CONFIG_FILE}. Run configure again."
        )
    return config


def prompt_value(label: str, existing: str = "", secret: bool = False) -> str:
    suffix = " [press Enter to keep current value]" if existing else ""
    prompt = f"{label}{suffix}: "
    value = getpass.getpass(prompt) if secret else input(prompt)
    return value.strip() or existing


def configure(args: argparse.Namespace) -> None:
    existing: dict[str, Any] = {}
    if CONFIG_FILE.exists():
        existing = read_json(CONFIG_FILE)
    appid = args.appid or prompt_value("WeChat AppID", existing.get("appid", ""))
    appsecret = args.appsecret or prompt_value(
        "WeChat AppSecret", existing.get("appsecret", ""), secret=True
    )
    default_author = (
        args.author
        if args.author is not None
        else prompt_value("Default author (optional)", existing.get("default_author", ""))
    )
    archive_dir = (
        Path(args.archive_dir).expanduser()
        if args.archive_dir
        else Path(existing.get("archive_dir", DEFAULT_ARCHIVE_DIR)).expanduser()
    )
    if not appid or not appsecret:
        raise WeChatDraftError("AppID and AppSecret are required.")
    write_private_json(
        CONFIG_FILE,
        {
            "appid": appid,
            "appsecret": appsecret,
            "default_author": default_author,
            "archive_dir": str(archive_dir),
        },
    )
    TOKEN_FILE.unlink(missing_ok=True)
    print(f"Saved local configuration: {CONFIG_FILE}")
    print("AppSecret is stored locally with file mode 600.")
    print("Next: run public-ip, add that address to the WeChat API whitelist, then run doctor.")


def show_config(_: argparse.Namespace) -> None:
    config = load_config()
    output = dict(config)
    output["appsecret"] = redact_secret(str(config["appsecret"]))
    print(json.dumps(output, ensure_ascii=False, indent=2))


def redact_secret(value: str) -> str:
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


class WeChatClient:
    def __init__(
        self,
        appid: str,
        appsecret: str,
        session: requests.Session | None = None,
        token_file: Path = TOKEN_FILE,
    ):
        self.appid = appid
        self.appsecret = appsecret
        self.session = session or requests.Session()
        self.token_file = token_file

    @classmethod
    def from_config(cls) -> "WeChatClient":
        config = load_config()
        return cls(str(config["appid"]), str(config["appsecret"]))

    def get_stable_token(self, force_refresh: bool = False) -> str:
        now = int(time.time())
        if not force_refresh and self.token_file.exists():
            cached = read_json(self.token_file)
            if cached.get("access_token") and int(cached.get("expires_at", 0)) > now + 300:
                return str(cached["access_token"])
        payload: dict[str, Any] = {
            "grant_type": "client_credential",
            "appid": self.appid,
            "secret": self.appsecret,
        }
        if force_refresh:
            payload["force_refresh"] = True
        data = self._request_json("POST", "/cgi-bin/stable_token", json_data=payload)
        token = data.get("access_token")
        if not token:
            raise WeChatAPIError(f"Stable token response is missing access_token: {data}")
        expires_in = int(data.get("expires_in", 7200))
        write_private_json(
            self.token_file,
            {"access_token": token, "expires_at": now + expires_in},
        )
        return str(token)

    def api_json(
        self,
        method: str,
        path: str,
        *,
        json_data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = self.get_stable_token()
        try:
            return self._request_json(
                method, path, token=token, json_data=json_data, files=files
            )
        except WeChatAPIError as exc:
            if exc.errcode not in RETRY_TOKEN_ERROR_CODES:
                raise
            token = self.get_stable_token(force_refresh=True)
            return self._request_json(
                method, path, token=token, json_data=json_data, files=files
            )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = {"access_token": token} if token else None
        body: bytes | None = None
        headers: dict[str, str] | None = None
        if json_data is not None:
            body = json.dumps(json_data, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json; charset=utf-8"}
        response = self.session.request(
            method,
            f"{API_BASE}{path}",
            params=params,
            data=body,
            headers=headers,
            files=files,
            timeout=30,
        )
        response.raise_for_status()
        response.encoding = "utf-8"
        try:
            data = response.json()
        except requests.JSONDecodeError as exc:
            raise WeChatAPIError(f"WeChat returned a non-JSON response for {path}") from exc
        errcode = data.get("errcode")
        if errcode not in (None, 0):
            errmsg = data.get("errmsg", "unknown error")
            raise WeChatAPIError(f"WeChat API error {errcode}: {errmsg}", int(errcode))
        return data

    def public_ip(self) -> str:
        response = self.session.get("https://api.ipify.org?format=json", timeout=15)
        response.raise_for_status()
        return str(response.json()["ip"])

    def draft_count(self) -> int:
        return int(self.api_json("GET", "/cgi-bin/draft/count").get("total_count", 0))

    def list_drafts(self, offset: int, count: int) -> dict[str, Any]:
        return self.api_json(
            "POST",
            "/cgi-bin/draft/batchget",
            json_data={"offset": offset, "count": count, "no_content": 0},
        )

    def get_draft(self, media_id: str) -> dict[str, Any]:
        return self.api_json(
            "POST", "/cgi-bin/draft/get", json_data={"media_id": media_id}
        )

    def create_draft(self, article: dict[str, Any]) -> str:
        data = self.api_json(
            "POST", "/cgi-bin/draft/add", json_data={"articles": [article]}
        )
        return str(data["media_id"])

    def update_draft(self, media_id: str, index: int, article: dict[str, Any]) -> None:
        self.api_json(
            "POST",
            "/cgi-bin/draft/update",
            json_data={"media_id": media_id, "index": index, "articles": article},
        )

    def upload_content_image(self, path: Path) -> str:
        with path.open("rb") as file_obj:
            data = self.api_json(
                "POST",
                "/cgi-bin/media/uploadimg",
                files={
                    "media": (
                        path.name,
                        file_obj,
                        mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                    )
                },
            )
        return str(data["url"])

    def upload_permanent_cover(self, path: Path) -> str:
        with path.open("rb") as file_obj:
            data = self.api_json(
                "POST",
                "/cgi-bin/material/add_material?type=image",
                files={
                    "media": (
                        path.name,
                        file_obj,
                        mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                    )
                },
            )
        return str(data["media_id"])

    def delete_permanent_material(self, media_id: str) -> None:
        self.api_json(
            "POST",
            "/cgi-bin/material/del_material",
            json_data={"media_id": media_id},
        )


def parse_frontmatter(markdown_path: Path) -> ArticleSource:
    markdown_path = markdown_path.expanduser().resolve()
    if not markdown_path.is_file():
        raise WeChatDraftError(f"Markdown file not found: {markdown_path}")
    text = markdown_path.read_text(encoding="utf-8")
    metadata: dict[str, Any] = {}
    body = text
    if text.startswith("---\n"):
        parts = text.split("\n---\n", 1)
        if len(parts) != 2:
            raise WeChatDraftError(f"Frontmatter is not closed in {markdown_path}")
        metadata = yaml.safe_load(parts[0][4:]) or {}
        if not isinstance(metadata, dict):
            raise WeChatDraftError(f"Frontmatter must be a YAML object in {markdown_path}")
        body = parts[1]
    return ArticleSource(markdown_path=markdown_path, metadata=metadata, body=body)


def resolve_relative_path(value: str, base_dir: Path) -> Path:
    parsed = urlparse(value)
    if parsed.scheme == "file":
        path = Path(parsed.path)
    else:
        path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def is_official_image_url(value: str) -> bool:
    hostname = (urlparse(value).hostname or "").lower()
    return any(hostname.endswith(suffix) for suffix in OFFICIAL_IMAGE_HOST_SUFFIXES)


def merge_style(tag: Any, style: str) -> None:
    current = str(tag.attrs.get("style", "")).strip()
    tag.attrs["style"] = f"{current.rstrip(';')}; {style}" if current else style


def apply_wechat_styles(soup: BeautifulSoup) -> None:
    styles = {
        "h1": "margin: 1.4em 0 0.8em; font-size: 24px; line-height: 1.4; color: #222; font-weight: 700;",
        "h2": "margin: 1.6em 0 0.8em; font-size: 20px; line-height: 1.5; color: #222; font-weight: 700;",
        "h3": "margin: 1.4em 0 0.7em; font-size: 18px; line-height: 1.5; color: #222; font-weight: 700;",
        "p": "margin: 0.9em 0; line-height: 1.85;",
        "blockquote": "margin: 1.2em 0; padding: 0.2em 1em; border-left: 3px solid #07c160; color: #666; background: #f7f7f7;",
        "ul": "margin: 0.8em 0; padding-left: 1.5em;",
        "ol": "margin: 0.8em 0; padding-left: 1.5em;",
        "li": "margin: 0.35em 0; line-height: 1.75;",
        "a": "color: #576b95; text-decoration: none;",
        "img": "display: block; max-width: 100%; height: auto; margin: 1.2em auto;",
        "code": "padding: 0.1em 0.3em; border-radius: 3px; background: #f3f3f3; font-size: 0.9em;",
        "pre": "padding: 0.8em; overflow-x: auto; background: #f7f7f7; line-height: 1.6;",
        "hr": "margin: 1.8em 0; border: 0; border-top: 1px solid #eee;",
    }
    for name, style in styles.items():
        for tag in soup.find_all(name):
            merge_style(tag, style)


def markdown_to_soup(source: ArticleSource) -> BeautifulSoup:
    raw_html = markdown.markdown(
        source.body,
        extensions=["extra", "sane_lists"],
        output_format="html5",
    )
    soup = BeautifulSoup(raw_html, "html.parser")
    title = str(source.metadata.get("title", "")).strip()
    first_h1 = soup.find("h1")
    if first_h1 and title and first_h1.get_text(strip=True) == title:
        first_h1.decompose()
    apply_wechat_styles(soup)
    return soup


def compact_html_for_wechat(html_path: Path) -> BeautifulSoup:
    html_path = html_path.expanduser().resolve()
    if not html_path.is_file():
        raise WeChatDraftError(f"HTML file not found: {html_path}")
    document = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
    root = document.body
    if root is None:
        raise WeChatDraftError(f"HTML file has no body element: {html_path}")
    for comment in root.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
    for wrapper in list(root.select(".table-wrap,.fw-layers")):
        wrapper.unwrap()
    for tag in list(root.find_all(True)):
        classes = set(tag.get("class", []))
        old_style = str(tag.get("style", ""))
        style = ""
        if "divider" in classes and not tag.get_text(strip=True):
            tag.decompose()
            continue
        if "cover" in classes:
            style = "background:#1a1025;color:#fff;text-align:center;padding:48px 14px"
        elif "container" in classes:
            style = "padding:18px 4px"
        elif "exec-summary" in classes:
            style = "background:#fff8fa;border-left:4px solid #f68;padding:16px;margin:20px 0"
        elif "toc" in classes:
            style = "background:#f8f9fc;padding:14px;margin:18px 0"
        elif "quote-box" in classes:
            style = (
                "background:#fffbf0;border-left:3px solid #d4a017;"
                "padding:14px;margin:18px 0;font-style:italic"
            )
        elif "attr" in classes:
            style = "font-size:12px;color:#888;margin-top:6px"
        elif "insight" in classes:
            style = "background:#f0f4fb;border:1px solid #d0d8f0;padding:14px;margin:18px 0"
        elif "framework" in classes:
            style = "border:1px solid #ddd;padding:12px;margin:18px 0"
        elif "fw-layer" in classes:
            style = "display:flex;gap:4px"
        elif "lbl" in classes:
            style = "font-weight:700;color:#5a6a7e;min-width:24px"
        elif "box" in classes:
            if "pink" in classes:
                style = "padding:6px;border:1px solid #f68;color:#f68"
            elif "blue" in classes:
                style = "padding:6px;border:1px solid #6c8ebf;color:#3a5a8c"
            else:
                style = "padding:6px;border:1px solid #d4a017;color:#9a7d0a"
        elif "tl-date" in classes:
            style = "font-weight:700;color:#f68"
        elif "tl-content" in classes:
            style = "padding-left:6px;border-left:1px solid #ddd"
        elif tag.name == "h2":
            style = (
                "font-size:22px;color:#1a1a2e;margin:38px 0 14px;"
                "padding-bottom:8px;border-bottom:2px solid #e4e8ee"
            )
        elif tag.name == "h3":
            style = (
                "font-size:18px;color:#1a1a2e;margin:26px 0 12px;"
                "padding-left:10px;border-left:4px solid #f68"
            )
        elif tag.name == "p":
            style = "margin:10px 0"
        elif tag.name == "li":
            style = "margin:6px 0"
        elif tag.name == "table":
            style = "width:100%;border-collapse:collapse;font-size:13px;margin:18px 0"
        elif tag.name == "th":
            style = "background:#1a1a2e;color:#fff;padding:8px 6px"
        elif tag.name == "td" and "border-top:3px solid" in old_style:
            match = re.search(r"border-top:3px solid ([^;]+)", old_style)
            if match:
                style = (
                    "text-align:center;padding:10px 6px;"
                    f"border-top:3px solid {match.group(1).lower()}"
                )
        elif tag.name == "td":
            style = "padding:7px 6px;border-bottom:1px solid #e4e8ee"
        elif tag.name == "ol" and old_style:
            style = "padding-left:22px;line-height:2"
        elif tag.name == "hr":
            style = "margin:30px 0 18px;border-top:1px solid #ddd"
        elif tag.name == "img":
            style = "display:block;width:100%;height:auto;margin:20px auto"
        elif tag.name == "div" and "background:var(--card)" in old_style:
            style = "background:#f8f9fc;padding:14px;font-size:12px;color:#5a6a7e"
        elif tag.name == "div" and "font-size:26px" in old_style:
            color_match = re.search(r"color:([^;]+)", old_style)
            color = color_match.group(1).lower() if color_match else "#1a1a2e"
            style = f"font-size:20px;font-weight:700;color:{color}"
        attrs: dict[str, Any] = {}
        for name in ("href", "src", "alt"):
            if name in tag.attrs:
                attrs[name] = tag.attrs[name]
        if style:
            attrs["style"] = style
        tag.attrs = attrs
    wrapper = document.new_tag("section")
    wrapper["style"] = "font-size:15px;line-height:1.85;color:#1a1a2e"
    for child in list(root.contents):
        wrapper.append(child.extract())
    compact = re.sub(r">\s+<", "><", str(wrapper)).strip()
    return BeautifulSoup(compact, "html.parser")


def hybrid_asset_dir(html_path: Path) -> Path:
    config = read_json(CONFIG_FILE) if CONFIG_FILE.exists() else {}
    archive_dir = Path(config.get("archive_dir", DEFAULT_ARCHIVE_DIR)).expanduser()
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", html_path.stem, flags=re.UNICODE)
    output_dir = archive_dir / "assets" / f"{stamp}-{slug[:60].strip('-') or 'html'}"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def capture_html_blocks(
    html_path: Path,
    selectors: list[str],
    output_dir: Path,
) -> tuple[Path, list[str]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise WeChatDraftError(
            "Hybrid HTML capture requires Playwright. Install it or omit --hybrid."
        ) from exc
    document = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
    root = document.body
    if root is None:
        raise WeChatDraftError(f"HTML file has no body element: {html_path}")
    candidates: set[int] = set()
    for selector in selectors:
        try:
            candidates.update(id(tag) for tag in root.select(selector))
        except Exception as exc:
            raise WeChatDraftError(f"Invalid hybrid selector: {selector}") from exc
    selected: list[Any] = []
    selected_ids: set[int] = set()
    for tag in root.find_all(True):
        if id(tag) not in candidates:
            continue
        if any(id(parent) in selected_ids for parent in tag.parents):
            continue
        marker = f"wechat-hybrid-{len(selected) + 1}"
        tag.attrs["data-wechat-hybrid-id"] = marker
        selected.append(tag)
        selected_ids.add(id(tag))
    if not selected:
        raise WeChatDraftError(
            "Hybrid mode found no matching blocks. Pass --hybrid-selector with a CSS selector."
        )
    capture_source = output_dir / "hybrid-capture-source.html"
    capture_source.write_text(str(document), encoding="utf-8")
    captured_images: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(
                viewport={"width": 900, "height": 1600},
                device_scale_factor=2,
            )
            page.goto(capture_source.as_uri(), wait_until="networkidle")
            for index, tag in enumerate(selected, start=1):
                marker = str(tag.attrs["data-wechat-hybrid-id"])
                classes = tag.get("class", [])
                label = classes[0] if classes else tag.name
                label = re.sub(r"[^\w-]+", "-", str(label)).strip("-") or "block"
                output_path = output_dir / f"{index:02d}-{label}.png"
                page.locator(f'[data-wechat-hybrid-id="{marker}"]').screenshot(
                    path=str(output_path)
                )
                captured_images.append(str(output_path))
        finally:
            browser.close()
    for tag, image_path in zip(selected, captured_images):
        image = document.new_tag("img")
        image.attrs["src"] = image_path
        image.attrs["alt"] = tag.get_text(" ", strip=True)[:80]
        tag.replace_with(image)
    capture_source.unlink(missing_ok=True)
    hybrid_source = output_dir / "hybrid-body-source.html"
    hybrid_source.write_text(str(document), encoding="utf-8")
    return hybrid_source, captured_images


def capture_html_cover(html_path: Path, selector: str, output_path: Path) -> Path:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise WeChatDraftError(
            "HTML cover capture requires Playwright. Install it or pass --cover."
        ) from exc
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 900, "height": 600})
            page.goto(html_path.expanduser().resolve().as_uri(), wait_until="networkidle")
            cover = page.locator(selector)
            if cover.count() != 1:
                raise WeChatDraftError(
                    f"Expected one HTML cover element for selector {selector!r}, "
                    f"found {cover.count()}. Pass --cover or --cover-selector."
                )
            cover.screenshot(path=str(output_path))
        finally:
            browser.close()
    return output_path


def optimize_body_image(path: Path, temp_dir: Path) -> Path:
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png"} and path.stat().st_size < BODY_IMAGE_MAX_BYTES:
        return path
    output = temp_dir / f"{path.stem}-wechat.jpg"
    with Image.open(path) as image:
        if image.mode not in ("RGB", "L"):
            background = Image.new("RGB", image.size, "white")
            if image.mode in ("RGBA", "LA"):
                background.paste(image, mask=image.getchannel("A"))
            else:
                background.paste(image.convert("RGB"))
            image = background
        else:
            image = image.convert("RGB")
        width, height = image.size
        quality = 88
        while True:
            image.save(output, format="JPEG", quality=quality, optimize=True)
            if output.stat().st_size < BODY_IMAGE_MAX_BYTES:
                return output
            if quality > 66:
                quality -= 8
                continue
            width = int(width * 0.85)
            height = int(height * 0.85)
            if width < 320 or height < 320:
                raise WeChatDraftError(f"Unable to compress body image below 1 MB: {path}")
            image = image.resize((width, height), Image.Resampling.LANCZOS)
            quality = 84


def replace_body_images(
    soup: BeautifulSoup,
    source: ArticleSource,
    client: WeChatClient | None,
    upload: bool,
    temp_dir: Path,
) -> list[str]:
    local_images: list[str] = []
    for image in soup.find_all("img"):
        src = str(image.attrs.get("src", "")).strip()
        if not src:
            raise WeChatDraftError("An image tag is missing src.")
        parsed = urlparse(src)
        if parsed.scheme in ("http", "https"):
            if not is_official_image_url(src):
                raise WeChatDraftError(
                    "External body images are filtered by WeChat. "
                    f"Download this image locally before upload: {src}"
                )
            continue
        if parsed.scheme and parsed.scheme != "file":
            raise WeChatDraftError(f"Unsupported image URL scheme: {src}")
        local_path = resolve_relative_path(src, source.markdown_path.parent)
        if not local_path.is_file():
            raise WeChatDraftError(f"Body image not found: {local_path}")
        local_images.append(str(local_path))
        if upload:
            if client is None:
                raise WeChatDraftError("Internal error: client is required for upload.")
            upload_path = optimize_body_image(local_path, temp_dir)
            image.attrs["src"] = client.upload_content_image(upload_path)
        else:
            image.attrs["src"] = str(local_path)
    return local_images


def wrap_content(soup: BeautifulSoup) -> str:
    wrapper = soup.new_tag("section")
    wrapper.attrs[
        "style"
    ] = "font-size: 16px; line-height: 1.85; color: #333; letter-spacing: 0.02em;"
    for child in list(soup.contents):
        wrapper.append(child.extract())
    return str(wrapper)


def read_bool(metadata: dict[str, Any], key: str, default: bool = False) -> bool:
    value = metadata.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def get_existing_cover_media_id(
    client: WeChatClient, draft_media_id: str, index: int
) -> str:
    draft = client.get_draft(draft_media_id)
    news_items = draft.get("news_item", [])
    try:
        cover_media_id = str(news_items[index].get("thumb_media_id", ""))
    except IndexError as exc:
        raise WeChatDraftError(
            f"Draft {draft_media_id} has no article at index {index}."
        ) from exc
    if not cover_media_id:
        raise WeChatDraftError(
            "Existing draft has no reusable cover. Add cover metadata or pass --cover."
        )
    return cover_media_id


def resolve_cover_media_id(
    source: ArticleSource,
    client: WeChatClient | None,
    *,
    upload: bool,
    cover_override: str | None,
    cover_media_id: str | None,
    existing_draft_media_id: str | None,
    index: int,
) -> tuple[str, str]:
    if cover_media_id:
        return cover_media_id, ""
    cover = cover_override or str(source.metadata.get("cover", "")).strip()
    if cover:
        cover_path = resolve_relative_path(cover, source.markdown_path.parent)
        if not cover_path.is_file():
            raise WeChatDraftError(f"Cover image not found: {cover_path}")
        if cover_path.stat().st_size >= COVER_IMAGE_MAX_BYTES:
            raise WeChatDraftError(f"Cover image must be smaller than 10 MB: {cover_path}")
        if upload:
            if client is None:
                raise WeChatDraftError("Internal error: client is required for upload.")
            return client.upload_permanent_cover(cover_path), str(cover_path)
        return "DRY_RUN_COVER_MEDIA_ID", str(cover_path)
    if existing_draft_media_id and upload:
        if client is None:
            raise WeChatDraftError("Internal error: client is required for upload.")
        return get_existing_cover_media_id(client, existing_draft_media_id, index), ""
    raise WeChatDraftError(
        "A cover is required. Set frontmatter cover, pass --cover, or pass --cover-media-id."
    )


def wechat_text_units(value: str) -> int:
    return len(value)


def validate_article_metadata(title: str, author: str, digest: str) -> None:
    if not title:
        raise WeChatDraftError("Article title is required.")
    if wechat_text_units(title) > 32:
        raise WeChatDraftError(
            f"Article title exceeds 32 WeChat text units: {title}"
        )
    if wechat_text_units(author) > 16:
        raise WeChatDraftError("Author exceeds 16 WeChat text units.")
    if wechat_text_units(digest) > 128:
        raise WeChatDraftError("Digest exceeds 128 WeChat text units.")


def validate_article(article: PreparedArticle) -> None:
    validate_article_metadata(article.title, article.author, article.digest)
    if len(article.content) >= CONTENT_MAX_CHARS:
        raise WeChatDraftError("Rendered article content must contain fewer than 20,000 characters.")
    if len(article.content.encode("utf-8")) >= CONTENT_MAX_BYTES:
        raise WeChatDraftError("Rendered article content must be smaller than 1 MB.")


def prepare_article(
    source: ArticleSource,
    client: WeChatClient | None,
    *,
    upload: bool,
    cover_override: str | None = None,
    cover_media_id: str | None = None,
    existing_draft_media_id: str | None = None,
    index: int = 0,
    author_override: str | None = None,
) -> tuple[PreparedArticle, dict[str, Any]]:
    config: dict[str, Any] = {}
    if CONFIG_FILE.exists():
        config = read_json(CONFIG_FILE)
    metadata = source.metadata
    soup = markdown_to_soup(source)
    with tempfile.TemporaryDirectory(prefix="wechat-draft-") as temp_name:
        local_images = replace_body_images(
            soup, source, client, upload, Path(temp_name)
        )
    thumb_media_id, cover_path = resolve_cover_media_id(
        source,
        client,
        upload=upload,
        cover_override=cover_override,
        cover_media_id=cover_media_id,
        existing_draft_media_id=existing_draft_media_id,
        index=index,
    )
    article = PreparedArticle(
        title=str(metadata.get("title", "")).strip(),
        author=(
            author_override
            if author_override is not None
            else str(metadata.get("author", config.get("default_author", ""))).strip()
        ),
        digest=str(metadata.get("digest", "")).strip(),
        content=wrap_content(soup),
        content_source_url=str(metadata.get("source_url", "") or "").strip(),
        thumb_media_id=thumb_media_id,
        need_open_comment=int(read_bool(metadata, "comments")),
        only_fans_can_comment=int(read_bool(metadata, "fans_only_comments")),
        pic_crop_235_1=str(metadata.get("cover_crop_235_1", "") or "").strip(),
        pic_crop_1_1=str(metadata.get("cover_crop_1_1", "") or "").strip(),
    )
    validate_article(article)
    return article, {"body_images": local_images, "cover": cover_path}


def prepare_html_article(
    html_path: Path,
    client: WeChatClient | None,
    *,
    title: str,
    digest: str,
    upload: bool,
    cover_override: str | None = None,
    cover_media_id: str | None = None,
    cover_selector: str = ".cover",
    hybrid: bool = False,
    hybrid_selectors: list[str] | None = None,
    existing_draft_media_id: str | None = None,
    index: int = 0,
    author_override: str | None = None,
) -> tuple[ArticleSource, PreparedArticle, dict[str, Any]]:
    html_path = html_path.expanduser().resolve()
    config = load_config() if CONFIG_FILE.exists() else {}
    author = (
        author_override
        if author_override is not None
        else str(config.get("default_author", "")).strip()
    )
    validate_article_metadata(title.strip(), author, digest.strip())
    source = ArticleSource(markdown_path=html_path, metadata={}, body="")
    with tempfile.TemporaryDirectory(prefix="wechat-draft-html-") as temp_name:
        temp_dir = Path(temp_name)
        prepared_html_path = html_path
        generated_images: list[str] = []
        hybrid_source = ""
        if hybrid:
            asset_dir = hybrid_asset_dir(html_path)
            prepared_html_path, generated_images = capture_html_blocks(
                html_path,
                hybrid_selectors or list(DEFAULT_HYBRID_SELECTORS),
                asset_dir,
            )
            hybrid_source = str(prepared_html_path)
        soup = compact_html_for_wechat(prepared_html_path)
        local_images = replace_body_images(soup, source, client, upload, temp_dir)
        auto_cover = ""
        if not cover_override and not cover_media_id and not existing_draft_media_id:
            auto_cover_path = temp_dir / "html-cover.png"
            if upload:
                capture_html_cover(html_path, cover_selector, auto_cover_path)
                if client is None:
                    raise WeChatDraftError("Internal error: client is required for upload.")
                resolved_cover_media_id = client.upload_permanent_cover(auto_cover_path)
                auto_cover = f"{html_path}#{cover_selector}"
            else:
                resolved_cover_media_id = "DRY_RUN_HTML_COVER_MEDIA_ID"
                auto_cover = f"{html_path}#{cover_selector}"
        else:
            resolved_cover_media_id, auto_cover = resolve_cover_media_id(
                source,
                client,
                upload=upload,
                cover_override=cover_override,
                cover_media_id=cover_media_id,
                existing_draft_media_id=existing_draft_media_id,
                index=index,
            )
    article = PreparedArticle(
        title=title.strip(),
        author=author,
        digest=digest.strip(),
        content=re.sub(r">\s+<", "><", str(soup)).strip(),
        content_source_url="",
        thumb_media_id=resolved_cover_media_id,
        need_open_comment=0,
        only_fans_can_comment=0,
        pic_crop_235_1="",
        pic_crop_1_1="",
    )
    validate_article(article)
    return source, article, {
        "body_images": local_images,
        "generated_body_images": generated_images,
        "hybrid_source": hybrid_source,
        "cover": auto_cover,
    }


def slugify(value: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", value, flags=re.UNICODE).strip("-")
    return slug[:60] or "wechat-draft"


def archive_receipt(
    source: ArticleSource,
    article: PreparedArticle,
    operation: str,
    draft_media_id: str,
    assets: dict[str, Any],
) -> Path:
    config = load_config()
    archive_dir = Path(config.get("archive_dir", DEFAULT_ARCHIVE_DIR)).expanduser()
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    base = archive_dir / f"{stamp}-{slugify(article.title)}"
    html_path = base.with_suffix(".html")
    receipt_path = base.with_suffix(".json")
    html_path.write_text(article.content + "\n", encoding="utf-8")
    receipt = {
        "operation": operation,
        "draft_media_id": draft_media_id,
        "title": article.title,
        "source_markdown": str(source.markdown_path),
        "source_file": str(source.markdown_path),
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "html_path": str(html_path),
        "assets": assets,
        "article": asdict(article),
    }
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return receipt_path


def public_ip(_: argparse.Namespace) -> None:
    client = WeChatClient("", "")
    print(f"Generic public IP lookup: {client.public_ip()}")
    print(
        "Note: proxy routing can make api.weixin.qq.com use a different source IP. "
        "If doctor returns error 40164, add the IPv4 address reported by WeChat."
    )


def extract_wechat_observed_ip(error: WeChatAPIError) -> str:
    if error.errcode != 40164:
        return ""
    match = IPV4_PATTERN.search(str(error))
    return match.group(0) if match else ""


def doctor(_: argparse.Namespace) -> None:
    client = WeChatClient.from_config()
    print(f"Generic public IP lookup: {client.public_ip()}")
    try:
        client.get_stable_token()
    except WeChatAPIError as exc:
        observed_ip = extract_wechat_observed_ip(exc)
        if observed_ip:
            raise WeChatDraftError(
                f"WeChat sees request source IP {observed_ip}. "
                "Add this IPv4 address to the WeChat API whitelist, then rerun doctor. "
                "The generic lookup may differ because local proxy rules route domains differently."
            ) from exc
        raise
    print("Stable token: OK")
    print(f"Draft-box access: OK ({client.draft_count()} drafts)")
    print("Ready to save drafts. Final publication remains manual.")


def render(args: argparse.Namespace) -> None:
    source = parse_frontmatter(Path(args.markdown))
    article, assets = prepare_article(
        source,
        None,
        upload=False,
        cover_override=args.cover,
        cover_media_id=args.cover_media_id,
        author_override=args.author,
    )
    output = Path(args.output).expanduser() if args.output else Path("/tmp/wechat-article.html")
    output.write_text(article.content + "\n", encoding="utf-8")
    print(f"Rendered HTML: {output}")
    print(json.dumps({"title": article.title, **assets}, ensure_ascii=False, indent=2))


def create(args: argparse.Namespace) -> None:
    source = parse_frontmatter(Path(args.markdown))
    if args.dry_run:
        article, assets = prepare_article(
            source,
            None,
            upload=False,
            cover_override=args.cover,
            cover_media_id=args.cover_media_id,
            author_override=args.author,
        )
        print(json.dumps({"article": article.to_api_payload(), "assets": assets}, ensure_ascii=False, indent=2))
        return
    client = WeChatClient.from_config()
    article, assets = prepare_article(
        source,
        client,
        upload=True,
        cover_override=args.cover,
        cover_media_id=args.cover_media_id,
        author_override=args.author,
    )
    media_id = client.create_draft(article.to_api_payload())
    receipt = archive_receipt(source, article, "create", media_id, assets)
    print(f"Created WeChat draft: {article.title}")
    print(f"Draft media_id: {media_id}")
    print(f"Local receipt: {receipt}")
    print("Next: preview and publish manually in the WeChat admin console.")


def create_html(args: argparse.Namespace) -> None:
    html_path = Path(args.html)
    if args.dry_run:
        _, article, assets = prepare_html_article(
            html_path,
            None,
            title=args.title,
            digest=args.digest,
            upload=False,
            cover_override=args.cover,
            cover_media_id=args.cover_media_id,
            cover_selector=args.cover_selector,
            hybrid=args.hybrid,
            hybrid_selectors=args.hybrid_selector,
            author_override=args.author,
        )
        print(
            json.dumps(
                {"article": article.to_api_payload(), "assets": assets},
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    client = WeChatClient.from_config()
    source, article, assets = prepare_html_article(
        html_path,
        client,
        title=args.title,
        digest=args.digest,
        upload=True,
        cover_override=args.cover,
        cover_media_id=args.cover_media_id,
        cover_selector=args.cover_selector,
        hybrid=args.hybrid,
        hybrid_selectors=args.hybrid_selector,
        author_override=args.author,
    )
    try:
        media_id = client.create_draft(article.to_api_payload())
    except Exception:
        if assets.get("cover", "").endswith(f"#{args.cover_selector}"):
            try:
                client.delete_permanent_material(article.thumb_media_id)
            except Exception:
                pass
        raise
    receipt = archive_receipt(source, article, "create-html", media_id, assets)
    print(f"Created WeChat draft from HTML: {article.title}")
    print(f"Draft media_id: {media_id}")
    print(f"Local receipt: {receipt}")
    print("Next: preview and publish manually in the WeChat admin console.")


def update(args: argparse.Namespace) -> None:
    source = parse_frontmatter(Path(args.markdown))
    if args.dry_run:
        article, assets = prepare_article(
            source,
            None,
            upload=False,
            cover_override=args.cover,
            cover_media_id=args.cover_media_id or "DRY_RUN_EXISTING_COVER_MEDIA_ID",
            existing_draft_media_id=args.media_id,
            index=args.index,
            author_override=args.author,
        )
        print(json.dumps({"article": article.to_api_payload(), "assets": assets}, ensure_ascii=False, indent=2))
        return
    client = WeChatClient.from_config()
    article, assets = prepare_article(
        source,
        client,
        upload=True,
        cover_override=args.cover,
        cover_media_id=args.cover_media_id,
        existing_draft_media_id=args.media_id,
        index=args.index,
        author_override=args.author,
    )
    client.update_draft(args.media_id, args.index, article.to_api_payload())
    receipt = archive_receipt(source, article, "update", args.media_id, assets)
    print(f"Updated WeChat draft: {article.title}")
    print(f"Draft media_id: {args.media_id}")
    print(f"Local receipt: {receipt}")
    print("Next: preview and publish manually in the WeChat admin console.")


def update_html(args: argparse.Namespace) -> None:
    html_path = Path(args.html)
    if args.dry_run:
        _, article, assets = prepare_html_article(
            html_path,
            None,
            title=args.title,
            digest=args.digest,
            upload=False,
            cover_override=args.cover,
            cover_media_id=args.cover_media_id or "DRY_RUN_EXISTING_COVER_MEDIA_ID",
            cover_selector=args.cover_selector,
            hybrid=args.hybrid,
            hybrid_selectors=args.hybrid_selector,
            existing_draft_media_id=args.media_id,
            index=args.index,
            author_override=args.author,
        )
        print(
            json.dumps(
                {"article": article.to_api_payload(), "assets": assets},
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    client = WeChatClient.from_config()
    source, article, assets = prepare_html_article(
        html_path,
        client,
        title=args.title,
        digest=args.digest,
        upload=True,
        cover_override=args.cover,
        cover_media_id=args.cover_media_id,
        cover_selector=args.cover_selector,
        hybrid=args.hybrid,
        hybrid_selectors=args.hybrid_selector,
        existing_draft_media_id=args.media_id,
        index=args.index,
        author_override=args.author,
    )
    client.update_draft(args.media_id, args.index, article.to_api_payload())
    receipt = archive_receipt(source, article, "update-html", args.media_id, assets)
    print(f"Updated WeChat draft from HTML: {article.title}")
    print(f"Draft media_id: {args.media_id}")
    print(f"Local receipt: {receipt}")
    print("Next: preview and publish manually in the WeChat admin console.")


def list_drafts(args: argparse.Namespace) -> None:
    client = WeChatClient.from_config()
    data = client.list_drafts(args.offset, args.count)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print(f"Drafts: showing {data.get('item_count', 0)} of {data.get('total_count', 0)}")
    for item in data.get("item", []):
        media_id = item.get("media_id", "")
        update_time = datetime.fromtimestamp(
            int(item.get("update_time", 0))
        ).astimezone().isoformat(timespec="minutes")
        news_items = item.get("content", {}).get("news_item", [])
        title = news_items[0].get("title", "") if news_items else ""
        print(f"- {update_time} | {title} | {media_id}")


def get_draft(args: argparse.Namespace) -> None:
    client = WeChatClient.from_config()
    data = client.get_draft(args.media_id)
    print(json.dumps(data, ensure_ascii=False, indent=2))


def add_article_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("markdown", help="Markdown article source file")
    parser.add_argument("--cover", help="Override local cover image path")
    parser.add_argument("--cover-media-id", help="Reuse an existing permanent cover MediaID")
    parser.add_argument("--author", help="Override the article author")
    parser.add_argument("--dry-run", action="store_true", help="Render and validate without calling WeChat")


def add_html_article_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("html", help="HTML article source file")
    parser.add_argument("--title", required=True, help="Draft title, at most 32 characters")
    parser.add_argument("--digest", default="", help="Draft summary, at most 128 characters")
    parser.add_argument("--cover", help="Override local cover image path")
    parser.add_argument("--cover-media-id", help="Reuse an existing permanent cover MediaID")
    parser.add_argument("--cover-selector", default=".cover", help="HTML element to screenshot as the cover")
    parser.add_argument(
        "--hybrid",
        action="store_true",
        help="Capture design-heavy HTML blocks as body images before compacting",
    )
    parser.add_argument(
        "--hybrid-selector",
        action="append",
        help=(
            "CSS selector to capture in --hybrid mode; may be repeated. "
            "Defaults to .cover, .framework, .timeline, and table."
        ),
    )
    parser.add_argument("--author", help="Override the article author")
    parser.add_argument("--dry-run", action="store_true", help="Compact and validate without calling WeChat")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Save Markdown articles to a WeChat Official Account draft box."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    configure_parser = subparsers.add_parser("configure", help="Store local credentials")
    configure_parser.add_argument("--appid")
    configure_parser.add_argument("--appsecret", help="Avoid this flag when possible; it appears in shell history")
    configure_parser.add_argument("--author")
    configure_parser.add_argument("--archive-dir")
    configure_parser.set_defaults(handler=configure)

    show_config_parser = subparsers.add_parser("show-config", help="Show redacted local configuration")
    show_config_parser.set_defaults(handler=show_config)

    ip_parser = subparsers.add_parser("public-ip", help="Show the outbound public IP for the WeChat whitelist")
    ip_parser.set_defaults(handler=public_ip)

    doctor_parser = subparsers.add_parser("doctor", help="Test credentials, whitelist, and draft-box access")
    doctor_parser.set_defaults(handler=doctor)

    render_parser = subparsers.add_parser("render", help="Render a Markdown article to local HTML")
    add_article_arguments(render_parser)
    render_parser.add_argument("--output")
    render_parser.set_defaults(handler=render)

    create_parser = subparsers.add_parser("create", help="Create a new draft")
    add_article_arguments(create_parser)
    create_parser.set_defaults(handler=create)

    create_html_parser = subparsers.add_parser("create-html", help="Create a new draft from styled HTML")
    add_html_article_arguments(create_html_parser)
    create_html_parser.set_defaults(handler=create_html)

    update_parser = subparsers.add_parser("update", help="Update an existing draft")
    update_parser.add_argument("media_id", help="Existing draft MediaID")
    add_article_arguments(update_parser)
    update_parser.add_argument("--index", type=int, default=0, help="Article index inside a multi-article draft")
    update_parser.set_defaults(handler=update)

    update_html_parser = subparsers.add_parser("update-html", help="Update an existing draft from styled HTML")
    update_html_parser.add_argument("media_id", help="Existing draft MediaID")
    add_html_article_arguments(update_html_parser)
    update_html_parser.add_argument("--index", type=int, default=0, help="Article index inside a multi-article draft")
    update_html_parser.set_defaults(handler=update_html)

    list_parser = subparsers.add_parser("list", help="List recent drafts")
    list_parser.add_argument("--offset", type=int, default=0)
    list_parser.add_argument("--count", type=int, choices=range(1, 21), default=10)
    list_parser.add_argument("--json", action="store_true")
    list_parser.set_defaults(handler=list_drafts)

    get_parser = subparsers.add_parser("get", help="Inspect one draft")
    get_parser.add_argument("media_id")
    get_parser.set_defaults(handler=get_draft)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.handler(args)
    except WeChatDraftError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        print(f"Network error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
