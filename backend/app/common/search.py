"""Search helpers."""


def contains_pattern(q: str) -> str:
    """ILIKE pattern for 'contains q', with LIKE wildcards in q escaped (use escape='\\\\')."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
