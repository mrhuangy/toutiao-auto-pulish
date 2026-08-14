"""
多平台热门话题聚合器
从多个平台采集热门话题，去重合并，统一排序，智能筛选
"""
import json
import logging
import math
import os
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Optional

from collectors import WeiboCollector, BaiduCollector, ZhihuCollector, DouyinCollector
from collectors.base import Topic

logger = logging.getLogger(__name__)

# 主题分类关键词映射 — 影响"可写性"评分
TOPIC_CATEGORY_WEIGHTS = {
    # 财经/经济 — 高价值
    "财经": 1.0,
    "经济": 1.0,
    "股市": 1.0,
    "利率": 1.0,
    "央行": 1.0,
    "美联储": 1.0,
    "加息": 1.0,
    "降息": 1.0,
    "通胀": 1.0,
    "人民币": 1.0,
    "汇率": 1.0,
    "GDP": 1.0,
    "新三样": 1.0,
    "产业链": 1.0,
    # 科技 — 高价值
    "科技": 0.95,
    "AI": 0.95,
    "人工智能": 0.95,
    "开源": 0.95,
    "芯片": 0.95,
    "机器人": 0.95,
    "机器人": 0.95,
    "Kimi": 0.95,
    "DeepSeek": 0.95,
    "大模型": 0.95,
    "量子": 0.95,
    # 社会民生 — 高价值
    "遇难": 0.9,
    "失联": 0.9,
    "教育": 0.9,
    "助学": 0.9,
    "房贷": 0.9,
    "医疗": 0.9,
    "反腐": 0.9,
    "降薪": 0.9,
    "退休": 0.9,
    "物业": 0.9,
    # 国际 — 高价值
    "国际": 0.9,
    "伊朗": 0.9,
    "特朗普": 0.9,
    "美国": 0.85,
    "韩国": 0.85,
    "日本": 0.85,
    "欧盟": 0.85,
    "北约": 0.85,
    "制裁": 0.85,
    "警告": 0.85,
    # 政策/军事
    "招飞": 0.8,
    "空军": 0.8,
    "歼": 0.8,
    "军工": 0.8,
    "试飞": 0.8,
    # 体育
    "晋级": 0.7,
    "比赛": 0.7,
    "冠军": 0.7,
    "禁赛": 0.7,
    "世界杯": 0.75,
    "退役": 0.75,
    # 娱乐 — 中等偏低
    "娱乐": 0.5,
    "综艺": 0.45,
    "花少": 0.4,
    "明星": 0.4,
    # 生活/鸡汤 — 低
    "旅行": 0.3,
    "夏天": 0.3,
    "汉服": 0.3,
    "拍照": 0.25,
    "穿搭": 0.2,
}

# 低价值过滤词 — 不适合写成文章
LOW_VALUE_KEYWORDS = [
    "广告", "推广", "红包", "抽奖", "福利",
    "道歉", "声明", "回应", "怒怼",
    "脾气测试", "小猫", "扭腰", "掰断",
]


def classify_topic_weight(title: str) -> float:
    """根据话题标题推断可写性权重 (0.0~1.0)"""
    # 检查低价值过滤词
    for kw in LOW_VALUE_KEYWORDS:
        if kw in title:
            return 0.1

    # 匹配高价值分类关键词
    max_weight = 0.5  # 默认基础分
    for keyword, weight in TOPIC_CATEGORY_WEIGHTS.items():
        if keyword.lower() in title.lower():
            max_weight = max(max_weight, weight)

    return max_weight


def estimate_discussion_depth(title: str) -> float:
    """预估话题讨论深度 (0.0~1.0)
    
    考虑因素: 标题长度、是否含问句、是否涉及争议/政策
    """
    score = 0.5  # 起始分

    # 长度越长通常意味着话题更有深度
    if len(title) >= 10:
        score += 0.15
    elif len(title) >= 7:
        score += 0.1

    # 疑问句暗示有讨论空间
    if any(q in title for q in ["为何", "为什么", "如何", "怎么", "真相", "背后"]):
        score += 0.15

    # 包含数字往往有具体细节
    if re.search(r"\d", title):
        score += 0.05

    # 政策/争议话题
    deep_keywords = ["禁止", "限制", "政策", "新规", "突发", "事故", "争议", \
                     "后续", "进展", "披露"]
    for kw in deep_keywords:
        if kw in title:
            score += 0.05
            break

    return min(score, 1.0)


class TopicAggregator:
    """多平台话题聚合器"""

    # 标题相似度阈值，超过此值视为同一话题
    SIMILARITY_THRESHOLD = 0.65
    # 历史记录文件，避免重复选同一话题
    HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "data", "topic_history.json")
    MAX_HISTORY = 100

    def __init__(self):
        self.collectors = [
            WeiboCollector(),
            BaiduCollector(),
            ZhihuCollector(),
            DouyinCollector(),
        ]

    def collect_all(self) -> list[Topic]:
        """从所有平台采集热门话题"""
        all_topics = []
        for collector in self.collectors:
            try:
                topics = collector.fetch_topics()
                all_topics.extend(topics)
                logger.info(f"{collector.source_name}: 采集 {len(topics)} 条")
            except Exception as e:
                logger.error(f"{collector.source_name} 采集失败: {e}")

        logger.info(f"总计采集 {len(all_topics)} 条原始话题")
        return all_topics

    def deduplicate_and_rank(self, topics: list[Topic]) -> list[Topic]:
        """去重合并，按综合热度排序"""
        merged = []
        used = set()

        for i, topic in enumerate(topics):
            if i in used:
                continue

            # 查找相同或相似的话题
            same_topics = [topic]
            used.add(i)

            for j in range(i + 1, len(topics)):
                if j in used:
                    continue
                if self._is_similar(topic.title, topics[j].title):
                    same_topics.append(topics[j])
                    used.add(j)

            # 合并：取最高热度、合并来源、取最低排名
            merged_topic = self._merge_same_topics(same_topics)
            merged.append(merged_topic)

        # 按热度降序排列
        merged.sort(key=lambda t: t.hot_value, reverse=True)

        # 重新编号
        for idx, topic in enumerate(merged):
            topic.rank = idx + 1

        logger.info(f"去重后剩余 {len(merged)} 条话题")
        return merged

    def get_top_topics(self, limit: int = 20) -> list[Topic]:
        """获取 TOP N 热门话题"""
        raw = self.collect_all()
        ranked = self.deduplicate_and_rank(raw)
        return ranked[:limit]

    def pick_featured_topic(self, topics: list[Topic]) -> Optional[Topic]:
        """从话题列表中挑选最适合写文章的话题（兼容旧接口）"""
        return self.select_best_topics(topics, count=1)[0] if topics else None

    def select_best_topics(self, topics: list[Topic], count: int = 2) -> list[Topic]:
        """���维评分筛选最佳创作话题

        策略:
        1. 热门话题 (2个) — 综合评分最高的，当前热度最大
        2. 新兴话题 (2个) — 偏新、有讨论深度和发展空间的话题

        同时过滤掉历史上已用过的相似话题，确保每次选题不重复。
        """
        if not topics:
            return []

        # ── 1. 加载历史，过滤已用话题 ──
        history = self._load_topic_history()
        logger.info(f"历史话题记录: {len(history)} 条")

        available = []
        excluded = 0
        for topic in topics:
            is_historical = False
            for hist_title in history:
                if self._is_similar(topic.title, hist_title):
                    is_historical = True
                    excluded += 1
                    break
            if not is_historical:
                available.append(topic)

        if excluded:
            logger.info(f"过滤掉 {excluded} 条历史相似话题，剩余 {len(available)} 条")

        # 如果新话题不够，回退到全量
        if len(available) < count:
            logger.info(f"新话题不足 {count} 条，回退到全量话题池")
            available = topics

        # ── 2. 计算多维评分 ──
        scored = []
        for topic in available:
            score_platform = self._score_platform_coverage(topic)
            score_hot = self._score_hot_value(topic, available)
            score_writable = self._score_writability(topic)
            score_depth = self._score_discussion_depth(topic)

            scored.append({
                "topic": topic,
                "total": round(score_platform + score_hot + score_writable + score_depth, 1),
                "platform": round(score_platform, 1),
                "hot": round(score_hot, 1),
                "writable": round(score_writable, 1),
                "depth": round(score_depth, 1),
            })

        scored.sort(key=lambda x: x["total"], reverse=True)

        # ── 3. 选「热门话题」— 综合分最高 ──
        hot_item = scored[0]
        hot_topic = hot_item["topic"]
        selected = [hot_topic]

        if count < 2:
            self._save_to_history([t.title for t in selected])
            self._log_selection(scored, selected)
            return selected

        # ── 4. 选第2个热门话题 — 综合分次高，与第1热门不重复 ──
        second_hot_candidates = []
        for item in scored[1:]:
            if not self._is_similar(item["topic"].title, hot_topic.title):
                second_hot_candidates.append(item)

        if second_hot_candidates:
            second_hot_topic = second_hot_candidates[0]["topic"]
            selected.append(second_hot_topic)
        elif len(scored) > 1:
            second_hot_topic = scored[1]["topic"]
            selected.append(second_hot_topic)

        # ── 5. 选「新兴话题」— 深度+可写性高，与热门不重复 ──
        selected_titles = [t.title for t in selected]
        emerging_candidates = []
        for item in scored:
            if not any(self._is_similar(item["topic"].title, t) for t in selected_titles):
                emerging_candidates.append(item)

        if not emerging_candidates:
            logger.info("无合适新兴候选，从剩余话题中选")
            for item in scored:
                if item["topic"] not in selected:
                    emerging_candidates.append(item)

        # 新兴评分: 深度+可写性越高越好，热度越低越好
        def _emerging_rank(item):
            return (item["depth"] + item["writable"]) * 0.5 - item["hot"] * 0.3

        emerging_candidates.sort(key=_emerging_rank, reverse=True)
        # 取前2个新兴话题
        for i2 in range(min(2, len(emerging_candidates))):
            selected.append(emerging_candidates[i2]["topic"])

        # ── 6. 保存到历史 ──
        self._save_to_history([t.title for t in selected])

        # 输出筛选结果
        self._log_selection(scored, selected)

        return selected

    def _log_selection(self, scored: list[dict], selected: list[Topic]):
        """输出话题筛选结果日志"""
        hot_topic = selected[0]
        emerging_topic = selected[1] if len(selected) > 1 else None

        def _find(t):
            return next((s for s in scored if s["topic"] == t), None)

        hot_score = _find(hot_topic)
        em_score = _find(emerging_topic) if emerging_topic else None

        logger.info(f"\n{'='*70}")
        logger.info("话题智能筛选 — 1热门 + 1新兴")
        logger.info(f"{'='*70}")

        if hot_score:
            logger.info(
                f"  [热门] [{hot_topic.source}] {hot_topic.title}"
            )
            logger.info(
                f"         综合 {hot_score['total']}分 "
                f"(覆盖{hot_score['platform']:.0f} 热度{hot_score['hot']:.0f} "
                f"可写{hot_score['writable']:.0f} 深度{hot_score['depth']:.0f})"
            )

        if em_score:
            logger.info(
                f"  [新兴] [{emerging_topic.source}] {emerging_topic.title}"
            )
            logger.info(
                f"         综合 {em_score['total']}分 "
                f"(覆盖{em_score['platform']:.0f} 热度{em_score['hot']:.0f} "
                f"可写{em_score['writable']:.0f} 深度{em_score['depth']:.0f})"
            )

        # 补打前15名评分供参考
        logger.info(f"\n  全部评分 (前15):")
        for item in scored[:15]:
            t = item["topic"]
            if t == hot_topic:
                mark = " [热门]"
            elif t == emerging_topic:
                mark = " [新兴]"
            else:
                mark = ""
            logger.info(
                f"  {item['total']:5.1f}分 "
                f"[覆{item['platform']:.0f} 热{item['hot']:.0f} "
                f"写{item['writable']:.0f} 深{item['depth']:.0f}] "
                f"[{t.source}] {t.title}{mark}"
            )

    # ── 历史记录管理 ──

    def _load_topic_history(self) -> list[str]:
        """加载历史上已选话题的标题列表"""
        try:
            if os.path.exists(self.HISTORY_FILE):
                with open(self.HISTORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("titles", [])
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"读取话题历史记录失败: {e}")
        return []

    def _save_to_history(self, new_titles: list[str]):
        """保存新选出的话题标题到历史记录（去重，限制条数）"""
        existing = self._load_topic_history()
        seen = set(existing)
        for t in new_titles:
            if t not in seen:
                existing.append(t)
                seen.add(t)
        if len(existing) > self.MAX_HISTORY:
            existing = existing[-self.MAX_HISTORY:]
        os.makedirs(os.path.dirname(self.HISTORY_FILE), exist_ok=True)
        with open(self.HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "updated": datetime.now().isoformat(),
                "count": len(existing),
                "titles": existing,
            }, f, ensure_ascii=False, indent=2)
        logger.info(f"话题历史已更新: +{len(new_titles)} 条, 共 {len(existing)} 条")

    def _score_platform_coverage(self, topic: Topic) -> float:
        """平台覆盖度评分 (0~25)
        
        跨平台出现 = 更多人在讨论 = 更值得创作
        """
        platforms = topic.source.split("+")
        count = len(platforms)
        # 指数加分：1平台→10, 2平台→18, 3平台→23, 4平台→25
        if count >= 4:
            return 25.0
        elif count >= 3:
            return 23.0
        elif count >= 2:
            return 18.0
        else:
            return 10.0

    def _score_hot_value(self, topic: Topic, all_topics: list[Topic]) -> float:
        """热度值评分 (0~25)
        
        基于热度值的百分位排名，有实际热度值（如抖音）的加权
        """
        hot = topic.hot_value

        # 如果有实际热度值，使用对数归一化
        if hot > 0:
            return min(25, max(0, math.log10(max(hot, 1)) * 3))

        # 没有热度值（微博/百度/知乎），根据排名推算
        if topic.rank <= 3:
            return 20.0
        elif topic.rank <= 5:
            return 18.0
        elif topic.rank <= 10:
            return 15.0
        elif topic.rank <= 20:
            return 12.0
        elif topic.rank <= 30:
            return 9.0
        else:
            return 6.0

    def _score_writability(self, topic: Topic) -> float:
        """话题可写性评分 (0~25)
        
        基于话题分类关键词判断是否适合写资讯评论
        """
        weight = classify_topic_weight(topic.title)
        return weight * 25.0

    def _score_discussion_depth(self, topic: Topic) -> float:
        """讨论深度评分 (0~25)
        
        评估话题是否有足够的分析和评论空间
        """
        depth = estimate_discussion_depth(topic.title)
        return depth * 25.0

    @staticmethod
    def _is_similar(title1: str, title2: str) -> bool:
        """判断两个标题是否相似"""
        if title1 == title2:
            return True
        # 去掉特殊字符后比较
        clean = lambda s: "".join(c for c in s if c.isalnum() or c.isspace())
        c1, c2 = clean(title1), clean(title2)
        if not c1 or not c2:
            return False
        return SequenceMatcher(None, c1, c2).ratio() >= TopicAggregator.SIMILARITY_THRESHOLD

    @staticmethod
    def _merge_same_topics(same: list[Topic]) -> Topic:
        """合并同一话题的多平台数据"""
        base = same[0]
        sources = list(set(t.source for t in same))
        max_hot = max(t.hot_value for t in same)
        best_rank = min(t.rank for t in same)

        # 汇总描述
        descs = [t.description for t in same if t.description]
        combined_desc = " | ".join(descs) if descs else ""

        # 优先选有 url 的
        urls = [t.url for t in same if t.url]
        best_url = urls[0] if urls else ""

        return Topic(
            title=base.title,
            hot_value=max_hot,
            url=best_url,
            source="+".join(sources),
            rank=best_rank,
            description=combined_desc,
            collected_at=base.collected_at
        )

    def save_report(self, topics: list[Topic], filepath: str):
        """保存话题采集报告"""
        report = {
            "collected_at": datetime.now().isoformat(),
            "total_topics": len(topics),
            "topics": [t.to_dict() for t in topics],
            "summary": {
                "sources": list(set(t.source for t in topics)),
                "hot_range": f"热度 {topics[-1].hot_value}-{topics[0].hot_value}" if topics else "N/A"
            }
        }
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        logger.info(f"话题报告已保存到 {filepath}")
