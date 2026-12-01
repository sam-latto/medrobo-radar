"""Deployment config (render.yaml, requirements-server.txt) and the database backup script."""
import importlib.abc
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_ONLY = {"pandas", "streamlit", "apscheduler", "pytest"}


def test_server_code_runs_on_the_slim_requirements():
    """The API and worker must import without the local dashboard's packages (not installed on Render)."""
    blocker = (
        "import sys, importlib.abc\n"
        "class B(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        f"        if name.split('.')[0] in {sorted(DASHBOARD_ONLY)!r}: raise ImportError('blocked ' + name)\n"
        "sys.meta_path.insert(0, B())\n"
        "import api.main, worker.run_daily, scripts.product_metrics, scripts.backup_db\n")
    r = subprocess.run([sys.executable, "-c", blocker], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL": ""})
    assert r.returncode == 0, r.stderr[-2000:]
    server = {re.split(r"[<>=\[ ]", line)[0].lower() for line in (ROOT / "requirements-server.txt").read_text().splitlines()
              if line.strip() and not line.startswith("#")}
    assert not server & DASHBOARD_ONLY
    full = {re.split(r"[<>=\[ ]", line)[0].lower() for line in (ROOT / "requirements.txt").read_text().splitlines()
            if line.strip() and not line.startswith("#")}
    assert server <= full, f"keep requirements.txt a superset: {server - full}"


def test_render_blueprint():
    bp = yaml.safe_load((ROOT / "render.yaml").read_text())
    services = {s["type"]: s for s in bp["services"]}
    api, worker = services["web"], services["cron"]
    assert api["healthCheckPath"] == "/health" and "api.main:app" in api["startCommand"]
    assert "$PORT" in api["startCommand"] and "0.0.0.0" in api["startCommand"]
    # The beta has no Jobs screen: the worker must not pay to collect postings yet
    assert worker["startCommand"] == "python -m worker.run_daily --no-jobs"
    assert worker["schedule"] == "0 10 * * *"
    for s in (api, worker):
        assert s["branch"] == "main" and "requirements-server.txt" in s["buildCommand"]
        secrets = {e["key"] for e in s["envVars"] if e.get("sync") is False}
        plain = {e["key"]: e.get("value") for e in s["envVars"] if "value" in e}
        assert "DATABASE_URL" in secrets and not any("KEY" in k or "SECRET" in k for k in plain), \
            "secrets must be sync: false, never values in git"
    assert {"SUPABASE_URL", "SUPABASE_SECRET_KEY", "WEB_ORIGINS"} <= {e["key"] for e in api["envVars"] if "key" in e}
    assert {"TAVILY_API_KEY", "ANTHROPIC_API_KEY"} <= {e["key"] for e in worker["envVars"] if "key" in e}


@pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="needs the dev database (RUN_DB_TESTS=1)")
def test_backup_writes_every_table_and_loads_back(tmp_path):
    import psycopg
    from config import DATABASE_URL
    from scripts import backup_db

    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        archive = backup_db.backup(conn, tmp_path)
        with zipfile.ZipFile(archive) as z:
            names = set(z.namelist())
            manifest = json.loads(z.read("manifest.json"))
        tables = {f"public.{t}" for t in backup_db.public_tables(conn)}
        assert tables | {"auth.users"} == set(manifest["tables"])
        assert {f"{t}.csv" for t in manifest["tables"]} | {"manifest.json"} == names
        assert manifest["tables"]["public.events"] > 0 and "20261130000002" in manifest["migrations"]
        assert not (tmp_path / archive.stem).exists()  # only the zip is left

        results = backup_db.verify(conn, archive)
        assert all(expected == loaded for expected, loaded in results.values())
        assert conn.execute("select count(*) from pg_tables where tablename like 'restore_check_%'").fetchone()[0] == 0

        # A damaged backup is caught
        broken = tmp_path / "broken.zip"
        with zipfile.ZipFile(archive) as src, zipfile.ZipFile(broken, "w") as dst:
            for n in src.namelist():
                data = src.read(n)
                if n == "public.industries.csv":
                    data = b"\n".join(data.split(b"\n")[:2]) + b"\n"  # header + one row
                dst.writestr(n, data)
        with pytest.raises(RuntimeError, match="public.industries"):
            backup_db.verify(conn, broken)
