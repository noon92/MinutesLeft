# SPDX-License-Identifier: GPL-3.0-or-later
"""A small robust regression: seconds = sum of count x seconds per unit."""

from typing import Dict, List, Mapping, NamedTuple, Sequence

ROUNDS = 25                 # of re-weighting; it settles long before
CLOSE = 5.                  # s: a miss below this counts in full
PULL = .01                  # towards the starting value, with little data


class Equation(NamedTuple):
    """These steps, this many of each, together took this long."""
    counts: Mapping[str, float]
    seconds: float
    weight: float = 1.
    near: float = CLOSE         # s: how exactly such a time is known


def _solve(a: List[List[float]], b: List[float]) -> List[float]:
    """Gaussian elimination with pivoting; `a` is never singular (PULL)."""
    n = len(b)
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(a[r][i]))
        if abs(a[p][i]) < 1e-12:
            continue
        a[i], a[p], b[i], b[p] = a[p], a[i], b[p], b[i]
        for r in range(i + 1, n):
            f = a[r][i] / a[i][i]
            if f:
                for c in range(i, n):
                    a[r][c] -= f * a[i][c]
                b[r] -= f * b[i]
    x = [0.] * n
    for i in range(n - 1, -1, -1):
        s = b[i] - sum(a[i][c] * x[c] for c in range(i + 1, n))
        x[i] = s / a[i][i] if abs(a[i][i]) >= 1e-12 else 0.
    return x


def fit(equations: Sequence[Equation],
        begin: Mapping[str, float] = {},
        signed: Sequence[str] = ()) -> Dict[str, float]:
    """Seconds per unit of every step named in the equations. One odd print
    doesn't move it: what misses by more counts for less. No step takes less
    than no time, but those named in `signed` may."""
    names = sorted({n for e in equations for n in e.counts})
    index = {n: i for i, n in enumerate(names)}
    rows = [([(index[n], c) for n, c in e.counts.items() if c],
             e.seconds, e.weight * (CLOSE / e.near) ** 2, e.near)
            for e in equations]
    start = [float(begin.get(n, 0.)) for n in names]
    size, may = len(names), {index[n] for n in signed if n in index}
    x = list(start)
    w = [1.] * len(rows)
    for _ in range(ROUNDS):
        zero = set()                    # held there, this round
        for _ in range(size + 1):
            a = [[0.] * size for _ in names]
            b = [PULL * s for s in start]
            for i in range(size):
                a[i][i] = PULL
            for (terms, y, w0, _), wi in zip(rows, w):
                k = w0 * wi
                for i, ci in terms:
                    b[i] += k * ci * y
                    for j, cj in terms:
                        a[i][j] += k * ci * cj
            for i in zero:
                a[i] = [0.] * size
                for r in range(size):
                    a[r][i] = 0.
                a[i][i], b[i] = 1., 0.
            new = _solve(a, b)
            low = [i for i in range(size) if new[i] < 0 and i not in may]
            if not low:
                break
            zero.add(min(low, key=lambda i: new[i]))
        moved = max((abs(p - q) for p, q in zip(new, x)), default=0.)
        x = new
        w = [min(1., near / max(1e-9, abs(
            y - sum(c * x[i] for i, c in terms))))
            for terms, y, _, near in rows]
        if moved < 1e-3:
            break
    return dict(zip(names, x))
