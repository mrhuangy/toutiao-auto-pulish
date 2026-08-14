"""
文章生成器
负责管理文章的创建、格式化、保存
实际的文章内容由 AI 生成，此模块负责数据流转和格式化
"""
import json
import logging
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)
PROJECT_DIR = Path(__file__).resolve().parent


@dataclass
class Article:
    """文章数据模型"""
    title: str
    content: str
    topic_title: str = ""
    topic_source: str = ""
    topic_url: str = ""
    category: str = "资讯"
    tags: list[str] = field(default_factory=list)
    images: dict = field(default_factory=lambda: {"cover": "", "inline": []})
    word_count: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    published: bool = False
    published_url: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


class ArticleGenerator:
    """文章管理工具"""

    def __init__(self, output_dir: str = None):
        if output_dir is None:
            output_dir = PROJECT_DIR / "outputs"
        self.output_dir = str(Path(output_dir).expanduser().resolve())
        os.makedirs(self.output_dir, exist_ok=True)

    def save_article(self, article: Article) -> str:
        """保存文章到文件（按时间戳子目录分组）"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # 文件名安全处理
        safe_title = "".join(c for c in article.title[:30] if c.isalnum()
                             or c in " _-").strip() or "article"
        # 创建时间戳子目录
        run_dir = os.path.join(self.output_dir, timestamp)
        os.makedirs(run_dir, exist_ok=True)
        filename = f"{timestamp}_{safe_title}.json"
        filepath = os.path.join(run_dir, filename)

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(article.to_json())

        logger.info(f"文章已保存: {filepath}")
        return filepath

    def save_markdown(self, article: Article) -> str:
        """保存文章为 Markdown 格式（方便直接复制到头条编辑器）"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_title = "".join(c for c in article.title[:30] if c.isalnum()
                             or c in " _-").strip() or "article"
        # 使用与 save_article 相同的时间戳子目录
        run_dir = os.path.join(self.output_dir, timestamp)
        os.makedirs(run_dir, exist_ok=True)
        filename = f"{timestamp}_{safe_title}.md"
        filepath = os.path.join(run_dir, filename)

        md_content = f"""# {article.title}

> 来源: {article.topic_source} | 分类: {article.category}
> 生成时间: {article.created_at}
> 字数: {article.word_count}

---

{article.content}

---

*本文由自动化工具生成，基于 {article.topic_source} 热门话题: {article.topic_title}*
"""

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(md_content)

        logger.info(f"Markdown 文章已保存: {filepath}")
        return filepath

    def load_article(self, filepath: str) -> Optional[Article]:
        """从文件加载文章"""
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            return Article(**data)
        except Exception as e:
            logger.error(f"加载文章失败: {e}")
            return None

    @staticmethod
    def create_article(title: str, content: str, topic_title: str = "",
                       topic_source: str = "", topic_url: str = "",
                       category: str = "资讯", tags: list[str] = None) -> Article:
        """创建文章对象"""
        word_count = len(content)
        return Article(
            title=title,
            content=content,
            topic_title=topic_title,
            topic_source=topic_source,
            topic_url=topic_url,
            category=category,
            tags=tags or [],
            word_count=word_count,
        )

    @staticmethod
    def format_topic_brief(topics: list) -> str:
        """将话题列表格式化为 AI 可用的话题简报"""
        lines = ["# 当前热门话题简报\n"]
        for t in topics[:15]:
            source_label = f"[{t.source}]"
            desc = f" - {t.description}" if t.description else ""
            lines.append(f"{t.rank}. {source_label} {t.title}{desc}")
        return "\n".join(lines)
