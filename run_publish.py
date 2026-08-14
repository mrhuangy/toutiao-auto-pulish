"""Publish the newest generated article from the project output directory."""
import argparse
import json
from pathlib import Path

from publisher import publish_article_sync


PROJECT_DIR = Path(__file__).resolve().parent


def find_latest_article(output_dir: Path) -> Path:
    """Return the newest JSON file that has the article data contract."""
    candidates = []
    for path in output_dir.rglob("*.json"):
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("title") and "content" in data:
                candidates.append(path)
        except (OSError, json.JSONDecodeError):
            continue
    if not candidates:
        raise FileNotFoundError(f"没有在 {output_dir} 中找到文章 JSON")
    return max(candidates, key=lambda item: item.stat().st_mtime)


def main() -> int:
    parser = argparse.ArgumentParser(description="发布最新生成的头条文章")
    parser.add_argument("article", nargs="?", help="文章 JSON；默认使用 outputs 中最新文章")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", dest="headless", action="store_true", default=None)
    mode.add_argument("--headed", dest="headless", action="store_false")
    args = parser.parse_args()

    article = Path(args.article).expanduser() if args.article else find_latest_article(PROJECT_DIR / "outputs")
    article = article.resolve()
    print(f"Publishing: {article}")
    success = publish_article_sync(str(article), headless=args.headless)
    print(f"Result: {'SUCCESS' if success else 'FAILED'}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
