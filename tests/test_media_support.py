import unittest

from xfm.feishu import FeishuNotifier
from xfm.x_api import Tweet, XApiClient


class XMediaSupportTests(unittest.TestCase):
    def test_extracts_photo_urls_by_tweet_media_order(self):
        payload = {
            "data": [
                {"id": "10", "attachments": {"media_keys": ["3_aaa", "7_video", "3_bbb"]}},
            ],
            "includes": {
                "media": [
                    {"media_key": "3_bbb", "type": "photo", "url": "https://pbs.twimg.com/media/b.jpg"},
                    {"media_key": "7_video", "type": "video", "preview_image_url": "https://example.com/video.jpg"},
                    {"media_key": "3_aaa", "type": "photo", "url": "https://pbs.twimg.com/media/a.jpg"},
                ]
            },
        }

        client = XApiClient("token")

        self.assertEqual(
            client._image_urls_by_tweet(payload),
            {"10": ["https://pbs.twimg.com/media/a.jpg", "https://pbs.twimg.com/media/b.jpg"]},
        )

    def test_feishu_payload_adds_image_links_without_invalid_img_elements(self):
        tweet = Tweet(
            tweet_id="10",
            author_id="1",
            author_username="alice",
            author_name="Alice",
            text="hello",
            created_at="2026-06-09T12:00:00Z",
            url="https://x.com/alice/status/10",
            is_reply=False,
            is_retweet=False,
            media_count=2,
            image_urls=("https://pbs.twimg.com/media/a.jpg", "https://pbs.twimg.com/media/b.jpg"),
        )

        payload = FeishuNotifier("https://example.com/webhook")._payload(tweet)
        elements = payload["card"]["elements"]
        content = elements[0]["text"]["content"]

        self.assertIn("[图片 1](https://pbs.twimg.com/media/a.jpg)", content)
        self.assertIn("[图片 2](https://pbs.twimg.com/media/b.jpg)", content)
        self.assertFalse(any(element.get("tag") == "img" for element in elements))


if __name__ == "__main__":
    unittest.main()
