import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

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

    def test_format_digest_escapes_html_and_splits_long_digests(self):
        now = datetime(2026, 12, 8, 18, 0, tzinfo=notifier.STOCKHOLM_TZ)
        items = [
            {
                "title": f"Rubrik & <viktigt> #{i}",
                "summary": "Kort sammanfattning med <tag> & specialtecken. " * 3,
                "url": f"https://8sidor.se/2026/12/artikel-{i}/",
            }
            for i in range(1, 6)
        ]
        messages = notifier.format_digest_messages(
            items,
            now=now,
            app_url="https://example.streamlit.app",
            max_len=750,
        )
        self.assertGreater(len(messages), 1)
        for msg in messages:
            self.assertLessEqual(len(msg), 750)
            self.assertNotIn("<viktigt>", msg)
            self.assertIn("&lt;viktigt&gt;", msg)
        self.assertIn("Öppna i Nyhetslässtudio", messages[0])
        self.assertIn("Läs på 8 Sidor", messages[0])


class RunDigestIntegrationTests(unittest.TestCase):
    def test_run_digest_sends_once_then_deduplicates(self):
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

                # Real run should post 1 message and save state.
                sent_count = notifier.run_digest(
                    state_path=state_file,
                    token="123:ABC",
                    chat_id="-100999",
                    now=now,
                )
                self.assertEqual(sent_count, 1)
                self.assertTrue(state_file.exists())
                mock_post.assert_called_once()
                sent_payload = mock_post.call_args.kwargs["json"]
                self.assertEqual(sent_payload["chat_id"], "-100999")
                self.assertEqual(sent_payload["parse_mode"], "HTML")
                self.assertTrue(sent_payload["disable_web_page_preview"])
                self.assertIn("Riksdagen har röstat ja", sent_payload["text"])
                self.assertIn("https://8sidor.se/2026/12/lag/", sent_payload["text"])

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
