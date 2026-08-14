"""
百度热搜采集器
URL: https://top.baidu.com/board?tab=realtime
"""
import logging
import re
import requests
from fake_useragent import UserAgent

from .base import BaseCollector, Topic

logger = logging.getLogger(__name__)


class BaiduCollector(BaseCollector):
    """百度热搜榜采集"""

    URL = "https://top.baidu.com/board?tab=realtime"

    def __init__(self):
        super().__init__(source_name="百度热搜")
        self.ua = UserAgent()

    def fetch_topics(self) -> list[Topic]:
        """获取百度热搜榜"""
        topics = []
        try:
            headers = {
                "User-Agent": self.ua.random,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }

            resp = requests.get(self.URL, headers=headers, timeout=15)
            resp.raise_for_status()
            html = resp.text

            # 从 HTML 中提取热搜数据（多策略）
            import json

            # 策略1: Vue SSR 渲染的数据（当前百度热搜格式）
            # 格式: <!--s-data:{"tabBoard":[...],...}-->
            data = self._extract_vue_ssr_data(html)
            if data:
                topics = self._parse_from_vue_data(data)

            # 策略2: window.__INITIAL_STATE__ 格式（旧版）
            if not topics:
                pattern = r'window\.__INITIAL_STATE__\s*=\s*({.*?});'
                match = re.search(pattern, html, re.DOTALL)
                if match:
                    data = json.loads(match.group(1))
                    topics = self._parse_from_init_state(data)

            # 策略3: HTML 直接解析
            if not topics:
                topics = self._parse_from_html(html)

            logger.info(f"百度热搜: 采集到 {len(topics)} 条话题")
        except Exception as e:
            logger.error(f"百度热搜采集失败: {e}")

        return topics[:50]

    def _extract_vue_ssr_data(self, html: str) -> dict | None:
        """从 Vue SSR 注释中提取数据 <!--s-data:{...}-->"""
        import json
        try:
            pattern = r'<!--s-data:(.*?)-->'
            match = re.search(pattern, html, re.DOTALL)
            if match:
                return json.loads(match.group(1))
        except (json.JSONDecodeError, Exception) as e:
            logger.debug(f"Vue SSR 数据解析失败: {e}")
        return None

    def _parse_from_vue_data(self, data: dict) -> list[Topic]:
        """从 Vue SSR 数据中解析热搜话题"""
        topics = []
        try:
            # Vue SSR 数据结构: {cards: [{component: "...", content: [...]}]}
            cards = data.get("cards", [])
            for card in cards:
                if card.get("component") != "textList":
                    continue
                content_list = card.get("content", [])
                for idx, item in enumerate(content_list):
                    title = item.get("word", "").strip()
                    if not title:
                        continue

                    hot_score = item.get("hotScore", "0")
                    hot_value = self._parse_hot_score(hot_score)
                    url = item.get("url", "") or item.get("appUrl", "")

                    topic = self._make_topic(
                        title=title,
                        hot_value=hot_value,
                        url=url,
                        rank=idx + 1,
                        description=item.get("desc", "")
                    )
                    topics.append(topic)
        except Exception as e:
            logger.debug(f"Vue 数据解析失败: {e}")
        return topics

    def _parse_from_init_state(self, data: dict) -> list[Topic]:
        """从 __INITIAL_STATE__ 格式解析话题"""
        topics = []
        try:
            cards = data.get("data", {}).get("cards", [])
            for card in cards:
                content_list = card.get("content", [])
                for item in content_list:
                    title = item.get("word", "").strip()
                    if not title:
                        continue
                    hot_score = item.get("hotScore", "0")
                    hot_value = self._parse_hot_score(hot_score)
                    url = item.get("url", "") or item.get("appUrl", "")
                    topics.append(self._make_topic(
                        title=title,
                        hot_value=hot_value,
                        url=url,
                        rank=item.get("index", 0),
                        description=item.get("desc", "")
                    ))
        except Exception as e:
            logger.debug(f"INIT_STATE 解析失败: {e}")
        return topics

    def _parse_from_html(self, html: str) -> list[Topic]:
        """备用：从 HTML 直接解析热搜条目"""
        topics = []
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")

        # 新版百度热搜 HTML 结构
        items = soup.select('a.c-text-item')
        if not items:
            items = soup.select('.category-wrap_iQLoo .content_1YWBm')

        for idx, item in enumerate(items):
            title_elem = (item.select_one('.item-word span')
                         or item.select_one('.c-single-text-ellipsis')
                         or item.select_one('[class*="word"]'))
            if not title_elem:
                continue
            title = title_elem.get_text(strip=True)
            if not title or len(title) < 2:
                continue

            url = item.get("href", "")
            hot_elem = item.select_one('[class*="hot-index"]')
            hot_value = 0
            if hot_elem:
                hot_text = hot_elem.get_text(strip=True)
                hot_value = self._parse_hot_score(hot_text)

            topics.append(self._make_topic(
                title=title,
                url=url,
                rank=idx + 1,
                hot_value=hot_value
            ))
        return topics

    def _parse_hot_score(self, score: str) -> int:
        """解析热度分"""
        try:
            num = re.search(r'[\d.]+', str(score))
            if num:
                val = float(num.group())
                if "万" in str(score):
                    val *= 10000
                return int(val)
        except (ValueError, TypeError):
            pass
        return 0
