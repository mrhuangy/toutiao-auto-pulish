"""
抖音热榜采集器

API: https://www.douyin.com/aweme/v1/web/hot/search/list/
关键: 必须使用移动端 UA，否则返回 "Unsupported path (Janus)" 错误
"""

import logging
import re
from typing import Optional

import requests

from .base import BaseCollector, Topic

logger = logging.getLogger(__name__)

# 抖音话题分类标签映射
SENTENCE_TAG_MAP = {
    0: "综合",
    10000: "春日",
    20002: "情感",
    2012: "演唱会",
    5000: "娱乐",
    30001: "体育",
    30002: "社会",
    30003: "科技",
    30004: "财经",
    30005: "国际",
    40000: "游戏",
}


class DouyinCollector(BaseCollector):
    """抖音热榜采集器"""

    SOURCE_NAME = "抖音热榜"

    # 参考抖音 App 的 User-Agent
    MOBILE_UA = (
        "com.ss.android.ugc.aweme/190300 (Linux; U; Android 12; zh_CN; "
        "SM-G9880; Build/SP1A.210812.016; Cronet/TTNetVersion:"
        "bd1f2f97 2023-11-21 QuicVersion:40f7ac3f 2023-11-15)"
    )

    HOT_SEARCH_API = "https://www.douyin.com/aweme/v1/web/hot/search/list/"

    def __init__(self):
        super().__init__(self.SOURCE_NAME)

    def fetch_topics(self) -> list[Topic]:
        """获取抖音热榜数据"""
        topics: list[Topic] = []

        try:
            headers = {
                "User-Agent": self.MOBILE_UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": "https://www.douyin.com/hot",
            }

            logger.info("正在请求抖音热榜 API...")
            resp = requests.get(
                self.HOT_SEARCH_API,
                headers=headers,
                timeout=15,
            )

            logger.info(f"抖音 API 响应状态码: {resp.status_code}")

            if resp.status_code != 200:
                logger.error(f"抖音 API 返回非 200 状态码: {resp.status_code}")
                return topics

            data = resp.json()

            # 解析 word_list (热搜榜)
            word_list = data.get("data", {}).get("word_list", [])
            logger.info(f"抖音 word_list 获取到 {len(word_list)} 条")

            for item in word_list:
                title = item.get("word", "").strip()
                if not title:
                    continue

                hot_value_raw = item.get("hot_value", 0)
                hot_value = int(hot_value_raw) if hot_value_raw else 0
                growth_value = self._get_growth_value(item)

                # 话题标签 (sentence_tag 可能是 int 或 dict)
                tag_id = item.get("sentence_tag", 0)
                if isinstance(tag_id, dict):
                    tag_name = tag_id.get("name", "")
                    tag_id = tag_id.get("id", 0)
                else:
                    tag_name = SENTENCE_TAG_MAP.get(tag_id, "")

                # 标签 (label 为 1 表示新/热标签)
                label = item.get("label", 0)
                label_map = {1: "热", 2: "新", 3: "爆"}
                label_text = label_map.get(label, "")

                description_parts = []
                if tag_name:
                    description_parts.append(tag_name)
                if label_text:
                    description_parts.append(label_text)

                # 视频数量
                video_count = item.get("video_count", 0)
                if video_count:
                    description_parts.append(f"相关视频{video_count}个")

                description = " | ".join(description_parts)

                # 构建链接
                url = f"https://www.douyin.com/search/{title}" if title else ""

                topic = self._make_topic(
                    title=title,
                    hot_value=hot_value,
                    url=url,
                    rank=item.get("position", 0) or 0,
                    description=description,
                    growth_value=growth_value,
                    is_trending=bool(growth_value or label == 2),
                )
                topics.append(topic)

            # 也解析 trending_list (上升热点)
            trending_list = data.get("data", {}).get("trending_list", [])
            logger.info(f"抖音 trending_list 获取到 {len(trending_list)} 条")

            for item in trending_list:
                title = item.get("word", "").strip()
                if not title:
                    continue

                hot_value_raw = item.get("hot_value", 0)
                hot_value = int(hot_value_raw) if hot_value_raw else 0
                growth_value = self._get_growth_value(item)

                # 上升热点标签
                tag_id = item.get("sentence_tag", 0)
                if isinstance(tag_id, dict):
                    tag_name = tag_id.get("name", "")
                else:
                    tag_name = SENTENCE_TAG_MAP.get(tag_id, "")

                description = f"上升中 | {tag_name}" if tag_name else "上升中"

                topic = self._make_topic(
                    title=title,
                    hot_value=hot_value,
                    url=f"https://www.douyin.com/search/{title}",
                    rank=len(topics) + 1,
                    description=description,
                    growth_value=growth_value,
                    is_trending=True,
                )
                topics.append(topic)

            logger.info(f"抖音共采集到 {len(topics)} 条热门话题")

        except requests.exceptions.Timeout:
            logger.error("抖音 API 请求超时")
        except requests.exceptions.RequestException as e:
            logger.error(f"抖音 API 请求异常: {e}")
        except Exception as e:
            logger.error(f"抖音数据解析异常: {e}")

        return topics

    def _parse_hot_value(self, hot_value_str: str) -> int:
        """解析热度值字符串为整数"""
        if not hot_value_str:
            return 0
        try:
            hot_value_str = str(hot_value_str).replace(",", "")
            if hot_value_str.endswith("万"):
                return int(float(hot_value_str.replace("万", "")) * 10000)
            return int(hot_value_str)
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _get_growth_value(item: dict) -> float:
        for key in ("growth_value", "increase", "incr", "hot_value_change", "trend_value", "rise_value"):
            value = item.get(key)
            if value in (None, ""):
                continue
            try:
                return float(str(value).replace(",", ""))
            except (ValueError, TypeError):
                continue
        return 0.0
