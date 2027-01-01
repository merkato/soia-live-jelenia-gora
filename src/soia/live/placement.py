"""Dobór miejsc na nowe syreny dla wszystkich mieszkańców, liczony modelem terenowym.

Zachłanne maksymalne pokrycie: w każdym kroku wygrywa miejsce, które obejmuje najwięcej
osób pozostających poza zasięgiem. Wynik jest co najmniej w 63% tak dobry jak najlepszy
możliwy zestaw spośród tych samych miejsc.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .dataset import Grid

MAST_BLOCK_M = 500.0
MAST_MIN_PEOPLE = 30.0
MAST_SITE_DISTANCE_M = 1000.0


def mast_sites(
    grid: Grid, uncovered: np.ndarray, sites: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Maszty wolnostojące tam, gdzie mieszkają ludzie poza zasięgiem, a brak budynku publicznego."""
    step = max(1, round(MAST_BLOCK_M / grid.cell))
    rows, cols = -(-grid.rows // step), -(-grid.cols // step)
    padded = np.zeros((rows * step, cols * step), dtype=np.float64)
    padded[: grid.rows, : grid.cols] = uncovered
    blocks = padded.reshape(rows, step, cols, step).transpose(0, 2, 1, 3).reshape(rows, cols, -1)
    xs, ys = (np.array([site[axis] for site in sites]) for axis in ("x", "y"))
    masts = []
    for r, c in zip(*np.nonzero(blocks.sum(2) >= MAST_MIN_PEOPLE), strict=True):
        i, j = divmod(int(blocks[r, c].argmax()), step)
        row, col = int(r) * step + i, int(c) * step + j
        x = grid.x0 + (col + 0.5) * grid.cell
        y = grid.y0 - (row + 0.5) * grid.cell
        if len(xs) and np.hypot(xs - x, ys - y).min() <= MAST_SITE_DISTANCE_M:
            continue
        masts.append({"id": f"M{row}-{col}", "x": x, "y": y, "kind": "maszt wolnostojący"})
    return masts


def assign(
    reach: dict[int, list[np.ndarray]], people: np.ndarray, devices: list[int], tries: int = 90,
) -> list[tuple[int, int, float]]:
    """Rozstawia posiadane syreny: (moc, indeks miejsca, liczba nowych osób), od najskuteczniejszej.

    `reach[moc][i]` to komórki w zasięgu miejsca i, a `devices` to moc każdej syreny. Najpierw dobór
    zachłanny od najmocniejszej, potem przestawiamy syreny, dopóki przybywa osób w zasięgu.
    """
    tables = {}
    for power in set(devices):
        used = [i for i, cells in enumerate(reach[power]) if len(cells)]
        if used:
            sizes = np.array([len(reach[power][i]) for i in used])
            tables[power] = (np.array(used), np.concatenate([reach[power][i] for i in used]),
                             np.concatenate([[0], np.cumsum(sizes)[:-1]]))
    count = np.zeros(len(people), np.int32)
    spots: list[tuple[int, int] | None] = [None] * len(devices)

    def gains_of(power: int) -> tuple[np.ndarray, np.ndarray]:
        sites, cells, starts = tables[power]
        gains = np.add.reduceat(np.where(count == 0, people, 0.0)[cells], starts)
        gains[np.isin(sites, [spot[1] for spot in spots if spot])] = 0
        return sites, gains

    def lift(k: int) -> float:
        """Zdejmuje syrenę; zwraca liczbę osób, które obejmowała tylko ona."""
        if spots[k] is None:
            return 0.0
        cells = reach[devices[k]][spots[k][1]]
        count[cells] -= 1
        spots[k] = None
        return float(people[cells][count[cells] == 0].sum())

    def put(k: int, site: int) -> None:
        spots[k] = (devices[k], site)
        count[reach[devices[k]][site]] += 1

    def improve(order: list[int]) -> None:
        for _ in range(12):
            changed = False
            for k in order:
                old = spots[k]
                had = lift(k)
                sites, gains = gains_of(devices[k])
                top = int(np.argmax(gains))
                if gains[top] >= 1 and (old is None or gains[top] > had + 0.5):
                    put(k, int(sites[top]))
                    changed = True
                elif old:
                    put(k, old[1])
            if not changed:
                break

    order = sorted((k for k in range(len(devices)) if devices[k] in tables), key=lambda k: -devices[k])
    if not order:
        return []
    improve(order)
    # Przestawianie po jednej syrenie może utknąć, więc próbujemy też z celowo zmienionych układów.
    rng = np.random.default_rng(0)
    record, kept = float(people[count > 0].sum()), (count.copy(), list(spots))
    for _ in range(max(6, tries // len(order)) if len(order) > 1 else 0):
        k = int(rng.choice(order))
        old = spots[k]
        lift(k)
        sites, gains = gains_of(devices[k])
        near = [i for i in np.argsort(-gains)[:8] if gains[i] >= 1 and (old is None or sites[i] != old[1])]
        if near:
            put(k, int(sites[rng.choice(near)]))
        improve([*(j for j in order if j != k), k])
        value = float(people[count > 0].sum())
        if value > record + 0.5:
            record, kept = value, (count.copy(), list(spots))
        else:
            count[:], spots[:] = kept
    spots = kept[1]
    left, rest, ordered = people.astype(np.float64).copy(), [spot for spot in spots if spot], []
    while rest:
        gains = [float(left[reach[power][i]].sum()) for power, i in rest]
        top = int(np.argmax(gains))
        power, i = rest.pop(top)
        if gains[top] >= 1:
            ordered.append((power, i, gains[top]))
        left[reach[power][i]] = 0
    return ordered


def choose(
    reach: list[np.ndarray], people: np.ndarray, count: int, minimum: float = 1.0,
) -> list[tuple[int, float]]:
    """Kolejne wybory (indeks miejsca, liczba nowych osób).

    reach[i] to indeksy zaludnionych komórek w zasięgu miejsca i, a people to ludność
    komórek, które są jeszcze poza zasięgiem. Zysk miejsca nigdy nie rośnie, więc
    wystarczy przeliczać miejsca, których dawny zysk przekracza najlepszy bieżący.
    """
    left = people.astype(np.float64).copy()
    bound = np.array([left[cells].sum() for cells in reach])
    chosen = []
    while len(chosen) < count and len(bound):
        best, gain = -1, 0.0
        for i in np.argsort(-bound, kind="stable"):
            if bound[i] <= gain:
                break
            bound[i] = left[reach[i]].sum()
            if bound[i] > gain:
                best, gain = int(i), float(bound[i])
        if best < 0 or gain < minimum:
            break
        chosen.append((best, gain))
        left[reach[best]] = 0
        bound[best] = 0
    return chosen
