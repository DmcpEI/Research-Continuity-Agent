"""What changed between two texts of a note, line by line (step 72e). Compared, not asked of a
model: it is exact, and there at once."""

from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher

# A line that was changed and not replaced shares this much with the one before, which is among the
# next or the last ones of the lines that went.
_SAME_LINE, _NEAR = 0.6, 10
_LONG = 15  # words; from there words are compared, since letter by letter is slow
_MANY = 2000  # lines that differ; from there lines that come often are left out of the search


def changes_between(before: str, after: str) -> list[dict[str, object]]:
    """The lines of both, in order: "same", "added", "removed", "moved" (it stood somewhere else),
    or "changed", with what it `was`. Empty lines are left out."""
    old, new = ([line for line in text.split("\n") if line.strip()] for text in (before, after))
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    rows: list[dict[str, object]] = [{"what": "same", "text": line} for line in new[:start]]
    middle_old, middle_new = old[start : len(old) - end], new[start : len(new) - end]
    matcher = SequenceMatcher(None, middle_old, middle_new, autojunk=len(middle_new) > _MANY)
    blocks = matcher.get_opcodes()
    gone = Counter(line for tag, a, b, _, _ in blocks if tag != "equal" for line in middle_old[a:b])
    come = Counter(line for tag, _, _, a, b in blocks if tag != "equal" for line in middle_new[a:b])
    moved_from, moved_to = gone & come, gone & come
    for tag, a, b, c, d in blocks:
        if tag == "equal":
            rows += [{"what": "same", "text": line} for line in middle_new[c:d]]
            continue
        left = []
        for line in middle_old[a:b]:
            if moved_from[line] > 0:
                moved_from[line] -= 1
            else:
                left.append(line)
        for line in middle_new[c:d]:
            if moved_to[line] > 0:
                moved_to[line] -= 1
                rows.append({"what": "moved", "text": line})
                continue
            near = sorted({*range(len(left))[:_NEAR], *range(len(left))[-_NEAR:]})
            at = next((n for n in near if _is_changed(left[n], line)), None)
            if at is None:
                rows.append({"what": "added", "text": line})
                continue
            rows += [{"what": "removed", "text": was} for was in left[:at]]
            rows.append({"what": "changed", "text": line, "was": left[at]})
            left = left[at + 1 :]
        rows += [{"what": "removed", "text": line} for line in left]
    return rows + [{"what": "same", "text": line} for line in (new[-end:] if end else [])]


def _is_changed(was: str, line: str) -> bool:
    was, line = was.strip()[:500], line.strip()[:500]
    old, new = was.split(), line.split()
    if min(len(old), len(new)) > _LONG:
        matcher = SequenceMatcher(None, old, new, autojunk=False)
    else:
        matcher = SequenceMatcher(None, was, line, autojunk=False)
    return matcher.quick_ratio() >= _SAME_LINE and matcher.ratio() >= _SAME_LINE
