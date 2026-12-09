export default function TrendingTopics({ topics, activeQuery, onPick }) {
  return (
    <section
      aria-labelledby="trending-heading"
      className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
    >
      <h2 id="trending-heading" className="text-sm font-semibold">
        Trending topics
      </h2>
      {topics.length === 0 ? (
        <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">
          Topics appear once a few articles have been collected.
        </p>
      ) : (
        <ol className="mt-3 flex flex-wrap gap-2 lg:block lg:space-y-1">
          {topics.map((topic, i) => {
            const active = activeQuery.toLowerCase() === topic.topic;
            return (
              <li key={topic.topic}>
                <button
                  type="button"
                  onClick={() => onPick(active ? "" : topic.topic)}
                  aria-pressed={active}
                  title={`Search "${topic.topic}"`}
                  className={
                    "flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-sm transition-colors " +
                    (active
                      ? "bg-indigo-600 text-white"
                      : "bg-slate-100 hover:bg-indigo-50 dark:bg-slate-800 dark:hover:bg-slate-700 lg:bg-transparent lg:dark:bg-transparent")
                  }
                >
                  <span className="hidden w-4 text-xs text-slate-400 lg:inline">{i + 1}</span>
                  <span className="flex-1 truncate font-medium">{topic.topic}</span>
                  <span className={"text-xs " + (active ? "text-indigo-100" : "text-slate-400")}>
                    {topic.mentions}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
