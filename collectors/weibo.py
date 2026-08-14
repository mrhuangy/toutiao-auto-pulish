"""
微博热搜采集器
API: https://weibo.com/ajax/side/hotSearch
"""
import logging
import requests
from fake_useragent import UserAgent

from .base import BaseCollector, Topic

logger = logging.getLogger(__name__)


class WeiboCollector(BaseCollector):
    """微博热搜榜采集"""

    API_URL = "https://weibo.com/ajax/side/hotSearch"

    def __init__(self):
        super().__init__(source_name="微博热搜")
        self.ua = UserAgent()

    def fetch_topics(self) -> list[Topic]:
        """获取微博热搜榜"""
        topics = []
        try:
            headers = {
                "User-Agent": self.ua.random,
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://weibo.com/",
                "X-Requested-With": "XMLHttpRequest",
            }

            resp = requests.get(self.API_URL, headers=headers, timeout=15)
            resp.raise_for_status()

            data = resp.json()
            realtime = data.get("data", {}).get("realtime", [])

            for idx, item in enumerate(realtime):
                title = item.get("word", "").strip()
                if not title or item.get("is_ad", False):
                    continue

                # 微博热度值格式: "1234567" 或 "123.4万"
                raw_hot = str(item.get("raw_hot", 0))
                hot_value = self._parse_hot_value(raw_hot)

                url = item.get("url", "")
                if url and not url.startswith("http"):
                    url = f"https://s.weibo.com{url}"

                topic = self._make_topic(
                    title=title,
                    hot_value=hot_value,
                    url=url,
                    rank=idx + 1,
                    description=self._get_label(item)
                )
                topics.append(topic)

            logger.info(f"微博热搜: 采集到 {len(topics)} 条话题")
        except Exception as e:
            logger.error(f"微博热搜采集失败: {e}")

        return topics

    def _parse_hot_value(self, raw: str) -> int:
        """解析热度值为整数"""
        try:
            if "万" in raw:
                return int(float(raw.replace("万", "")) * 10000)
            return int(raw)
        except (ValueError, TypeError):
            return 0

    def _get_label(self, item: dict) -> str:
        """获取话题标签"""
        # 微博的话题可能带有 icon 描述，如 "热"、"沸"、"新"、"爆"
        label = item.get("label_name", "")
        return label if label else ""
