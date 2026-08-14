"""Manually publish one article while emitting useful diagnostics."""
import argparse
import json
import logging
from pathlib import Path

from publisher import publish_article_sync


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def inspect_article(article_file: Path) -> None:
    with article_file.open("r", encoding="utf-8") as f:
        article = json.load(f)
    images = article.get("images", {})
    logger.info("标题: %s", article.get("title", ""))
    logger.info("内容字数: %s", article.get("word_count", len(article.get("content", ""))))
    logger.info("封面图配置: %s", images.get("cover", ""))
    for index, path in enumerate(images.get("inline", []), 1):
        logger.info("内文图%s配置: %s", index, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="测试发布指定文章")
    parser.add_argument("article", help="文章 JSON 文件路径")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", dest="headless", action="store_true", default=None)
    mode.add_argument("--headed", dest="headless", action="store_false")
    args = parser.parse_args()

    article_file = Path(args.article).expanduser().resolve()
    if not article_file.is_file():
        parser.error(f"文章文件不存在: {article_file}")
    inspect_article(article_file)
    success = publish_article_sync(str(article_file), headless=args.headless)
    logger.info("发布结果: %s", "成功" if success else "失败")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
