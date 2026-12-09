import { timeAgo } from "../utils.js";

export default function Header({ query, onQueryChange, status }) {
  const lastRun = status?.last_run?.finished_at;

  return (
    <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/80 backdrop-blur dark:border-slate-800 dark:bg-slate-950/80">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3">
        <div className="flex items-center gap-2">
          <svg
            viewBox="0 0 24 24"
            className="h-7 w-7 text-indigo-600 dark:text-indigo-400"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M3 12h4l3-8 4 16 3-8h4" />
          </svg>
          <div>
            <h1 className="text-lg font-bold leading-none tracking-tight">TechPulse</h1>
            <p className="mt-1 hidden text-xs text-slate-500 sm:block dark:text-slate-400">
              Your 5-minute tech briefing
            </p>
          </div>
        </div>

        <div className="relative min-w-[12rem] flex-1 sm:max-w-md">
          <label htmlFor="search" className="sr-only">
            Search articles
          </label>
          <input
            id="search"
            type="search"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            placeholder="Search headlines and summaries…"
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm placeholder:text-slate-400 focus:border-indigo-500 dark:border-slate-700 dark:bg-slate-900"
          />
        </div>

        <p className="ml-auto text-xs text-slate-500 dark:text-slate-400" aria-live="polite">
          {lastRun ? `Updated ${timeAgo(lastRun)}` : "Waiting for first update"}
        </p>
      </div>
    </header>
  );
}
