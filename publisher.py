"""
头条创作者平台发布器
使用 Playwright 自动化登录、发文流程
"""
import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

logger = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parent


def _env_flag(name: str) -> Optional[bool]:
    """Read a boolean environment variable, returning None when unset."""
    value = os.environ.get(name)
    if value is None:
        return None
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _default_headless() -> bool:
    """Use headless Chromium automatically on Linux servers without a display."""
    configured = _env_flag("TOUTIAO_HEADLESS")
    if configured is not None:
        return configured
    return sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    )


def _resolve_media_path(path_value: str, article_dir: Path) -> Path:
    """Resolve an article media path without depending on the process cwd."""
    raw = os.path.expandvars(os.path.expanduser(str(path_value).strip()))
    if not raw:
        return Path()

    # A Windows absolute path cannot point to a local file on Linux. Keeping it
    # as-is produces a clearer warning than treating it as a relative path.
    if sys.platform.startswith("linux") and re.match(r"^[A-Za-z]:[\\/]", raw):
        return Path(raw)

    path = Path(raw)
    candidates = [path] if path.is_absolute() else [article_dir / path, PROJECT_DIR / path]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return candidates[0].resolve()


class ToutiaoPublisher:
    """头条自动发布器"""

    LOGIN_URL = "https://mp.toutiao.com/auth/page/login/"
    DASHBOARD_URL = "https://mp.toutiao.com"
    PUBLISH_URL = "https://mp.toutiao.com/profile_v4/graphic/publish"
    ARTICLES_PATH = "/profile_v4/graphic/articles"

    def __init__(self, headless: Optional[bool] = None,
                 session_dir: str = "data/session", output_dir: str = None):
        self.headless = _default_headless() if headless is None else headless
        session_path = Path(session_dir).expanduser()
        self.session_dir = (
            session_path if session_path.is_absolute() else PROJECT_DIR / session_path
        ).resolve()
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.session_file = self.session_dir / "toutiao_state.json"

        # 截图输出目录：默认按本次运行时间归档到项目 outputs/YYYYMMDD_HH/scans
        if output_dir is None:
            project_dir = os.path.dirname(os.path.abspath(__file__))
            output_dir = os.path.join(
                project_dir,
                "outputs",
                datetime.now().strftime("%Y%m%d_%H"),
                "scans",
            )
        output_path = Path(output_dir).expanduser()
        self.output_dir = (
            output_path if output_path.is_absolute() else PROJECT_DIR / output_path
        ).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self._playwright = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None

    async def start(self):
        """启动浏览器"""
        if self._playwright:
            return
        launch_options = {"headless": self.headless, "args": []}
        if sys.platform.startswith("linux"):
            launch_options["args"].append("--disable-dev-shm-usage")
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                launch_options["args"].append("--no-sandbox")

        executable_path = os.environ.get("TOUTIAO_BROWSER_PATH", "").strip()
        browser_channel = os.environ.get("TOUTIAO_BROWSER_CHANNEL", "").strip()
        if executable_path:
            if not Path(executable_path).is_file():
                raise FileNotFoundError(f"TOUTIAO_BROWSER_PATH 不存在: {executable_path}")
            launch_options["executable_path"] = executable_path
        elif browser_channel:
            launch_options["channel"] = browser_channel

        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(**launch_options)
            context_options = {
                "viewport": {"width": 1280, "height": 800},
                "locale": "zh-CN",
            }
            if self.session_file.is_file() and self.session_file.stat().st_size > 0:
                try:
                    with self.session_file.open("r", encoding="utf-8") as f:
                        state = json.load(f)
                    if isinstance(state, dict) and "cookies" in state:
                        context_options["storage_state"] = str(self.session_file)
                        logger.info("检测到已保存的登录状态，尝试恢复...")
                except (OSError, json.JSONDecodeError) as exc:
                    logger.warning(f"忽略无效的会话文件 {self.session_file}: {exc}")

            self._context = await self._browser.new_context(**context_options)
            self._page = await self._context.new_page()
            logger.info("浏览器已启动（headless=%s, platform=%s）", self.headless, sys.platform)
        except Exception:
            await self.close()
            raise

    async def close(self):
        """关闭浏览器"""
        try:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
        finally:
            if self._playwright:
                await self._playwright.stop()
            self._page = None
            self._context = None
            self._browser = None
            self._playwright = None
        logger.info("浏览器已关闭")

    async def login(self) -> bool:
        """执行登录流程"""
        logger.info("开始登录头条创作者平台...")

        # 先访问首页建立会话，再跳转登录页
        try:
            await self._page.goto("https://mp.toutiao.com/", wait_until="domcontentloaded", timeout=30000)
        except Exception:
            logger.warning("首页加载慢，直接跳转登录页")

        await self._page.goto(self.LOGIN_URL, wait_until="domcontentloaded", timeout=60000)

        if await self._check_logged_in():
            logger.info("已处于登录状态")
            await self._save_session()
            return True

        logger.info("========================================")
        logger.info("请在浏览器中手动完成登录（扫码/手机号）")
        logger.info("登录完成后，脚本将自动继续...")
        logger.info("========================================")

        if self.headless:
            login_image = self.output_dir / "login_qr.png"
            await self._page.screenshot(path=str(login_image), full_page=True)
            logger.info("无头模式登录页截图已保存: %s", login_image)

        try:
            await self._wait_for_login(timeout=300)
            logger.info("登录成功！")
            await self._save_session()
            return True
        except TimeoutError:
            logger.error("登录超时（5分钟），请重试")
            return False

    async def publish_article(self, article_data: dict) -> bool:
        """
        发布文章到头条

        Args:
            article_data: 包含 title, content, images 等字段的字典
                          images: { "cover": "path", "inline": ["path1", "path2"] }
        """
        try:
            # 确保已登录
            if not await self._check_logged_in():
                logger.info("需要先登录...")
                if not await self.login():
                    return False

            # 导航到发布页面
            logger.info("导航到发布页面...")
            await self._page.goto(self.PUBLISH_URL, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1.5)

            # 关闭可能出现的 AI 助手抽屉和其他弹窗
            await self._dismiss_overlays()

            # 保存页面截图以便调试
            await self._page.screenshot(path=str(self.output_dir / "publish_page.png"))
            logger.info(f"已保存发布页面截图: {self.output_dir}/publish_page.png")

            # 填写标题
            title = article_data.get("title", "")
            images = article_data.get("images", {})
            logger.info(f"填写标题: {title}")
            if not await self._fill_title(title):
                logger.error("填写标题失败")
                await self._page.screenshot(path=str(self.output_dir / "error_title.png"))
                return False

            await asyncio.sleep(0.3)

            # 填写正文（包含内文插图）
            content = article_data.get("content", "")
            inline_images = images.get("inline", [])
            logger.info("填写正文内容...")
            if not await self._fill_content_with_images(content, inline_images):
                logger.error("填写正文失败")
                await self._page.screenshot(path=str(self.output_dir / "error_content.png"))
                return False

            await asyncio.sleep(0.3)

            # 上传封面图（需要先滚动到底部让封面区域可见）
            cover_path = images.get("cover", "")
            if cover_path:
                logger.info(f"上传封面图: {cover_path}")
                # 滚动到底部确保封面区域在视口内
                await self._page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(0.5)
                await self._upload_cover(cover_path)
                # 等待封面模态完全关闭（解决确定按钮点击后模态仍遮挡的问题）
                await asyncio.sleep(2.0)
                # 强制关闭可能残留的封面选择模态
                await self._page.evaluate("""
                    document.querySelectorAll('.byte-modal, .byte-modal-mask, [class*="cover-modal"], [class*="CoverModal"]').forEach(el => {
                        if (el.offsetParent !== null) {
                            const closeBtn = el.querySelector('[class*="close"], [class*="cancel"], button[aria-label*="close"]');
                            if (closeBtn) closeBtn.click();
                        }
                    });
                """)
                await asyncio.sleep(0.5)

            # 保存当前编辑器截图
            await self._page.screenshot(path=str(self.output_dir / "before_preview.png"))

            # 点击"预览并发布"进入预览页
            logger.info("点击预览并发布...")
            if not await self._click_preview_and_publish():
                logger.error("点击预览并发布失败")
                await self._page.screenshot(path=str(self.output_dir / "error_preview_click.png"))
                return False

            # 等待预览页加载
            await asyncio.sleep(4.0)
            await self._page.screenshot(path=str(self.output_dir / "preview_page.png"))
            logger.info(f"已保存预览页截图: {self.output_dir}/preview_page.png")

            # 在预览页检查并补充封面（如果编辑页上传失败）
            if cover_path:
                logger.info(f"在预览页检查封面图: {cover_path}")
                await self._handle_cover_on_preview(cover_path)

            # 在预览页点击最终发布
            logger.info("点击最终发布...")
            if not await self._click_final_publish():
                logger.error("点击最终发布失败")
                await self._page.screenshot(path=str(self.output_dir / "error_final_publish.png"))
                return False

            await self._save_session()
            logger.info("文章发布成功！")
            return True

        except Exception as e:
            logger.error(f"发布过程出错: {e}")
            try:
                await self._page.screenshot(path=str(self.output_dir / "error_screenshot.png"))
                logger.info(f"已保存错误截图: {self.output_dir}/error_screenshot.png")
            except:
                pass
            return False

    async def _check_logged_in(self) -> bool:
        """检查是否已登录"""
        try:
            current_url = self._page.url
            # 如果当前页面已不是登录页，直接判断
            if "login" not in current_url and "auth" not in current_url:
                await asyncio.sleep(1)
                # 检查页面是否有用户信息
                avatar = await self._page.query_selector('[class*="avatar"], [class*="Avatar"], img[class*="user"]')
                username = await self._page.query_selector('[class*="username"], [class*="user-name"], [class*="name"]')
                if avatar or username:
                    return True
                # 再试试导航到首页确认
                try:
                    await self._page.goto(self.DASHBOARD_URL, wait_until="domcontentloaded", timeout=20000)
                except Exception:
                    pass
                await asyncio.sleep(2)
                current_url = self._page.url
                if "login" in current_url or "auth" in current_url:
                    return False
                avatar = await self._page.query_selector('[class*="avatar"], [class*="Avatar"]')
                username = await self._page.query_selector('[class*="username"], [class*="user-name"]')
                return avatar is not None or username is not None
            return False
        except Exception as e:
            logger.warning(f"检查登录状态异常: {e}")
            return False

    async def _wait_for_login(self, timeout: int = 300):
        """等待用户完成登录"""
        start = time.time()
        while time.time() - start < timeout:
            try:
                current_url = self._page.url
                if "login" not in current_url and "auth" not in current_url:
                    await asyncio.sleep(2)
                    if await self._check_logged_in():
                        return
            except:
                pass
            await asyncio.sleep(3)
        raise TimeoutError("登录等待超时")

    async def _dismiss_overlays(self):
        """关闭 AI 助手抽屉、弹窗、遮罩等干扰元素"""
        methods = [
            # 方法1: 按 Escape 键关闭弹窗
            ("Escape键", lambda: self._page.keyboard.press("Escape")),
            # 方法2: 点击遮罩层
            ("遮罩层", lambda: self._page.click(".byte-drawer-mask", timeout=2000)),
            # 方法3: 关闭 AI 助手按钮
            ("关闭按钮", lambda: self._page.click('[class*="ai-assistant"] [class*="close"], [class*="drawer-close"], .byte-drawer [class*="close"]', timeout=2000)),
            # 方法4: JS 直接移除遮罩
            ("JS移除", lambda: self._page.evaluate(
                "document.querySelectorAll('.byte-drawer-mask, .byte-drawer-wrapper').forEach(el => el.remove())")),
        ]

        for name, action in methods:
            try:
                await action()
                await asyncio.sleep(0.5)
                # 检查是否还存在遮罩
                mask = await self._page.query_selector('.byte-drawer-mask')
                if not mask:
                    logger.info(f"已关闭AI助手抽屉（{name}）")
                    return
            except Exception:
                continue

        logger.info("未检测到需要关闭的弹窗，继续执行")

    async def _fill_title(self, title: str) -> bool:
        """填写文章标题"""
        try:
            selectors = [
                'input[placeholder*="标题"]',
                'input[class*="title"]',
                '.article-title input',
                '[class*="title-input"] input',
                'textarea[placeholder*="标题"]',
                'input[type="text"]',
                '[contenteditable="true"][class*="title"]',
            ]

            for selector in selectors:
                try:
                    element = await self._page.wait_for_selector(selector, timeout=3000)
                    if element:
                        await element.click()
                        await asyncio.sleep(0.3)
                        await self._page.keyboard.press("Control+a")
                        await self._page.keyboard.press("Backspace")
                        await element.fill(title)
                        logger.info(f"标题填写完成 (选择器: {selector})")
                        return True
                except:
                    continue

            # 最后兜底：通过键盘快捷键聚焦第一个输入框
            logger.info("尝试通过 Tab 键定位标题输入框...")
            await self._page.keyboard.press("Tab")
            await asyncio.sleep(0.5)
            await self._page.keyboard.press("Control+a")
            await asyncio.sleep(0.2)
            await self._page.keyboard.type(title)
            logger.info("标题填写完成 (Tab定位)")
            return True

        except Exception as e:
            logger.error(f"填写标题异常: {e}")
            return False

    async def _fill_content_with_images(self, content: str, image_paths: list) -> bool:
        """填写文章正文，支持分散插入图片（开头/中间/末尾）"""
        try:
            # 再次确保遮罩已关闭
            await self._dismiss_overlays()

            # 找到编辑区域
            editor = await self._find_editor()
            if not editor:
                logger.warning("未找到正文编辑区域")
                return False

            await editor.click()
            await asyncio.sleep(0.5)

            # 清空编辑器现有内容
            await self._page.keyboard.press("Control+a")
            await asyncio.sleep(0.2)
            await self._page.keyboard.press("Backspace")
            await asyncio.sleep(0.2)

            # 将内容按段落拆分
            paragraphs = content.split('\n\n')
            if len(paragraphs) == 1 and '\n' in content:
                paragraphs = content.split('\n')

            # 过滤空段落
            paragraphs = [p.strip() for p in paragraphs if p.strip()]
            num_paras = len(paragraphs)
            num_imgs = len(image_paths)
            logger.info(f"文章共 {num_paras} 段，图片 {num_imgs} 张")

            # ── 计算每张图片的插入位置（0-based 段落索引，插在该段之后） ──
            if num_imgs == 0:
                img_positions = []
            elif num_imgs == 1:
                img_positions = [num_paras // 2]          # 1 张 → 中间
            elif num_imgs == 2:
                # 2 张 → 第 1 张靠前（第 2-3 段后），第 2 张在中间
                first = min(3, max(1, num_paras // 4))
                second = num_paras // 2
                img_positions = [first, second]
            else:
                step = num_paras // (num_imgs + 1)
                img_positions = [step * (i + 1) for i in range(num_imgs)]

            # 确保不越界
            img_positions = [min(p, num_paras - 1) for p in img_positions]
            pos_to_img = {p: i for i, p in enumerate(img_positions)}
            logger.info(f"图片插入位置（段落索引）: {img_positions}")

            # ── 逐段写入，碰到图片位置就插入 ──
            editor_selector = '[contenteditable="true"]:not([class*="title"])'

            for i, para in enumerate(paragraphs):
                # 插入段落，并紧跟把光标移到编辑器末尾
                await self._page.evaluate("""
                    ([editorSelector, paragraph, paragraphIndex]) => {
                    const editor = document.querySelector(editorSelector);
                    if (editor) {
                        const p = document.createElement('p');
                        p.textContent = paragraph;
                        p.setAttribute('data-para-idx', String(paragraphIndex));
                        editor.appendChild(p);
                        const range = document.createRange();
                        range.selectNodeContents(editor);
                        range.collapse(false);
                        const sel = window.getSelection();
                        sel.removeAllRanges();
                        sel.addRange(range);
                    }
                    }
                """, [editor_selector, para, i])
                await asyncio.sleep(0.1)

                # 当前段落后是否需要插入图片
                if i in pos_to_img:
                    img_idx = pos_to_img[i]
                    img_path = image_paths[img_idx]
                    position_desc = "开头" if i <= 2 else ("中间" if i < num_paras - 2 else "末尾")
                    logger.info(
                        f"在「第 {i + 1} 段后」（{position_desc}）插入图片 {img_idx + 1}/{num_imgs}: "
                        f"{os.path.basename(img_path)}"
                    )

                    # 确保编辑器拥有焦点，再触发工具栏图片上传
                    await editor.click()
                    await asyncio.sleep(0.3)
                    await self._insert_image(img_path)
                    await asyncio.sleep(0.5)

            logger.info("正文填写完成")
            return True

        except Exception as e:
            logger.error(f"填写正文异常: {e}")
            return False

    async def _find_editor(self):
        """查找文章编辑器元素"""
        # 策略1: contenteditable 区域
        try:
            editor = await self._page.wait_for_selector(
                '[contenteditable="true"]:not([class*="title"])', timeout=5000)
            if editor:
                return editor
        except:
            pass

        # 策略2: iframe 中的编辑器
        try:
            for frame in self._page.frames:
                try:
                    editor = await frame.wait_for_selector(
                        '[contenteditable="true"]', timeout=2000)
                    if editor:
                        return editor
                except:
                    continue
        except:
            pass

        # 策略3: 富文本编辑器 div
        try:
            for cls in ['[class*="editor"]', '[class*="Editor"]',
                        '[class*="rich-text"]', '[class*="richtext"]',
                        '[class*="ql-editor"]', '.ProseMirror']:
                try:
                    editor = await self._page.wait_for_selector(cls, timeout=2000)
                    if editor:
                        return editor
                except:
                    continue
        except:
            pass

        return None

    async def _paste_text(self, text: str):
        """通过剪切板粘贴文本到编辑器（比 type 快很多）"""
        # 方法：使用 evaluate 直接设置剪切板内容 + 触发 paste
        # Playwright 的 clipboard API 需要特殊处理
        try:
            # 先尝试 evaluate 直接插入 HTML/文本
            await self._page.evaluate("""
                value => {
                const editor = document.querySelector('[contenteditable="true"]');
                if (editor) {
                    const sel = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(editor);
                    range.collapse(false);
                    sel.removeAllRanges();
                    sel.addRange(range);
                    document.execCommand('insertText', false, value);
                }
                }
            """, text)
            await asyncio.sleep(0.3)
            return
        except Exception as e:
            logger.debug(f"evaluate 方式失败: {e}")

        # 兜底：逐字输入（慢但可靠）
        try:
            await self._page.keyboard.type(text, delay=5)
        except:
            pass

    async def _confirm_image_dialog(self):
        """图片上传后，点击确认对话框的'确定'按钮"""
        try:
            # 等待对话框出现（缩短等待）
            await asyncio.sleep(0.5)
            confirm_selectors = [
                'button:has-text("确定")',
                'button:has-text("确认")',
                '[class*="confirm"] button',
            ]
            for sel in confirm_selectors:
                try:
                    btn = await self._page.wait_for_selector(sel, timeout=1500)
                    if btn:
                        await btn.click(no_wait_after=True)
                        logger.info("已点击图片上传确认按钮")
                        await asyncio.sleep(0.5)
                        return
                except:
                    continue
        except Exception as e:
            logger.debug(f"图片确认对话框处理: {e}")

    async def _insert_image_via_toolbar(self, abs_path: str) -> bool:
        """Use the article editor image toolbar and its local-upload dialog."""
        buttons = self._page.locator(".syl-toolbar-button")
        image_button = None
        image_terms = ("图片", "插图", "image", "picture", "photo")

        for index in range(await buttons.count()):
            button = buttons.nth(index)
            try:
                metadata = await button.evaluate("""el => [
                    el.getAttribute('aria-label') || '',
                    el.getAttribute('title') || '',
                    el.getAttribute('data-tooltip') || '',
                    el.getAttribute('data-type') || '',
                    el.className || '',
                    el.innerText || '',
                    el.innerHTML || ''
                ].join(' ').toLowerCase()""")
                if any(term in metadata for term in image_terms):
                    image_button = button
                    break
            except Exception:
                continue

        if image_button is None:
            # 当前编辑器没有给图片按钮提供可读的 aria/title 属性，按截图中的
            # 工具栏顺序使用第 12 个按钮作为最后兜底。
            if await buttons.count() > 11:
                candidate = buttons.nth(11)
                if await candidate.is_visible():
                    image_button = candidate
                    logger.debug("使用 .syl-toolbar-button 第 12 个按钮作为图片入口")
            if image_button is None:
                logger.debug(".syl-toolbar-button 中未找到图片按钮")
                return False

        try:
            await image_button.click()
            await asyncio.sleep(0.5)
            local_upload = self._page.get_by_text("本地上传", exact=True)
            if await local_upload.count() == 0:
                local_upload = self._page.locator("button:has-text('本地上传')")
            if await local_upload.count() == 0:
                logger.warning("图片弹窗已打开，但未找到‘本地上传’按钮")
                return False

            # Clicking the dialog button normally opens the browser file chooser.
            try:
                async with self._page.expect_file_chooser(timeout=5000) as chooser_info:
                    await local_upload.first.click()
                chooser = await chooser_info.value
                await chooser.set_files(abs_path)
            except Exception:
                # Some editor versions attach the input after the click instead.
                await asyncio.sleep(0.5)
                file_inputs = self._page.locator("input[type='file']")
                input_count = await file_inputs.count()
                for index in range(input_count - 1, -1, -1):
                    candidate = file_inputs.nth(index)
                    try:
                        accept = (await candidate.get_attribute("accept") or "").lower()
                        if "image" in accept or index == input_count - 1:
                            await candidate.set_input_files(abs_path)
                            break
                    except Exception:
                        continue
                else:
                    logger.warning("点击‘本地上传’后未找到文件选择控件")
                    return False

            logger.info(f"图片已通过正文工具栏上传: {os.path.basename(abs_path)}")
            await self._confirm_image_dialog()
            await asyncio.sleep(0.8)
            return True
        except Exception as e:
            logger.warning(f"正文工具栏上传图片失败: {e}")
            return False

    async def _insert_image(self, image_path: str):
        """在编辑器中插入图片 — 快速混合策略"""
        if not os.path.exists(image_path):
            logger.warning(f"图片不存在: {image_path}")
            return

        abs_path = os.path.abspath(image_path)
        FC_TIMEOUT = 3000

        try:
            # 正文编辑器使用 syl-toolbar-button 打开图片弹窗，优先走该流程。
            if await self._insert_image_via_toolbar(abs_path):
                return

            # ── 策略1: 找任何可用的 file input 直接 set_files ──
            for sel in [
                'input[type="file"]',
                'input[type="file"][accept*="image"]',
                'input[type="file"]:not([accept])',
            ]:
                try:
                    file_input = await self._page.wait_for_selector(sel, timeout=2000)
                    if file_input:
                        await file_input.set_input_files(abs_path)
                        logger.info(f"图片已上传（input: {sel}）: {os.path.basename(image_path)}")
                        await self._confirm_image_dialog()
                        return
                except:
                    continue

            # ── 策略2: JS 触发隐藏 file input + 文件选择器 ──
            triggered = await self._page.evaluate("""
                (() => {
                    const inputs = document.querySelectorAll('input[type="file"]');
                    for (const inp of inputs) {
                        if (inp.offsetParent === null || inp.style.display === 'none' || inp.style.visibility === 'hidden') {
                            inp.click();
                            return 'hidden';
                        }
                    }
                    if (inputs.length > 0) { inputs[0].click(); return 'visible'; }
                    return 'none';
                })()
            """)

            if triggered != 'none':
                try:
                    async with self._page.expect_file_chooser(timeout=FC_TIMEOUT) as fc_info:
                        pass
                    file_chooser = await fc_info.value
                    await file_chooser.set_files(abs_path)
                    logger.info(f"图片已上传（file chooser）: {os.path.basename(image_path)}")
                    await self._confirm_image_dialog()
                    return
                except:
                    pass

            # ── 策略3: 工具栏按钮（短超时）──
            img_btn = await self._page.evaluate("""
                (() => {
                    const toolbar = document.querySelector('[class*="toolbar"], [class*="Toolbar"]');
                    if (!toolbar) return null;
                    const buttons = toolbar.querySelectorAll('button, [role="button"]');
                    for (const btn of buttons) {
                        const text = btn.textContent || btn.title || '';
                        const html = btn.innerHTML || '';
                        if (text.includes('图片') || text.includes('image') || text.includes('Image') ||
                            html.includes('image') || html.includes('picture') || html.includes('photo') ||
                            html.includes('<svg')) {
                            btn.dataset.ttImgBtn = 'true';
                            return true;
                        }
                    }
                    return false;
                })()
            """)

            if img_btn:
                try:
                    btn = await self._page.wait_for_selector('[data-tt-img-btn="true"]', timeout=2000)
                    if btn:
                        async with self._page.expect_file_chooser(timeout=FC_TIMEOUT) as fc_info:
                            await btn.click()
                        file_chooser = await fc_info.value
                        await file_chooser.set_files(abs_path)
                        logger.info(f"图片已上传（工具栏）: {os.path.basename(image_path)}")
                        await self._confirm_image_dialog()
                        return
                except:
                    pass

            # ── 策略4: CSS 选择器速查 ──
            for sel in [
                'button[class*="image"]', '[class*="toolbar"] [class*="img"]',
                '[class*="icon-picture"]', '[class*="icon-image"]',
            ]:
                try:
                    btn = await self._page.wait_for_selector(sel, timeout=1000)
                    if btn:
                        async with self._page.expect_file_chooser(timeout=FC_TIMEOUT) as fc_info:
                            await btn.click()
                        file_chooser = await fc_info.value
                        await file_chooser.set_files(abs_path)
                        logger.info(f"图片已上传（{sel}）: {os.path.basename(image_path)}")
                        await self._confirm_image_dialog()
                        return
                except:
                    continue

            logger.warning(f"未能找到图片上传入口，跳过: {image_path}")

        except Exception as e:
            logger.error(f"插入图片异常: {e}")

    async def _open_cover_upload_dialog(self) -> Optional[str]:
        """Open the cover picker through replace or add, preferring replace."""
        replace_buttons = self._page.locator(".article-cover-img-replace")
        try:
            replace_count = await replace_buttons.count()
        except Exception:
            replace_count = 0

        for index in range(replace_count):
            button = replace_buttons.nth(index)
            try:
                await button.scroll_into_view_if_needed(timeout=2000)
                # The replace action is commonly hidden until the cover is hovered.
                parent = button.locator("xpath=..")
                if await parent.count():
                    await parent.hover(timeout=2000)
                await button.click(force=True, timeout=3000)
                logger.info("检测到已有封面，已点击替换按钮")
                return "replace"
            except Exception as exc:
                logger.debug("点击第 %s 个封面替换按钮失败: %s", index + 1, exc)

        logger.info("未检测到已有封面，点击封面添加区域...")
        try:
            cover_selectors = [
                '.article-cover-add',
                '[class*="article-cover-add"]',
                '[class*="cover-add"]',
                '[class*="cover-add"] div',
                'div[class*="cover"]:has-text("+")',
            ]
            for sel in cover_selectors:
                try:
                    el = await self._page.wait_for_selector(sel, timeout=2000)
                    if el:
                        await el.click()
                        logger.info(f"封面区域已点击 (选择器: {sel})")
                        return "add"
                except:
                    continue

            # If the replace overlay or add area is difficult to click, use DOM click.
            clicked_type = await self._page.evaluate("""
                (() => {
                    const replace = document.querySelector('.article-cover-img-replace');
                    if (replace) { replace.click(); return 'replace'; }
                    const addArea = document.querySelector('.article-cover-add');
                    if (addArea) { addArea.click(); return 'article-cover-add'; }
                    const alt = document.querySelector('[class*="cover-add"]');
                    if (alt) { alt.click(); return 'cover-add'; }
                    for (const el of document.querySelectorAll('div, span')) {
                        const text = (el.textContent || '').trim();
                        const rect = el.getBoundingClientRect();
                        if ((text === '+' || text === '＋') && rect.width > 40 && rect.height > 40) {
                            el.click(); return 'plus-sign';
                        }
                    }
                    return 'none';
                })()
            """)
            logger.info(f"JS 点击封面入口: {clicked_type}")
            return None if clicked_type == "none" else clicked_type
        except Exception as exc:
            logger.warning("打开封面上传弹窗失败: %s", exc)
            return None

    async def _select_cover_upload_tab(self) -> bool:
        """Select the cover drawer's exact '上传图片' tab."""
        try:
            tabs = self._page.get_by_text("上传图片", exact=True)
            for index in range(await tabs.count()):
                tab = tabs.nth(index)
                if await tab.is_visible():
                    await tab.click(timeout=3000)
                    logger.info("已点击封面弹窗顶部的上传图片")
                    return True
        except Exception as exc:
            logger.debug("Playwright 点击上传图片标签失败: %s", exc)

        try:
            clicked = await self._page.evaluate("""
                (() => {
                    const candidates = Array.from(document.querySelectorAll(
                        '[role="tab"], button, a, div, span'
                    ));
                    const target = candidates.find(el => {
                        const text = (el.textContent || '').trim();
                        return text === '上传图片' && el.offsetParent !== null;
                    });
                    if (!target) return false;
                    target.click();
                    return true;
                })()
            """)
            if clicked:
                logger.info("已通过 JS 点击封面弹窗顶部的上传图片")
                return True
        except Exception as exc:
            logger.debug("JS 点击上传图片标签失败: %s", exc)

        logger.warning("封面替换弹窗中未找到上传图片标签")
        return False

    async def _upload_cover(self, cover_path: str):
        """上传封面图 - 通过弹窗交互：替换/添加 -> 本地上传 -> 选文件 -> 确定"""
        if not os.path.exists(cover_path):
            logger.warning(f"封面图不存在: {cover_path}")
            return

        abs_path = os.path.abspath(cover_path)

        try:
            # 步骤1: 滚动到底部让封面区域可见
            await self._page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1)

            # 步骤2: 已有封面时点击替换，否则点击添加区域
            entry_type = await self._open_cover_upload_dialog()
            if not entry_type:
                logger.warning("未找到封面替换或添加入口")
                return
            logger.info("已通过 %s 入口打开封面选择页", entry_type)

            await asyncio.sleep(1.5)

            # 替换现有封面时，抽屉默认停在“正文图片”，需先进入“上传图片”。
            if entry_type == "replace":
                if not await self._select_cover_upload_tab():
                    logger.warning("无法切换到上传图片页面，终止封面替换")
                    return
                await asyncio.sleep(0.8)

            # 步骤3: 等待弹窗出现，点击"本地上传"按钮并处理文件选择器
            logger.info("点击本地上传按钮...")
            try:
                async with self._page.expect_file_chooser(timeout=8000) as fc_info:
                    # 通过 JS 点击"本地上传"按钮
                    upload_clicked = await self._page.evaluate("""
                        (() => {
                            const buttons = Array.from(document.querySelectorAll('button, div, span'));
                            for (const btn of buttons) {
                                const text = (btn.textContent || '').trim();
                                if (text === '本地上传' || text.includes('本地上传')) {
                                    btn.click();
                                    return 'local-upload';
                                }
                            }
                            return 'none';
                        })()
                    """)
                    logger.info(f"本地上传点击结果: {upload_clicked}")

                file_chooser = await fc_info.value
                await file_chooser.set_files(abs_path)
                logger.info(f"已选择封面文件: {cover_path}")
            except Exception as e:
                logger.warning(f"文件选择器处理异常: {e}")
                # 尝试备选: 直接找弹窗里的 file input
                try:
                    file_input = await self._page.wait_for_selector(
                        'input[type="file"]', timeout=3000)
                    if file_input:
                        await file_input.set_input_files(abs_path)
                        logger.info(f"通过 input 上传封面: {cover_path}")
                except:
                    logger.warning("封面文件上传失败")
                    # 尝试关闭弹窗
                    await self._page.evaluate("""
                        const closeBtn = document.querySelector('button[class*="close"], .close, [class*="dialog"] button');
                        if (closeBtn) closeBtn.click();
                    """)
                    return

            # 步骤4: 等待图片上传完成（检测"已上传"文字或缩略图）
            logger.info("等待封面上传完成...")
            for _ in range(15):  # 最多等15秒
                await asyncio.sleep(1)
                uploaded = await self._page.evaluate("""
                    (() => {
                        const bodyText = document.body.textContent || '';
                        return bodyText.includes('已上传') || bodyText.includes('上传成功');
                    })()
                """)
                if uploaded:
                    logger.info("封面图片已上传至弹窗")
                    break
            else:
                logger.warning("等待封面上传超时，继续尝试点击确定")

            await asyncio.sleep(1)

            # 步骤5: 点击"确定"按钮关闭弹窗
            logger.info("点击确定按钮...")
            confirmed = await self._page.evaluate("""
                (() => {
                    const buttons = Array.from(document.querySelectorAll('button, div[role="button"]'));
                    // 优先找红色/主色确定按钮
                    for (const btn of buttons) {
                        const text = (btn.textContent || '').trim();
                        if (text === '确定' || text === '确认') {
                            // 检查是否是主按钮样式（通常红色）
                            const style = window.getComputedStyle(btn);
                            const bg = style.backgroundColor || '';
                            if (bg.includes('255') || bg.includes('red') || bg.includes('220')) {
                                btn.click();
                                return 'primary-confirm';
                            }
                        }
                    }
                    // 兜底: 找任何确定按钮
                    for (const btn of buttons) {
                        const text = (btn.textContent || '').trim();
                        if (text === '确定' || text === '确认') {
                            btn.click();
                            return 'confirm';
                        }
                    }
                    return 'none';
                })()
            """)
            logger.info(f"确定按钮点击结果: {confirmed}")

            if confirmed != 'none':
                logger.info(f"封面图上传完成: {cover_path}")
                await asyncio.sleep(0.5)
            else:
                logger.warning("未找到确定按钮")

        except Exception as e:
            logger.error(f"上传封面异常: {e}")

    async def _click_publish(self) -> bool:
        """点击发布按钮"""
        try:
            publish_selectors = [
                'button:has-text("预览并发布")',
                'button:has-text("发布")',
                'button:has-text("发表")',
                '[class*="publish"] button',
                '.publish-btn',
                'button[class*="submit"]',
                'text=发布',
            ]

            for selector in publish_selectors:
                try:
                    btn = await self._page.wait_for_selector(selector, timeout=3000)
                    if btn:
                        is_visible = await btn.is_visible()
                        is_enabled = await btn.is_enabled()
                        if is_visible and is_enabled:
                            await btn.click(no_wait_after=True)
                            logger.info(f"已点击发布按钮 (选择器: {selector})")
                            await asyncio.sleep(1)

                            # 检查是否有验证错误（如封面缺失）
                            error_msg = await self._check_publish_errors()
                            if error_msg:
                                logger.error(f"发布被阻止: {error_msg}")
                                return False

                            success = await self._check_publish_success()
                            if success:
                                return True
                            # 可能还有二次确认弹窗
                            confirm_btn = await self._page.query_selector(
                                'button:has-text("确定"), button:has-text("确认"), '
                                'button:has-text("发布")')
                            if confirm_btn:
                                await confirm_btn.click(no_wait_after=True)
                                await asyncio.sleep(1)
                                return True
                            return True
                except:
                    continue

            logger.warning("未找到发布按钮")
            return False

        except Exception as e:
            logger.error(f"点击发布异常: {e}")
            return False

    async def _check_publish_errors(self) -> str:
        """检查是否有阻止发布的错误提示"""
        try:
            error_selectors = [
                '[class*="error"]',
                '[class*="toast"]',
                'text=请设置封面',
                'text=封面不能为空',
                'text=请添加封面',
            ]
            for sel in error_selectors:
                try:
                    elem = await self._page.wait_for_selector(sel, timeout=2000)
                    if elem:
                        text = await elem.text_content()
                        if text and ('封面' in text or 'error' in text.lower() or '失败' in text):
                            return text.strip()
                except:
                    continue
            return ""
        except:
            return ""

    async def _check_publish_success(self, timeout: float = 15.0) -> bool:
        """Wait for a success toast or navigation to the article list."""
        deadline = time.monotonic() + timeout
        success_texts = ("提交成功", "发布成功")

        while True:
            try:
                current_path = urlsplit(self._page.url).path.rstrip("/")
                if current_path == self.ARTICLES_PATH:
                    logger.info("发布成功，页面已跳转到文章列表: %s", self._page.url)
                    return True

                for text in success_texts:
                    indicator = self._page.get_by_text(text, exact=True).first
                    if await indicator.is_visible():
                        logger.info("检测到发布成功提示: %s", text)
                        return True
            except Exception as exc:
                logger.debug("检查发布成功状态异常: %s", exc)

            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.5)

    async def _confirm_publish_result(self) -> bool:
        """Confirm that the final click produced a success state or navigation."""
        if await self._check_publish_success():
            return True

        error_message = await self._check_publish_errors()
        if error_message:
            logger.error("发布被阻止: %s", error_message)
            return False

        logger.error(
            "点击发布后既未检测到成功提示，也未跳转到文章列表，当前 URL: %s",
            self._page.url,
        )
        return False

    async def _click_preview_and_publish(self) -> bool:
        """点击编辑页的'预览并发布'按钮"""
        try:
            # 优先精确匹配'预览并发布'，避免点到'定时发布'
            logger.info("JS点击预览并发布按钮...")
            clicked = await self._page.evaluate("""
                (() => {
                    const btns = Array.from(document.querySelectorAll(
                        'button, [role="button"], a'
                    ));
                    // 只接受按钮自身的精确文本，避免匹配包含发布字样的父容器。
                    const order = ['预览并发布', '发表'];
                    for (const keyword of order) {
                        const target = btns.find(b => {
                            const t = (b.textContent || '').replace(/\\s+/g, '').trim();
                            return t === keyword && b.offsetParent !== null && !b.disabled;
                        });
                        if (target) { target.click(); return keyword; }
                    }
                    return '';
                })()
            """)
            if clicked:
                logger.info(f"JS已点击按钮: {clicked}")
            else:
                logger.warning("未找到预览并发布按钮")
                return False
            await asyncio.sleep(3)

            # 处理可能出现的定时发布弹窗（点击关闭）
            await self._dismiss_scheduling_dialog()

            return True
        except Exception as e:
            logger.error(f"点击预览并发布异常: {e}")
            return False

    async def _dismiss_scheduling_dialog(self):
        """关闭定时发布弹窗"""
        try:
            # 只检查真正的弹窗容器，不能把编辑页底部的“定时发布”按钮当成弹窗。
            dialogs = self._page.locator(
                '[role="dialog"], [class*="modal"], [class*="Modal"], [class*="dialog"]'
            )
            dialog = None
            for index in range(await dialogs.count()):
                candidate = dialogs.nth(index)
                if await candidate.is_visible() and "定时发布" in (await candidate.inner_text()):
                    dialog = candidate
                    break
            if dialog:
                logger.info("检测到定时发布弹窗，点击关闭...")
                # 找关闭按钮（X 或 取消）
                close_btn = dialog.locator(
                    'button:has-text("取消"), [class*="close"], [class*="dialog-close"]'
                ).first
                if await close_btn.count():
                    await close_btn.click()
                    await asyncio.sleep(1)
                    logger.info("已关闭定时发布弹窗")
                else:
                    # 兜底：按 Escape
                    await self._page.keyboard.press("Escape")
                    await asyncio.sleep(1)
        except:
            pass

    async def _handle_cover_on_preview(self, cover_path: str):
        """在预览页处理封面上传/选择"""
        if not os.path.exists(cover_path):
            return
        abs_path = os.path.abspath(cover_path)

        try:
            # 等待预览页加载
            await asyncio.sleep(2)

            # 方法1: 查找封面设置按钮
            cover_actions = [
                'text=设置封面',
                'text=添加封面',
                'text=上传封面',
                '[class*="cover"]',
            ]
            for sel in cover_actions:
                try:
                    area = await self._page.wait_for_selector(sel, timeout=2000)
                    if area:
                        async with self._page.expect_file_chooser() as fc_info:
                            await area.click()
                        file_chooser = await fc_info.value
                        await file_chooser.set_files(abs_path)
                        logger.info(f"封面图已上传（预览页）: {cover_path}")
                        await asyncio.sleep(2)
                        return
                except:
                    continue

            # 方法2: JS查找封面相关按钮
            logger.info("尝试JS方式在预览页查找封面...")
            try:
                await self._page.evaluate("""
                    (() => {
                        const all = Array.from(document.querySelectorAll('*'));
                        const coverBtn = all.find(e => {
                            const t = (e.textContent || '').trim();
                            return t.includes('封面') || t.includes('设置') || t.includes('上传');
                        });
                        if (coverBtn) coverBtn.dataset.coverBtn = 'true';
                        return coverBtn ? coverBtn.textContent.trim() : '';
                    })()
                """)
                btn = await self._page.wait_for_selector('[data-cover-btn="true"]', timeout=2000)
                if btn:
                    async with self._page.expect_file_chooser() as fc_info:
                        await btn.click()
                    file_chooser = await fc_info.value
                    await file_chooser.set_files(abs_path)
                    logger.info(f"封面图已上传（JS查找预览页）: {cover_path}")
                    await asyncio.sleep(2)
                    return
            except:
                pass

            logger.warning("预览页未找到封面上传入口")
        except Exception as e:
            logger.error(f"预览页封面上传异常: {e}")

    async def _click_final_publish(self) -> bool:
        """在预览页点击最终发布按钮"""
        try:
            logger.info("JS点击最终发布按钮...")
            clicked = await self._page.evaluate("""
                (() => {
                    // 只搜索真正的按钮，并要求文本精确匹配，避免误点工具栏父元素。
                    const candidates = Array.from(document.querySelectorAll(
                        'button, [role="button"]'
                    ));
                    const order = ['确认发布', '发布文章', '确定发布', '发布'];
                    for (const keyword of order) {
                        const target = candidates.find(el => {
                            const t = (el.textContent || '').replace(/\\s+/g, '').trim();
                            return t === keyword && el.offsetParent !== null && !el.disabled;
                        });
                        if (target) {
                            target.click();
                            // 返回匹配到的文本用于日志
                            return (target.textContent || '').trim().substring(0, 20);
                        }
                    }
                    // 兜底：打印所有按钮文本用于调试
                    const allTexts = candidates.map(el => (el.textContent || '').replace(/\\s+/g, '').trim()).filter(t => t.length > 0 && t.length < 20);
                    console.log('预览页所有按钮:', JSON.stringify(allTexts));
                    return '';
                })()
            """)
            if clicked:
                logger.info(f"JS已点击按钮: {clicked}")
                await asyncio.sleep(0.2)
                return await self._confirm_publish_result()
            else:
                # 兜底：尝试 Playwright 选择器
                logger.warning("JS未找到按钮，尝试 Playwright 选择器...")
                for sel in [
                    'button:has-text("确认发布")',
                    'button:has-text("发布文章")',
                    'button:has-text("确定发布")',
                    '[role="button"]:has-text("确认发布")',
                ]:
                    try:
                        btn = await self._page.wait_for_selector(sel, timeout=3000)
                        if btn:
                            visible = await btn.is_visible()
                            if visible:
                                text = await btn.text_content()
                                normalized = ''.join(text.split())
                                if normalized in ('确认发布', '发布文章', '确定发布'):
                                    await btn.click()
                                    logger.info(f"Playwright 已点击: {text.strip()}")
                                    await asyncio.sleep(0.2)
                                    return await self._confirm_publish_result()
                    except:
                        continue
                logger.error("未找到确认发布按钮，发布可能未完成")
                # 保存调试截图
                try:
                    await self._page.screenshot(path=str(self.output_dir / "debug_final_publish.png"))
                    logger.info(f"已保存调试截图: {self.output_dir}/debug_final_publish.png")
                except:
                    pass
                return False
        except Exception as e:
            logger.error(f"点击最终发布异常: {e}")
            return False

    async def _save_session(self):
        """保存可跨进程恢复的 cookie 和 localStorage 状态。"""
        if not self._context:
            raise RuntimeError("浏览器尚未启动，无法保存会话")
        await self._context.storage_state(path=str(self.session_file))
        try:
            os.chmod(self.session_file, 0o600)
        except OSError:
            pass
        logger.info(f"会话状态已保存到 {self.session_file}")


# 便捷的同步包装器（供 CLI 调用）
def publish_article_sync(article_path: str, headless: Optional[bool] = None) -> bool:
    """
    同步方式发布文章

    Args:
        article_path: 文章 JSON 文件路径
        headless: 是否使用无头模式
    """
    # 加载文章数据
    article_file = Path(article_path).expanduser().resolve()
    if not article_file.is_file():
        raise FileNotFoundError(f"文章文件不存在: {article_file}")
    with article_file.open("r", encoding="utf-8") as f:
        article_data = json.load(f)

    # 修正图片路径
    # JSON 保存在 OUTPUT_DIR 下，图片路径如 outputs/images/xxx 是相对于 OUTPUT_DIR 的
    article_dir = article_file.parent
    images = article_data.get("images", {})
    if images:
        cover = images.get("cover", "")
        if cover:
            resolved = _resolve_media_path(cover, article_dir)
            if not resolved.is_file():
                logger.warning("封面图片不存在，将跳过: %s", resolved)
                images["cover"] = ""
            else:
                images["cover"] = str(resolved)
        inline = images.get("inline", [])
        if inline:
            resolved_inline = []
            for p in inline:
                resolved = _resolve_media_path(p, article_dir)
                if resolved.is_file():
                    resolved_inline.append(str(resolved))
                else:
                    logger.warning("正文图片不存在，将跳过: %s", resolved)
            images["inline"] = resolved_inline

    async def _run():
        publisher = ToutiaoPublisher(
            headless=headless,
            output_dir=str(article_dir / "scans"),
        )
        try:
            await publisher.start()
            return await publisher.publish_article(article_data)
        finally:
            await publisher.close()

    result = asyncio.run(_run())
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                       format='%(asctime)s [%(levelname)s] %(message)s')

    import sys
    if len(sys.argv) > 1:
        article_file = sys.argv[1]
        result = publish_article_sync(article_file, headless=False)
        print(f"发布结果: {'成功' if result else '失败'}")
    else:
        print("用法: python publisher.py <article.json>")
