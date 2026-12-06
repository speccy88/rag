"""Probe extension durability with disposable databases and interrupted writers."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from measure import Index, touch_artifacts, vectors


def answer(index, row):
    return index.db.execute('SELECT rowid FROM vectors WHERE rowid=?', (row,)).fetchall()


def child(operation, path, libraries):
    index = Index('vectorlite', path, libraries, 16).open()
    if operation == 'crash-write':
        samples, _ = vectors(4, 1)
        index.db.execute('INSERT INTO vectors(rowid,embedding) VALUES(16,?)', (samples[-1].tobytes(),))
        index.db.execute('INSERT INTO membership VALUES(16,1)')
        index.db.commit()
        os._exit(17)
    try:
        result = {'row_0': answer(index, 0), 'row_16': answer(index, 16),
                  'sqlite_metadata_16': index.db.execute('SELECT count(*) FROM membership WHERE id=16').fetchone()[0]}
        print(json.dumps(result), flush=True)
    except sqlite3.Error as exc:
        print(json.dumps({'sqlite_error': str(exc)}), flush=True)
    finally:
        index.close()


def parent(args):
    args.out.mkdir(parents=True, exist_ok=True)
    touch_artifacts(args.libraries, args.archives)
    samples, _ = vectors(4, 1)
    measure = {}
    for name in ('sqlite-vec', 'sqlite-vector', 'vectorlite'):
        path = args.out / name
        path.mkdir(exist_ok=False)
        engine = Index(name, path, args.libraries, 16).open(create=True)
        engine.bulk(samples)
        engine.db.execute('BEGIN')
        engine.db.execute('DELETE FROM vectors WHERE rowid=0')
        during = answer(engine, 0)
        engine.db.rollback()
        measure[name] = {'found_during_delete': bool(during), 'restored_by_rollback': bool(answer(engine, 0))}
        if name == 'vectorlite' and not measure[name]['restored_by_rollback']:
            engine.db.execute('INSERT INTO vectors(rowid,embedding) VALUES(0,?)', (samples[0].tobytes(),))
            engine.db.commit()
        engine.close()

    path = args.out / 'vectorlite'

    def run(operation):
        command = [sys.executable, str(Path(__file__).resolve()), '--out', str(path.resolve()),
                   '--libraries', str(args.libraries.resolve()), '--op', operation]
        execution = subprocess.run(command, capture_output=True, text=True, timeout=15)
        return {'exit': execution.returncode, 'stdout': execution.stdout.strip(), 'stderr': execution.stderr.strip()}

    measure['vectorlite_reopen'] = run('read')
    measure['vectorlite_hard_exit'] = run('crash-write')
    measure['vectorlite_reopen_after_crash'] = run('read')
    artifact = path / 'hnsw.bin'
    saved = path / 'hnsw.good.bin'
    shutil.copyfile(artifact, saved)
    artifact.unlink()
    measure['vectorlite_missing_sidecar'] = run('read')
    artifact.write_bytes(b'damaged index')
    measure['vectorlite_corrupt_sidecar'] = run('read')
    shutil.copyfile(saved, artifact)
    measure['vectorlite_recover_last_saved_sidecar'] = run('read')
    (args.out / 'recovery.json').write_text(json.dumps(measure, indent=2), encoding='utf-8')
    print(json.dumps(measure, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--libraries', type=Path, default=Path('.work/vector-native'))
    parser.add_argument('--archives', type=Path, default=Path('.work/vector-downloads'))
    parser.add_argument('--op', choices=('read', 'crash-write'))
    args = parser.parse_args()
    if args.op is not None:
        child(args.op, args.out, args.libraries)
    else:
        parent(args)
