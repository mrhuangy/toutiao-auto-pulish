"""Toutiao hot-board collector.

The public hot-board page is used instead of private creator APIs. The page
has changed shape several times, so the parser deliberately accepts common
JSON field names and keeps unknown records out of the topic list.
"""
import json
import logging
import re

import requests

from .base import BaseCollector, Topic

logger = logging.getLogger(__name__)


class ToutiaoCollector(BaseCollector):
    SOURCE_NAME = "头条热榜"
    HOT_BOARD_URL = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"

    def __init__(self, url: str = None):
        super().__init__(self.SOURCE_NAME)
        self.url = url or self.HOT_BOARD_URL

    def fetch_topics(self) -> list[Topic]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        try:
            response = requests.get(self.url, headers=headers, timeout=15)
            response.raise_for_status()
            topics = self._parse_html(response.text)
            logger.info("头条热榜: 采集到 %s 条话题", len(topics))
            return topics
        except requests.RequestException as exc:
            logger.error("头条热榜请求失败: %s", exc)
        except Exception as exc:
            logger.error("头条热榜解析失败: %s", exc)
        return []

    def _parse_html(self, html: str) -> list[Topic]:
        records = []
        for match in re.finditer(
            r"<script[^>]*>(\{.*?\})</script>", html, flags=re.DOTALL
        ):
            try:
                records.append(json.loads(match.group(1)))
            except json.JSONDecodeError:
                continue

        # Also accept JSON embedded in escaped/known state assignments.
        for pattern in (
            r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;",
            r"window\.__NEXT_DATA__\s*=\s*(\{.*?\})\s*;",
        ):
            for match in re.finditer(pattern, html, flags=re.DOTALL):
                try:
                    records.append(json.loads(match.group(1)))
                except json.JSONDecodeError:
                    continue

        candidates = []
        for record in records:
            self._collect_records(record, candidates)
        return self._records_to_topics(candidates)

    def _collect_records(self, value, output: list[dict]):
        if isinstance(value, dict):
            title = value.get("title") or value.get("word") or value.get("name")
            if isinstance(title, str) and title.strip():
                hot = self._number(value, "hot_value", "hotValue", "hot", "heat")
                if hot or any(k in value for k in ("rank", "position", "hot_value", "hotValue")):
                    output.append(value)
            for child in value.values():
                self._collect_records(child, output)
        elif isinstance(value, list):
            for child in value:
                self._collect_records(child, output)

    def _records_to_topics(self, records: list[dict]) -> list[Topic]:
        topics = []
        seen = set()
        for index, item in enumerate(records, 1):
            title = str(item.get("title") or item.get("word") or item.get("name") or "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            rank = self._number(item, "rank", "position", "index") or index
            hot = self._number(item, "hot_value", "hotValue", "hot", "heat")
            growth = self._number(
                item, "growth_value", "growthValue", "increase", "incr",
                "hot_value_change", "hotValueChange", "trend_value",
            )
            growth_rank = self._number(item, "growth_rank", "growthRank", "rise_rank", "riseRank")
            trending = bool(growth or growth_rank or item.get("is_rise") or item.get("isRise"))
            description = str(item.get("description") or item.get("desc") or "").strip()
            if trending:
                description = f"上升中{(' | ' + description) if description else ''}"
            topics.append(self._make_topic(
                title=title,
                hot_value=int(hot),
                url=str(item.get("url") or f"https://www.toutiao.com/search/?keyword={title}"),
                rank=int(rank),
                description=description,
                growth_value=growth,
                growth_rank=int(growth_rank),
                is_trending=trending,
            ))
        return topics

    @staticmethod
    def _number(item: dict, *keys: str) -> float:
        for key in keys:
            value = item.get(key)
            if value in (None, ""):
                continue
            try:
                return float(str(value).replace(",", ""))
            except (ValueError, TypeError):
                continue
        return 0.0
