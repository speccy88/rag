"""Native Windows CPU vector-engine comparison, with failure-isolated child runs."""

import argparse
import concurrent.futures
import ctypes
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tarfile
import time
import urllib.request
import winreg
import zipfile
from pathlib import Path

os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'
import numpy as np

CONFIG = Path(__file__).with_name('artifacts.json')
DIMENSIONS, TOP, BUCKET = 384, 10, 2
ENGINES = ('numpy', 'sqlite-vec', 'sqlite-vec-int8', 'sqlite-vector', 'sqlite-vector-int8', 'vectorlite')


def touch_artifacts(provisioned, archive_dir):
    provisioned.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    records = json.loads(CONFIG.read_text(encoding='utf-8'))
    for name, item in records.items():
        filename = item['url'].split('/')[-1]
        archive = archive_dir / filename
        library = provisioned / Path(item['member']).name
        if library.exists() and sha(library) == item['dllSha256']:
            continue
        if not archive.exists() or sha(archive) != item['archiveSha256']:
            temporary = archive.with_suffix(archive.suffix + '.part')
            with urllib.request.urlopen(item['url'], timeout=45) as downloader, temporary.open('wb') as output:
                shutil.copyfileobj(downloader, output)
            if sha(temporary) != item['archiveSha256']:
                raise RuntimeError(f'{name} archive hash mismatch')
            temporary.replace(archive)
        if filename.endswith('.tar.gz'):
            with tarfile.open(archive) as tar:
                payload = tar.extractfile(item['member']).read()
        else:
            with zipfile.ZipFile(archive) as zipped:
                payload = zipped.read(item['member'])
        if hashlib.sha256(payload).hexdigest() != item['dllSha256']:
            raise RuntimeError(f'{name} library hash mismatch')
        library.write_bytes(payload)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_host(output):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
        processor, _ = winreg.QueryValueEx(key, 'ProcessorNameString')
    active_scheme = subprocess.run(['powercfg', '/getactivescheme'], text=True, capture_output=True, timeout=10)
    data = {'processor': processor.strip(), 'logical_processors': os.cpu_count(), 'windows': platform.version(),
            'architecture': platform.machine(), 'sqlite': sqlite3.sqlite_version, 'numpy': np.__version__,
            'openblas_threads': os.environ['OPENBLAS_NUM_THREADS'], 'power_plan': active_scheme.stdout.strip()}
    (output / 'host.json').write_text(json.dumps(data, indent=2), encoding='utf-8')


def sqlite_open(filename, library=None):
    db = sqlite3.connect(filename, timeout=5)
    if library is not None:
        db.enable_load_extension(True)
        db.load_extension(str(library.resolve()))
        db.enable_load_extension(False)
    db.execute('PRAGMA cache_size=-30000')
    return db


def vectors(size, queries):
    generator = np.random.Generator(np.random.PCG64(334193))
    samples = generator.standard_normal((size, DIMENSIONS), dtype=np.float32)
    samples /= np.linalg.norm(samples, axis=1)[:, None]
    generator = np.random.Generator(np.random.PCG64(21991))
    prompts = generator.standard_normal((queries, DIMENSIONS), dtype=np.float32)
    prompts /= np.linalg.norm(prompts, axis=1)[:, None]
    return samples, prompts


def reference(candidate_vectors, candidate_ids, query):
    distances = candidate_vectors @ query
    ids = np.argpartition(distances, -TOP)[-TOP:]
    ids = sorted(ids, key=lambda index: (-distances[index], candidate_ids[index]))
    return [(int(candidate_ids[index]), float(1 - distances[index])) for index in ids]


def int8(vector):
    return np.clip(np.rint(vector * 256), -127, 127).astype(np.int8).tobytes()


def memory():
    class Counters(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_uint32), ('PageFaultCount', ctypes.c_uint32)]
        _fields_ += [(key, ctypes.c_size_t) for key in ('PeakWorkingSetSize', 'WorkingSetSize',
                     'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                     'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage', 'PrivateUsage')]

    values = Counters()
    values.cb = ctypes.sizeof(values)
    ctypes.windll.kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(values), values.cb):
        raise ctypes.WinError()
    return {key: getattr(values, key) for key in ('PeakWorkingSetSize', 'WorkingSetSize', 'PrivateUsage', 'PeakPagefileUsage')}


class Index:
    def __init__(self, engine, path, libraries, size):
        self.engine, self.path, self.size = engine, path, size
        self.filename = path / 'benchmark.sqlite'
        self.sidecar = path / 'hnsw.bin'
        self.quantized = engine.endswith('-int8')
        self.family = engine.removesuffix('-int8')
        if self.family != 'numpy':
            self.library = libraries / {'sqlite-vec': 'vec0.dll', 'sqlite-vector': 'vector.dll', 'vectorlite': 'vectorlite.dll'}[self.family]
        else:
            self.library = None
        self.db = None
        self.update_workaround = None

    def open(self, create=False):
        self.db = sqlite_open(self.filename, self.library)
        if create:
            if self.family == 'sqlite-vec':
                dtype = 'int8' if self.quantized else 'float'
                self.db.execute(f'CREATE VIRTUAL TABLE vectors USING vec0(embedding {dtype}[{DIMENSIONS}] distance_metric=cosine, bucket INTEGER PARTITION KEY)')
            elif self.family == 'sqlite-vector':
                for table in ('vectors', 'allowed'):
                    self.db.execute(f'CREATE TABLE {table}(id INTEGER PRIMARY KEY,embedding BLOB NOT NULL)')
            elif self.family == 'vectorlite':
                location = self.sidecar.as_posix().replace("'", "''")
                self.db.execute(f"""CREATE VIRTUAL TABLE vectors USING vectorlite(
                    embedding float32[{DIMENSIONS}] cosine,
                    hnsw(max_elements={self.size + 10},ef_construction=120,M=16,random_seed=42), '{location}')""")
                self.db.execute('CREATE TABLE membership(id INTEGER PRIMARY KEY,bucket INTEGER NOT NULL)')
                self.db.execute('CREATE INDEX bucket_lookup ON membership(bucket,id)')
        if self.family == 'sqlite-vector':
            self.initialize_scans()
        return self

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def identity(self):
        return self.db.execute({'sqlite-vec': 'SELECT vec_version()',
            'sqlite-vector': "SELECT vector_version() || ' ' || vector_backend()",
            'vectorlite': 'SELECT vectorlite_info()'}[self.family]).fetchone()[0]

    def initialize_scans(self):
        for table in ('vectors', 'allowed'):
            self.db.execute("SELECT vector_init(?, 'embedding', ?)", (table, f'dimension={DIMENSIONS},type=FLOAT32,distance=cosine,normalized=1')).fetchone()

    def bulk(self, samples):
        if self.family == 'sqlite-vec':
            func = 'vec_int8' if self.quantized else 'vec_f32'
            self.db.executemany(f'INSERT INTO vectors(rowid,embedding,bucket) VALUES(?,{func}(?),?)',
                ((index, int8(vector) if self.quantized else vector.tobytes(), index % 5) for index, vector in enumerate(samples)))
        else:
            self.db.executemany('INSERT INTO vectors(rowid,embedding) VALUES(?,?)', ((index, vector.tobytes()) for index, vector in enumerate(samples)))
            if self.family == 'sqlite-vector':
                self.db.execute('INSERT INTO allowed SELECT * FROM vectors WHERE id % 5=?', (BUCKET,))
            else:
                self.db.executemany('INSERT INTO membership VALUES(?,?)', ((index, index % 5) for index in range(len(samples))))
        self.db.commit()
        self.quantize()

    def quantize(self):
        if self.family == 'sqlite-vector' and self.quantized:
            for table in ('vectors', 'allowed'):
                self.db.execute("SELECT vector_quantize(?, 'embedding', 'qtype=INT8')", (table,)).fetchone()
            self.db.commit()

    def query(self, q, filtered):
        if self.family == 'sqlite-vec':
            func = 'vec_int8' if self.quantized else 'vec_f32'
            filter_sql = ' AND bucket=2' if filtered else ''
            sql = f'SELECT rowid,distance FROM vectors WHERE embedding MATCH {func}(?) AND k=?{filter_sql} ORDER BY distance'
            return self.db.execute(sql, (int8(q) if self.quantized else q.tobytes(), TOP)).fetchall()
        if self.family == 'sqlite-vector':
            func = 'vector_quantize_scan' if self.quantized else 'vector_full_scan'
            table = 'allowed' if filtered else 'vectors'
            return self.db.execute(f"SELECT rowid,distance FROM {func}(?, 'embedding', ?, ?)", (table, q.tobytes(), TOP)).fetchall()
        filter_sql = ' AND rowid IN (SELECT id FROM membership WHERE bucket=2)' if filtered else ''
        return self.db.execute(f'SELECT rowid,distance FROM vectors WHERE knn_search(embedding, knn_param(?, ?, 100)){filter_sql}',
            (q.tobytes(), TOP)).fetchall()

    def mutate(self, q):
        tested_row = BUCKET
        original = q.tobytes()
        if self.family == 'sqlite-vec':
            func = 'vec_int8' if self.quantized else 'vec_f32'
            try:
                self.db.execute(f'UPDATE vectors SET embedding={func}(?) WHERE rowid=?', (int8(q) if self.quantized else original, tested_row))
            except sqlite3.OperationalError as exc:
                if not self.quantized:
                    raise
                self.update_workaround = str(exc)
                self.db.rollback()
                self.db.execute('DELETE FROM vectors WHERE rowid=?', (tested_row,))
                self.db.execute('INSERT INTO vectors(rowid,embedding,bucket) VALUES(?,vec_int8(?),?)', (tested_row, int8(q), BUCKET))
        else:
            self.db.execute('UPDATE vectors SET embedding=? WHERE rowid=?', (original, tested_row))
            if self.family == 'sqlite-vector':
                self.db.execute('UPDATE allowed SET embedding=? WHERE rowid=?', (original, tested_row))
        self.db.commit()
        return tested_row

    def remove(self, row):
        self.db.execute('DELETE FROM vectors WHERE rowid=?', (row,))
        if self.family == 'sqlite-vector':
            self.db.execute('DELETE FROM allowed WHERE rowid=?', (row,))
        if self.family == 'vectorlite':
            self.db.execute('DELETE FROM membership WHERE id=?', (row,))
        self.db.commit()


def timed(function):
    start = time.perf_counter_ns()
    result = function()
    return result, (time.perf_counter_ns() - start) / 1e6


def run_case(args):
    if platform.system() != 'Windows' or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise RuntimeError('Windows x64 run required')
    args.out.mkdir(parents=True, exist_ok=True)
    samples, prompts = vectors(args.size, args.queries)
    ids = np.arange(len(samples))
    allowed = ids[ids % 5 == BUCKET]
    approved_vectors = samples[allowed]
    refs = {}
    for filtered, pair in ((False, (samples, ids)), (True, (approved_vectors, allowed))):
        refs[filtered] = [reference(*pair, q) for q in prompts]
    details = {'engine': args.engine, 'n': args.size, 'dimensions': DIMENSIONS,
               'dataset': 'seeded synthetic FP32 normalized Gaussian', 'k': TOP,
               'windows': platform.version(), 'sqlite': sqlite3.sqlite_version, 'numpy': np.__version__,
               'memory_before': memory()}
    idx = Index(args.engine, args.out, args.libraries, args.size)
    if args.engine == 'numpy':
        def query(q, filtered):
            return reference(approved_vectors, allowed, q) if filtered else reference(samples, ids, q)
    else:
        _, details['load_ms'] = timed(lambda: idx.open(create=True))
        details['native_version'] = idx.identity()
        _, details['build_ms'] = timed(lambda: idx.bulk(samples))
        query = idx.query
    scores = []
    for filtered in (False, True):
        query(prompts[0], filtered)
        for rep in range(2):
            for query_id, prompt in enumerate(prompts):
                actual, latency = timed(lambda: query(prompt, filtered))
                before = {row for row, _ in refs[filtered][query_id]}
                after = {row for row, _ in actual}
                if filtered and any(row % 5 != BUCKET for row in after):
                    raise RuntimeError('native engine returned a row outside the authorized prefilter')
                scores.append({'query': query_id, 'filtered': filtered, 'repeat': rep, 'ms': latency,
                   'matched': len(before & after), 'expected': len(before), 'ids': [row for row, _ in actual]})
    with (args.out / 'queries.jsonl').open('w', encoding='utf-8') as output:
        for row in scores:
            output.write(json.dumps(row) + '\n')
    for label, filtered in (('all', False), ('filtered', True)):
        subset = [row for row in scores if row['filtered'] == filtered]
        times = sorted(row['ms'] for row in subset)
        details[label] = {'samples': len(times), 'p50_ms': statistics.median(times), 'p95_ms': float(np.quantile(times, .95)),
                          'matched': sum(row['matched'] for row in subset), 'expected': sum(row['expected'] for row in subset)}
    details['memory_after_queries'] = memory()
    if args.engine != 'numpy':
        idx.close()
        details['bytes'] = sum(file.stat().st_size for file in (idx.filename, idx.sidecar) if file.exists())
        _, details['reopen_ms'] = timed(idx.open)
        details['reopened_ids'] = [row for row, _ in idx.query(prompts[0], True)]
        details['sidecar_bytes'] = idx.sidecar.stat().st_size if idx.sidecar.exists() else 0
        idx.close()

        def read_any(_):
            reader = Index(args.engine, args.out, args.libraries, args.size).open()
            try:
                return [row for row, _ in reader.query(prompts[0], False)]
            finally:
                reader.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as readers:
            concurrent_reads, details['concurrent_2_readers_ms'] = timed(lambda: list(readers.map(read_any, range(2))))
        details['concurrent_readers_agree'] = concurrent_reads[0] == concurrent_reads[1]
        idx.open()
        row, details['update_ms'] = timed(lambda: idx.mutate(prompts[0]))
        if idx.update_workaround:
            details['update_reinsert_reason'] = idx.update_workaround
        details['update_visible_without_rebuild'] = row in {value for value, _ in idx.query(prompts[0], True)}
        _, details['delete_ms'] = timed(lambda: idx.remove(row))
        details['delete_visible_without_rebuild'] = row not in {value for value, _ in idx.query(prompts[0], True)}
        idx.close()
    details['memory_final'] = memory()
    details['status'] = 'measured'
    (args.out / 'summary.json').write_text(json.dumps(details, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--libraries', type=Path, default=Path('.work/vector-native'))
    parser.add_argument('--archives', type=Path, default=Path('.work/vector-downloads'))
    parser.add_argument('--sizes', type=int, nargs='+', default=[10000, 50000, 100000])
    parser.add_argument('--queries', type=int, default=30)
    parser.add_argument('--engines', choices=ENGINES, nargs='+', default=ENGINES)
    parser.add_argument('--engine', choices=ENGINES)
    parser.add_argument('--size', type=int)
    args = parser.parse_args()
    if args.engine:
        run_case(args)
        return
    touch_artifacts(args.libraries, args.archives)
    args.out.mkdir(parents=True, exist_ok=True)
    write_host(args.out)
    with (args.out / 'summary.jsonl').open('w', encoding='utf-8') as all_results:
        for size in args.sizes:
            for engine in args.engines:
                destination = args.out / f'{engine}-{size}'
                destination.mkdir(parents=True, exist_ok=True)
                command = [sys.executable, str(Path(__file__).resolve()), '--out', str(destination.resolve()),
                    '--libraries', str(args.libraries.resolve()), '--engine', engine, '--size', str(size), '--queries', str(args.queries)]
                try:
                    with (destination / 'native.log').open('w', encoding='utf-8') as log:
                        child = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=480)
                    result_path = destination / 'summary.json'
                    record = json.loads(result_path.read_text(encoding='utf-8')) if child.returncode == 0 and result_path.exists() else {
                        'engine': engine, 'n': size, 'status': 'failed', 'exit': child.returncode, 'log': str(destination / 'native.log')}
                except subprocess.TimeoutExpired:
                    record = {'engine': engine, 'n': size, 'status': 'resource-limited', 'time_bound_s': 480}
                record['command'] = command
                all_results.write(json.dumps(record) + '\n')
                all_results.flush()
                print(f"{engine} {size}: {record['status']}", flush=True)


if __name__ == '__main__':
    main()
