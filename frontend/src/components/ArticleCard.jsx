import { useState } from "react";
import { api } from "../api.js";
import { CATEGORY_STYLES, compactNumber, formatDate, safeHref, timeAgo } from "../utils.js";

const BASIS_LABEL = {
  article_text: "Summarized from the article text",
  description: "Summarized from the short description only",
};

function Meta({ article }) {
  const isRepo = article.item_type === "repo";
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
      <span
        className={
          "rounded-full px-2 py-0.5 font-medium " +
          (CATEGORY_STYLES[article.category] ?? CATEGORY_STYLES.Other)
        }
      >
        {article.category}
      </span>
      {article.publisher && <span className="font-medium">{article.publisher}</span>}
      {article.published_at && (
        <time dateTime={article.published_at} title={formatDate(article.published_at)}>
          {timeAgo(article.published_at)}
        </time>
      )}
      {article.score > 0 && (
        <span title={isRepo ? "GitHub stars" : "Points on Hacker News"}>
          {isRepo ? "★" : "▲"} {compactNumber(article.score)}
        </span>
      )}
    </div>
  );
}

function SummaryBody({ summary }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="mt-3 space-y-3 text-sm leading-relaxed">
      <p>
        <span className="font-semibold">What happened: </span>
        {summary.what_happened}
      </p>
      <ul className="list-disc space-y-1 pl-5 marker:text-indigo-500">
        {summary.key_points.map((point, i) => (
          <li key={i}>{point}</li>
        ))}
      </ul>

      {expanded && (
        <div className="space-y-2 rounded-lg bg-slate-50 p-3 dark:bg-slate-800/60">
          <p>
            <span className="font-semibold">What's new: </span>
            {summary.what_is_new}
          </p>
          <p>
            <span className="font-semibold">Why it matters: </span>
            {summary.why_it_matters}
          </p>
          <p>
            <span className="font-semibold">Who should care: </span>
            {summary.who_should_care}
          </p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="text-xs font-medium text-indigo-600 hover:underline dark:text-indigo-400"
        >
          {expanded ? "Hide details" : "Why it matters & who should care"}
        </button>
        <span className="text-xs text-slate-400">{BASIS_LABEL[summary.based_on]}</span>
      </div>
    </div>
  );
}

function NoSummary({ article, summariesEnabled, onGenerate, busy, error }) {
  const status = article.summary_status;

  return (
    <div className="mt-3 text-sm">
      {article.snippet && (
        <p className="leading-relaxed text-slate-600 dark:text-slate-300">{article.snippet}</p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-3">
        {status === "skipped" && (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            No AI summary: {article.summary_note ?? "not enough source text."}
          </p>
        )}
        {summariesEnabled && status !== "skipped" && (
          <button
            type="button"
            onClick={onGenerate}
            disabled={busy}
            className="rounded-md border border-indigo-300 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-50 disabled:opacity-60 dark:border-indigo-500/40 dark:text-indigo-300 dark:hover:bg-indigo-500/10"
          >
            {busy ? "Summarizing…" : status === "failed" ? "Retry summary" : "Generate summary"}
          </button>
        )}
        {status === "failed" && !error && (
          <p className="text-xs text-slate-500 dark:text-slate-400">The last attempt failed.</p>
        )}
        {error && (
          <p role="alert" className="text-xs text-rose-600 dark:text-rose-400">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

export default function ArticleCard({ article, summariesEnabled, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const originalUrl = safeHref(article.url);
  const discussionUrl = safeHref(article.discussion_url);
  // Text-only posts (like Ask HN) have no external link; link to the discussion.
  const titleUrl = originalUrl ?? discussionUrl;

  async function generate() {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.summarize(article.id, { force: article.summary_status === "failed" });
      onChange(updated);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-5">
      <Meta article={article} />
      <h3 className="mt-2 text-base font-semibold leading-snug sm:text-lg">
        {titleUrl ? (
          <a
            href={titleUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-indigo-600 hover:underline dark:hover:text-indigo-400"
          >
            {article.title}
          </a>
        ) : (
          article.title
        )}
      </h3>

      {article.summary ? (
        <SummaryBody summary={article.summary} />
      ) : (
        <NoSummary
          article={article}
          summariesEnabled={summariesEnabled}
          onGenerate={generate}
          busy={busy}
          error={error}
        />
      )}

      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        {originalUrl && (
          <a
            href={originalUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
          >
            Read original →
          </a>
        )}
        {discussionUrl && (
          <a
            href={discussionUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="text-slate-500 hover:underline dark:text-slate-400"
          >
            Discussion{article.comments_count > 0 ? ` (${article.comments_count})` : ""}
          </a>
        )}
      </div>
    </article>
  );
}
