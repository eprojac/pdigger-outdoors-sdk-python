"""The notebook's own code, without a notebook, a plotting library or a unit: what it keeps apart, and its titles."""

from __future__ import annotations

import ast
import json
import math
import random
from typing import Any

import pytest

from pdigger_outdoors_sdk.testing import FakeUnit
from pdigger_outdoors_sdk.text import count, day_time
from tests.support import ROOT, yard_of

CELLS = json.loads((ROOT / "notebooks" / "pDigger_Outdoors_Yard_Reports.ipynb").read_text("utf-8"))["cells"]
GEOMETRY = {"OVERLAP", "area", "edges", "overlap_share", "shadows", "cross_depth", "apart", "kept_apart"}


def geometry() -> dict[str, Any]:
    """What cell 4 defines to keep vehicles apart (it needs only `math`); the rest of the cell draws."""
    tree = ast.parse("".join(CELLS[4]["source"]))
    wanted: list[ast.stmt] = [
        node
        for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name in GEOMETRY)
        or (
            isinstance(node, ast.Assign)
            and GEOMETRY & {n.id for n in ast.walk(node.targets[0]) if isinstance(n, ast.Name)}
        )
    ]
    names: dict[str, Any] = {"math": math}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), "notebook cell 4", "exec"), names)
    return names


def box(x: float, y: float = 0.0, length: float = 4.0, width: float = 2.0, degrees: float = 0.0) -> list[Any]:
    """A vehicle's shape: a rectangle centred at (x, y), its length along the heading."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    corners = ((-length / 2, -width / 2), (length / 2, -width / 2), (length / 2, width / 2), (-length / 2, width / 2))
    return [(x + u * c - v * s, y + u * s + v * c) for u, v in corners]


@pytest.mark.parametrize(
    ("rows", "given"),
    [
        ({"a": (0, 2, [3]), "b": (3, 2, [1]), "d": (6.2, 2, [2])}, {"b": None}),
        ({"a": (0, 2, [1]), "b": (3, 2, [3]), "d": (6.2, 2, [2])}, {"a": (-0.265, 0), "d": (0.065, 0)}),
        ({"a": (0, 2, []), "b": (2.9, 2, [])}, {"b": (0.365, 0)}),
        ({"a": (0, 1, []), "b": (0.5, 2, [])}, {"a": None}),
        ({"a": (0, 2, [3]), "b": (3, 1, [1]), "d": (6.2, 2, [2])}, {"b": None}),
        ({"a": (0, 2, [3]), "b": (3.6, 2, [2]), "c": (7.2, 2, [1])}, {}),
    ],
    ids=["sandwich", "sandwich, middle surest", "two cars", "held one on a seen one", "middle held", "chain"],
)
def test_vehicles_kept_apart(rows: dict[str, tuple[float, int, list[int]]], given: dict[str, Any]) -> None:
    """The cases every SDK draws alike (4 m x 2 m along x, centred at (x, 0)); moves to the millimetre."""
    out = geometry()["kept_apart"]([(key, box(x), seen, rank) for key, (x, seen, rank) in rows.items()])
    assert out.keys() == given.keys()
    for key, moved in given.items():
        assert out[key] == moved if moved is None else math.dist(out[key], moved) < 0.001


def test_no_two_vehicles_are_drawn_on_one_spot() -> None:
    """Whatever the scene, of what is drawn (moved, without what is left out) no two are on one spot."""
    g, rng = geometry(), random.Random(7)
    for _ in range(600):
        rows = []
        for i in range(rng.randint(2, 6)):
            x, y = rng.uniform(0, 14), rng.uniform(-1.5, 1.5)
            length, width = rng.choice([(4.0, 2.0), (4.5, 1.8), (9.0, 2.5)])
            shape = box(x, y, length, width, rng.choice([0, 0, 0, 15, 90]))
            rows.append((f"k{i}", shape, rng.choice([2, 2, 2, 1, 0]), [rng.randint(0, 3)]))
        out = g["kept_apart"](rows)
        drawn = [
            [(x + out[key][0], y + out[key][1]) for x, y in shape] if out.get(key) else shape
            for key, shape, _, _ in rows
            if key not in out or out[key] is not None
        ]
        for i, p in enumerate(drawn):
            for q in drawn[i + 1 :]:
                assert g["overlap_share"](p, q) <= 0.25, rows
                assert g["cross_depth"](p, q) <= 0.75, rows


class Drawn:
    """Stands in for what draws, and notes the texts it is given."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.texts += [a for a in args if isinstance(a, str)]
        return self

    def __iter__(self) -> Any:
        return iter((self, self))

    def __add__(self, other: Any) -> Any:
        return self


def test_a_place_without_data_yet_is_drawn() -> None:
    """A unit that has seen nothing yet has no time for `now`: the titles say so."""
    drawn = Drawn()
    stand_ins = ["cameras_of", "place_points", "can_draw", "plt", "Labels", "draw_place", "reach_of", "draw_now"]
    stand_ins += ["fit", "bounds", "legend", "place", "middle_of", "scene", "ways", "kinds", "report", "INK"]
    names: dict[str, Any] = dict.fromkeys(stand_ins, drawn)
    names |= {"yard": yard_of(FakeUnit()), "UNTIL": "", "PLACE": "weighbridge", "FIGURES": {}}
    names |= {"count": count, "day_time": day_time, "print": lambda *args: None}
    for cell in (6, 12):
        exec(compile("".join(CELLS[cell]["source"]), f"notebook cell {cell}", "exec"), names)
    assert names["now"].time is None
    assert [t for t in drawn.texts if "no data yet" in t] == [
        f"{drawn}, no data yet: 0 vehicles, 0 people",
        f"{drawn} in 3-D, no data yet",
    ]
