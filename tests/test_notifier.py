import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import notifier
import scraper


SAMPLE_ARTICLE_HTML_META = """
<html>
<head>
  <meta property="article:published_time" content="2026-12-08T10:30:00+01:00" />
  <meta property="og:image" content="https://8sidor.se/wp-content/uploads/hero.jpg" />
</head>
<body>
  <h1>Sverige får ny lag om energi</h1>
  <article>
    <p>Riksdagen har röstat ja till ett nytt förslag om el och energi i hela landet.</p>
    <p>Förslaget betyder att flera kommuner ska bygga ny elproduktion under nästa år.</p>
    <p>Lyssna på texten här om du vill.</p>
  </article>
</body>
</html>
"""

SAMPLE_ARTICLE_HTML_TIME = """
<html>
<body>
  <article>
    <h1>Kort rubrik med &amp; tecken &lt;test&gt;</h1>
    <time datetime="2026-12-04T09:00:00Z">4 december</time>
    <p>Det här är en äldre nyhet från förra veckan som redan har legat på startsidan ett tag.</p>
  </article>
</body>
</html>
"""

SAMPLE_ARTICLE_HTML_JSONLD = """
<html>
<head>
  <script type="application/ld+json">
    {"@context": "https://schema.org", "@graph": [{"@type": "NewsArticle", "datePublished": "2026-12-08T08:15:00Z"}]}
  </script>
</head>
<body>
  <main><h1>JSON-LD artikel</h1><p>En artikel som använder strukturerad metadata för datum.</p></main>
</body>
</html>
"""


class ScraperHelpersTests(unittest.TestCase):
    def test_parse_article_content_filters_boilerplate_and_finds_og_image(self):
        parsed = scraper.parse_article_content(
            SAMPLE_ARTICLE_HTML_META, "https://8sidor.se/2026/12/ny-lag/"
        )
        self.assertEqual(parsed["title"], "Sverige får ny lag om energi")
        self.assertEqual(len(parsed["paragraphs"]), 2)
        self.assertEqual(
            parsed["image_url"], "https://8sidor.se/wp-content/uploads/hero.jpg"
        )

    def test_extract_published_at_variants(self):
        meta_dt = scraper.extract_published_at(SAMPLE_ARTICLE_HTML_META)
        self.assertIsNotNone(meta_dt)
        self.assertEqual(meta_dt.year, 2026)
        self.assertEqual(meta_dt.day, 8)

        time_dt = scraper.extract_published_at(SAMPLE_ARTICLE_HTML_TIME)
        self.assertIsNotNone(time_dt)
        self.assertEqual(time_dt.day, 4)

        ld_dt = scraper.extract_published_at(SAMPLE_ARTICLE_HTML_JSONLD)
        self.assertIsNotNone(ld_dt)
        self.assertEqual(ld_dt.hour, 8)

        self.assertIsNone(scraper.extract_published_at("<html><body><h1>Hej</h1></body></html>"))

    def test_get_with_retries_recovers_from_read_timeout(self):
        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.raise_for_status.return_value = None

        with (
            patch(
                "scraper.requests.get",
                side_effect=[requests.exceptions.ReadTimeout("timed out"), ok_resp],
            ) as mock_get,
            patch("scraper.time.sleep") as mock_sleep,
        ):
            resp = scraper._get_with_retries("https://8sidor.se/", backoff_seconds=0.1)
            self.assertIs(resp, ok_resp)
            self.assertEqual(mock_get.call_count, 2)
            mock_sleep.assert_called_once()


class NotifierLogicTests(unittest.TestCase):
    def test_build_summary_truncates_cleanly_at_word_boundary(self):
        long_p = " ".join(["ord"] * 80)
        summary = notifier.build_summary([long_p], max_chars=50)
        self.assertTrue(summary.endswith("…"))
        self.assertLessEqual(len(summary), 50)

    def test_cold_start_filters_to_recent_articles_when_dates_present(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        links = [
            {"title": "Nyhet idag", "url": "https://8sidor.se/2026/12/idag/"},
            {"title": "Gammal nyhet", "url": "https://8sidor.se/2026/12/gammal/"},
        ]
        html_map = {
            "https://8sidor.se/2026/12/idag/": SAMPLE_ARTICLE_HTML_META,
            "https://8sidor.se/2026/12/gammal/": SAMPLE_ARTICLE_HTML_TIME,
        }
        items, updated_seen = notifier.collect_new_articles(
            links,
            state={"initialized": False, "seen_urls": []},
            now=now,
            fetch_html=lambda u: html_map[u],
        )
        self.assertEqual([i["url"] for i in items], ["https://8sidor.se/2026/12/idag/"])
        self.assertEqual(
            set(updated_seen),
            {
                "https://8sidor.se/2026/12/idag/",
                "https://8sidor.se/2026/12/gammal/",
            },
        )

    def test_cold_start_fallback_when_no_dates_available(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        links = [
            {"title": f"Artikel {i}", "url": f"https://8sidor.se/2026/12/a{i}/"}
            for i in range(6)
        ]
        items, updated_seen = notifier.collect_new_articles(
            links,
            state={"initialized": False, "seen_urls": []},
            now=now,
            fetch_html=lambda u: "<html><body><h1>Titel</h1><p>Ett ganska långt stycke text för testet.</p></body></html>",
        )
        self.assertEqual(len(items), 3)
        self.assertEqual(len(updated_seen), 6)

    def test_subsequent_run_skips_seen_and_handles_fetch_error(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        links = [
            {"title": "Redan skickad", "url": "https://8sidor.se/2026/12/seen/"},
            {"title": "Ny trasig sida", "url": "https://8sidor.se/2026/12/new/"},
        ]

        def failing_fetch(_url):
            raise RuntimeError("network hiccup")

        items, updated_seen = notifier.collect_new_articles(
            links,
            state={"initialized": True, "seen_urls": ["https://8sidor.se/2026/12/seen/"]},
            now=now,
            fetch_html=failing_fetch,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Ny trasig sida")
        self.assertEqual(items[0]["summary"], "")
        self.assertIn("https://8sidor.se/2026/12/new/", updated_seen)

    def test_build_digest_payloads_single_and_multi_with_images(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        single = [
            {
                "title": "Rubrik & <viktigt>",
                "summary": "Kort sammanfattning med <tag> & specialtecken. " * 25,
                "image_url": "https://8sidor.se/wp-content/uploads/hero.jpg",
                "url": "https://8sidor.se/2026/12/artikel-1/",
            }
        ]
        single_payloads = notifier.build_digest_payloads(
            single, now=now, app_url="https://example.streamlit.app"
        )
        self.assertEqual(len(single_payloads), 1)
        self.assertEqual(single_payloads[0]["type"], "photo")
        self.assertLessEqual(len(single_payloads[0]["text"]), notifier.TELEGRAM_CAPTION_LIMIT)
        self.assertNotIn("<viktigt>", single_payloads[0]["text"])
        self.assertIn("&lt;viktigt&gt;", single_payloads[0]["text"])
        self.assertIn("Nyhetslässtudio – Dagens nyheter", single_payloads[0]["text"])
        self.assertIn("Öppna i Nyhetslässtudio", single_payloads[0]["text"])
        self.assertNotIn("Läs på 8 Sidor", single_payloads[0]["text"])

        multi = [
            single[0],
            {
                "title": "Artikel utan bild",
                "summary": "En textbaserad artikel utan omslagsbild.",
                "image_url": None,
                "url": "https://8sidor.se/2026/12/artikel-2/",
            },
        ]
        multi_payloads = notifier.build_digest_payloads(multi, now=now)
        self.assertEqual(len(multi_payloads), 3)
        self.assertEqual(multi_payloads[0]["type"], "text")
        self.assertIn("2 nya artiklar", multi_payloads[0]["text"])
        self.assertEqual(multi_payloads[1]["type"], "photo")
        self.assertEqual(multi_payloads[2]["type"], "text")


class RunDigestIntegrationTests(unittest.TestCase):
    def test_photo_fallback_uploads_bytes_then_falls_back_to_text(self):
        ok_resp = MagicMock()
        ok_resp.json.return_value = {"ok": True}
        ok_resp.raise_for_status.return_value = None

        bad_resp = MagicMock()
        bad_resp.raise_for_status.side_effect = RuntimeError("400 bad url")

        img_get_resp = MagicMock()
        img_get_resp.content = b"fake-jpeg-bytes"
        img_get_resp.raise_for_status.return_value = None

        payload = [
            {
                "type": "photo",
                "image_url": "https://8sidor.se/hero.jpg",
                "text": "<b>Rubrik</b>",
            }
        ]

        # 1. URL send fails -> image downloaded & uploaded via multipart files.
        with (
            patch("notifier.requests.post", side_effect=[bad_resp, ok_resp]) as mock_post,
            patch("notifier.requests.get", return_value=img_get_resp),
        ):
            notifier.send_telegram_payloads("123:ABC", "@channel", payload)
            self.assertEqual(mock_post.call_count, 2)
            self.assertIn("files", mock_post.call_args_list[1].kwargs)

        # 2. URL send fails AND image download fails -> falls back to sendMessage.
        with (
            patch("notifier.requests.post", side_effect=[bad_resp, ok_resp]) as mock_post,
            patch("notifier.requests.get", side_effect=RuntimeError("img blocked")),
        ):
            notifier.send_telegram_payloads("123:ABC", "@channel", payload)
            self.assertEqual(mock_post.call_count, 2)
            self.assertTrue(mock_post.call_args_list[1].args[0].endswith("/sendMessage"))

    def test_only_first_payload_triggers_notification(self):
        ok_resp = MagicMock()
        ok_resp.json.return_value = {"ok": True}
        ok_resp.raise_for_status.return_value = None

        payloads = [
            {"type": "text", "text": "Header"},
            {"type": "photo", "image_url": "https://8sidor.se/1.jpg", "text": "Card 1"},
            {"type": "text", "text": "Card 2"},
        ]

        with patch("notifier.requests.post", return_value=ok_resp) as mock_post:
            notifier.send_telegram_payloads("123:ABC", "@channel", payloads)
            self.assertEqual(mock_post.call_count, 3)
            self.assertFalse(mock_post.call_args_list[0].kwargs["json"]["disable_notification"])
            self.assertTrue(mock_post.call_args_list[1].kwargs["json"]["disable_notification"])
            self.assertTrue(mock_post.call_args_list[2].kwargs["json"]["disable_notification"])

    def test_run_digest_sends_photo_once_then_deduplicates(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        links = [{"title": "Sverige får ny lag", "url": "https://8sidor.se/2026/12/lag/"}]

        mock_post_resp = MagicMock()
        mock_post_resp.json.return_value = {"ok": True}
        mock_post_resp.raise_for_status.return_value = None

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"

            with (
                patch("notifier.scraper.fetch_article_links", return_value=links),
                patch("notifier.scraper.fetch_article_html", return_value=SAMPLE_ARTICLE_HTML_META),
                patch("notifier.requests.post", return_value=mock_post_resp) as mock_post,
            ):
                # Dry run should not post or create state file.
                dry_count = notifier.run_digest(
                    state_path=state_file, dry_run=True, now=now
                )
                self.assertEqual(dry_count, 1)
                self.assertFalse(state_file.exists())
                mock_post.assert_not_called()

                # Real run should post 1 photo card and save state.
                sent_count = notifier.run_digest(
                    state_path=state_file,
                    token="123:ABC",
                    chat_id="-100999",
                    now=now,
                )
                self.assertEqual(sent_count, 1)
                self.assertTrue(state_file.exists())
                mock_post.assert_called_once()
                self.assertTrue(mock_post.call_args.args[0].endswith("/sendPhoto"))
                sent_payload = mock_post.call_args.kwargs["json"]
                self.assertEqual(sent_payload["chat_id"], "-100999")
                self.assertEqual(sent_payload["parse_mode"], "HTML")
                self.assertEqual(
                    sent_payload["photo"],
                    "https://8sidor.se/wp-content/uploads/hero.jpg",
                )
                self.assertIn("Riksdagen har röstat ja", sent_payload["caption"])
                self.assertIn("https://8sidor.se/2026/12/lag/", sent_payload["caption"])

                # Second run with same articles should not send again.
                mock_post.reset_mock()
                repeat_count = notifier.run_digest(
                    state_path=state_file,
                    token="123:ABC",
                    chat_id="-100999",
                    now=now,
                )
                self.assertEqual(repeat_count, 0)
                mock_post.assert_not_called()

                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertTrue(saved["initialized"])
                self.assertIn("https://8sidor.se/2026/12/lag/", saved["seen_urls"])


if __name__ == "__main__":
    unittest.main()
