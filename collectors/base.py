"""
热门话题采集器基类
"""
from abc import ABC, abstractmethod
import json
import logging
from dataclasses import dataclass, field, asdict
from typing import Optional
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass
class Topic:
    """热门话题数据模型"""
    title: str
    hot_value: int = 0
    url: str = ""
    source: str = ""
    rank: int = 0
    description: str = ""
    growth_value: float = 0.0
    growth_rank: int = 0
    is_trending: bool = False
    collected_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict:
        return asdict(self)


class BaseCollector(ABC):
    """采集器基类"""

    def __init__(self, source_name: str):
        self.source_name = source_name

    @abstractmethod
    def fetch_topics(self) -> list[Topic]:
        """获取热门话题列表"""
        pass

    def _make_topic(self, title: str, hot_value: int = 0,
                    url: str = "", rank: int = 0,
                    description: str = "", growth_value: float = 0.0,
                    growth_rank: int = 0, is_trending: bool = False) -> Topic:
        """创建 Topic 实例的便捷方法"""
        return Topic(
            title=title.strip(),
            hot_value=hot_value,
            url=url.strip(),
            source=self.source_name,
            rank=rank,
            description=description.strip(),
            growth_value=growth_value,
            growth_rank=growth_rank,
            is_trending=is_trending,
        )

    def save_topics(self, topics: list[Topic], filepath: str):
        """保存话题到 JSON 文件"""
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump([t.to_dict() for t in topics], f,
                      ensure_ascii=False, indent=2)
        logger.info(f"已保存 {len(topics)} 条话题到 {filepath}")
