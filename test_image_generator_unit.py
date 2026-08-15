import unittest
from unittest.mock import Mock, patch

from image_generator import ImageGenerator


class PixabayProviderTests(unittest.TestCase):
    def make_generator(self, **overrides):
        config = {
            "backend": "pixabay",
            "pixabay_api_key": "test-key",
            "stockphoto_fallback": False,
            "retry": 0,
        }
        config.update(overrides)
        return ImageGenerator(config)

    def test_pixabay_search_and_download(self):
        api_response = Mock(status_code=200, text="")
        api_response.json.return_value = {
            "hits": [
                {
                    "id": 42,
                    "largeImageURL": "https://cdn.example/image.jpg",
                    "tags": "economy, chart",
                }
            ]
        }
        image_response = Mock(status_code=200, content=b"image-bytes")

        generator = self.make_generator()
        with patch("image_generator.requests.get", side_effect=[api_response, image_response]) as get:
            result = generator._call_pixabay(
                "A professional news cover featuring economic data visualization"
            )

        self.assertEqual(result, b"image-bytes")
        search_call = get.call_args_list[0]
        self.assertEqual(search_call.args[0], "https://pixabay.com/api/")
        self.assertEqual(search_call.kwargs["params"]["key"], "test-key")
        self.assertEqual(search_call.kwargs["params"]["orientation"], "horizontal")
        self.assertEqual(search_call.kwargs["params"]["safesearch"], "true")
        self.assertIn("Windows NT 10.0", search_call.kwargs["headers"]["User-Agent"])
        self.assertEqual(get.call_args_list[1].args[0], "https://cdn.example/image.jpg")
        self.assertIn(42, generator._used_stockphoto_ids)

    def test_pixabay_without_key_does_not_call_network(self):
        generator = self.make_generator(pixabay_api_key="")
        with patch("image_generator.requests.get") as get:
            self.assertIsNone(generator._call_pixabay("news image"))
        get.assert_not_called()

    def test_generate_image_routes_to_pixabay(self):
        generator = self.make_generator()
        with patch.object(generator, "_call_pixabay", return_value=b"image") as call:
            self.assertEqual(generator._generate_image("topic"), b"image")
        call.assert_called_once_with("topic")


if __name__ == "__main__":
    unittest.main()
