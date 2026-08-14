"""LLM 文章生成器

调用大模型 API 根据热门话题自动生成资讯评论文章。
支持 OpenAI 兼容接口（OpenAI / DeepSeek / 通义千问等）。
"""
import json
import logging
import os
import re
from datetime import datetime
from typing import Optional

import requests

logger = logging.getLogger(__name__)

# ── 默认配置 ────────────────────────────────────────────────
# 可通过环境变量或 .env 文件覆盖
# DEFAULT_API_BASE = os.getenv("LLM_API_BASE", "https://mo.929323.xyz/v1")
# DEFAULT_API_KEY = os.getenv("LLM_API_KEY", "")
# DEFAULT_MODEL = os.getenv("LLM_MODEL", "mimo-v2.5-pro")
DEFAULT_API_BASE = "https://mo.929323.xyz/v1"
DEFAULT_API_KEY =  "sk-5d350b4f14fd35ea0f1267fa7a4158b3"
DEFAULT_MODEL = "mimo-v2.5-pro"

SYSTEM_PROMPT = """你是一位资深资讯自媒体作者，擅长撰写 800-1200 字的今日头条资讯评论文章。

写作要求：
1. 标题：简洁有力，适合头条平台，能吸引读者点击；标题必须控制在30个字符以内（含标点符号）
2. 开头：用一两句话抓住读者注意力，引出话题
3. 正文：分析事件背景、核心观点、多方立场，逻辑清晰
4. 结尾：总结观点，可适当引导读者思考
5. 风格：专业但不晦涩，通俗易懂，有个人见解
6. 不要使用 markdown 格式，纯文本即可
7. 段落之间用换行分隔
8. 不要输出 URL、Markdown 链接、参考文献、[来源]、(citation:数字) 等引用标记
9. 不要输出 Facebook、网页编码、HTML 标签、乱码或抓取页面残片
10. 避免“综上所述”“值得注意的是”等模板化 AI 表达，尽量像人在聊天一样自然

输出格式：
第一行为文章标题
第二行空行
第三行起为正文内容"""

USER_PROMPT_TEMPLATE = """请根据以下话题写一篇 800-1200 字的资讯评论文章：

话题：{topic_title}
来源：{topic_source}
{topic_desc}

话题背景信息：
{brief}

请直接输出文章，不要有多余说明。标题必须不超过30个字符（含标点符号）。"""

POLISH_USER_PROMPT_TEMPLATE = """请编辑下面这篇文章，清除不协调的引用和网页残片，并改成自然口语化表达。

原文章标题：
{title}

原文章内容：
{content}

请直接输出编辑后的标题和正文，不要添加说明。"""

POLISH_SYSTEM_PROMPT = """你是一位中文资讯编辑，负责把 AI 生成的初稿整理成自然、适合今日头条发布的文章。

处理要求：
1. 保留原文事实、数字、人物和核心观点，不要编造新事实
2. 删除所有 Markdown 标记、# 标题符号、Markdown 链接格式
3. 删除所有 URL、网页地址、(citation:数字)、[来源]、参考文献和脚注占位符
4. 删除 Facebook、HTML、网页编码、乱码和抓取页面残片
5. 将语言改得更口语化、更像真实作者表达，减少生硬的“首先/其次/综上所述”等套话
6. 保留清晰的段落结构，不要使用项目符号或 Markdown
7. 标题不超过30个字符（含标点符号）

输出格式：第一行是标题，空一行后输出正文，不要添加任何说明。"""


class ArticleCreator:
    """调用大模型生成文章"""

    def __init__(
        self,
        api_base: str = None,
        api_key: str = None,
        model: str = None,
        timeout: int = 120,
    ):
        self.api_base = (api_base or DEFAULT_API_BASE).rstrip("/")
        self.api_key = api_key or DEFAULT_API_KEY
        self.model = model or DEFAULT_MODEL
        self.timeout = timeout

        if not self.api_key:
            raise ValueError(
                "未配置 LLM API Key，请设置环境变量 LLM_API_KEY "
                "或在构造时传入 api_key 参数"
            )

    def _call_llm(self, user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
        """调用 OpenAI 兼容接口"""
        url = f"{self.api_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 2000,
        }

        logger.info(f"调用 LLM: {self.model} @ {self.api_base}")
        resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()

        data = resp.json()
        content = data["choices"][0]["message"]["content"].strip()
        logger.info(f"LLM 返回 {len(content)} 字符")
        return content

    def generate_article(
        self,
        topic_title: str,
        topic_source: str = "",
        topic_description: str = "",
        brief: str = "",
    ) -> dict:
        """生成文章，返回 {title, content} 字典"""
        desc_part = f"描述：{topic_description}" if topic_description else ""
        brief_part = brief if brief else "（无额外背景信息）"

        user_prompt = USER_PROMPT_TEMPLATE.format(
            topic_title=topic_title,
            topic_source=topic_source,
            topic_desc=desc_part,
            brief=brief_part,
        )

        raw = self._call_llm(user_prompt)
        draft = self._parse_response(raw)

        # 第二次调用专门清理引用残片并做口语化润色；失败时保留可用初稿。
        try:
            polished_raw = self._call_llm(
                POLISH_USER_PROMPT_TEMPLATE.format(
                    title=draft["title"], content=draft["content"]
                ),
                system_prompt=POLISH_SYSTEM_PROMPT,
            )
            polished = self._parse_response(polished_raw)
            if polished.get("title") and polished.get("content"):
                return self._clean_article_text(polished)
        except Exception as e:
            logger.warning(f"文章润色失败，使用初稿: {e}")

        return self._clean_article_text(draft)

    @staticmethod
    def _clean_article_text(article: dict) -> dict:
        """Remove residual citation/URL/markdown artifacts as a final guard."""
        title = re.sub(r"^\s*#+\s*", "", article.get("title", "")).strip()
        content = article.get("content", "")
        content = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", content)
        content = re.sub(r"\(?citation\s*:\s*\d+(?:\s*[,，]\s*\d+)*\)?", "", content, flags=re.I)
        content = re.sub(r"\[?Facebook\]?\(https?://[^)]*\)", "", content, flags=re.I)
        content = re.sub(r"https?://\S+", "", content)
        content = re.sub(r"^\s*#+\s*", "", content, flags=re.M)
        content = re.sub(r"[ \t]{2,}", " ", content)
        content = re.sub(r"\n{3,}", "\n\n", content).strip()
        if len(title) > 30:
            title = title[:30].rstrip("，。！？；：、,.!?;:")
        return {"title": title, "content": content}

    @staticmethod
    def _parse_response(raw: str) -> dict:
        """解析 LLM 输出，分离标题和正文"""
        lines = raw.split("\n")
        title = lines[0].strip()
        # 去掉可能的 markdown 标题标记
        if title.startswith("#"):
            title = title.lstrip("# ").strip()
        # 去掉可能的引号包裹
        if (title.startswith('"') and title.endswith('"')) or \
           (title.startswith("'") and title.endswith("'")):
            title = title[1:-1]

        # 最终保护：避免模型偶尔返回超长标题，确保符合头条标题限制。
        if len(title) > 30:
            title = title[:30].rstrip("，。！？；：、,.!?;:")

        # 正文：跳过标题后的空行
        body_lines = lines[1:]
        while body_lines and not body_lines[0].strip():
            body_lines = body_lines[1:]
        content = "\n".join(body_lines).strip()

        return {"title": title, "content": content}

    def generate_from_topic_dict(self, topic: dict, brief: str = "") -> dict:
        """从话题字典生成文章（兼容 pipeline_state.json 格式）"""
        return self.generate_article(
            topic_title=topic.get("title", ""),
            topic_source=topic.get("source", ""),
            topic_description=topic.get("description", ""),
            brief=brief,
        )

    def generate_from_brief_file(self, brief_path: str, topic: dict) -> dict:
        """从简报文件读取背景信息并生成文章"""
        brief = ""
        if os.path.exists(brief_path):
            with open(brief_path, "r", encoding="utf-8") as f:
                brief = f.read()
        return self.generate_from_topic_dict(topic, brief=brief)


# ── 便捷函数 ────────────────────────────────────────────────
def create_article(
    topic_title: str,
    topic_source: str = "",
    topic_description: str = "",
    brief: str = "",
    api_key: str = None,
    api_base: str = None,
    model: str = None,
) -> dict:
    """一键生成文章的便捷函数"""
    creator = ArticleCreator(api_key=api_key, api_base=api_base, model=model)
    return creator.generate_article(
        topic_title=topic_title,
        topic_source=topic_source,
        topic_description=topic_description,
        brief=brief,
    )


def save_generated_article(result: dict, topic_title: str, topic_source: str = "",
                           output_dir: str = None) -> tuple[str, str]:
    """Save a generated article as JSON and Markdown in a dated output directory."""
    project_dir = os.path.dirname(os.path.abspath(__file__))
    run_dir = output_dir or os.path.join(
        project_dir, "outputs", datetime.now().strftime("%Y%m%d_%H")
    )
    os.makedirs(run_dir, exist_ok=True)

    now = datetime.now()
    timestamp = now.strftime("%Y%m%d_%H%M%S")
    title = result.get("title", "article").strip()
    safe_title = re.sub(r"[\\/:*?\"<>|]", "", title[:50]).strip() or "article"
    stem = f"{timestamp}_{safe_title}"
    article = {
        "title": title,
        "content": result.get("content", ""),
        "topic_title": topic_title,
        "topic_source": topic_source,
        "word_count": len(result.get("content", "")),
        "created_at": now.isoformat(),
        "published": False,
        "published_url": "",
        "images": {"cover": "", "inline": []},
    }

    json_path = os.path.join(run_dir, f"{stem}.json")
    md_path = os.path.join(run_dir, f"{stem}.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(article, f, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n{article['content']}\n")

    return json_path, md_path


if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="调用 LLM 生成资讯文章")
    parser.add_argument("title", help="话题标题")
    parser.add_argument("source", nargs="?", default="", help="话题来源")
    parser.add_argument("description", nargs="?", default="", help="话题描述")
    parser.add_argument("--output-dir", default=None, help="文章输出目录，默认 outputs/YYYYMMDD_HH")
    args = parser.parse_args()

    result = create_article(
        topic_title=args.title,
        topic_source=args.source,
        topic_description=args.description,
    )
    json_path, md_path = save_generated_article(
        result, args.title, args.source, output_dir=args.output_dir
    )
    print(f"\n{'='*50}")
    print(f"标题: {result['title']}")
    print(f"{'='*50}")
    print(result["content"])
    print(f"\nJSON: {json_path}")
    print(f"Markdown: {md_path}")
