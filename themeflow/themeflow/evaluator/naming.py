from __future__ import annotations


def subtheme_signature(name: str, industries: list[str] | None = None, concepts: list[str] | None = None) -> str:
    parts: list[str] = []
    parts.extend(f"industry:{value}" for value in _unique_sorted(industries or []))
    parts.extend(f"concept:{value}" for value in _unique_sorted(concepts or []))
    return "|".join(parts[:6]) if parts else "generic"


def theme_display_name(
    name: str,
    industries: list[str] | None = None,
    concepts: list[str] | None = None,
    keywords: list[str] | None = None,
) -> str:
    theme_name = str(name or "").strip()
    small_labels = _display_labels(theme_name, industries or [], concepts or [], keywords or [])
    if not theme_name or not small_labels:
        return theme_name
    return f"{theme_name} / {'+'.join(small_labels[:3])}"


def _display_labels(name: str, industries: list[str], concepts: list[str], keywords: list[str]) -> list[str]:
    labels: list[str] = []
    for value in list(industries) + list(concepts) + list(keywords):
        text = str(value or "").strip()
        if not text:
            continue
        if _same_label(text, name):
            continue
        if any(_same_label(text, existing) for existing in labels):
            continue
        labels.append(text)
    return labels


def _unique_sorted(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return sorted(result)


def _same_label(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()
