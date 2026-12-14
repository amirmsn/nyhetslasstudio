# Nyhetslässtudio 🇸🇪📖

A small **Streamlit** web app for people learning Swedish. It gathers Swedish
news from three different sources — [8 Sidor](https://8sidor.se) (simplified,
easy-to-read news), [Omni](https://omni.se) (regular, full-complexity
news), and [Aftonbladet](https://www.aftonbladet.se) (a major Swedish
tabloid, also full-complexity news) — and lets the reader **click any word in
an article** to instantly see its meaning — base form, word type
(noun/verb/adjective...), a Swedish/English explanation, and an example
sentence.

> This README explains what the project does, what each file is responsible
> for, how to set it up, and how to keep it running smoothly over time.

---

## 1. What the app actually does

1. The sidebar lets the user pick a **news source** ("8 Sidor", "Omni", or
   "Aftonbladet"), then a **category** within that source (e.g.
   Start/Sverige/Politik for 8 Sidor, Inrikes/Ekonomi/Sport for Omni, or
   Nyheter/Kultur/Debatt for Aftonbladet).
2. The app **downloads** ("scrapes") the list of recent article headlines
   for that category directly from the chosen website (none of the three
   sites offer an official public API).
3. When the user selects an article, the app downloads that article's full
   text, title, and header image.
4. The article text is rendered with a **custom interactive component**: every
   word is wrapped so it can be clicked/tapped.
5. When a word is clicked, the app analyzes it with **NLP** (spaCy, for
   Swedish grammar) to guess its dictionary base form and word type, then
   looks up its meaning in a local Swedish-English dictionary file, falling
   back to the Swedish Wiktionary online if the word isn't found locally.
   In parallel, it also translates the *whole sentence* the word appeared in
   (via machine translation) to show the word's meaning **in that specific
   context** - a dictionary only ever lists a word's generic base-form
   meaning(s), so this catches cases (inflected forms, idioms, multi-word
   phrases) where the dictionary entry doesn't quite match how the word is
   actually used in the article.
6. The meaning is shown in a popup dialog, with the dictionary lookup and
   the contextual translation displayed side by side.
7. Selecting an article updates the browser's address bar with a direct
   **deep link** to that exact article (source + category + article URL
   encoded as query parameters), and a "🔗 Dela den här artikeln" ("Share
   this article") box under the article shows that link explicitly. Opening
   a shared/bookmarked link later reopens the exact same article instead of
   always landing on the default category - see
   [Sharing/deep-linking articles](#sharing-deep-linking-articles) below.

## 2. How the pieces fit together

```
User's browser
     │
     ▼
app.py ──┬──► scraper.py ──────────────► https://8sidor.se
  │      │      (downloads 8 Sidor article lists & text)
  │      │
  │      ├──► omni_scraper.py ────────► https://omni.se
  │      │      (downloads Omni article lists & text)
  │      │
  │      └──► aftonbladet_scraper.py ─► https://www.aftonbladet.se
  │             (downloads Aftonbladet article lists & text)
  │  (Streamlit UI, page logic, caching - picks whichever
  │   scraper module matches the sidebar's source choice)
  │
  ├──► reader_component/ (index.html + __init__.py)
  │       Custom HTML/JS widget rendered in an <iframe>.
  │       Splits article text into clickable word spans and
  │       reports the clicked word back to app.py.
  │
  └──► nlp_engine.py
          │
          ├──► spaCy ("sv_core_news_md" model) — guesses word base form & type
          ├──► folkets_sv_en.xml — local Swedish→English dictionary (primary source)
          ├──► sv.wiktionary.org API — online fallback if word isn't in the XML
          └──► MyMemory (via deep-translator) — whole-sentence machine
                 translation, for the word's meaning *in context*
```

All three scraper modules return the exact same shape of data (a dict with
`title`, `paragraphs`, `image_url`, `url`), so everything downstream of
scraping (hero image, reader component, word lookup) works identically
regardless of which news source an article came from.

Streamlit re-runs `app.py` from top to bottom on every user interaction
(button click, word click, category change, etc.) — it is not a traditional
"start once and keep running" script, so keep that mental model in mind when
reading or changing the code.

## 3. Project structure — what each file does

| File / folder | Responsibility |
|---|---|
| [`app.py`](./app.py) | The main Streamlit page. Builds the sidebar (news source picker, category picker, article list), renders the selected article (title, hero image, body via `reader_component`), opens the word-meaning popup when a word is clicked, and manages deep-linking (reads `st.query_params` on load to restore a shared article, writes `src`/`cat`/`url` query parameters back to the address bar whenever the selection changes, and renders the "🔗 Dela den här artikeln" shareable-link box). This is the file you run to start the app. |
| [`scraper.py`](./scraper.py) | All web-scraping logic for **8sidor.se**: `fetch_article_links()` gets the headline list for a category, `fetch_article_content()` gets one article's title, paragraphs, and image, and `extract_published_at()` parses publication timestamps for the daily digest. Uses `requests` + `BeautifulSoup`. |
| [`notifier.py`](./notifier.py) | Standalone daily-digest script for **8 Sidor → Start**. Checks the front page for unseen articles, extracts each article's short summary and image URL, and sends one photo card per new article (or text card if no image is available) to a Telegram channel or group—notifying only on the first message (`--dry-run` supported for local testing). |
| [`.github/workflows/daily-digest.yml`](./.github/workflows/daily-digest.yml) | GitHub Actions workflow that checks `notifier.py` at 18:23 and 19:23 Stockholm time, persisting seen article URLs between runs via GitHub Actions cache. |
| [`tests/test_notifier.py`](./tests/test_notifier.py) | Offline `unittest` suite covering `scraper.py` parsing helpers and `notifier.py` summary, deduplication, photo fallback, and single-notification Telegram delivery. |
| [`omni_scraper.py`](./omni_scraper.py) | All web-scraping logic for **omni.se** (the same two functions as `scraper.py`, so `app.py` can treat all sources interchangeably). Also defines `CATEGORIES`, the mapping from Swedish category labels to Omni's URL slugs. |
| [`aftonbladet_scraper.py`](./aftonbladet_scraper.py) | All web-scraping logic for **aftonbladet.se** (the same two functions as `scraper.py`/`omni_scraper.py`). Also defines `CATEGORIES` (only the sections with a simple, consistent headline-list template: Nyheter, Senaste nytt, Kultur, Ledare, Min ekonomi, Debatt) and skips paywalled "Aftonbladet Plus" articles. |
| [`nlp_engine.py`](./nlp_engine.py) | The "dictionary brain". Loads the spaCy Swedish model (`load_nlp`), loads/parses the local dictionary XML into a fast lookup index (`load_lexicon_index`), guesses possible base forms for inflected Swedish words (`_candidate_lemmas`), queries Swedish Wiktionary as a fallback (`_lookup_sv_wiktionary`), translates the clicked word's whole sentence into English for a *contextual* translation (`_translate_in_context`, via MyMemory/`deep-translator`), and ties it all together in `lookup_selection()`, which `app.py` calls whenever a word is clicked. Source-agnostic: it works the same way for 8 Sidor, Omni, and Aftonbladet text. |
| [`reader_component/__init__.py`](./reader_component/__init__.py) | Registers the custom front-end widget (`article_reader`) as a reusable Streamlit component backed by `index.html`. |
| [`reader_component/index.html`](./reader_component/index.html) | The actual front-end code (HTML/CSS/JS) for the clickable article text. Wraps each word in a `<span>`, listens for clicks, and sends the clicked word back to Python via Streamlit's `postMessage` protocol. Also auto-resizes its iframe height and adapts to Streamlit's light/dark theme. |
| [`folkets_sv_en.xml`](./folkets_sv_en.xml) | A local copy of the **Folkets lexikon** Swedish-English dictionary (from KTH). This is the primary source of word definitions. If missing, `nlp_engine.py` automatically re-downloads it on first run. ⚠️ This file is large (~15 MB) — see [Maintenance](#5-maintaining-the-project) below. |
| [`assets/sweden_flag.png`](./assets/sweden_flag.png) | A static Swedish flag image used for the browser-tab favicon and the sidebar title icon, generated by [`assets/generate_sweden_flag.py`](./assets/generate_sweden_flag.py). A real image is used instead of the 🇸🇪 emoji character because Windows browsers don't render flag emoji as flags (see [Known limitations](#7-known-limitations)). |
| [`requirements.txt`](./requirements.txt) | The list of Python packages needed to run the app (install with `pip`). |
| `__pycache__/` folders | Auto-generated Python bytecode caches. Not meant to be committed to git (see [Housekeeping](#housekeeping--gitignore)). |

## 4. Getting started

### Prerequisites

- **Python 3.10+** (the project has been run with Python 3.13; anything
  reasonably recent should work).
- An internet connection **when installing dependencies** (`pip install -r
  requirements.txt` downloads the Swedish spaCy model directly, since it's
  listed in `requirements.txt` as a pip-installable wheel - see
  [Prerequisites](#prerequisites)) and the **first time** you run the app
  (to download `folkets_sv_en.xml` if it isn't already present).
- `pip` for installing dependencies.

### Installation

```powershell
# 1. Clone the repository
git clone https://github.com/amirmsn/nyhetslasstudio.git
cd nyhetslasstudio

# 2. (Recommended) create and activate a virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# 3. Install the Python dependencies (this also installs the Swedish spaCy
#    model directly, since it's listed in requirements.txt as a pip wheel)
pip install -r requirements.txt
```

### Running the app

```powershell
streamlit run app.py
```

Streamlit will print a local URL (usually `http://localhost:8501`) — open it
in your browser. Pick a category in the sidebar, choose an article, and
click any underlined word to see its meaning.

### Using the app

- **"Nyhetskälla"** dropdown — choose which news source to browse: "8 Sidor"
  (simplified/easy-reading news), "Omni" (regular news, more varied
  vocabulary - good for more advanced learners), or "Aftonbladet" (a major
  Swedish tabloid - regular/advanced vocabulary; paywalled "Aftonbladet
  Plus" articles are automatically excluded from the headline list).
- **"Välj nyhetskategori"** dropdown (for 8 Sidor) — defaults to **"Start"**,
  which mirrors 8sidor.se's own front page ("Startsida") and mixes the
  latest headlines across *all* categories, so it's a good general-purpose
  "what's new" overview; pick one of the other categories (Sverige, Politik,
  Världen, Din vardag, Sport, Kultur) to narrow down to a single topic
  instead.
- **"Uppdatera rubriker"** button — clears the cached headline list and
  re-downloads the latest headlines for the selected source/category.
- Clicking a word opens a popup showing: the clicked word, its base
  (dictionary) form, its word type, a dictionary explanation with a link to
  look it up directly on Lexin, an example sentence from the article, **and**
  a contextual translation section showing the example sentence translated
  into English plus the clicked word/phrase's meaning *as used in that
  sentence* - useful when the dictionary's generic definition doesn't quite
  match how the word is actually used (e.g. inflected verb forms, idioms, or
  multi-word phrases the dictionary doesn't have an entry for at all).
- **"🔗 Dela den här artikeln"** expander (below the article title) — shows a
  direct link to the article currently open, ready to copy and share. See
  [Sharing/deep-linking articles](#sharing-deep-linking-articles) for how
  this works.

### Sharing/deep-linking articles

Streamlit apps are normally a single page: which article you're reading
lives only in memory, not in the browser's URL, so simply sharing "the
current page" would always share the app's bare root address no matter
which article was open. To fix that, `app.py` mirrors the current
source/category/article selection into the browser's address bar as query
parameters (`?src=...&cat=...&url=...`) via `st.query_params`:

- Picking a source, category, or article updates the address bar to match,
  e.g. `https://your-app-url/?src=8sidor&cat=Sverige&url=https%3A%2F%2F8sidor.se%2F...`
- Opening/reloading/bookmarking that exact URL restores the same source,
  category, and article selection, instead of resetting to the default.
- The "🔗 Dela den här artikeln" expander under each article displays this
  link explicitly (built from `st.context.url`, Streamlit's read-only URL of
  the app as seen by the visitor's browser), so there's always a visible,
  copyable link to share - no need to rely on manually copying the address
  bar.

Streamlit doesn't support true per-item URL routes (e.g. `/article/<id>`) -
its multi-page feature only covers a small, fixed set of static pages, not
one page per dynamically scraped article - so query parameters are the
practical equivalent here: a real, shareable, bookmarkable link per article
without a framework rewrite. Note that `st.context.url` requires
**Streamlit ≥ 1.45.0** (see `requirements.txt`).

## 5. Maintaining the project

### Caching behavior

The app uses Streamlit's caching decorators to avoid unnecessary network
calls and slow reloads. Each news source has its own pair of cached
functions in `app.py` (e.g. `cached_links_8sidor`/`cached_article_8sidor`,
`cached_links_omni`/`cached_article_omni`, and
`cached_links_aftonbladet`/`cached_article_aftonbladet`), but they all follow
the same pattern:

- `@st.cache_data(ttl=1800, ...)` on the `cached_links_*` functions —
  headline lists are cached for 30 minutes.
- `@st.cache_data(ttl=3600, ...)` on the `cached_article_*` functions — full
  article content is cached for 1 hour.
- `@st.cache_resource` on `load_nlp()` and `load_lexicon_index()` in
  `nlp_engine.py` — the NLP model and dictionary index are loaded once and
  reused for the lifetime of the running app (they're expensive to rebuild).
- `@st.cache_data(ttl=86400, ...)` on `_lookup_sv_wiktionary()` and
  `_translate_in_context()` — individual Wiktionary lookups and contextual
  (MyMemory) translations are each cached for 24 hours to avoid hammering
  those external APIs.

If you change scraping/NLP logic and the app seems to show "stale" results
while testing, restart the Streamlit process (caches are in-memory) or use
`.clear()` on the relevant cached function.

### If a scraper breaks

`scraper.py` (8 Sidor), `omni_scraper.py` (Omni), and
`aftonbladet_scraper.py` (Aftonbladet) all work by reading their website's
HTML structure. **These are third-party websites and can change their page
layout at any time**, which may break `fetch_article_links()` or
`fetch_article_content()` in any of them. If articles stop showing up or
text/images look wrong:

1. Open the affected page in a browser and inspect its current HTML
   structure (dev tools → "Inspect element").
2. Update the selectors/filtering rules in the relevant scraper module to
   match the new structure.
3. Keep requests polite: the `HEADERS` dict sets a browser-like
   `User-Agent`, and `limit`/timeouts keep requests bounded — don't remove
   these when editing.

`scraper.py`'s "Start" category is a special case: instead of building a
`/kategori/<slug>/` URL like every other 8 Sidor category, it requests the
site root (`https://8sidor.se/`) directly, since 8sidor.se has no dedicated
"/kategori/start/" listing page for its front page ("Startsida"). If
8sidor.se changes its front-page layout independently of its category
pages, `fetch_article_links("Start")` may need separate fixes from the rest
of the categories.

Omni in particular uses auto-generated CSS class names that change whenever
Omni redeploys their site (e.g. `_teaserTitle_omy5o_1`). `omni_scraper.py`
deliberately avoids matching on those hashed class names where possible,
preferring the `data-testid="article-teaser-link"` attribute and the
`aria-label` attribute instead, since those are far less likely to change.
If Omni's scraper breaks, check whether those attributes still exist before
reaching for CSS class selectors. Omni's real category URLs can be
rediscovered via their sitemap: `https://omni.se/sitemap-static.xml`.

`aftonbladet_scraper.py` similarly avoids Aftonbladet's hashed CSS class
names, instead relying on the `data-track-access-level` attribute (to find
headline links and skip paywalled "Aftonbladet Plus" articles marked
`"Paid"`) and the `data-track-name` attribute (for the exact headline
text), plus the schema.org `itemprop="articleBody"` attribute to locate the
article text. Only sections with a simple, consistent headline-list
template are included in `CATEGORIES` (Nyheter, Senaste nytt, Kultur,
Ledare, Min ekonomi, Debatt) - sections like Sportbladet and Nöjesbladet use
a much more complex hub-page layout (live scores, multiple sub-feeds) that
isn't a good fit for this kind of scraping and are intentionally left out.

### Keeping the dictionary (`folkets_sv_en.xml`) fresh

This file is downloaded once from KTH's public Folkets lexikon server and
then reused forever (since `nlp_engine.py` only re-downloads it if the file
is missing). If you want to refresh it with the latest dictionary data,
simply delete `folkets_sv_en.xml` and restart the app — it will be
re-downloaded automatically. Because the file is fairly large (~15 MB), avoid
committing frequent re-downloads to git unless the dictionary content has
meaningfully changed.

### Contextual translation (MyMemory)

`nlp_engine._translate_in_context()` provides the word popup's "contextual
translation" section by sending the clicked word's whole sentence to
[MyMemory](https://mymemory.translated.net/) (via the `deep-translator`
library) and translating it into English. To also pinpoint which part of the
translated sentence corresponds to the clicked word/phrase specifically, it
wraps the word in `[[` `]]` markers before translating and looks for the
same markers in the English result - MyMemory reliably leaves bracket-like
punctuation untouched, so whatever ends up between the markers is the
word's translation *in that context*. If the markers get lost (or the word
isn't found verbatim in the sentence), it falls back to two separate,
non-contextual translations instead of showing nothing.

We deliberately use MyMemory rather than Google Translate: `deep-translator`'s
`GoogleTranslator` works by scraping translate.google.com (there's no
official free API), and in testing it was reliably blocked with a
"TooManyRequests" error on this project's corporate network (likely because
the shared outbound IP had already been flagged). MyMemory is a free,
officially-provided translation-memory API with no such issue, though it
does have its own daily character quota for anonymous use - if that's
exceeded, `_translate_in_context()` returns an empty result and the popup
simply omits the contextual translation section (the Lexin/Folkets
word-by-word lookup above it is unaffected either way).

### Updating dependencies

```powershell
pip install --upgrade -r requirements.txt
```

After upgrading `spacy`, you may also need to bump the Swedish model's
version pinned in `requirements.txt` (the
`sv_core_news_md-X.Y.Z-py3-none-any.whl` line) so it matches the new
spaCy version - check [the model's release list](https://github.com/explosion/spacy-models/releases?q=sv_core_news_md)
for a compatible version.

Always re-run the app manually afterward and click a few words in different
articles to confirm lookups and grammar analysis still work as expected —
there is currently no automated test suite for this project (see below).

### Housekeeping / `.gitignore`

This repository currently has compiled `__pycache__/*.pyc` files committed
to git (including stale ones left over from files that no longer exist,
like `db.py`/`exporter.py`). These files are machine- and version-specific
and shouldn't be tracked. It's recommended to:

1. Add a `.gitignore` containing at least:
   ```
   __pycache__/
   *.pyc
   .venv/
   ```
2. Stop tracking the existing cache files:
   ```powershell
   git rm -r --cached __pycache__ reader_component/__pycache__
   git commit -m "Stop tracking __pycache__"
   ```

### No automated tests yet

There is currently no test suite. If you add new features (especially to
any of the scraper modules' HTML parsing or `nlp_engine.py`'s
suffix-stripping/lemma logic), consider adding small unit tests around
those pure functions (e.g. `_candidate_lemmas()`) using sample HTML/text
fixtures, so future HTML or grammar-rule changes are easier to verify.

### Telegram daily digest (GitHub Actions)

`notifier.py` and [`.github/workflows/daily-digest.yml`](./.github/workflows/daily-digest.yml) monitor **8 Sidor → Start** (`https://8sidor.se/`) at 18:23 Stockholm time, with a 19:23 fallback check in case GitHub misses or delays the first scheduled trigger. The workflow checks the Stockholm local time before doing any work, so scheduled events outside those hours cannot send a morning digest; this also keeps the schedule aligned across daylight-saving changes. The saved seen-article URLs prevent the fallback from resending an already-sent digest. New articles are posted under the **Nyhetslässtudio** header to a Telegram channel or group—one photo card per article (with its image, short summary, and Nyhetslässtudio link when `NYHETSLAS_APP_URL` is set, falling back to text if an article has no image). Only the first message triggers a notification alert; subsequent cards in the same batch are sent silently (`disable_notification: true`).

#### Setup steps

1. **Create a Telegram bot**:
   - Open `@BotFather` in Telegram, run `/newbot`, and copy the bot token.
2. **Add the bot to your Telegram channel or group and get `TELEGRAM_CHAT_ID`**:
   - **Channel**: Add the bot under **Manage Channel → Administrators** with **Post Messages** enabled. For a public channel, use `@channel_username`; for a private channel, post a message, open `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates`, and copy `"channel_post" → "chat" → "id"` (`-100...`).
   - **Group**: Add the bot to the group, send a message, and copy `"chat":{"id":-100...}` from `getUpdates`.
3. **Add GitHub Repository Secrets**:
   - In your GitHub repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add:
     - `TELEGRAM_BOT_TOKEN` = your BotFather token
     - `TELEGRAM_CHAT_ID` = your group's chat ID (including the leading `-`)
   - *(Recommended)* Under **Variables**, add `NYHETSLAS_APP_URL` (e.g. `https://your-app.streamlit.app`) so each article links directly to **"Öppna i Nyhetslässtudio"** (instead of `8sidor.se`).
4. **Test it manually**:
   - Go to **Actions → 8 Sidor Daily Digest → Run workflow**.
   - You can tick `dry_run` to preview the formatted digest in the workflow logs first, or leave it unticked to send a live test digest to your group.

#### Running tests locally

```bash
python -m unittest discover -s tests -v
```

### Deploying (e.g. Streamlit Community Cloud)

The app is compatible with Streamlit Community Cloud. Keep in mind:

- The Swedish spaCy model is installed during the normal `pip install -r
  requirements.txt` build step (it's listed there as a direct wheel URL),
  **not** downloaded at runtime - this matters because installing packages
  at runtime, inside the already-running app, is unreliable on managed
  platforms like Streamlit Community Cloud and can silently fail. If it
  ever does fail there (or on another host), `nlp_engine.load_nlp()` falls
  back to a tagger-less blank pipeline and - since it's wrapped in
  `@st.cache_resource` - gets stuck returning that fallback for the entire
  lifetime of that process (symptom: "Ordklass" always shows "Ord" no
  matter which word you click). If you ever see that again after a deploy,
  check the deployment's build logs for an error installing
  `sv-core-news-md`, and use the platform's "reboot"/restart action after
  fixing it - just pushing new code isn't enough to clear that in-memory
  cache.
- The **first load** after a deploy/restart will still be slower, since the
  app needs to download the dictionary XML (`folkets_sv_en.xml`) if it
  isn't already cached/present.
- Outbound internet access is required at runtime (for scraping 8sidor.se,
  omni.se, and aftonbladet.se, downloading the dictionary XML on first run,
  the Wiktionary fallback, and the MyMemory contextual translation).

## 6. Data sources & attribution

- **Article content**: scraped from [8sidor.se](https://8sidor.se) (an
  easy-to-read Swedish news service), [omni.se](https://omni.se) (a Swedish
  news aggregator), and [aftonbladet.se](https://www.aftonbladet.se) (a
  major Swedish tabloid). This app is not affiliated with any of these
  services; it links back to the original article URL as its source.
  Please respect all three sites and avoid aggressive/high-frequency
  scraping. (Note: a fourth major Swedish tabloid, Expressen, was
  deliberately **not** added as a source - its `robots.txt` contains an
  explicit notice prohibiting scraping/reproduction of its content for any
  purpose without prior written permission, unlike the other three sites.)
- **Dictionary data**: [Folkets lexikon](https://folkets-lexikon.csc.kth.se/)
  (Swedish-English dictionary maintained by KTH), downloaded as a public XML
  export.
- **Fallback definitions**: [Swedish Wiktionary](https://sv.wiktionary.org)
  via its public REST API, used only when a word isn't found in the local
  dictionary.
- **Contextual translation**: [MyMemory](https://mymemory.translated.net/)
  (via the `deep-translator` library), used to translate each clicked
  word's sentence into English for the popup's "contextual translation"
  section.

## 7. Known limitations

- Scraping external websites means the app can break whenever 8sidor.se,
  omni.se, or aftonbladet.se changes its page structure (see [Maintaining the project](#5-maintaining-the-project)).
- The Lexin/Folkets dictionary lookup only ever returns a word's generic
  base-form meaning(s), so it can miss context (inflected forms, idioms, or
  phrases it has no entry for at all). The contextual translation section
  (see [Contextual translation (MyMemory)](#contextual-translation-mymemory))
  is meant to cover that gap, but it's still a machine translation - treat it
  as a helpful hint rather than an authoritative definition, and prefer the
  dictionary entry when the two seem to disagree.
- Omni marks subscriber-only articles with an "Omni Mer" label; `omni_scraper.py`
  filters those out of the headline list since their full text isn't
  readable anyway. If Omni changes that label's wording, premium articles
  may start appearing in the list (and show only a short/empty body).
- Similarly, Aftonbladet marks subscriber-only ("Aftonbladet Plus")
  articles with a `data-track-access-level="Paid"` attribute;
  `aftonbladet_scraper.py` filters those out for the same reason. Only a
  subset of Aftonbladet's sections (Nyheter, Senaste nytt, Kultur, Ledare,
  Min ekonomi, Debatt) are available, since Sportbladet and Nöjesbladet use
  a different, more complex page layout this scraper doesn't support.
- Swedish base-form guessing uses a hand-written suffix-stripping heuristic
  (`_candidate_lemmas`) in addition to spaCy's lemmatizer; it's a best-effort
  approach and won't always find the "textbook correct" base form for
  irregular words.
- If spaCy's full Swedish model can't be downloaded (e.g. no internet on
  first run), the app falls back to a minimal blank pipeline with much
  weaker grammar analysis.
- No automated tests currently exist.
- **Flag emoji (🇸🇪) rendering**: country flag emoji only display as actual
  flags if the viewer's OS font supports it — notably, **Windows browsers do
  not render flag emoji as flags** (they show plain letters like "SE"
  instead), regardless of which browser is used. This is why the app uses a
  real image file (`assets/sweden_flag.png`) for the favicon and sidebar
  icon instead of the 🇸🇪 character. Avoid reintroducing flag emoji
  characters elsewhere in the UI for the same reason.

## 8. License

No license file is currently included in this repository. If you intend to
share or distribute this project publicly, consider adding a `LICENSE` file
that states the terms under which others may use, modify, or redistribute
the code.
