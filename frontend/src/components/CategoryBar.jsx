// Horizontal list of category chips. "All" clears the filter.
export default function CategoryBar({ categories, selected, onSelect }) {
  const total = categories.reduce((sum, c) => sum + c.count, 0);
  const chips = [{ name: "", label: "All", count: total }].concat(
    categories
      .filter((c) => c.count > 0 || c.name === selected)
      .map((c) => ({ name: c.name, label: c.name, count: c.count })),
  );

  return (
    <nav aria-label="Categories" className="-mx-4 overflow-x-auto px-4 pb-1">
      <ul className="flex gap-2">
        {chips.map((chip) => {
          const active = (selected ?? "") === chip.name;
          return (
            <li key={chip.label}>
              <button
                type="button"
                onClick={() => onSelect(chip.name)}
                aria-pressed={active}
                className={
                  "whitespace-nowrap rounded-full border px-3 py-1.5 text-sm font-medium transition-colors " +
                  (active
                    ? "border-indigo-600 bg-indigo-600 text-white"
                    : "border-slate-300 bg-white text-slate-700 hover:border-indigo-400 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300")
                }
              >
                {chip.label}
                <span className={"ml-1.5 text-xs " + (active ? "text-indigo-100" : "text-slate-400")}>
                  {chip.count}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
