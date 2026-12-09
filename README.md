# TechPulse: AI-powered tech news aggregator

Collects technology news from **Hacker News**, **Google News RSS** (plus TechCrunch,
Ars Technica, The Verge) and **GitHub**, removes duplicates, categorizes it, and shows
short point-wise AI summaries in a React dashboard. Everything runs on free resources.

```
Collectors -> Process (clean, categorize, dedupe) -> PostgreSQL -> Summarizer -> API -> React
 HN / RSS / GitHub                                          (extract text -> LangChain + LLM)
```

## Quick start

You need: Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 20+, and Docker (for PostgreSQL).

```bash
# 1. Database
docker compose up -d db

# 2. Backend  (terminal 1)
cd backend
uv sync
cp .env.example .env          # then edit .env (see "AI summaries" below)
uv run uvicorn app.main:app --reload

# 3. Frontend  (terminal 2)
cd frontend
npm install
npm run dev                   # open http://localhost:5173
```

On startup the backend runs one collection immediately, then every 30 minutes.
Interactive API docs: http://127.0.0.1:8000/docs

No Docker? Set `DATABASE_URL=sqlite:///techpulse.db` in `.env` and skip step 1.
SQLite is fine for trying it out; use PostgreSQL for real use.

Want to see the UI before any data arrives? `cd backend && uv run python -m scripts.seed_demo`
adds a few clearly labelled `[Demo]` articles.

## AI summaries (free)

Summaries are optional. Pick ONE option in `backend/.env`:

| Provider | Cost | Setup |
|---|---|---|
| Gemini | Free tier | Key from https://aistudio.google.com/apikey: `LLM_PROVIDER=gemini`, `LLM_API_KEY=...` |
| Groq | Free tier | Key from https://console.groq.com: `LLM_PROVIDER=groq`, `LLM_API_KEY=...` |
| Ollama (local) | Free, no key | Install Ollama, `ollama pull llama3.2`, then `LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL=http://localhost:11434/v1`, `LLM_MODEL=llama3.2` |
| Claude | Paid API key | `LLM_PROVIDER=anthropic`, `LLM_API_KEY=...` |

Summaries use **LangChain**: a `ChatPromptTemplate` feeds a chat model (`ChatGroq` or
`ChatGoogleGenerativeAI`) wrapped with `with_structured_output(SummaryDraft)`, so the reply
is already a validated Pydantic object. There is no agent and no graph: one fixed pipeline.
For Claude or Ollama install the optional package (`uv add langchain-anthropic` or
`uv add langchain-openai`).

Free-tier limits and model names change over time. If you hit a rate limit the app
stops for that run and retries the rest on the next one. Lower `SUMMARIES_PER_RUN` if needed.

**How article text is found** (first match wins)
1. Full content already in the feed (RSS `content:encoded`).
2. The article page, downloaded with httpx, read by BeautifulSoup, then Trafilatura.
3. A description that holds real content (a repeated headline does not count).
4. Otherwise the article is **skipped** with a reason shown on the card.

**What happens when something fails**
| Problem | Result |
|---|---|
| Blocked (403), paywall, JavaScript page, Google News link, headline only | `skipped`, never retried |
| Page timeout / 5xx, LLM timeout / 5xx / bad JSON | retried with exponential backoff; then `failed`, retried again later (15, 30, 60 min), up to `SUMMARY_MAX_RETRIES` |
| HTTP 429 rate limit, wrong API key | the run stops; nothing is marked failed; next run continues |

Existing database? The app adds the two new columns by itself at startup. Run
`uv run python -m scripts.summary_report` to see why articles were skipped or failed, and
`uv run python -m scripts.requeue_summaries` to give old "skipped" articles another try.

**How "never invent facts" is enforced**
1. The prompt tells the model to use only the supplied source text and to answer
   "Not stated in the source." otherwise.
2. The app fetches the article page for real text. If it cannot get at least a
   paragraph or two (paywall, bot blocking), it **skips** the summary instead of letting
   the model guess from a headline. The card shows why.
3. The reply must match the Pydantic schema, or it is retried once and then rejected.
4. Each summary is labelled "from the article text" or "from the short description only".

Summaries are still AI output; the dashboard always links to the original.

## Project layout

```
backend/app/
  collectors/   one file per source (hackernews, rss, github), all return RawArticle
  processing/   normalize, dedupe, categorize (keywords), trending topics
  summarizer/   LLM providers (swappable), prompts, article text fetcher, service
  db/           SQLAlchemy models, session, repository (all queries)
  services/     pipeline.py: the order of steps
  scheduler/    APScheduler job
  routes/       thin HTTP layer (articles, system, news)
backend/tests/  offline tests (HTTP mocked, SQLite)
frontend/src/   React + Tailwind dashboard
```

**Adding a news source:** write a class extending `BaseCollector` that returns `RawArticle`s,
then add it to the `collectors` list in `app/main.py`.
**Adding an LLM provider:** subclass `LLMProvider` (one method), register it in `summarizer/factory.py`.
**Changing RSS feeds / categories:** edit `DEFAULT_FEEDS` in `collectors/rss.py` and the keyword
lists in `processing/categorize.py`.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/articles?category=&q=&days=&sort=&limit=&offset=` | List / search |
| `GET /api/articles/{id}` | One article |
| `POST /api/articles/{id}/summarize[?force=true]` | Generate a summary now |
| `GET /api/categories` | Categories with counts |
| `GET /api/topics/trending` | Trending topics |
| `GET /api/status` | Counts, provider, last pipeline run (errors per source) |
| `POST /api/admin/refresh` | Run collection now (send `X-Admin-Token` if `ADMIN_TOKEN` is set) |
| `GET /news/hackernews` | Raw live Hacker News fetch (no database) |

## Tests

```bash
cd backend && uv run pytest        # 134 tests, no network, API key or database needed
cd backend && uv run ruff check .  # lint
```

## Notes and limits

- GitHub has no official "trending" API; the collector lists repos created in the last
  7 days with the most stars. A `GITHUB_TOKEN` raises the rate limit.
- Google News links are wrappers around the real article. Older-format links are decoded
  offline; newer ones cannot be (that needs an undocumented Google endpoint, which we do not
  use), so those items are skipped with a clear note. Direct publisher feeds (TechCrunch,
  Ars Technica, The Verge) and Hacker News links summarize best.
- Some publishers block bots or need JavaScript. We never work around that.
- Tables are created automatically on startup. For schema changes in a real deployment, add Alembic.
- The scheduler runs inside the API process: run a single API instance (or move it to a worker).
- Deployment idea (free tiers): backend on Render/Fly, PostgreSQL on Neon/Supabase,
  frontend on Vercel/Netlify with `VITE_API_BASE` set to the backend URL and
  `CORS_ORIGINS` updated.
