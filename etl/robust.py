"""Regresi garis robust (Huber, IRLS) dengan numpy saja: tanpa scikit-learn agar quality gate ringan.

Dipakai bersama oleh quality gate (aturan residual G2-06b), transform (kolom residual), dan ml.anomaly,
sehingga ketiganya menandai baris yang SAMA.
"""
import numpy as np

HUBER_K = 1.345
MIN_ROWS = 30          # di bawah ini model tidak dipercaya -> tidak ada penandaan


def _eps(y):
    """Ambang 'nol' relatif terhadap skala data (galat floating point pada fit sempurna bukan sebaran nyata)."""
    return 1e-9 * max(1.0, float(np.max(np.abs(y))) if len(y) else 1.0)


def huber_line(x, y, iters=30, tol=1e-8):
    """Return (intercept, slope) dari regresi Huber y ~ a + b x (bobot iteratif; skala = MAD residual)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    A = np.column_stack([np.ones_like(x), x])
    beta = np.linalg.lstsq(A, y, rcond=None)[0]
    for _ in range(iters):
        r = y - A @ beta
        s = 1.4826 * np.median(np.abs(r - np.median(r)))
        if s <= _eps(y):
            break
        u = np.abs(r) / (HUBER_K * s)
        w = np.where(u <= 1, 1.0, 1.0 / u)
        sw = np.sqrt(w)
        new = np.linalg.lstsq(A * sw[:, None], y * sw, rcond=None)[0]
        if np.max(np.abs(new - beta)) < tol:
            beta = new
            break
        beta = new
    return float(beta[0]), float(beta[1])


def residual_z(x, y):
    """Skor z-robust residual (median dan MAD). Return array z; nol bila data terlalu sedikit atau MAD = 0."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if len(x) < MIN_ROWS:
        return np.zeros(len(x))
    a, b = huber_line(x, y)
    r = y - (a + b * x)
    mad = np.median(np.abs(r - np.median(r)))
    if mad <= _eps(y):
        return np.zeros(len(x))
    return (r - np.median(r)) / (1.4826 * mad)
