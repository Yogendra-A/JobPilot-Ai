from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from backend.app.backups import Backups
from backend.app.database import IngestionBusy, ingestion_lock
from backend.app.ingestion import configured_ingestion, search_plan
from backend.app.schema_v1 import jobs
from backend.tests.test_matching import store


def test_backup_restore_replaces_only_isolated_database(store):
    source = Path(store.engine.url.database)
    snapshots = Backups(source,source.parent/"backups")
    first = snapshots.create()
    assert snapshots.preview(first["name"])["compatible"]
    store.engine.dispose()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("update jobs set title='Changed locally'")
    with pytest.raises(ValueError):
        snapshots.restore(first["name"],"wrong")
    with ingestion_lock(source.with_suffix(".server.db")):
        with pytest.raises(IngestionBusy):
            snapshots.restore(first["name"],first["name"])
    restored = snapshots.restore(first["name"],first["name"])
    assert restored["pre_restore"]["name"] != first["name"]
    with store.engine.connect() as db:
        assert db.scalar(jobs.select().with_only_columns(jobs.c.title).limit(1)) != "Changed locally"
    with pytest.raises(ValueError):
        snapshots.resolve("../outside.db")
    last = snapshots.create(keep=1)
    assert snapshots.list() == [last["name"]]


def test_real_config_chunking_and_optional_broader_seniority():
    config = configured_ingestion(seniority=None)
    plans = search_plan(config)
    assert len(config.roles)==14
    assert all(len(query.query.split(" OR "))<=5 for query in plans)
    assert all(query.seniority is None for query in plans)
    assert any(query.countries==["IN"] and query.work_mode=="remote" for query in plans)
    assert any(query.cities and {"Bangalore","Bengaluru","Chennai"}<=set(query.cities) for query in plans)



def test_real_description_word_ranges_and_headings():
    from backend.app.matching.domain import SkillLexicon, load_rules
    from backend.app.matching.requirements import extract_requirements
    text = "Requirements:\nZero to one year of relevant experience.\nFreshers only.\nWhat You'll Get (Transparency First)\nMentorship"
    results = extract_requirements({"description":text},SkillLexicon(load_rules()))
    assert any(r.kind=="experience" and r.value["max_months"]==12 for r in results)
    assert any(r.kind=="fresher" and r.value["only"] for r in results)
    assert not any(r.kind=="other" for r in results)


def test_process_exit_releases_shared_ingestion_lock(store):
    import subprocess
    import sys

    path = Path(store.engine.url.database)
    script = """
import os,sys
from contextlib import closing
from pathlib import Path
from backend.app.database import IngestionBusy,ingestion_lock
try:
    with ingestion_lock(Path(sys.argv[1])):
        os._exit(0)
except IngestionBusy:
    os._exit(3)
"""
    command = [sys.executable,"-c",script,str(path)]
    with ingestion_lock(path):
        assert subprocess.run(command,timeout=10).returncode == 3
    assert subprocess.run(command,timeout=10).returncode == 0
    with ingestion_lock(path):
        pass
