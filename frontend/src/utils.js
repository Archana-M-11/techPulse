export function timeAgo(iso) {
  if (!iso) return "";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

export function formatDate(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function compactNumber(n) {
  return new Intl.NumberFormat(undefined, { notation: "compact" }).format(n ?? 0);
}

// Only allow http(s) links, as a safety net against javascript: URLs.
export function safeHref(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : undefined;
  } catch {
    return undefined;
  }
}

// Tailwind needs full class names written out (it can't build them from pieces).
export const CATEGORY_STYLES = {
  AI: "bg-violet-100 text-violet-800 dark:bg-violet-500/15 dark:text-violet-300",
  "Machine Learning": "bg-fuchsia-100 text-fuchsia-800 dark:bg-fuchsia-500/15 dark:text-fuchsia-300",
  Python: "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
  "Web Development": "bg-sky-100 text-sky-800 dark:bg-sky-500/15 dark:text-sky-300",
  Cloud: "bg-cyan-100 text-cyan-800 dark:bg-cyan-500/15 dark:text-cyan-300",
  Cybersecurity: "bg-rose-100 text-rose-800 dark:bg-rose-500/15 dark:text-rose-300",
  Startups: "bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300",
  "Developer Tools": "bg-orange-100 text-orange-800 dark:bg-orange-500/15 dark:text-orange-300",
  Other: "bg-slate-200 text-slate-700 dark:bg-slate-700/50 dark:text-slate-300",
};
