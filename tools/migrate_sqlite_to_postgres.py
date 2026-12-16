"""Migrate Mobile Dealer ERP SQLite database to PostgreSQL.

Usage:
  python tools/migrate_sqlite_to_postgres.py --sqlite data/erp.db --dump postgres_dump.sql
  DATABASE_URL=postgresql://user:pass@host:5432/erp python tools/migrate_sqlite_to_postgres.py --sqlite data/erp.db --apply

Without --apply it writes a PostgreSQL SQL dump (schema + data) that can be
reviewed and loaded with psql. With --apply it connects via psycopg and loads
directly. Always take a backup first and test on a copy.
"""
import argparse, os, sqlite3, sys

TYPE_MAP = {"INTEGER": "BIGINT", "REAL": "DOUBLE PRECISION", "TEXT": "TEXT", "": "TEXT"}

def pg_type(sqlite_type, pk):
    t = (sqlite_type or "").upper()
    if pk and "INT" in t:
        return "BIGSERIAL PRIMARY KEY"
    for key, val in TYPE_MAP.items():
        if key and key in t:
            return val
    return "TEXT"

def quote(v):
    if v is None: return "NULL"
    if isinstance(v, (int, float)): return repr(v)
    return "'" + str(v).replace("'", "''") + "'"

def build_dump(sqlite_path):
    con = sqlite3.connect(sqlite_path); con.row_factory = sqlite3.Row
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    out = ["-- Mobile Dealer ERP PostgreSQL migration dump", "BEGIN;"]
    stats = {}
    for table in tables:
        cols = con.execute(f"PRAGMA table_info({table})").fetchall()
        col_defs = []
        for c in cols:
            definition = f'"{c[1]}" {pg_type(c[2], c[5])}'
            if c[4] is not None and not c[5]:
                definition += f" DEFAULT {c[4]}"
            col_defs.append(definition)
        out.append(f'DROP TABLE IF EXISTS "{table}" CASCADE;')
        out.append(f'CREATE TABLE "{table}" (' + ", ".join(col_defs) + ");")
        rows = con.execute(f'SELECT * FROM "{table}"').fetchall()
        stats[table] = len(rows)
        col_names = ", ".join(f'"{c[1]}"' for c in cols)
        for row in rows:
            vals = ", ".join(quote(row[c[1]]) for c in cols)
            out.append(f'INSERT INTO "{table}" ({col_names}) VALUES ({vals});')
        # reset serial sequence
        pk_cols = [c[1] for c in cols if c[5] and "INT" in (c[2] or "").upper()]
        for pk in pk_cols:
            out.append(f"SELECT setval(pg_get_serial_sequence('{table}','{pk}'), "
                       f"COALESCE((SELECT MAX(\"{pk}\") FROM \"{table}\"),1));")
    out.append("COMMIT;")
    con.close()
    return "\n".join(out) + "\n", stats

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sqlite", default="data/erp.db")
    ap.add_argument("--dump", default="postgres_dump.sql")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    dump, stats = build_dump(args.sqlite)
    with open(args.dump, "w", encoding="utf-8") as fh:
        fh.write(dump)
    print(f"Dump written: {args.dump} ({len(dump)} bytes)")
    for table, count in stats.items():
        print(f"  {table}: {count} rows")
    if args.apply:
        url = os.environ.get("DATABASE_URL")
        if not url:
            sys.exit("DATABASE_URL environment variable দিতে হবে")
        try:
            import psycopg
        except ImportError:
            sys.exit("psycopg install করুন: pip install 'psycopg[binary]'")
        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(dump)
        print("PostgreSQL-এ Migration সম্পন্ন")

if __name__ == "__main__":
    main()
