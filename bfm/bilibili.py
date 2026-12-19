from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MIXIN_KEY_ENC_TAB = [
    46,
    47,
    18,
    2,
    53,
    8,
    23,
    32,
    15,
    50,
    10,
    31,
    58,
    3,
    45,
    35,
    27,
    43,
    5,
    49,
    33,
    9,
    42,
    19,
    29,
    28,
    14,
    39,
    12,
    38,
    41,
    13,
    37,
    48,
    7,
    16,
    24,
    55,
    40,
    61,
    26,
    17,
    0,
    1,
    60,
    51,
    30,
    4,
    22,
    25,
    54,
    21,
    56,
    59,
    6,
    63,
    57,
    62,
    11,
    36,
    20,
    34,
    44,
    52,
]


@dataclass(frozen=True)
class BilibiliItem:
    kind: str
    item_id: str
    title: str
    url: str
    published_at: int
    author_mid: str
    author_name: str
    description: str = ""
    cover_url: str = ""


class BilibiliApiError(RuntimeError):
    pass


class BilibiliClient:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout_seconds: int = 15,
        cookie: str = "",
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.cookie = cookie
        self._mixin_key: str | None = None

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
        return [self._video_item(video, mid, author_name) for video in videos if video.get("bvid")]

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
        return [self._article_item(article, mid, author_name) for article in articles if self._article_id(article)]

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
        opuses = [self._opus_item(item, mid, author_name) for item in items]
        return [item for item in opuses if item is not None]

    def resolve_opus_author(self, opus_id: str) -> dict[str, str]:
        payload = self._get_json(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail",
            {"id": opus_id},
            referer=f"https://www.bilibili.com/opus/{opus_id}",
            sign_wbi=False,
        )
        return self._author_from_dynamic_detail(payload)

    def _video_item(self, video: dict[str, Any], mid: str, author_name: str) -> BilibiliItem:
        bvid = str(video["bvid"])
        return BilibiliItem(
            kind="video",
            item_id=bvid,
            title=str(video.get("title") or "未命名视频"),
            url=f"https://www.bilibili.com/video/{bvid}",
            published_at=int(video.get("created") or video.get("pubdate") or 0),
            author_mid=mid,
            author_name=author_name or str(video.get("author") or mid),
            description=str(video.get("description") or ""),
            cover_url=str(video.get("pic") or ""),
        )

    def _article_item(self, article: dict[str, Any], mid: str, author_name: str) -> BilibiliItem:
        cvid = self._article_id(article)
        title = article.get("title") or article.get("name") or "未命名专栏"
        published_at = article.get("publish_time") or article.get("ctime") or article.get("mtime") or 0
        summary = article.get("summary") or article.get("desc") or ""
        cover = article.get("image_url") or article.get("banner_url") or ""
        return BilibiliItem(
            kind="article",
            item_id=f"cv{cvid}",
            title=str(title),
            url=f"https://www.bilibili.com/read/cv{cvid}",
            published_at=int(published_at),
            author_mid=mid,
            author_name=author_name or str(article.get("author_name") or mid),
            description=str(summary),
            cover_url=str(cover),
        )

    def _article_id(self, article: dict[str, Any]) -> str:
        value = article.get("cvid") or article.get("id") or article.get("cv_id")
        return str(value) if value else ""

    def _opus_item(self, item: dict[str, Any], mid: str, author_name: str) -> BilibiliItem | None:
        item_type = str(item.get("type") or "")
        if item_type in {"DYNAMIC_TYPE_AV", "DYNAMIC_TYPE_FORWARD"}:
            return None

        modules = item.get("modules") or {}
        author = modules.get("module_author") or {}
        dynamic = modules.get("module_dynamic") or {}
        major = dynamic.get("major") or {}
        opus = major.get("opus") or {}
        article = major.get("article") or {}
        desc = dynamic.get("desc") or {}

        dynamic_id = str(item.get("id_str") or item.get("id") or "")
        if not dynamic_id:
            return None
        title = (
            opus.get("title")
            or article.get("title")
            or desc.get("text")
            or f"图文动态 {dynamic_id}"
        )
        summary = opus.get("summary") or article.get("desc") or desc.get("text") or ""
        jump_url = opus.get("jump_url") or article.get("jump_url") or ""
        if jump_url.startswith("//"):
            jump_url = "https:" + jump_url
        if not jump_url:
            jump_url = f"https://www.bilibili.com/opus/{dynamic_id}"

        return BilibiliItem(
            kind="opus",
            item_id=f"opus:{dynamic_id}",
            title=str(title).strip() or f"图文动态 {dynamic_id}",
            url=str(jump_url),
            published_at=int(author.get("pub_ts") or item.get("pub_ts") or 0),
            author_mid=mid,
            author_name=author_name or str(author.get("name") or mid),
            description=str(summary),
            cover_url="",
        )

    def _author_from_dynamic_detail(self, payload: dict[str, Any]) -> dict[str, str]:
        data = payload.get("data") or {}
        item = data.get("item") or data.get("card") or data
        modules = item.get("modules") or {}
        author = modules.get("module_author") or item.get("user") or {}
        mid = str(author.get("mid") or author.get("uid") or "")
        name = str(author.get("name") or author.get("uname") or "")
        if not mid:
            raise BilibiliApiError("没有从 opus 详情里解析到作者 MID")
        return {"mid": mid, "name": name}

    def _get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        referer: str,
        sign_wbi: bool,
        allow_codes: set[int] | None = None,
    ) -> dict[str, Any]:
        query = dict(params or {})
        if sign_wbi:
            query = self._sign_wbi(query)

        full_url = url if not query else f"{url}?{urlencode(query)}"
        request = Request(full_url, headers=self._headers(referer))
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            hint = "；如果是 412，通常是 B 站风控，请在 config.json 填入浏览器 Cookie 后重试"
            raise BilibiliApiError(f"HTTP {exc.code} {exc.reason}: {body[:200]}{hint}") from exc
        except URLError as exc:
            raise BilibiliApiError(f"网络请求失败：{exc.reason}") from exc
        payload = json.loads(raw)
        code = payload.get("code", 0)
        if code != 0 and code not in (allow_codes or set()):
            message = payload.get("message") or payload.get("msg") or "unknown error"
            if code in {-352, -799}:
                message += "；通常是请求频率或风控问题，可以稍后重试，或在 config.json 填入浏览器 Cookie"
            raise BilibiliApiError(f"Bilibili API failed: code={code}, message={message}")
        return payload

    def _headers(self, referer: str) -> dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Referer": referer,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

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
        data = payload.get("data") or {}
        wbi_img = data.get("wbi_img") or {}
        img_key = self._file_stem(wbi_img.get("img_url") or "")
        sub_key = self._file_stem(wbi_img.get("sub_url") or "")
        if not img_key or not sub_key:
            raise BilibiliApiError("Bilibili WBI keys not found; try adding a browser cookie in config.json.")

        raw = img_key + sub_key
        self._mixin_key = "".join(raw[index] for index in MIXIN_KEY_ENC_TAB if index < len(raw))[:32]
        return self._mixin_key

    def _file_stem(self, url: str) -> str:
        path = PurePosixPath(urlparse(url).path)
        return path.stem


def parse_cookie_header(cookie: str) -> dict[str, str]:
    return dict(parse_qsl(cookie.replace("; ", "&").replace(";", "&"), keep_blank_values=True))
