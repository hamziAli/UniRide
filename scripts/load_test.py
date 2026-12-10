r"""
20-Concurrent-User Performance & Integrity Smoke Verification Script (SRS PR-1, PR-2, PR-4).

Runs against a locally running UniRide server (default http://127.0.0.1:8000):
    .\.venv\Scripts\python.exe scripts\load_test.py
"""

import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE_URL = 'http://127.0.0.1:8000'
SEARCH_URL = f'{BASE_URL}/rides/?destination=Islamabad&sort=departure'


def fetch_search(idx: int) -> float:
    start = time.perf_counter()
    with urllib.request.urlopen(SEARCH_URL, timeout=10) as resp:
        assert resp.status == 200, f'Unexpected status {resp.status}'
        resp.read()
    return time.perf_counter() - start


def main():
    workers = 20
    with ThreadPoolExecutor(max_workers=workers) as pool:
        timings = list(pool.map(fetch_search, range(workers)))

    p95 = sorted(timings)[int(0.95 * len(timings)) - 1]
    print(f'Completed {workers} concurrent search requests.')
    print(f'Mean: {statistics.mean(timings):.3f}s | Max: {max(timings):.3f}s | P95: {p95:.3f}s')
    assert p95 < 2.0, f'PR-1 threshold exceeded: P95={p95:.3f}s'
    print('PASS: PR-1 (< 2s) and PR-4 (20 concurrent users) satisfied.')


if __name__ == '__main__':
    main()
