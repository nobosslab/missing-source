"""Measure one whole batch, including failures. In a checkout, see the instructions in docs/CHECKS.md."""
import argparse
import hashlib
import json
import resource
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / 'cases.json').read_text())


def cpu():
    usage = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(u.ru_utime + u.ru_stime for u in usage)


def measure(folder):
    assert len(CASES['builds']) == len({b['digest'] for b in CASES['builds']}) == 18
    start, first = time.perf_counter(), cpu()
    rows = []
    for case in CASES['builds']:
        before, begin = cpu(), time.perf_counter()
        # Cold Node process, checked local source, compiler and saved runtime. Do not retry failed checks.
        raw = subprocess.check_output(['node', str(HERE / 'check-once.mjs'), str(folder), case['digest']],
                                      timeout=120, text=True)
        end, after = time.perf_counter(), cpu()
        row = json.loads(raw)
        assert row['digest'] == case['digest'] and row['exact'] is case['exact']
        rows.append(dict(row, cpu=round(after - before, 6), wall=round(end - begin, 6)))
    elapsed, used = time.perf_counter() - start, cpu() - first
    successes = sum(r['exact'] for r in rows)
    # Charge the entire shared host to the batch while running, even though this check uses one lane.
    rate = 30.51 / (31 * 86400)
    return dict(attempts=len(rows), matches=successes, wall=round(elapsed, 6), cpu=round(used, 6),
                usdPerHostSecond=rate, allocationPerMatchUSD=elapsed * rate / successes, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='local input directory')
    parser.add_argument('--repeat', type=int, default=1, choices=range(1, 6))
    args = parser.parse_args()
    print(json.dumps(dict(node=subprocess.check_output(['node', '-v'], text=True).strip(),
                          cases=hashlib.sha256((HERE / 'cases.json').read_bytes()).hexdigest(),
                          batches=[measure(args.folder) for _ in range(args.repeat)]), indent=2))


if __name__ == '__main__':
    main()
