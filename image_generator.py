# -*- coding: utf-8 -*-
"""
自动配图生成器
根据文章标题和内容，自动生成配图提示词并调用图片生成 API

支持后端:
- stockphoto: 免费图库搜索 (Pexels, 默认, 零成本)
- pixabay: Pixabay 免费图库搜索
- siliconflow: 硅基流动 (速度快, 质量好)
- zhipu: 智谱 AI (GLM)
- openai_compatible: 任何 OpenAI 兼容的图片 API

用法:
    from image_generator import ImageGenerator

    gen = ImageGenerator()
    images = gen.generate_for_article(
        title="房贷利率杀入2字头",
        content="...",
        output_dir="outputs/images/article_fangdai"
    )
    # images = { "cover": "path/to/cover.png", "inline": ["path1.png", "path2.png"] }
"""

import json
import logging
import os
import re
import time
import base64
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

logger = logging.getLogger(__name__)

# ── 默认配置 ──────────────────────────────────────────────────────────────

DEFAULT_CONFIG = {
    "backend": "stockphoto",       # 默认用免费图库, 零成本
    "pexels_api_key": "",          # Pexels API Key (免费申请: https://www.pexels.com/api/)
    "pixabay_api_key": "",         # Pixabay API Key (https://pixabay.com/api/docs/)
    "stockphoto_fallback": True,   # 图库没结果时自动回退到 AI 生成
    "api_key": "",           # 需要设置或从环境变量读取
    "base_url": "https://api.siliconflow.cn/v1",
    "model": "black-forest-labs/FLUX.1-schnell",  # 快速模型, 约2-5秒
    "image_size": "1024x768",  # 横版, 适合头条封面
    "num_inference_steps": 20,  # 步数越少越快
    "cover_count": 1,          # 生成几张封面候选
    "inline_count": 2,         # 生成几张内文插图
    "timeout": 60,             # 单张图片超时秒数
    "retry": 2,                # 失败重试次数
}


class ImageGenerator:
    """自动配图生成器"""

    def __init__(self, config: dict = None, config_path: str = None):
        """
        Args:
            config: 配置字典, 覆盖默认值
            config_path: 配置文件路径 (JSON), 优先级低于 config 参数
        """
        # 加载配置
        cfg = dict(DEFAULT_CONFIG)

        # 从文件加载
        if config_path and os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                file_cfg = json.load(f)
                cfg.update(file_cfg.get("image_generator", file_cfg))

        # 从参数覆盖
        if config:
            cfg.update(config)

        self.backend = cfg["backend"]
        self.pexels_api_key = cfg.get("pexels_api_key", "")
        self.pixabay_api_key = cfg.get("pixabay_api_key", "")
        self.stockphoto_fallback = cfg.get("stockphoto_fallback", True)
        self._used_stockphoto_ids = set()
        self.api_key = cfg["api_key"] or os.environ.get("SILICONFLOW_API_KEY", "")
        self.base_url = cfg["base_url"].rstrip("/")
        self.model = cfg["model"]
        self.image_size = cfg["image_size"]
        self.num_inference_steps = cfg["num_inference_steps"]
        self.cover_count = cfg["cover_count"]
        self.inline_count = cfg["inline_count"]
        self.timeout = cfg["timeout"]
        self.retry = cfg["retry"]

        ai_backends = {"siliconflow", "zhipu", "openai_compatible"}
        needs_ai_key = self.backend in ai_backends or self.stockphoto_fallback
        if not self.api_key and needs_ai_key:
            logger.warning("未设置 API Key! 请设置 config['api_key'] 或环境变量 SILICONFLOW_API_KEY")

    # ── 提示词生成 ──────────────────────────────────────────────────────────

    def _make_prompts(self, title: str, content: str, topic: str = "") -> dict:
        """
        根据文章标题和内容生成图片提示词

        Returns:
            {
                "cover": "cover prompt",
                "inline": ["inline1 prompt", "inline2 prompt"]
            }
        """
        # 提取关键词
        keywords = self._extract_keywords(title, content)
        topic_label = topic or title

        # 封面提示词: 大气、有冲击力、适合作封面
        cover_prompt = (
            f"A professional news editorial cover image about '{topic_label}'. "
            f"Featuring {keywords[0] if keywords else 'relevant imagery'}. "
            f"Modern, clean composition with dramatic lighting, "
            f"suitable for a Chinese news media platform. "
            f"No text or watermarks. High quality, photorealistic style."
        )

        # 内文插图: 从内容提取场景
        inline_prompts = []
        scenes = self._extract_scenes(title, content, keywords)
        for i in range(self.inline_count):
            scene = scenes[i] if i < len(scenes) else keywords[i % len(keywords)] if keywords else "relevant scene"
            prompt = (
                f"A detailed editorial illustration about '{scene}'. "
                f"Professional news photography style, clear composition, "
                f"relevant to the article topic '{topic_label}'. "
                f"No text, no watermarks, no UI elements. High quality."
            )
            inline_prompts.append(prompt)

        return {
            "cover": cover_prompt,
            "inline": inline_prompts
        }

    def _extract_keywords(self, title: str, content: str) -> list:
        """从标题和内容提取关键视觉元素"""
        # 简单的关键词提取: 标题中出现的名词/实体
        text = title + " " + content[:500]

        # 常见的视觉化关键词映射
        visual_map = {
            "房贷": "house mortgage financial concept",
            "利率": "financial chart interest rate",
            "央行": "central bank building",
            "股票": "stock market trading screen",
            "科技": "futuristic technology concept",
            "AI": "artificial intelligence visualization",
            "芯片": "semiconductor chip closeup",
            "手机": "modern smartphone display",
            "汽车": "modern electric vehicle",
            "楼市": "city skyline with buildings",
            "房价": "residential buildings aerial view",
            "经济": "economic data visualization",
            "股市": "stock market trading floor",
            "天气": "dramatic weather landscape",
            "台风": "storm clouds ocean",
            "地震": "seismic wave visualization",
            "教育": "modern classroom",
            "医疗": "medical technology",
            "军事": "military equipment modern",
            "体育": "athletic sports action",
            "足球": "football stadium",
            "篮球": "basketball court action",
            "立秋": "autumn leaves golden scene",
            "节气": "seasonal nature landscape",
            "美食": "gourmet food plating",
            "旅游": "scenic travel destination",
        }

        keywords = []
        for cn_key, en_desc in visual_map.items():
            if cn_key in text:
                keywords.append(en_desc)

        # 如果没有匹配到映射，用通用关键词
        if not keywords:
            keywords = ["news editorial concept image", "modern informational graphic"]

        return keywords[:5]

    def _extract_scenes(self, title: str, content: str, keywords: list) -> list:
        """从文章内容提取多个场景描述"""
        scenes = list(keywords)  # 先用关键词作为场景

        # 从内容前几段提取更多场景线索
        paragraphs = content.split('\n')[:10]
        for p in paragraphs:
            p = p.strip()
            if len(p) < 10:
                continue
            # 匹配 "某场景" 的描述
            for pattern in ['场景', '画面', '现场', '展示', '位于', '坐落于']:
                if pattern in p:
                    # 提取包含该词的短句
                    for seg in re.split(r'[。！？，]', p):
                        if pattern in seg and len(seg) < 50:
                            scenes.append(seg.strip())
                            break

        return scenes[:5]

    # ── 图片生成 API 调用 ──────────────────────────────────────────────────

    def _generate_image(self, prompt: str) -> Optional[bytes]:
        """
        调用图片生成 API, 返回图片二进制数据

        Returns:
            bytes: 图片数据, 或 None 表示失败
        """
        if self.backend == "stockphoto":
            result = self._call_stockphoto(prompt)
            if result is None and self.stockphoto_fallback and self.api_key:
                logger.info("图库未找到, 回退到 AI 生成...")
                return self._call_siliconflow(prompt)
            return result
        elif self.backend == "pixabay":
            result = self._call_pixabay(prompt)
            if result is None and self.stockphoto_fallback and self.api_key:
                logger.info("Pixabay 未找到图片, 回退到 AI 生成...")
                return self._call_siliconflow(prompt)
            return result
        elif self.backend == "siliconflow":
            return self._call_siliconflow(prompt)
        elif self.backend == "zhipu":
            return self._call_zhipu(prompt)
        elif self.backend == "openai_compatible":
            return self._call_openai_compatible(prompt)
        else:
            logger.error(f"不支持的后端: {self.backend}")
            return None

    def _call_siliconflow(self, prompt: str) -> Optional[bytes]:
        """调用硅基流动图片生成 API"""
        url = f"{self.base_url}/images/generations"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "prompt": prompt,
            "image_size": self.image_size,
            "num_inference_steps": self.num_inference_steps,
            "batch_size": 1,
        }

        for attempt in range(self.retry + 1):
            try:
                logger.info(f"[SiliconFlow] 生成图片 (尝试 {attempt+1}): {prompt[:60]}...")
                resp = requests.post(url, json=payload, headers=headers, timeout=self.timeout)

                if resp.status_code == 200:
                    data = resp.json()
                    # SiliconFlow 返回格式: { "images": [{"url": "..."}] }
                    images = data.get("images", [])
                    if images:
                        img_url = images[0].get("url", "")
                        if img_url:
                            # 下载图片
                            img_resp = requests.get(img_url, timeout=30)
                            if img_resp.status_code == 200:
                                logger.info(f"图片生成成功, 大小: {len(img_resp.content)} bytes")
                                return img_resp.content

                    # 尝试 base64 格式
                    if "data" in data:
                        for item in data["data"]:
                            if "b64_json" in item:
                                return base64.b64decode(item["b64_json"])

                    logger.warning(f"API 返回了意外格式: {json.dumps(data, ensure_ascii=False)[:200]}")

                elif resp.status_code == 429:
                    logger.warning("API 限流, 等待 5 秒后重试...")
                    time.sleep(5)
                    continue
                else:
                    logger.error(f"API 错误 {resp.status_code}: {resp.text[:300]}")

            except requests.Timeout:
                logger.warning(f"请求超时 (尝试 {attempt+1})")
            except Exception as e:
                logger.error(f"请求异常: {e}")

            if attempt < self.retry:
                time.sleep(2)

        return None

    def _call_zhipu(self, prompt: str) -> Optional[bytes]:
        """调用智谱 AI 图片生成 API"""
        url = "https://open.bigmodel.cn/api/paas/v4/images/generations"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": "cogview-3-flash",
            "prompt": prompt,
            "size": "1024x768",
        }

        for attempt in range(self.retry + 1):
            try:
                logger.info(f"[Zhipu] 生成图片 (尝试 {attempt+1}): {prompt[:60]}...")
                resp = requests.post(url, json=payload, headers=headers, timeout=self.timeout)

                if resp.status_code == 200:
                    data = resp.json()
                    images = data.get("data", [])
                    if images:
                        img_url = images[0].get("url", "")
                        if img_url:
                            img_resp = requests.get(img_url, timeout=30)
                            if img_resp.status_code == 200:
                                return img_resp.content
                else:
                    logger.error(f"智谱 API 错误 {resp.status_code}: {resp.text[:300]}")

            except Exception as e:
                logger.error(f"请求异常: {e}")

            if attempt < self.retry:
                time.sleep(2)

        return None

    def _call_openai_compatible(self, prompt: str) -> Optional[bytes]:
        """调用 OpenAI 兼容的图片生成 API (DALL-E 格式)"""
        url = f"{self.base_url}/images/generations"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "prompt": prompt,
            "n": 1,
            "size": "1024x1024",
            "response_format": "b64_json",
        }

        for attempt in range(self.retry + 1):
            try:
                logger.info(f"[OpenAI] 生成图片 (尝试 {attempt+1}): {prompt[:60]}...")
                resp = requests.post(url, json=payload, headers=headers, timeout=self.timeout)

                if resp.status_code == 200:
                    data = resp.json()
                    for item in data.get("data", []):
                        if "b64_json" in item:
                            return base64.b64decode(item["b64_json"])
                        elif "url" in item:
                            img_resp = requests.get(item["url"], timeout=30)
                            if img_resp.status_code == 200:
                                return img_resp.content
                else:
                    logger.error(f"API 错误 {resp.status_code}: {resp.text[:300]}")

            except Exception as e:
                logger.error(f"请求异常: {e}")

            if attempt < self.retry:
                time.sleep(2)

        return None

    @staticmethod
    def _stock_search_query(prompt: str) -> str:
        """Extract a compact English query for stock-photo providers."""
        stop_words = {
            "a", "an", "the", "of", "in", "on", "at", "to", "for", "with",
            "and", "or", "is", "are", "was", "were", "be", "been", "being",
            "have", "has", "had", "do", "does", "did", "will", "would",
            "could", "should", "may", "might", "must", "shall",
            "no", "not", "very", "about", "from", "by", "as", "it", "its",
            "this", "that", "these", "those", "such", "suitable", "relevant",
            "high", "quality", "clean", "modern", "professional", "editorial",
            "image", "photo", "picture", "photography", "style", "concept",
        }
        words = re.findall(r'[a-zA-Z]+', prompt.lower())
        keywords = [w for w in words if w not in stop_words and len(w) > 2]
        return " ".join(keywords[:5]) if keywords else "news"

    def _call_stockphoto(self, prompt: str) -> Optional[bytes]:
        """搜索 Pexels 免费图库并下载图片"""
        api_key = self.pexels_api_key or os.environ.get("PEXELS_API_KEY", "")
        if not api_key:
            logger.warning("未设置 Pexels API Key, 跳过图库搜索")
            return None

        search_query = self._stock_search_query(prompt)

        logger.info(f"[Pexels] 搜索: {search_query}")

        url = "https://api.pexels.com/v1/search"
        headers = {"Authorization": api_key}
        params = {
            "query": search_query,
            "per_page": 3,
            "orientation": "landscape",
        }

        for attempt in range(self.retry + 1):
            try:
                resp = requests.get(url, headers=headers, params=params, timeout=15)
                if resp.status_code == 200:
                    data = resp.json()
                    photos = data.get("photos", [])
                    if photos:
                        # Prefer an unused result so repeated prompts do not produce duplicate images.
                        photo = next(
                            (p for p in photos if p.get("id") not in self._used_stockphoto_ids),
                            photos[0],
                        )
                        if photo.get("id") is not None:
                            self._used_stockphoto_ids.add(photo["id"])
                        img_url = photo.get("src", {}).get("large", photo.get("src", {}).get("original", ""))
                        if img_url:
                            img_resp = requests.get(img_url, timeout=30)
                            if img_resp.status_code == 200:
                                logger.info(f"[Pexels] 下载成功: {photo.get('alt', 'untitled')} ({len(img_resp.content)} bytes)")
                                return img_resp.content
                    logger.info("[Pexels] 无匹配结果")
                    return None
                elif resp.status_code == 429:
                    logger.warning("[Pexels] 限流, 等待 2 秒重试...")
                    time.sleep(2)
                    continue
                else:
                    logger.error(f"[Pexels] 错误 {resp.status_code}: {resp.text[:200]}")
            except requests.Timeout:
                logger.warning(f"[Pexels] 超时 (尝试 {attempt+1})")
            except Exception as e:
                logger.error(f"[Pexels] 异常: {e}")

            if attempt < self.retry:
                time.sleep(2)

        return None

    def _call_pixabay(self, prompt: str) -> Optional[bytes]:
        """Search Pixabay for a landscape photo and download it locally."""
        api_key = self.pixabay_api_key or os.environ.get("PIXABAY_API_KEY", "")
        if not api_key:
            logger.warning("未设置 Pixabay API Key, 跳过图库搜索")
            return None

        search_query = self._stock_search_query(prompt)
        logger.info(f"[Pixabay] 搜索: {search_query}")

        headers = {
            "Accept": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
        }
        params = {
            "key": api_key,
            "q": search_query[:100],
            "image_type": "photo",
            "orientation": "horizontal",
            "safesearch": "true",
            "order": "popular",
            "per_page": 10,
        }

        for attempt in range(self.retry + 1):
            try:
                response = requests.get(
                    "https://pixabay.com/api/",
                    headers=headers,
                    params=params,
                    timeout=15,
                )
                if response.status_code == 200:
                    hits = response.json().get("hits", [])
                    if not hits:
                        logger.info("[Pixabay] 无匹配结果")
                        return None

                    image = next(
                        (item for item in hits
                         if item.get("id") not in self._used_stockphoto_ids),
                        hits[0],
                    )
                    if image.get("id") is not None:
                        self._used_stockphoto_ids.add(image["id"])
                    image_url = image.get("largeImageURL") or image.get("webformatURL", "")
                    if not image_url:
                        logger.warning("[Pixabay] 返回结果缺少图片地址")
                        return None

                    image_response = requests.get(
                        image_url,
                        headers={**headers, "Referer": "https://pixabay.com/"},
                        timeout=30,
                    )
                    if image_response.status_code == 200:
                        logger.info(
                            "[Pixabay] 下载成功: %s (%s bytes)",
                            image.get("tags", "untitled"),
                            len(image_response.content),
                        )
                        return image_response.content
                    logger.warning("[Pixabay] 图片下载失败: HTTP %s", image_response.status_code)
                elif response.status_code == 429:
                    logger.warning("[Pixabay] 限流, 等待 2 秒重试...")
                else:
                    logger.error("[Pixabay] 错误 %s: %s", response.status_code, response.text[:200])
                    return None
            except requests.Timeout:
                logger.warning(f"[Pixabay] 超时 (尝试 {attempt+1})")
            except (requests.RequestException, ValueError) as exc:
                logger.error(f"[Pixabay] 异常: {exc}")

            if attempt < self.retry:
                time.sleep(2)

        return None

    # ── 文件保存 ──────────────────────────────────────────────────────────

    def _save_image(self, image_data: bytes, output_dir: str, prefix: str) -> str:
        """保存图片到文件, 返回路径"""
        os.makedirs(output_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        # 用内容哈希避免重复
        content_hash = hashlib.md5(image_data).hexdigest()[:6]
        filename = f"{prefix}_{content_hash}_{timestamp}.png"
        filepath = os.path.join(output_dir, filename)

        with open(filepath, "wb") as f:
            f.write(image_data)

        logger.info(f"图片已保存: {filepath}")
        return filepath

    # ── 主入口 ──────────────────────────────────────────────────────────

    def generate_for_article(
        self,
        title: str,
        content: str,
        output_dir: str,
        topic: str = "",
        cover_count: int = None,
        inline_count: int = None,
    ) -> dict:
        """
        为一篇文章生成配图

        Args:
            title: 文章标题
            content: 文章正文
            output_dir: 图片保存目录
            topic: 话题标题 (可选, 用于提示词)
            cover_count: 封面图数量 (覆盖默认)
            inline_count: 内文插图数量 (覆盖默认)

        Returns:
            {
                "cover": "封面图路径",
                "inline": ["内文插图1路径", "内文插图2路径"],
                "prompts": {"cover": "...", "inline": ["...", "..."]},
                "success": True/False
            }
        """
        n_cover = cover_count if cover_count is not None else self.cover_count
        n_inline = inline_count if inline_count is not None else self.inline_count

        logger.info(f"开始为文章生成配图: {title}")
        logger.info(f"  封面: {n_cover} 张, 内文: {n_inline} 张")

        # 生成提示词
        prompts = self._make_prompts(title, content, topic)

        result = {
            "cover": "",
            "inline": [],
            "prompts": prompts,
            "success": False,
            "errors": []
        }

        # 生成封面图
        logger.info("── 生成封面图 ──")
        cover_path = None
        for i in range(n_cover):
            img_data = self._generate_image(prompts["cover"])
            if img_data:
                path = self._save_image(img_data, output_dir, "cover")
                if not cover_path:
                    cover_path = path
                time.sleep(0.5)  # 礼貌间隔
            else:
                result["errors"].append(f"封面图生成失败 (第{i+1}张)")

        if cover_path:
            result["cover"] = cover_path

        # 生成内文插图
        logger.info("── 生成内文插图 ──")
        for i, prompt in enumerate(prompts["inline"]):
            img_data = self._generate_image(prompt)
            if img_data:
                path = self._save_image(img_data, output_dir, f"inline{i+1}")
                result["inline"].append(path)
            else:
                result["errors"].append(f"内文插图{i+1}生成失败")
            time.sleep(0.5)

        # 判断成功
        result["success"] = bool(result["cover"])

        if result["success"]:
            logger.info(f"配图生成完成: 封面={result['cover']}, 内文={len(result['inline'])}张")
        else:
            logger.error(f"配图生成失败: {result['errors']}")

        return result

    def generate_for_pipeline(
        self,
        article_json_path: str,
        images_base_dir: str = None,
    ) -> dict:
        """
        为管线中的文章 JSON 自动生成配图并更新 JSON

        Args:
            article_json_path: 文章 JSON 文件路径
            images_base_dir: 图片基础目录 (默认从 JSON 推断)

        Returns:
            同 generate_for_article, 额外包含 "json_updated" 字段
        """
        with open(article_json_path, "r", encoding="utf-8") as f:
            article = json.load(f)

        title = article.get("title", "")
        content = article.get("content", "")

        if not title:
            return {"success": False, "errors": ["文章标题为空"]}

        # 推断输出目录
        if not images_base_dir:
            # 从文章 JSON 路径推断: 同级的 images/ 子目录
            json_dir = os.path.dirname(os.path.abspath(article_json_path))
            images_base_dir = os.path.join(json_dir, "images")

        # 用标题的前20个字符做子目录名
        safe_title = "".join(c for c in title[:20] if c.isalnum() or c in " _-").strip() or "article"
        # 清理多余空格
        safe_title = "_".join(safe_title.split())
        output_dir = os.path.join(images_base_dir, safe_title)

        # 生成配图
        result = self.generate_for_article(title, content, output_dir)

        # 更新文章 JSON 的 images 字段
        if result["success"]:
            article["images"] = {
                "cover": result["cover"],
                "inline": result["inline"]
            }
            with open(article_json_path, "w", encoding="utf-8") as f:
                json.dump(article, f, ensure_ascii=False, indent=2)
            result["json_updated"] = True
            logger.info(f"已更新文章 JSON: {article_json_path}")
        else:
            result["json_updated"] = False

        return result


# ── CLI 入口 ──────────────────────────────────────────────────────────────

def main():
    """命令行入口"""
    import argparse

    parser = argparse.ArgumentParser(description="自动配图生成器")
    parser.add_argument("action", choices=["generate", "test"],
                       help="generate=为文章生成配图, test=测试API连接")
    parser.add_argument("--article", help="文章 JSON 文件路径")
    parser.add_argument("--title", help="文章标题 (generate 时可替代 --article)")
    parser.add_argument("--content", help="文章内容 (generate 时可替代 --article)")
    parser.add_argument("--output-dir", default=None, help="图片输出目录")
    parser.add_argument("--config", default=None, help="配置文件路径")
    parser.add_argument("--api-key", default=None, help="API Key (覆盖配置)")
    parser.add_argument(
        "--backend", default=None,
        help="后端: stockphoto/pixabay/siliconflow/zhipu/openai_compatible",
    )

    args = parser.parse_args()

    # 配置
    config = {}
    if args.api_key:
        config["api_key"] = args.api_key
    if args.backend:
        config["backend"] = args.backend

    gen = ImageGenerator(config=config, config_path=args.config)

    if args.action == "test":
        # 测试生成一张小图
        print("测试图片生成 API...")
        img_data = gen._generate_image("A simple test image: a blue sky with white clouds")
        if img_data:
            test_path = os.path.join(os.getcwd(), "test_image.png")
            with open(test_path, "wb") as f:
                f.write(img_data)
            print(f"✅ 测试成功! 图片已保存: {test_path} ({len(img_data)} bytes)")
        else:
            print("❌ 测试失败, 请检查 API Key 和网络连接")
        return

    if args.action == "generate":
        if args.article:
            result = gen.generate_for_pipeline(args.article, args.output_dir)
        elif args.title:
            output_dir = args.output_dir or os.path.join(os.getcwd(), "generated_images")
            result = gen.generate_for_article(args.title, args.content or "", output_dir)
        else:
            parser.error("generate 需要 --article 或 --title")

        print(f"\n{'='*50}")
        print(f"生成结果: {'✅ 成功' if result['success'] else '❌ 失败'}")
        if result.get("cover"):
            print(f"  封面: {result['cover']}")
        for i, p in enumerate(result.get("inline", []), 1):
            print(f"  内文{i}: {p}")
        if result.get("errors"):
            print(f"  错误: {result['errors']}")
        print(f"{'='*50}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                       format='%(asctime)s [%(levelname)s] %(message)s')
    main()
