import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
