"""Inspect the Toutiao publishing DOM without submitting an article."""
import argparse
import asyncio
from pathlib import Path

from publisher import ToutiaoPublisher


async def diagnose(headless=None, output_dir: str = None):
    publisher = ToutiaoPublisher(headless=headless, output_dir=output_dir)
    try:
        await publisher.start()
        page = publisher._page
        await page.goto(
            publisher.PUBLISH_URL,
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await asyncio.sleep(5)

        await page.evaluate(
            "document.querySelectorAll('.byte-drawer-mask, .byte-drawer-wrapper')"
            ".forEach(el => el.remove())"
        )
        await asyncio.sleep(1)

        print("先填入假内容，观察封面区域是否出现...")
        await page.fill('textarea[placeholder*="标题"]', "测试文章标题")
        editor = await page.wait_for_selector(
            '[contenteditable="true"]:not([class*="title"])', timeout=5000
        )
        await editor.click()
        await page.keyboard.type("这是一段测试正文内容。")
        await asyncio.sleep(2)

        print("\n" + "=" * 60)
        print("1. 包含'封面'或'cover'的元素:")
        print("=" * 60)
        cover_elements = await page.evaluate("""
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
        for element in cover_elements:
            print(f"  {element['tag']:<10} id={element['id']:<20} text='{element['text']}'")
        if not cover_elements:
            print("  未找到")

        print("\n" + "=" * 60)
        print("2. 所有 file input 元素:")
        print("=" * 60)
        file_inputs = await page.evaluate("""
            Array.from(document.querySelectorAll('input[type="file"]'))
                .map(el => ({
                    accept: el.accept,
                    cls: typeof el.className === 'string' ? el.className : '',
                    id: el.id,
                    parentTag: el.parentElement ? el.parentElement.tagName : '',
                    parentCls: el.parentElement && typeof el.parentElement.className === 'string'
                        ? el.parentElement.className : ''
                }))
        """)
        for file_input in file_inputs:
            print(
                f"  accept={file_input['accept']:<30} "
                f"parent={file_input['parentTag']}/{file_input['parentCls'][:50]}"
            )
        if not file_inputs:
            print("  未找到")

        screenshot = Path(publisher.output_dir) / "diagnose_publish.png"
        await page.screenshot(path=str(screenshot), full_page=True)
        print(f"\n截图已保存: {screenshot}")
    finally:
        await publisher.close()


def main():
    parser = argparse.ArgumentParser(description="检查头条发布页 DOM")
    parser.add_argument("--output-dir", help="截图输出目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", dest="headless", action="store_true", default=None)
    mode.add_argument("--headed", dest="headless", action="store_false")
    args = parser.parse_args()
    asyncio.run(diagnose(headless=args.headless, output_dir=args.output_dir))


if __name__ == "__main__":
    main()
