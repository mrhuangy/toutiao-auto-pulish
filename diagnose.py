"""
诊断脚本：探查头条发布页的DOM结构，找封面上传入口
"""
import asyncio
import json
import os
from playwright.async_api import async_playwright

OUTPUT_DIR = r"E:\openclaw_file\toutiao-auto-report"

async def diagnose():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        session_path = "data/session.json"
        context_options = {
            "viewport": {"width": 1400, "height": 900},
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        if os.path.exists(session_path):
            context_options["storage_state"] = session_path
            print(f"使用已保存的会话: {session_path}")
        context = await browser.new_context(**context_options)
        page = await context.new_page()

        # 加载发布页
        await page.goto("https://mp.toutiao.com/profile_v4/graphic/publish", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)

        # 关闭弹窗
        await page.evaluate("document.querySelectorAll('.byte-drawer-mask, .byte-drawer-wrapper').forEach(el => el.remove())")
        await asyncio.sleep(1)

        # 先填一个假标题和正文，看封面区域是否出现
        print("先填入假内容，观察封面区域是否出现...")
        await page.fill('textarea[placeholder*="标题"]', "测试文章标题")
        await asyncio.sleep(1)
        editor = await page.wait_for_selector('[contenteditable="true"]:not([class*="title"])', timeout=5000)
        if editor:
            await editor.click()
            await page.keyboard.type("这是一段测试正文内容。")
            await asyncio.sleep(2)

        # 1. 搜索所有包含"封面"的元素
        print("\n" + "=" * 60)
        print("1. 包含'封面'或'cover'的元素:")
        print("=" * 60)
        cover_elems = await page.evaluate("""
            Array.from(document.querySelectorAll('*'))
                .filter(el => {
                    const text = (el.textContent || '').trim();
                    const cls = typeof el.className === 'string' ? el.className.toLowerCase() : '';
                    return text.includes('封面') || cls.includes('cover');
                })
                .map(el => ({
                    tag: el.tagName,
                    cls: typeof el.className === 'string' ? el.className : '',
                    id: el.id,
                    text: (el.textContent || '').trim().slice(0, 100)
                }))
                .slice(0, 30)
        """)
        if cover_elems:
            for e in cover_elems:
                print(f"  {e['tag']:<10} id={e['id']:<20} text='{e['text']}'")
        else:
            print("  未找到")

        # 2. 搜索所有 file input
        print("\n" + "=" * 60)
        print("2. 所有 file input 元素:")
        print("=" * 60)
        file_inputs = await page.evaluate("""
            Array.from(document.querySelectorAll('input[type=\"file\"]'))
                .map(el => ({
                    accept: el.accept,
                    cls: typeof el.className === 'string' ? el.className : '',
                    id: el.id,
                    parentTag: el.parentElement ? el.parentElement.tagName : '',
                    parentCls: el.parentElement && typeof el.parentElement.className === 'string' ? el.parentElement.className : ''
                }))
        """)
        if file_inputs:
            for f in file_inputs:
                print(f"  accept={f['accept']:<30} parent={f['parentTag']}/{f['parentCls'][:50]}")
        else:
            print("  未找到")

        # 3. 点击"发文设置"，查看内容
        print("\n" + "=" * 60)
        print("3. 点击'发文设置'后的内容:")
        print("=" * 60)
        try:
            settings_btn = await page.wait_for_selector('text=发文设置', timeout=3000)
            if settings_btn:
                await settings_btn.click()
                await asyncio.sleep(1)
                settings_text = await page.evaluate("""
                    const all = Array.from(document.querySelectorAll('*'));
                    const el = all.find(e => e.textContent && e.textContent.includes('发文设置'));
                    if (el) {
                        let parent = el;
                        for (let i = 0; i < 4 && parent; i++) parent = parent.parentElement;
                        return parent ? parent.innerText.slice(0, 800) : '';
                    }
                    return '';
                """)
                print(settings_text)
        except Exception as e:
            print(f"  点击发文设置失败: {e}")

        # 4. 截图
        await page.screenshot(path=os.path.join(OUTPUT_DIR, "diagnose_publish.png"))
        print(f"\n截图已保存: {OUTPUT_DIR}/diagnose_publish.png")

        await browser.close()

if __name__ == "__main__":
    asyncio.run(diagnose())
