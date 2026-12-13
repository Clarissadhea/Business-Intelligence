"""Retry dengan exponential backoff. Fungsi sleep dapat disuntikkan agar mudah diuji."""
import time


def call_with_retry(fn, *, attempts=3, base_delay=2.0, retry_on=(Exception,), sleep=time.sleep,
                    on_retry=None):
    """Jalankan fn(); ulangi bila melempar salah satu retry_on. Return (hasil, jumlah_percobaan)."""
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return fn(), attempt
        except retry_on as exc:          # PipelineHalt tidak termasuk retry_on -> langsung naik
            last = exc
            if attempt == attempts:
                break
            delay = base_delay * (2 ** (attempt - 1))
            if on_retry:
                on_retry(attempt, exc, delay)
            sleep(delay)
    raise last
