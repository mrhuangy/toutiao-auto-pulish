"""
头条热门话题自动创作工具 - 主入口

用法:
    # 采集热门话题
    python main.py collect

    # 采集并生成话题简报
    python main.py report

    # 登录头条（手动扫码）
    python main.py login

    # 发布文章
    python main.py publish <article.json>

    # 完整管线（采集+生成简报+登录+发布）
    python main.py run
"""
import sys

MIN_PYTHON = (3, 10)
if sys.version_info < MIN_PYTHON:
    current = ".".join(str(part) for part in sys.version_info[:3])
    required = ".".join(str(part) for part in MIN_PYTHON)
    print(
        f"错误: 当前 Python 版本为 {current}，本项目需要 Python {required} 或更高版本。\n"
        f"请使用 python3.10（推荐 python3.11）创建虚拟环境后重试。",
        file=sys.stderr,
    )
    raise SystemExit(2)

import argparse
import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from topic_aggregator import TopicAggregator
from generator import ArticleGenerator, Article
from create_article import create_article as generate_article, save_generated_article
from publisher import ToutiaoPublisher, publish_article_sync
from image_generator import ImageGenerator

# 项目根目录
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(PROJECT_DIR, "outputs")
DATA_DIR = os.path.join(PROJECT_DIR, "data")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

# 每次执行的输出目录: outputs/YYYYMMDD_HH/
RUN_DIR = os.path.join(OUTPUT_DIR, datetime.now().strftime("%Y%m%d_%H"))
os.makedirs(RUN_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(OUTPUT_DIR, "app.log"),
                           encoding="utf-8")
    ]
)
logger = logging.getLogger("main")


def cmd_collect():
    """采集热门话题"""
    logger.info("开始采集热门话题...")
    aggregator = TopicAggregator()

    # 采集
    all_topics = aggregator.collect_all()
    # 去重排序
    ranked = aggregator.deduplicate_and_rank(all_topics)

    # 保存报告
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(RUN_DIR, f"topics_{timestamp}.json")
    aggregator.save_report(ranked, report_path)

    # 同时保存简洁版供 AI 使用
    brief_path = os.path.join(RUN_DIR, "latest_topics.json")
    with open(brief_path, "w", encoding="utf-8") as f:
        json.dump({
            "collected_at": datetime.now().isoformat(),
            "count": len(ranked),
            "topics": [t.to_dict() for t in ranked[:20]]
        }, f, ensure_ascii=False, indent=2)

    # 输出摘要
    print(f"\n{'='*60}")
    print(f"热门话题采集完成！共 {len(ranked)} 条")
    print(f"{'='*60}")
    for t in ranked[:10]:
        source_tag = f"[{t.source}]"
        print(f"  {t.rank:2d}. {source_tag:12s} {t.title}")
    print(f"\n报告已保存: {report_path}")
    print(f"简报已保存: {brief_path}")

    return ranked, report_path


def cmd_report():
    """采集并生成话题简报（供 AI 使用）"""
    aggregator = TopicAggregator()
    all_topics = aggregator.collect_all()
    ranked = aggregator.deduplicate_and_rank(all_topics)

    # 保存完整话题报告（命名规则与 collect 一致）
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    report_path = os.path.join(RUN_DIR, f'topics_{timestamp}.json')
    aggregator.save_report(ranked, report_path)

    # 保存简洁版供 AI 使用
    latest_path = os.path.join(RUN_DIR, 'latest_topics.json')
    with open(latest_path, 'w', encoding='utf-8') as f:
        json.dump({
            'collected_at': datetime.now().isoformat(),
            'count': len(ranked),
            'topics': [t.to_dict() for t in ranked[:20]]
        }, f, ensure_ascii=False, indent=2)

    # 智能筛选最佳话题
    best = aggregator.select_best_topics(ranked, count=4)

    brief = ArticleGenerator.format_topic_brief(ranked[:15])

    # 保存简报
    brief_path = os.path.join(RUN_DIR, "topic_brief.txt")
    with open(brief_path, "w", encoding="utf-8") as f:
        f.write(brief)

    print(brief)

    # 输出推荐话题
    print(f"\n{'='*50}")
    print(f"智能筛选 — 2热度最高 + 2增长最好")
    print(f"{'='*50}")
    for i, t in enumerate(best, 1):
        label = "热度最高" if i <= 2 else "增长最好"
        platforms = len(t.source.split("+"))
        hot_str = f"{t.hot_value/10000:.0f}万" if t.hot_value else "-"
        print(f"  {label}: [{t.source}] {t.title}")
        growth = f"增长:{t.growth_value:g}" if t.growth_value else ("上升榜" if t.is_trending else "增长:-")
        print(f"         热度:{hot_str} | {growth} | 覆盖{platforms}个平台")

    # 保存推荐话题
    best_path = os.path.join(RUN_DIR, "recommended_topics.json")
    with open(best_path, "w", encoding="utf-8") as f:
        json.dump([t.to_dict() for t in best], f, ensure_ascii=False, indent=2)

    print(f"\n简报已保存: {brief_path}")
    print(f"推荐话题已保存: {best_path}")

    return ranked[:15], brief_path


async def cmd_login_async(headless=None):
    """登录头条"""
    publisher = ToutiaoPublisher(headless=headless)
    try:
        await publisher.start()
        await publisher.login()
    finally:
        await publisher.close()


def cmd_login(headless=None):
    """登录头条（同步包装）"""
    asyncio.run(cmd_login_async(headless=headless))


def cmd_publish(article_path: str, headless=None):
    """发布文章"""
    return publish_article_sync(article_path, headless=headless)


async def cmd_run_async(headless=None):
    """完整管线: 采集 -> AI 写作 -> 配图 -> 发布全部精选文章"""
    logger.info("=" * 60)
    logger.info("头条自动创作管线启动")
    logger.info("=" * 60)

    state_path = os.path.join(DATA_DIR, "pipeline_state.json")
    state = {"status": "starting", "created_at": datetime.now().isoformat()}

    def save_state(state):
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

    try:
        print("\n[Step 1/5] 采集并筛选热门话题...")
        aggregator = TopicAggregator()
        ranked = aggregator.deduplicate_and_rank(aggregator.collect_all())
        featured_list = aggregator.select_best_topics(ranked, count=4)
        if not featured_list:
            raise RuntimeError("没有找到合适的话题")
        brief = ArticleGenerator.format_topic_brief(ranked[:15])
        brief_path = os.path.join(RUN_DIR, "topic_brief.txt")
        featured_path = os.path.join(RUN_DIR, "featured_topics.json")
        with open(brief_path, "w", encoding="utf-8") as f:
            f.write(brief)
        with open(featured_path, "w", encoding="utf-8") as f:
            json.dump([t.to_dict() for t in featured_list], f, ensure_ascii=False, indent=2)
        print(f"  共选中 {len(featured_list)} 个话题")
        for index, selected_topic in enumerate(featured_list, 1):
            print(f"  {index}. [{selected_topic.source}] {selected_topic.title}")

        state = {
            "status": "topic_selected",
            "topics": [t.to_dict() for t in featured_list],
            "brief_path": brief_path,
            "featured_path": featured_path,
            "created_at": datetime.now().isoformat(),
        }
        save_state(state)

        print(f"\n[Step 2/5] 调用 LLM 生成 {len(featured_list)} 篇文章...")
        with open(os.path.join(PROJECT_DIR, "config.json"), "r", encoding="utf-8") as f:
            image_config = json.load(f).get("image_generator", {})
        image_generator = ImageGenerator(image_config)
        all_records = []
        articles = []
        for index, topic in enumerate(featured_list, 1):
            record = {"index": index, "topic": topic.to_dict(), "status": "starting"}
            all_records.append(record)
            try:
                result = generate_article(
                    topic_title=topic.title,
                    topic_source=topic.source,
                    topic_description=topic.description,
                    brief=brief,
                )
                article_path, markdown_path = save_generated_article(
                    result, topic.title, topic.source, output_dir=RUN_DIR
                )
                record.update({"status": "article_ready", "article_path": article_path,
                               "article_md_path": markdown_path})
                print(f"  [{index}/{len(featured_list)}] 文章已保存: {article_path}")

                image_result = image_generator.generate_for_pipeline(
                    article_path, images_base_dir=os.path.join(RUN_DIR, "images")
                )
                if not image_result.get("success"):
                    raise RuntimeError(f"配图生成失败: {image_result.get('errors', [])}")
                record.update({"status": "images_ready", "images": {
                    "cover": image_result.get("cover", ""),
                    "inline": image_result.get("inline", []),
                }})
                articles.append(record)
            except Exception as exc:
                record.update({"status": "failed", "error": str(exc)})
                logger.exception("第 %s 篇文章生成失败", index)
                print(f"  [{index}/{len(featured_list)}] 生成失败: {exc}")

        state.update({"status": "images_ready", "articles": all_records,
                      "failed_count": len(featured_list) - len(articles)})
        save_state(state)

        if not articles:
            raise RuntimeError("没有成功生成可发布的文章")

        print(f"\n[Step 3/5] 登录并发布 {len(articles)} 篇文章...")
        publisher = ToutiaoPublisher(
            headless=headless,
            output_dir=os.path.join(RUN_DIR, "scans"),
        )
        try:
            await publisher.start()
            for record in articles:
                index = record["index"]
                article_path = record["article_path"]
                scan_dir = Path(RUN_DIR) / "scans" / f"{index:02d}"
                scan_dir.mkdir(parents=True, exist_ok=True)
                publisher.output_dir = scan_dir
                try:
                    with open(article_path, "r", encoding="utf-8") as f:
                        article_data = json.load(f)
                    published = await publisher.publish_article(article_data)
                    if not published:
                        raise RuntimeError("头条发布失败")
                    article_data["published"] = True
                    article_data["published_at"] = datetime.now().isoformat()
                    with open(article_path, "w", encoding="utf-8") as f:
                        json.dump(article_data, f, ensure_ascii=False, indent=2)
                    record.update({"status": "published", "published_at": article_data["published_at"]})
                    print(f"  [{index}/{len(articles)}] 发布成功: {article_path}")
                except Exception as exc:
                    record.update({"status": "publish_failed", "error": str(exc)})
                    logger.exception("第 %s 篇文章发布失败", index)
                    print(f"  [{index}/{len(articles)}] 发布失败: {exc}")
        finally:
            await publisher.close()

        published_count = sum(1 for item in articles if item["status"] == "published")
        state.update({
            "status": "published" if published_count == len(featured_list) else "partial_failure",
            "articles": all_records,
            "published_count": published_count,
            "failed_count": len(featured_list) - published_count,
            "published_at": datetime.now().isoformat(),
        })
        save_state(state)
        print(f"\n[Step 4/5] 发布完成: {published_count}/{len(featured_list)} 篇")
        return published_count == len(featured_list)
    except Exception as exc:
        logger.exception("完整管线失败")
        state.update({"status": "failed", "error": str(exc),
                      "failed_at": datetime.now().isoformat()})
        save_state(state)
        print(f"\n全流程失败: {exc}")
        return False


def cmd_run(headless=None):
    """运行完整管线"""
    return asyncio.run(cmd_run_async(headless=headless))


def cmd_save_article(title: str, content: str, topic_file: str = None):
    """保存 AI 生成的文章"""
    generator = ArticleGenerator(RUN_DIR)

    # 修复：将字面量 \n 转为实际换行符（shell 传参时 \n 不会被自动转换）
    if '\n' not in content and '\\n' in content:
        content = content.replace('\\n', '\n')

    # 读取精选话题信息
    topic_title = ""
    topic_source = ""
    topic_url = ""

    if topic_file:
        with open(topic_file, "r", encoding="utf-8") as f:
            topic_data = json.load(f)
            topic_title = topic_data.get("title", "")
            topic_source = topic_data.get("source", "")
            topic_url = topic_data.get("url", "")

    article = generator.create_article(
        title=title,
        content=content,
        topic_title=topic_title,
        topic_source=topic_source,
        topic_url=topic_url,
    )

    json_path = generator.save_article(article)
    md_path = generator.save_markdown(article)

    print(f"文章已保存:")
    print(f"  JSON: {json_path}")
    print(f"  Markdown: {md_path}")

    # 更新管线状态
    state_path = os.path.join(DATA_DIR, "pipeline_state.json")
    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        state["status"] = "article_ready"
        state["article_path"] = json_path
        state["article_md_path"] = md_path
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

    return json_path


def cmd_generate_images(article_json: str, topic_json: str = None):
    """为已保存的文章生成配图"""
    import asyncio
    from image_generator import ImageGenerator

    if not os.path.exists(article_json):
        print(f"错误: 文章文件不存在: {article_json}")
        return False

    with open(article_json, "r", encoding="utf-8") as f:
        article = json.load(f)

    topic_data = None
    if topic_json and os.path.exists(topic_json):
        with open(topic_json, "r", encoding="utf-8") as f:
            topic_data = json.load(f)

    config = load_config()
    gen = ImageGenerator(config)

    # 读取主题词
    theme = ""
    if topic_data:
        theme = topic_data.get("title", "")

    result = asyncio.run(gen.generate_article_images(article, theme))

    if result["success"]:
        print(f"\n配图生成完成:")
        print(f"  成功: {result['saved']}/{result['total']} 张")
        print(f"  输出目录: {result['output_dir']}")
        if result["files"]:
            for f in result["files"]:
                print(f"    - {f['path']}")
    else:
        print(f"\n配图生成失败: {result.get('error', '未知错误')}")
        return False

    return True

def main():
    parser = argparse.ArgumentParser(
        description="头条热门话题自动创作工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py collect              # 采集热门话题
  python main.py report               # 生成话题简报
  python main.py login                # 登录头条账号
  python main.py run                  # 采集、写作、配图并发布
  python main.py publish article.json  # 发布文章到头条
  python main.py generate-images article.json  # 为文章生成配图
        """
    )

    subparsers = parser.add_subparsers(dest="command", help="可用命令")

    # collect
    subparsers.add_parser("collect", help="采集热门话题")

    # report
    subparsers.add_parser("report", help="生成话题简报")

    def add_browser_mode(parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--headless", dest="headless", action="store_true", default=None,
            help="无头模式；无 DISPLAY 的 Linux 会自动启用",
        )
        group.add_argument(
            "--headed", dest="headless", action="store_false",
            help="显示浏览器；Linux 服务器需要 DISPLAY 或 Xvfb",
        )

    # login
    login_parser = subparsers.add_parser("login", help="登录头条账号")
    add_browser_mode(login_parser)

    # run
    run_parser = subparsers.add_parser("run", help="采集、写作、配图并发布一篇文章")
    add_browser_mode(run_parser)

    # publish
    pub_parser = subparsers.add_parser("publish", help="发布文章")
    pub_parser.add_argument("article", help="文章 JSON 文件路径")
    add_browser_mode(pub_parser)

    # save-article
    save_parser = subparsers.add_parser("save-article", help="保存AI生成的文章")
    save_parser.add_argument("--title", required=True, help="文章标题")
    save_parser.add_argument("--content", required=True, help="文章内容")
    save_parser.add_argument("--topic-file", help="精选话题 JSON 文件路径")

    # generate-images
    img_parser = subparsers.add_parser("generate-images", help="为文章生成配图")
    img_parser.add_argument("article", help="文章 JSON 文件路径")
    img_parser.add_argument("--topic-file", help="话题 JSON 文件路径（用于提取主题词）")

    args = parser.parse_args()

    if args.command == "collect":
        cmd_collect()
    elif args.command == "report":
        cmd_report()
    elif args.command == "login":
        cmd_login(headless=args.headless)
    elif args.command == "run":
        success = cmd_run(headless=args.headless)
        sys.exit(0 if success else 1)
    elif args.command == "publish":
        success = cmd_publish(args.article, headless=args.headless)
        sys.exit(0 if success else 1)
    elif args.command == "save-article":
        cmd_save_article(args.title, args.content, args.topic_file)
    elif args.command == "generate-images":
        success = cmd_generate_images(args.article, args.topic_file)
        sys.exit(0 if success else 1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
