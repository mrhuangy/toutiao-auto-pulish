import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import publisher


class PublisherPlatformTests(unittest.TestCase):
    def test_linux_without_display_defaults_to_headless(self):
        env = {key: value for key, value in os.environ.items()
               if key not in {"DISPLAY", "WAYLAND_DISPLAY", "TOUTIAO_HEADLESS"}}
        with patch.object(publisher.sys, "platform", "linux"), patch.dict(os.environ, env, clear=True):
            self.assertTrue(publisher._default_headless())

    def test_environment_can_force_headed_mode(self):
        with patch.dict(os.environ, {"TOUTIAO_HEADLESS": "false"}, clear=True):
            self.assertFalse(publisher._default_headless())

    def test_relative_media_path_is_resolved_from_article(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            article_dir = Path(temp_dir)
            image = article_dir / "images" / "cover.png"
            image.parent.mkdir()
            image.write_bytes(b"image")
            self.assertEqual(
                publisher._resolve_media_path("images/cover.png", article_dir),
                image.resolve(),
            )

    def test_publisher_uses_absolute_session_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            instance = publisher.ToutiaoPublisher(
                headless=True,
                session_dir=str(root / "session"),
                output_dir=str(root / "scans"),
            )
            self.assertTrue(instance.session_dir.is_absolute())
            self.assertEqual(instance.session_file.parent, instance.session_dir)

    def test_storage_state_contract_is_valid_json(self):
        state = {"cookies": [], "origins": []}
        self.assertIn("cookies", json.loads(json.dumps(state)))


class CoverUploadEntryTests(unittest.IsolatedAsyncioTestCase):
    def make_publisher(self, root: Path):
        return publisher.ToutiaoPublisher(
            headless=True,
            session_dir=str(root / "session"),
            output_dir=str(root / "scans"),
        )

    async def test_existing_cover_prefers_replace_button(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = self.make_publisher(Path(temp_dir))
            page = MagicMock()
            replace_buttons = MagicMock()
            replace_buttons.count = AsyncMock(return_value=1)
            button = MagicMock()
            button.scroll_into_view_if_needed = AsyncMock()
            button.click = AsyncMock()
            parent = MagicMock()
            parent.count = AsyncMock(return_value=1)
            parent.hover = AsyncMock()
            button.locator.return_value = parent
            replace_buttons.nth.return_value = button
            page.locator.return_value = replace_buttons
            page.wait_for_selector = AsyncMock()
            instance._page = page

            result = await instance._open_cover_upload_dialog()

            self.assertEqual(result, "replace")
            button.click.assert_awaited_once_with(force=True, timeout=3000)
            page.wait_for_selector.assert_not_awaited()

    async def test_missing_cover_uses_add_area(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = self.make_publisher(Path(temp_dir))
            page = MagicMock()
            replace_buttons = MagicMock()
            replace_buttons.count = AsyncMock(return_value=0)
            page.locator.return_value = replace_buttons
            add_area = MagicMock()
            add_area.click = AsyncMock()
            page.wait_for_selector = AsyncMock(return_value=add_area)
            instance._page = page

            result = await instance._open_cover_upload_dialog()

            self.assertEqual(result, "add")
            add_area.click.assert_awaited_once()

    async def test_cover_replace_selects_upload_image_tab(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = self.make_publisher(Path(temp_dir))
            page = MagicMock()
            tabs = MagicMock()
            tabs.count = AsyncMock(return_value=1)
            tab = MagicMock()
            tab.is_visible = AsyncMock(return_value=True)
            tab.click = AsyncMock()
            tabs.nth.return_value = tab
            page.get_by_text.return_value = tabs
            instance._page = page

            result = await instance._select_cover_upload_tab()

            self.assertTrue(result)
            page.get_by_text.assert_called_once_with("上传图片", exact=True)
            tab.click.assert_awaited_once_with(timeout=3000)


class PublishSuccessTests(unittest.IsolatedAsyncioTestCase):
    def make_publisher(self, root: Path):
        return publisher.ToutiaoPublisher(
            headless=True,
            session_dir=str(root / "session"),
            output_dir=str(root / "scans"),
        )

    async def test_submit_success_toast_counts_as_success(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = self.make_publisher(Path(temp_dir))
            page = MagicMock()
            page.url = instance.PUBLISH_URL

            hidden = MagicMock()
            hidden.first = hidden
            hidden.is_visible = AsyncMock(return_value=False)
            visible = MagicMock()
            visible.first = visible
            visible.is_visible = AsyncMock(return_value=True)
            page.get_by_text.side_effect = lambda text, exact: (
                visible if text == "提交成功" else hidden
            )
            instance._page = page

            self.assertTrue(await instance._check_publish_success(timeout=0))

    async def test_article_list_navigation_counts_as_success(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = self.make_publisher(Path(temp_dir))
            page = MagicMock()
            page.url = (
                "https://mp.toutiao.com/profile_v4/graphic/articles"
                "?status=published"
            )
            instance._page = page

            self.assertTrue(await instance._check_publish_success(timeout=0))
            page.get_by_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
