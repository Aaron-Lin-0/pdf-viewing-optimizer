"""Compare the experimental Rust numeric-array digest with Python navigation."""

import argparse
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from navigation import Graph, navigation_fingerprint, reader_for
from rust_optimizer import RustArrayDigest, RustNavigationGraph
from tools.rust_probe_process import RustProbeProcess


def executable_array_digest(worker, tokens):
    payload = ' '.join(tokens).encode('ascii')
    if len(payload) > 1 << 20:
        return None
    result = worker.request(payload, 32)
    if not result:
        return None
    if len(result) != 32:
        raise ValueError('Rust executable returned an invalid navigation digest.')
    return result.hex()


def hash_file(path):
    digest = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def compare_navigation(source, reader, native_digest, repeats):
    samples = {'python': [], 'rust': []}
    expected = None
    for repeat in range(repeats):
        order = ('python', 'rust') if repeat % 2 == 0 else ('rust', 'python')
        for engine in order:
            counts = {'arrays': 0, 'values': 0}

            def rust_graph(document):
                return RustNavigationGraph(document, native_digest, counts)

            started = perf_counter()
            with reader(source) as document:
                opened = perf_counter()
                result = navigation_fingerprint(document, _graph_type=rust_graph if engine == 'rust' else Graph)
                finished = perf_counter()
            signature = sha256(repr(result).encode()).hexdigest()
            if expected is not None and signature != expected:
                raise SystemExit(f'Navigation fingerprint mismatch in {engine} pass {repeat + 1}')
            expected = signature
            samples[engine].append({'open_seconds': opened - started,
                                    'fingerprint_seconds': finished - opened, **counts})
    return {'fingerprint_sha256': expected, 'median_fingerprint_seconds': {
        engine: median(sample['fingerprint_seconds'] for sample in readings)
        for engine, readings in samples.items()}, 'samples': samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument('--library', type=Path)
    backend.add_argument('--executable', type=Path)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--classic-incremental', action='store_true',
                        help='Use the existing reviewed classic incremental reader.')
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('--repeats must be positive')
    reader = reader_for
    if args.classic_incremental:
        from tools.normalize_boox import open_classic_incremental

        reader = open_classic_incremental

    native = args.library or args.executable
    source_hash, native_hash = hash_file(args.source), hash_file(native)
    started = perf_counter()
    context = (RustProbeProcess(native, 'navigation') if args.executable
               else nullcontext(RustArrayDigest(native)))
    with context as engine:
        startup = perf_counter() - started
        digest = (lambda tokens: executable_array_digest(engine, tokens)) if args.executable else engine
        report = compare_navigation(args.source, reader, digest, args.repeats)
    if hash_file(args.source) != source_hash or hash_file(native) != native_hash:
        raise SystemExit('The PDF or Rust binary changed during the probe')
    identity = ({'executable_sha256': native_hash, 'worker_startup_seconds': startup} if args.executable
                else {'library_sha256': native_hash, 'library_load_seconds': startup})
    print(json.dumps({'source_sha256': source_hash, **identity, **report}, indent=2))


if __name__ == '__main__':
    main()
