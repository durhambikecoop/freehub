"""Load a mysqldump file (.sql or .sql.gz) of the legacy Freehub database into SQLite.

Usage:
    python scripts/import_mysql_dump.py <dump.sql[.gz]> <output.sqlite3>

Only INSERT statements for the known Freehub tables are read; the schema comes
from freehub/db.py, so it matches what the app expects.
"""
import gzip
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import Boolean, Date, DateTime, Float, Integer  # noqa: E402

from freehub.db import make_engine, metadata  # noqa: E402

ESCAPES = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a",
           "\\": "\\", "'": "'", '"': '"'}


def parse_values(s, i):
    """Parse `(...),(...);` starting at s[i]. Yields lists of raw values."""
    n = len(s)
    while i < n:
        while s[i] in " ,\n\r":
            i += 1
        if s[i] == ";":
            return
        assert s[i] == "(", s[i - 20:i + 20]
        i += 1
        row = []
        while True:
            c = s[i]
            if c == "'":
                i += 1
                buf = []
                while True:
                    c = s[i]
                    if c == "\\":
                        buf.append(ESCAPES.get(s[i + 1], s[i + 1]))
                        i += 2
                    elif c == "'":
                        if s[i + 1] == "'":
                            buf.append("'")
                            i += 2
                        else:
                            i += 1
                            break
                    else:
                        j = i
                        while s[j] not in "\\'":
                            j += 1
                        buf.append(s[i:j])
                        i = j
                row.append("".join(buf))
            else:
                j = i
                while s[j] not in ",)":
                    j += 1
                tok = s[i:j].strip()
                row.append(None if tok == "NULL" else tok)
                i = j
            if s[i] == ",":
                i += 1
                continue
            assert s[i] == ")"
            i += 1
            break
        yield row


def convert(value, coltype):
    if value is None:
        return None
    if isinstance(coltype, Boolean):
        return value not in ("0", "")
    if isinstance(coltype, Integer):
        return int(value)
    if isinstance(coltype, Float):
        return float(value)
    if isinstance(coltype, DateTime):
        if value.startswith("0000"):
            return None
        return datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
    if isinstance(coltype, Date):
        if value.startswith("0000"):
            return None
        return date.fromisoformat(value[:10])
    return value


def main(dump_path, out_path):
    opener = gzip.open if dump_path.endswith(".gz") else open
    with opener(dump_path, "rt", encoding="utf-8") as f:
        sql = f.read()

    if os.path.exists(out_path):
        os.remove(out_path)
    engine = make_engine("sqlite:///" + out_path)
    metadata.create_all(engine)

    counts = {}
    with engine.begin() as conn:
        pos = 0
        while True:
            pos = sql.find("INSERT INTO `", pos)
            if pos < 0:
                break
            name_end = sql.index("`", pos + 13)
            name = sql[pos + 13:name_end]
            vpos = sql.index("VALUES ", name_end) + 7
            table = metadata.tables.get(name)
            if table is None:
                pos = vpos
                continue
            cols = list(table.columns)
            batch = []
            for raw in parse_values(sql, vpos):
                assert len(raw) == len(cols), (name, raw)
                batch.append({c.name: convert(v, c.type) for c, v in zip(cols, raw)})
            conn.execute(table.insert(), batch)
            counts[name] = counts.get(name, 0) + len(batch)
            pos = vpos
    for name in sorted(counts):
        print(f"{name}: {counts[name]} rows")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
