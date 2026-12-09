// All communication with the backend lives in this file.
// In development the Vite proxy forwards /api to FastAPI. For production you
// can set VITE_API_BASE (e.g. https://api.example.com) at build time.
const BASE = import.meta.env.VITE_API_BASE ?? "";

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, { params, method = "GET", signal } = {}) {
  const url = new URL(BASE + path, window.location.origin);
  for (const [key, value] of Object.entries(params ?? {})) {
    // Skip empty values so we don't send ?category=&q=
    if (value !== undefined && value !== null && value !== "") {
      url.searchParams.set(key, value);
    }
  }

  let response;
  try {
    response = await fetch(url, { method, signal });
  } catch (err) {
    if (err.name === "AbortError") throw err; // caller cancelled on purpose
    throw new ApiError("Can't reach the server. Is the backend running?", 0);
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* body was not JSON; keep the generic message */
    }
    throw new ApiError(detail, response.status);
  }
  return response.json();
}

export const api = {
  articles: (params, signal) => request("/api/articles", { params, signal }),
  categories: (params, signal) => request("/api/categories", { params, signal }),
  trending: (params, signal) => request("/api/topics/trending", { params, signal }),
  status: (signal) => request("/api/status", { signal }),
  summarize: (id, { force = false } = {}) =>
    request(`/api/articles/${id}/summarize`, {
      method: "POST",
      params: force ? { force: "true" } : {},
    }),
};
