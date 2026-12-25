"""Boolean column filters must match the partial indexes written for them.

The node value tables index only their current rows (`WHERE is_current`).
PostgreSQL uses those indexes for `WHERE is_current` but not for
`WHERE is_current IS true`, which is what SQLAlchemy's `.is_(True)` renders, so a
filter written that way scans the whole table. Filter on the column itself;
`.is_(True)` stays right only for nullable values such as JSON fields.
"""

import re
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "pandary"
NULLABLE_VALUE = re.compile(r"\.as_boolean\(\)\.is_\(True\)")


def test_boolean_columns_are_filtered_without_is_true() -> None:
    offenders = []
    for path in sorted(SOURCE.rglob("*.py")):
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if re.search(r"\.is_\((True|False)\)", line) and not NULLABLE_VALUE.search(line):
                offenders.append(f"{path.relative_to(SOURCE)}:{number}: {line.strip()}")
    assert offenders == []
