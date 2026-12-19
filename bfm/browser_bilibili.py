from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlencode, urlparse

from .bilibili import BilibiliApiError, BilibiliClient, BilibiliItem, MIXIN_KEY_ENC_TAB


class BrowserBilibiliClient:
    def __init__(
        self,
        *,
        profile_dir: Path,
        channel: str = "chrome",
        headless: bool = False,
        timeout_seconds: int = 15,
        user_agent: str,
        start_wait_seconds: int = 0,
    ) -> None:
        self.profile_dir = profile_dir
        self.channel = channel
        self.headless = headless
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent
        self.start_wait_seconds = start_wait_seconds
        self._playwright = None
        self._context = None
        self._page = None
        self._mixin_key: str | None = None
        self._mapper = BilibiliClient(user_agent=user_agent, timeout_seconds=timeout_seconds)

    def close(self) -> None:
        context, driver = self._context, self._playwright
        self._context = self._page = self._playwright = None
        self._mixin_key = None
        try:
            if context:
                context.close()
        finally:
            if driver:
                driver.stop()

    def fetch_videos(self, mid: str, *, page_size: int = 10, author_name: str = "") -> list[BilibiliItem]:
        payload = self._get_json(
            "https://api.bilibili.com/x/space/wbi/arc/search",
            {
                "mid": mid,
                "pn": 1,
                "ps": page_size,
                "tid": 0,
                "order": "pubdate",
                "platform": "web",
                "web_location": 1550101,
            },
            referer=f"https://space.bilibili.com/{mid}/video",
            sign_wbi=True,
        )
        videos = (((payload.get("data") or {}).get("list") or {}).get("vlist") or [])
        return [self._mapper._video_item(video, mid, author_name) for video in videos if video.get("bvid")]

    def fetch_articles(self, mid: str, *, page_size: int = 10, author_name: str = "") -> list[BilibiliItem]:
        payload = self._get_json(
            "https://api.bilibili.com/x/space/wbi/article",
            {
                "mid": mid,
                "pn": 1,
                "ps": page_size,
                "sort": "publish_time",
                "web_location": 333.999,
            },
            referer=f"https://space.bilibili.com/{mid}/article",
            sign_wbi=True,
        )
        data = payload.get("data") or {}
        articles = data.get("articles") or data.get("list") or []
        return [self._mapper._article_item(article, mid, author_name) for article in articles if self._mapper._article_id(article)]

    def fetch_opuses(self, mid: str, *, page_size: int = 10, author_name: str = "") -> list[BilibiliItem]:
        payload = self._get_json(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space",
            {
                "host_mid": mid,
                "features": "itemOpusStyle,listOnlyfans,opusBigCover,onlyfansVote,decorationCard",
                "web_location": 333.999,
            },
            referer=f"https://space.bilibili.com/{mid}/dynamic",
            sign_wbi=False,
        )
        items = ((payload.get("data") or {}).get("items") or [])[:page_size]
        opuses = [self._mapper._opus_item(item, mid, author_name) for item in items]
        return [item for item in opuses if item is not None]

    def resolve_opus_author(self, opus_id: str) -> dict[str, str]:
        payload = self._get_json(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail",
            {"id": opus_id},
            referer=f"https://www.bilibili.com/opus/{opus_id}",
            sign_wbi=False,
        )
        return self._mapper._author_from_dynamic_detail(payload)

    def _get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        referer: str,
        sign_wbi: bool,
        allow_codes: set[int] | None = None,
    ) -> dict[str, Any]:
        page = self._ensure_page(referer)
        query = dict(params or {})
        if sign_wbi:
            query = self._sign_wbi(query)
        full_url = url if not query else f"{url}?{urlencode(query)}"
        result = self._browser_fetch(page, full_url)
        if result["status"] == 412:
            page.goto(referer, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            result = self._browser_fetch(page, full_url)
        if result["status"] >= 400:
            raise BilibiliApiError(f"浏览器请求失败：HTTP {result['status']} {result['text'][:200]}")
        payload = json.loads(result["text"])
        code = payload.get("code", 0)
        if code != 0 and code not in (allow_codes or set()):
            message = payload.get("message") or payload.get("msg") or "unknown error"
            raise BilibiliApiError(f"Bilibili API failed: code={code}, message={message}")
        return payload

    def _browser_fetch(self, page, url: str) -> dict[str, Any]:
        return page.evaluate(
            """
            async (url) => {
              const response = await fetch(url, {
                credentials: 'include',
                headers: { 'Accept': 'application/json, text/plain, */*' }
              });
              return { status: response.status, text: await response.text() };
            }
            """,
            url,
        )

    def _ensure_page(self, referer: str):
        if self._page and not self._page.is_closed():
            return self._page
        if self._playwright:
            self.close()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("浏览器模式需要先安装 Playwright：python -m pip install playwright && python -m playwright install chromium") from exc

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = sync_playwright().start()
        launch_options = {
            "headless": self.headless,
            "user_agent": self.user_agent,
            "viewport": {"width": 1280, "height": 800},
        }
        if self.channel:
            launch_options["channel"] = self.channel
        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                str(self.profile_dir),
                **launch_options,
            )
        except Exception:
            if launch_options.pop("channel", None):
                self._context = self._playwright.chromium.launch_persistent_context(
                    str(self.profile_dir),
                    **launch_options,
                )
            else:
                raise
        self._context.set_default_timeout(self.timeout_seconds * 1000)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._page.goto(referer, wait_until="domcontentloaded")
        if self.start_wait_seconds > 0:
            print(f"浏览器已打开，等待 {self.start_wait_seconds} 秒后继续读取。")
            self._page.wait_for_timeout(self.start_wait_seconds * 1000)
        return self._page

    def _sign_wbi(self, params: dict[str, Any]) -> dict[str, Any]:
        signed = {key: str(value) for key, value in params.items() if value is not None}
        signed["wts"] = str(int(time.time()))
        mixin_key = self._get_mixin_key()
        filtered = {
            key: "".join(ch for ch in value if ch not in "!'()*")
            for key, value in sorted(signed.items())
        }
        query = urlencode(filtered, quote_via=quote)
        filtered["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
        return filtered

    def _get_mixin_key(self) -> str:
        if self._mixin_key:
            return self._mixin_key
        payload = self._get_json(
            "https://api.bilibili.com/x/web-interface/nav",
            referer="https://www.bilibili.com/",
            sign_wbi=False,
            allow_codes={-101},
        )
        wbi_img = ((payload.get("data") or {}).get("wbi_img") or {})
        img_key = self._file_stem(wbi_img.get("img_url") or "")
        sub_key = self._file_stem(wbi_img.get("sub_url") or "")
        if not img_key or not sub_key:
            raise BilibiliApiError("浏览器模式没有拿到 WBI 密钥，请确认浏览器能正常打开 B 站。")
        raw = img_key + sub_key
        self._mixin_key = "".join(raw[index] for index in MIXIN_KEY_ENC_TAB if index < len(raw))[:32]
        return self._mixin_key

    def _file_stem(self, url: str) -> str:
        path = PurePosixPath(urlparse(url).path)
        return path.stem
