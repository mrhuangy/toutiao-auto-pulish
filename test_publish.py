"""
测试发布修改后的文章
"""
import asyncio
import json
import logging
import os
from pathlib import Path

from publisher import ToutiaoPublisher

logging.basicConfig(level=logging.INFO,
                   format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = r"E:\openclaw_file\toutiao-auto-report"

async def test_publish():
    # 加载最新文章重新测试
    article_file = os.path.join(OUTPUT_DIR, "20260808_222208_当AI开始反过来问你问题一场颠覆认知的人机交互革命正在到来.json")

    with open(article_file, "r", encoding="utf-8") as f:
        article_data = json.load(f)

    # 修正图片路径为绝对路径
    article_dir = os.path.dirname(os.path.abspath(article_file))
    images = article_data.get("images", {})
    if images:
        cover = images.get("cover", "")
        if cover and not os.path.isabs(cover):
            images["cover"] = os.path.join(article_dir, cover)
        inline = images.get("inline", [])
        if inline:
            images["inline"] = [
                os.path.join(article_dir, p) if not os.path.isabs(p) else p
                for p in inline
            ]

    # 验证文件存在
    logger.info(f"标题: {article_data['title']}")
    logger.info(f"内容字数: {article_data.get('word_count', 0)}")
    logger.info(f"封面图: {images.get('cover')} -> 存在: {os.path.exists(images.get('cover', ''))}")
    for i, p in enumerate(images.get('inline', [])):
        logger.info(f"内文图{i+1}: {p} -> 存在: {os.path.exists(p)}")

    publisher = ToutiaoPublisher(headless=False)
    try:
        await publisher.start()
        result = await publisher.publish_article(article_data)
        logger.info(f"发布结果: {'成功' if result else '失败'}")
    finally:
        await publisher.close()

if __name__ == "__main__":
    asyncio.run(test_publish())