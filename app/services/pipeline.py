import re
from collections import Counter


def summarize(content: str) -> str:
    words = content.split()
    excerpt = " ".join(words[:40])
    return excerpt + (" …" if len(words) > 40 else "")


def keywords(summary: str) -> list[str]:
    words = re.findall(r"[^\W\d_]{4,}", summary.casefold())
    return [word for word, _ in Counter(words).most_common(5)]
