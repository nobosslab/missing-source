"""Recompute the allocation from the recorded benchmark or from measure.py output."""
import argparse
import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def summarize(raw, result):
    if result['cases'] != hashlib.sha256(raw).hexdigest():
        raise ValueError('Different case manifest')
    expected = [(b['digest'], b['exact']) for b in json.loads(raw)['builds']]
    if len(set(d for d, _ in expected)) != len(expected) or not result['batches']:
        raise ValueError('Missing batch or duplicate file')
    matches = attempts = 0
    seconds = cpu = 0
    rate = 30.51 / (31 * 86400)
    reference = None
    for b in result['batches']:
        rows = b['rows']
        if ([(r['digest'], r['exact']) for r in rows] != expected or len(rows) != b['attempts'] or
                sum(r['exact'] for r in rows) != b['matches'] or not b['matches']):
            raise ValueError('Missing, changed or unexpected result')
        counts = [(r['compared'], r['matched'], r['excluded']) for r in rows]
        if reference is not None and counts != reference:
            raise ValueError('Comparison counts changed')
        reference = counts
        for r in rows:
            if (not 0 <= r['matched'] <= r['compared'] or r['compared'] <= 0 or r['excluded'] < 0 or
                    (r['matched'] == r['compared']) != r['exact']):
                raise ValueError('Inconsistent comparison')
        for field in ('cpu', 'wall'):
            if not all(math.isfinite(r[field]) and r[field] > 0 for r in [*rows, b]):
                raise ValueError('Invalid timing')
            if sum(r[field] for r in rows) > b[field] + len(rows) * 1e-6:
                raise ValueError('Batch shorter than the checks it includes')
        if (not math.isclose(rate, b['usdPerHostSecond']) or
                not math.isclose(rate * b['wall'] / b['matches'], b['allocationPerMatchUSD'], abs_tol=1e-10)):
            raise ValueError('Inconsistent allocation')
        attempts += len(rows)
        matches += b['matches']
        seconds += b['wall']
        cpu += b['cpu']
    print(f"{attempts} checks, {matches} matches, {attempts - matches} misses")
    print(f"{seconds:.6f} seconds elapsed, {cpu:.6f} CPU seconds")
    print(f"Per match including misses: {seconds / matches:.3f} seconds, {seconds * rate / matches:.8f} USD host allocation")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', nargs='?', default=HERE / 'result.json', type=Path)
    args = parser.parse_args()
    summarize((HERE / 'cases.json').read_bytes(), json.loads(args.file.read_text()))
