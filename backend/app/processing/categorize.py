"""Keyword-based categorization.

Why keywords instead of an LLM? It's free, instant and predictable. An LLM
could be added later as a fallback for articles that end up in "Other".

How it scores: every keyword found in the TITLE is worth 3 points, in the body
text 1 point. The category with the most points wins. If nothing matches we use
the source's own hint (e.g. the RSS query "cybersecurity"), else "Other".
"""

import re

from app.schemas.article import RawArticle

CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "AI": [
        "ai",
        "artificial intelligence",
        "llm",
        "llms",
        "chatgpt",
        "openai",
        "anthropic",
        "claude",
        "gemini",
        "copilot",
        "generative",
        "gpt",
        "agentic",
        "ai agent",
        "language model",
        "chatbot",
        "deepmind",
        "mistral",
        "ai model",
    ],
    "Machine Learning": [
        "machine learning",
        "deep learning",
        "neural network",
        "pytorch",
        "tensorflow",
        "dataset",
        "training data",
        "reinforcement learning",
        "transformer",
        "fine-tuning",
        "scikit-learn",
        "computer vision",
        "embeddings",
        "inference",
        "mlops",
        "diffusion",
    ],
    "Python": [
        "python",
        "pip",
        "pypi",
        "django",
        "fastapi",
        "flask",
        "numpy",
        "pandas",
        "pydantic",
        "asyncio",
        "cpython",
        "jupyter",
        "uv",
        "poetry",
    ],
    "Web Development": [
        "javascript",
        "typescript",
        "react",
        "vue",
        "svelte",
        "angular",
        "css",
        "html",
        "frontend",
        "front-end",
        "next.js",
        "nextjs",
        "node.js",
        "nodejs",
        "webassembly",
        "wasm",
        "web development",
        "tailwind",
        "browser",
        "chrome",
        "firefox",
        "webpack",
        "vite",
        "web app",
    ],
    "Cloud": [
        "aws",
        "azure",
        "gcp",
        "google cloud",
        "kubernetes",
        "k8s",
        "docker",
        "serverless",
        "cloudflare",
        "devops",
        "terraform",
        "cloud",
        "data center",
        "datacenter",
        "outage",
        "vercel",
        "netlify",
    ],
    "Cybersecurity": [
        "security",
        "vulnerability",
        "vulnerabilities",
        "cve",
        "ransomware",
        "malware",
        "breach",
        "exploit",
        "zero-day",
        "0-day",
        "phishing",
        "cyberattack",
        "hackers",
        "hacked",
        "encryption",
        "backdoor",
        "botnet",
        "infosec",
        "cybersecurity",
        "leak",
    ],
    "Startups": [
        "startup",
        "startups",
        "funding",
        "raises",
        "series a",
        "series b",
        "venture",
        "seed round",
        "ipo",
        "acquisition",
        "acquires",
        "valuation",
        "y combinator",
        "yc",
        "founder",
        "unicorn",
        "layoffs",
    ],
    "Developer Tools": [
        "github",
        "git",
        "vscode",
        "vs code",
        "ide",
        "cli",
        "compiler",
        "open source",
        "open-source",
        "rust",
        "golang",
        "sdk",
        "library",
        "framework",
        "editor",
        "terminal",
        "linter",
        "debugger",
        "neovim",
        "developer tools",
        "devtools",
        "release",
        "api",
        "repository",
        "package manager",
    ],
}


def _compile(term: str) -> re.Pattern[str]:
    # (?<![a-z0-9]) / (?![a-z0-9]) = "whole word" matching that also works for
    # terms like "next.js" or "c++" where \b behaves oddly.
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")


_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    category: [_compile(term) for term in terms] for category, terms in CATEGORY_KEYWORDS.items()
}


def categorize(article: RawArticle) -> str:
    title = article.title.lower()
    body = (article.text or "").lower()[:2000]

    scores: dict[str, int] = {}
    for category, patterns in _PATTERNS.items():
        score = 0
        for pattern in patterns:
            if pattern.search(title):
                score += 3
            if body and pattern.search(body):
                score += 1
        if score:
            scores[category] = score

    if scores:
        # max() returns the first best category in dict order on ties,
        # which keeps results deterministic.
        return max(scores, key=lambda c: scores[c])
    if article.category_hint:
        return article.category_hint
    return "Other"
