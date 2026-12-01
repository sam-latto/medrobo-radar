"""Weekly database backup (PRD decision 5.16): every table's rows as CSV, plus a manifest.

The schema itself is in git (supabase/migrations), so a backup only needs the data. Uses the same
Postgres driver as the app, so nothing else (pg_dump, Docker) has to be installed.

Usage:  python scripts/backup_db.py                    # back up DATABASE_URL to the backup folder
        python scripts/backup_db.py --out D:\\backups
        python scripts/backup_db.py --verify <folder>  # check a backup loads back, changing nothing

A backup holds personal data (emails, and resumes' text after the Jobs release): keep it out of
git and off shared drives. Resume files in Supabase Storage are not included.

--verify loads every CSV into temporary copies of the tables inside a transaction that is rolled
back, and checks the row counts against the manifest: proof the files restore, with no effect on
the database. A full restore into a new project is described in docs/DEPLOY.md.
"""
import argparse
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_OUT = Path.home() / "Documents" / "IndustryRadarBackups"
# Sign-in identities the profiles belong to: only the columns a restore needs
AUTH_USERS_SQL = ("select id, email, raw_app_meta_data, raw_user_meta_data, created_at "
                  "from auth.users order by created_at")


def public_tables(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "select table_name from information_schema.tables "
        "where table_schema = 'public' and table_type = 'BASE TABLE' order by table_name")]


def _copy_out(conn, sql: str, path: Path) -> None:
    with path.open("wb") as f, conn.cursor().copy(f"copy ({sql}) to stdout with (format csv, header)") as copy:
        for chunk in copy:
            f.write(chunk)


def backup(conn, out_dir: Path, now: datetime | None = None) -> Path:
    """Write <out_dir>/industry-radar-<UTC time>.zip and return its path."""
    now = now or datetime.now(timezone.utc)
    name = f"industry-radar-{now:%Y%m%d-%H%M%S}"
    work = out_dir / name
    work.mkdir(parents=True, exist_ok=False)
    manifest = {"created_at": now.isoformat(), "tables": {},
                "migrations": [r[0] for r in conn.execute(
                    "select version from supabase_migrations.schema_migrations order by version")]}
    with conn.transaction():
        # One snapshot for every table, so the files agree with each other
        conn.execute("set transaction isolation level repeatable read, read only")
        sources = {f"public.{t}": f"select * from public.{t}" for t in public_tables(conn)}
        sources["auth.users"] = AUTH_USERS_SQL
        for table, sql in sources.items():
            _copy_out(conn, sql, work / f"{table}.csv")
            manifest["tables"][table] = conn.execute(f"select count(*) from ({sql}) t").fetchone()[0]
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2))
    archive = out_dir / f"{name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(work.iterdir()):
            z.write(f, f.name)
            f.unlink()
    work.rmdir()
    return archive


def verify(conn, archive: Path) -> dict[str, tuple[int, int]]:
    """Load each CSV into a temporary copy of its table (rolled back) and compare row counts.
    Returns {table: (expected, loaded)}; raises if any differ or a file doesn't load."""
    results: dict[str, tuple[int, int]] = {}
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read("manifest.json"))
        conn.execute("begin")
        try:
            for i, (table, expected) in enumerate(manifest["tables"].items()):
                tmp = f"restore_check_{i}"
                if table == "auth.users":
                    conn.execute(f"create temp table {tmp} as {AUTH_USERS_SQL} limit 0")
                else:
                    conn.execute(f"create temp table {tmp} (like {table})")
                with conn.cursor().copy(f"copy {tmp} from stdin with (format csv, header)") as copy:
                    copy.write(z.read(f"{table}.csv"))
                loaded = conn.execute(f"select count(*) from {tmp}").fetchone()[0]
                results[table] = (expected, loaded)
        finally:
            conn.execute("rollback")
    bad = {t: c for t, c in results.items() if c[0] != c[1]}
    if bad:
        raise RuntimeError(f"Row counts differ (expected, loaded): {bad}")
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"backup folder (default {DEFAULT_OUT})")
    parser.add_argument("--verify", type=Path, metavar="ZIP", help="check that a backup loads back")
    args = parser.parse_args(argv)
    import psycopg
    from config import DATABASE_URL
    if not DATABASE_URL:
        raise SystemExit("DATABASE_URL is not set (see .env)")
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        if args.verify:
            results = verify(conn, args.verify)
            print(f"OK: {len(results)} tables, {sum(e for e, _ in results.values())} rows load back as expected")
        else:
            archive = backup(conn, args.out)
            print(f"Backup written: {archive}")
            results = verify(conn, archive)
            print(f"Checked: {len(results)} tables, {sum(e for e, _ in results.values())} rows load back")


if __name__ == "__main__":
    main()
