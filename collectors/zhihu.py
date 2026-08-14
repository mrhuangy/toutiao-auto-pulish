"""
知乎热榜采集器
通过多种策略获取知乎热榜数据
"""
import json
import logging
import re
import requests
from fake_useragent import UserAgent

from .base import BaseCollector, Topic

logger = logging.getLogger(__name__)


class ZhihuCollector(BaseCollector):
    """知乎热榜采集"""

    PAGE_URL = "https://www.zhihu.com/hot"
    # 备用 API（无需认证）
    ALT_API = "https://api.zhihu.com/topstory/hot-lists/total?limit=50"

    def __init__(self):
        super().__init__(source_name="知乎热榜")
        self.ua = UserAgent()
        self.session = requests.Session()
        self.session.cookies.set("_zap", "1", domain=".zhihu.com")

    def fetch_topics(self) -> list[Topic]:
        """获取知乎热榜（多策略降级）"""
        topics = []

        # 策略1: 使用 Session + 完整浏览器 headers
        topics = self._try_api_with_session()
        if topics:
            return topics

        # 策略2: 抓取页面 HTML 再解析
        topics = self._try_page_scrape()
        if topics:
            return topics

        # 策略3: 备用 API
        topics = self._try_alt_api()
        return topics

    def _try_api_with_session(self) -> list[Topic]:
        """使用带 Session 的 API 请求"""
        topics = []
        try:
            headers = {
                "User-Agent": self.ua.chrome,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip, deflate, br",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Upgrade-Insecure-Requests": "1",
            }

            # 先访问首页获取 cookie
            self.session.get("https://www.zhihu.com", headers=headers, timeout=10)

            # 再请求热榜页面
            resp = self.session.get(self.PAGE_URL, headers=headers, timeout=15)
            resp.raise_for_status()

            topics = self._parse_from_initial_state_v2(resp.text)
            if not topics:
                topics = self._parse_from_html_elements(resp.text)

            logger.info(f"知乎热榜(Session): 采集到 {len(topics)} 条话题")
        except Exception as e:
            logger.debug(f"知乎 Session 方式失败: {e}")

        return topics

    def _try_page_scrape(self) -> list[Topic]:
        """直接抓取页面"""
        topics = []
        try:
            headers = {
                "User-Agent": self.ua.chrome,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
            resp = requests.get(self.PAGE_URL, headers=headers, timeout=15)
            resp.raise_for_status()

            topics = self._parse_from_initial_state_v2(resp.text)
            if not topics:
                topics = self._parse_from_html_elements(resp.text)

            logger.info(f"知乎热榜(页面): 采集到 {len(topics)} 条话题")
        except Exception as e:
            logger.debug(f"知乎页面抓取失败: {e}")

        return topics

    def _try_alt_api(self) -> list[Topic]:
        """使用备用 API"""
        topics = []
        try:
            headers = {
                "User-Agent": self.ua.chrome,
                "Accept": "application/json",
                "Referer": "https://www.zhihu.com/",
            }
            resp = requests.get(self.ALT_API, headers=headers, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                hot_list = data.get("data", [])
                for idx, item in enumerate(hot_list):
                    target = item.get("target", {})
                    title = target.get("title", "")
                    if not title:
                        continue
                    topics.append(self._make_topic(
                        title=title.strip(),
                        url=f"https://www.zhihu.com/question/{target.get('id', '')}",
                        rank=idx + 1,
                        description=target.get("excerpt", "").strip()
                    ))
                logger.info(f"知乎热榜(备用API): 采集到 {len(topics)} 条话题")
        except Exception as e:
            logger.debug(f"知乎备用 API 失败: {e}")

        return topics

    def _parse_from_initial_state_v2(self, html: str) -> list[Topic]:
        """从多种格式的 INITIAL_STATE 中提取数据"""
        topics = []
        try:
            # 匹配多种可能的 script 标签格式
            patterns = [
                r'<script id="js-initialData" type="text/json">(.*?)</script>',
                r'window\.__INITIAL_STATE__\s*=\s*({.*?});',
            ]

            json_data = None
            for pattern in patterns:
                match = re.search(pattern, html, re.DOTALL)
                if match:
                    json_data = json.loads(match.group(1))
                    break

            if not json_data:
                return topics

            # 尝试多种可能的数据路径
            hot_list = (
                json_data.get("initialState", {}).get("topstory", {}).get("hotList", [])
                or json_data.get("topstory", {}).get("hotList", [])
                or []
            )

            for idx, item in enumerate(hot_list):
                target = item.get("target", {})
                title = (target.get("titleArea", {}).get("text", "")
                         or target.get("title", ""))
                if not title:
                    continue

                excerpt = (target.get("excerptArea", {}).get("text", "")
                           or target.get("excerpt", ""))
                metrics = target.get("metricsArea", {}).get("text", "")

                topics.append(self._make_topic(
                    title=title.strip(),
                    hot_value=self._parse_zhihu_hot(metrics),
                    url=f"https://www.zhihu.com/question/{target.get('id', '')}",
                    rank=idx + 1,
                    description=excerpt.strip()
                ))
        except Exception as e:
            logger.debug(f"INITIAL_STATE 解析失败: {e}")

        return topics

    def _parse_from_html_elements(self, html: str) -> list[Topic]:
        """从 HTML 元素中提取"""
        from bs4 import BeautifulSoup
        topics = []
        soup = BeautifulSoup(html, "lxml")

        # 尝试多种可能的选择器
        selectors = [".HotList-item", ".HotItem", '[class*="HotItem"]',
                     '[class*="hot-item"]', '[data-id]']
        items = []
        for sel in selectors:
            items = soup.select(sel)
            if items:
                break

        for idx, item in enumerate(items):
            title_elem = (item.select_one("h2") or item.select_one('[class*="title"]')
                         or item.select_one("a"))
            if not title_elem:
                continue

            title = title_elem.get_text(strip=True)
            if not title or len(title) < 2:
                continue

            link = item.select_one("a")
            url = ""
            if link and link.get("href"):
                href = link["href"]
                url = f"https://www.zhihu.com{href}" if href.startswith("/") else href

            topics.append(self._make_topic(title=title, url=url, rank=idx + 1))

        return topics

    def _parse_zhihu_hot(self, metrics_text: str) -> int:
        try:
            match = re.search(r'([\d,.]+)\s*万?\s*热度', str(metrics_text))
            if match:
                val = float(match.group(1).replace(",", ""))
                if "万" in str(metrics_text):
                    val *= 10000
                return int(val)
        except (ValueError, TypeError):
            pass
        return 0
