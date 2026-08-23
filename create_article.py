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

SYSTEM_PROMPT = """你是一位资深中文资讯作者，擅长撰写适合今日头条的 800-1200 字事实评论文章。

核心原则：话题标题和热度只是写作线索，不等于已经确认的事实。你只能使用用户提供的背景资料和原文中明确出现的信息；资料没有提到的时间、地点、人物、数字、因果关系、政策细节或现场情节，禁止自行补全。资料不足时要明确使用“目前公开信息显示”“尚无官方确认”等谨慎表述，不要为了凑字数编造细节。

写作要求：
1. 先在内部整理“已确认事实”和“作者分析”，不要输出思考过程。
2. 标题简洁、有信息量，准确对应正文，控制在30个字符以内（含标点符号），避免夸张标题党。
3. 开头要有吸引力：用一两句话制造真实的阅读悬念，先点出最重要的变化、矛盾或读者最关心的问题，引导读者继续看下去；但必须基于已确认资料，不得故意夸大、虚构冲突或用“震惊”“速看”等低质标题党话术。随后交代发生了什么；正文说明关键事实或数据、可能影响和公众关切；然后给出至少一个清晰且有依据的作者判断；结尾简洁收束并引导思考。
4. 优先写具体事实、变化和影响，避免空泛的口号、重复改写和无意义的背景铺陈。资料不足时宁可缩短，也不要虚构“多方回应”或不存在的细节。
5. 将事实与推测分开。涉及争议时说明不同观点，不把未经证实的说法写成结论，不使用绝对化和煽动性表达。
6. 语言专业但自然、通俗易懂，像有经验的作者在解释一件事，少用“综上所述”“值得注意的是”“首先/其次”等模板套话。
7. 不使用 Markdown、项目符号或表格，段落之间用换行分隔。
8. 不输出 URL、Markdown 链接、参考文献、[来源]、(citation:数字) 等引用标记，也不要输出 Facebook、HTML、网页编码、乱码或抓取页面残片。

输出格式：第一行为文章标题，第二行空行，第三行起为正文内容，不要添加任何说明。"""

USER_PROMPT_TEMPLATE = """请根据下面的选题线索和背景资料，写一篇 800-1200 字的资讯评论文章。

请把背景资料视为可能不完整的资料，而不是让你自由发挥的设定。写作前请在内部核对：哪些内容是资料明确支持的事实，哪些只是合理分析。没有资料支持的细节不要添加；不确定的内容使用谨慎措辞。文章开头必须在一两句话内抛出读者关心的关键问题、反差或影响，让人有继续阅读的理由，但不能靠虚假夸张吸引点击。文章应有具体信息和明确观点，不要用套话凑字数。

话题：{topic_title}
来源：{topic_source}
{topic_desc}

背景资料（仅可据此确认事实）：
{brief}

请直接输出文章，不要输出资料整理过程或多余说明。标题必须不超过30个字符（含标点符号），并严格按照“标题、空行、正文”的格式输出。"""

POLISH_USER_PROMPT_TEMPLATE = """请对下面的文章做一次事实审校和语言编辑，输出可以直接发布的版本。

原文章标题：
{title}

原文章内容：
{content}

请检查标题是否与正文一致，删除空洞套话、重复段落、无依据的数字和过度绝对化的因果判断。不得补充原文没有的事实、人物、时间、数字或回应；不确定内容改成谨慎表达。请直接输出编辑后的标题和正文，不要添加说明。"""

POLISH_SYSTEM_PROMPT = """你是一位严格的中文资讯编辑，负责把 AI 初稿整理成事实边界清楚、自然、适合今日头条发布的文章。

处理要求：
1. 只保留原文明确提供的事实、数字、人物和核心观点，不得编造或补充新事实。
2. 删除原文中无法由上下文支持的绝对化结论、虚构回应、无依据数字和因果关系；必要时改成“可能”“目前尚无官方确认”等谨慎表达。
3. 检查标题是否准确概括正文，不夸大、不制造冲突，标题不超过30个字符（含标点符号）。
4. 删除所有 Markdown 标记、# 标题符号、Markdown 链接格式、URL、(citation:数字)、[来源]、参考文献和脚注占位符。
5. 删除 Facebook、HTML、网页编码、乱码和抓取页面残片。
6. 将语言改得更口语化、更像真实作者表达，删除空洞重复内容，减少“首先/其次/综上所述”等套话。
7. 保留清晰的段落结构，不要使用项目符号或 Markdown。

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
