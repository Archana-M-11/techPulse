import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import ArticleCard from "./components/ArticleCard.jsx";
import CategoryBar from "./components/CategoryBar.jsx";
import Header from "./components/Header.jsx";
import Segmented from "./components/Segmented.jsx";
import TrendingTopics from "./components/TrendingTopics.jsx";

const PAGE_SIZE = 20;
const MIN_QUERY_LENGTH = 2; // the API rejects shorter searches

const RANGE_OPTIONS = [
  { value: 1, label: "Today" },
  { value: 3, label: "3 days" },
  { value: 7, label: "Week" },
];
const SORT_OPTIONS = [
  { value: "score", label: "Top" },
  { value: "recent", label: "Latest" },
];

// Returns `value`, but only after it has stopped changing for `delay` ms.
// This stops us from calling the API on every single keystroke.
function useDebounce(value, delay) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function SkeletonCard() {
  return (
    <div className="animate-pulse rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="h-3 w-1/3 rounded bg-slate-200 dark:bg-slate-700" />
      <div className="mt-4 h-5 w-4/5 rounded bg-slate-200 dark:bg-slate-700" />
      <div className="mt-4 space-y-2">
        <div className="h-3 rounded bg-slate-200 dark:bg-slate-700" />
        <div className="h-3 w-5/6 rounded bg-slate-200 dark:bg-slate-700" />
      </div>
    </div>
  );
}

export default function App() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [days, setDays] = useState(1);
  const [sort, setSort] = useState("score");
  const [reloadKey, setReloadKey] = useState(0);

  const [articles, setArticles] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);

  const [categories, setCategories] = useState([]);
  const [topics, setTopics] = useState([]);
  const [status, setStatus] = useState(null);

  const debouncedQuery = useDebounce(query.trim(), 350);
  const searchTerm = debouncedQuery.length >= MIN_QUERY_LENGTH ? debouncedQuery : "";

  // --- the article list: reloads whenever a filter changes --------------------
  useEffect(() => {
    // AbortController lets us cancel an old request when a newer one starts,
    // so a slow response can never overwrite a fresher one.
    const controller = new AbortController();
    setLoading(true);
    setError(null);

    api
      .articles(
        { q: searchTerm, category, days, sort, limit: PAGE_SIZE, offset: 0 },
        controller.signal,
      )
      .then((data) => {
        setArticles(data.items);
        setTotal(data.total);
        setLoading(false);
      })
      .catch((err) => {
        if (err.name === "AbortError") return;
        setError(err.message);
        setArticles([]);
        setTotal(0);
        setLoading(false);
      });

    return () => controller.abort();
  }, [searchTerm, category, days, sort, reloadKey]);

  // --- sidebar data: category counts + trending topics -------------------------
  useEffect(() => {
    const controller = new AbortController();
    api
      .categories({ days }, controller.signal)
      .then(setCategories)
      .catch(() => {});
    api
      .trending({ days, limit: 10 }, controller.signal)
      .then(setTopics)
      .catch(() => {});
    return () => controller.abort();
  }, [days, reloadKey]);

  useEffect(() => {
    const controller = new AbortController();
    api
      .status(controller.signal)
      .then(setStatus)
      .catch(() => {});
    return () => controller.abort();
  }, [reloadKey]);

  async function loadMore() {
    setLoadingMore(true);
    try {
      const data = await api.articles({
        q: searchTerm,
        category,
        days,
        sort,
        limit: PAGE_SIZE,
        offset: articles.length,
      });
      // Skip anything we already have (new articles may have shifted the pages).
      setArticles((current) => {
        const seen = new Set(current.map((a) => a.id));
        return current.concat(data.items.filter((a) => !seen.has(a.id)));
      });
      setTotal(data.total);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingMore(false);
    }
  }

  const replaceArticle = useCallback((updated) => {
    setArticles((current) => current.map((a) => (a.id === updated.id ? updated : a)));
  }, []);

  const hasFilters = Boolean(searchTerm || category);
  const clearFilters = () => {
    setQuery("");
    setCategory("");
  };

  return (
    <div className="min-h-screen">
      <Header query={query} onQueryChange={setQuery} status={status} />

      <main className="mx-auto max-w-6xl px-4 py-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented label="Time range" options={RANGE_OPTIONS} value={days} onChange={setDays} />
          <Segmented label="Sort order" options={SORT_OPTIONS} value={sort} onChange={setSort} />
        </div>

        <div className="mt-4">
          <CategoryBar categories={categories} selected={category} onSelect={setCategory} />
        </div>

        {status && !status.summaries_enabled && (
          <p className="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
            AI summaries are turned off. Add an <code>LLM_PROVIDER</code> and API key to{" "}
            <code>backend/.env</code> to enable them (a free Gemini or Groq key works).
          </p>
        )}

        <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
          <section aria-label="Articles" aria-busy={loading} className="space-y-4">
            {error && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200"
              >
                <span>{error}</span>
                <button
                  type="button"
                  onClick={() => setReloadKey((k) => k + 1)}
                  className="rounded-md border border-rose-300 px-2.5 py-1 font-medium hover:bg-rose-100 dark:border-rose-500/40 dark:hover:bg-rose-500/20"
                >
                  Try again
                </button>
              </div>
            )}

            {loading && [0, 1, 2].map((i) => <SkeletonCard key={i} />)}

            {!loading && !error && articles.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-300 p-10 text-center dark:border-slate-700">
                <p className="font-medium">
                  {hasFilters ? "No articles match these filters." : "No articles yet."}
                </p>
                <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                  {hasFilters
                    ? "Try a different search, category or time range."
                    : "The first collection runs when the server starts. Check back in a minute."}
                </p>
                {hasFilters && (
                  <button
                    type="button"
                    onClick={clearFilters}
                    className="mt-4 rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"
                  >
                    Clear filters
                  </button>
                )}
              </div>
            )}

            {!loading &&
              articles.map((article) => (
                <ArticleCard
                  key={article.id}
                  article={article}
                  summariesEnabled={Boolean(status?.summaries_enabled)}
                  onChange={replaceArticle}
                />
              ))}

            {!loading && articles.length > 0 && (
              <div className="flex flex-col items-center gap-2 pt-2">
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Showing {articles.length} of {total}
                </p>
                {articles.length < total && (
                  <button
                    type="button"
                    onClick={loadMore}
                    disabled={loadingMore}
                    className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium hover:border-indigo-400 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-900"
                  >
                    {loadingMore ? "Loading…" : "Load more"}
                  </button>
                )}
              </div>
            )}
          </section>

          <aside className="lg:sticky lg:top-20 lg:self-start">
            <TrendingTopics topics={topics} activeQuery={query.trim()} onPick={setQuery} />
          </aside>
        </div>
      </main>

      <footer className="mx-auto max-w-6xl px-4 pb-10 text-center text-xs text-slate-400">
        TechPulse collects headlines from Hacker News, Google News, tech publications and GitHub.
        Summaries are AI-generated from the source text. Always check the original.
      </footer>
    </div>
  );
}
