# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import base64
import sys
import tempfile
import unittest
from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, override
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/rex-screenshot.py"
APP = "client:app"
DARK = "\x1b[0m\x1b[48;5;236m"
PIXEL_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/64sAAAAASUVORK5CYII="


class Cell(Protocol):
    column: int
    width: int
    text: str


class Screen(Protocol):
    rows: list[list[Cell]]
    cursor: tuple[int, int] | None


@dataclass(frozen=True)
class Grid:
    columns: int
    rows: int
    cell_width: int
    cell_height: int


class Colors(Protocol):
    background: str


class CapturingRex(Protocol):
    reply: Callable[..., object]

    def tabs(self) -> list[object]: ...
    def terminal(self, block: str) -> Iterator[str]: ...


class Screenshot(Protocol):
    GHOSTTY_COLORS: Colors
    PART_BYTES: int
    Rex: Callable[[], CapturingRex]

    def parse_screen(self, chunks: Iterable[str], height: int) -> Screen: ...
    def page(self, screen: Screen, grid: Grid, colors: Colors, font: str) -> str: ...
    def grid_tyler_sees(self, rex: FakeRex, block: str) -> Grid: ...
    def chrome_picture(self, command: list[str], picture: Path) -> bytes: ...


def load() -> Screenshot:
    spec = spec_from_file_location("rex_screenshot", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast("Screenshot", module)


def palette() -> str:
    return "".join(f"\x1b]4;{index};rgb:30/30/30\x1b\\" for index in range(256))


def size(
    columns: int, rows: int, cell: tuple[int, int], shown: str
) -> dict[str, object]:
    return {
        "columns": columns,
        "rows": rows,
        "cell_width_px": cell[0],
        "cell_height_px": cell[1],
        "owner": APP if shown != "" else None,
        "desired": [{"client_id": APP, "updated_at": shown}] if shown != "" else [],
    }


def tab(*blocks: str, owned: bool) -> dict[str, object]:
    owner = {"owner": APP} if owned else {}
    return {
        "layers": [
            {
                "blocks": [
                    {"block_id": block, "creator_name": "com.superlogical.terminal"}
                    | owner
                    for block in blocks
                ]
            }
        ]
    }


class FakeRex:
    def __init__(self, sizes: dict[str, dict[str, object]], tabs: list[object]) -> None:
        self.sizes = sizes
        self.windows = tabs
        self.changes: list[tuple[str, str, dict[str, object]]] = []

    def size(self, block: str) -> dict[str, object]:
        return self.sizes[block]

    def app_clients(self) -> set[str]:
        return {APP}

    def tabs(self) -> list[object]:
        return self.windows

    def terminal(self, block: str) -> Iterator[str]:
        yield palette() + f"{block}\r\n"

    def call(self, block: str, method: str, arguments: dict[str, object]) -> None:
        self.changes.append((block, method, arguments))


class RexScreenshotTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.screenshot = load()
        for patcher in (
            mock.patch.object(
                self.screenshot,
                "colors_of",
                return_value=self.screenshot.GHOSTTY_COLORS,
            ),
            mock.patch("sys.stderr"),
            mock.patch("time.sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_rex_session_with_no_tabs_hides_no_other_tab(self) -> None:
        shown = tab("block:1", owned=False)
        views = {
            "session:empty": {"label": "Review"},
            "session:full": {"label": "Workers", "windows": [shown]},
        }

        def reply(*arguments: str) -> object:
            if arguments[0] == "ls":
                return {"sessions": [{"session_id": name} for name in views]}
            return views[arguments[3]]

        with mock.patch.object(self.screenshot.Rex, "__init__", return_value=None):
            rex = self.screenshot.Rex()
        rex.reply = reply
        self.assertEqual(rex.tabs(), [shown])

    def drawn(self, terminal: str, rows: int, columns: int = 10) -> str:
        screen = self.screenshot.parse_screen([palette(), terminal], rows)
        grid = Grid(columns, rows, 10, 20)
        return self.screenshot.page(
            screen, grid, self.screenshot.GHOSTTY_COLORS, "Menlo"
        )

    def test_a_row_that_only_holds_a_background_color_is_painted(self) -> None:
        drawn = self.drawn(f"top\r\n{DARK}\x1b[10X\x1b[10C\x1b[0m\r\n", 3)
        painted = [part for part in drawn.split("</i>") if "top:20px" in part]
        self.assertEqual(len(painted), 10)
        self.assertIn(
            "left:90px;top:20px;width:10px;height:20px;background:#303030", drawn
        )

    def test_only_the_last_screenful_is_the_screen(self) -> None:
        screen = self.screenshot.parse_screen(
            ["old\r\nolder\r\nnew\r\nlast\x1b[2;3H"], 2
        )
        self.assertEqual(
            ["".join(cell.text for cell in row) for row in screen.rows],
            ["new", "last"],
        )
        self.assertEqual(screen.cursor, (1, 2))

    def test_scrollback_is_read_at_character_boundaries_and_keeps_complete_rows(
        self,
    ) -> None:
        first = "old 🧪\r"
        second = "\nnew \x1b[38;"
        third = "2;1;2;3m漢\x1b[0m"
        part_bytes = self.screenshot.PART_BYTES
        replies = [
            {"content": first, "id": 7, "total": part_bytes * 4},
            {"data": second, "eof": False},
            {"data": third, "eof": True},
        ]
        with (
            mock.patch.object(self.screenshot.Rex, "__init__", return_value=None),
            mock.patch.object(self.screenshot.Rex, "call", side_effect=replies) as call,
        ):
            screen = self.screenshot.parse_screen(
                self.screenshot.Rex().terminal("demo"), 1
            )
        self.assertEqual(
            ["".join(cell.text for cell in row) for row in screen.rows], ["new 漢"]
        )
        self.assertEqual(
            call.call_args_list[1:],
            [
                mock.call(
                    "demo",
                    "blob_read",
                    {"id": 7, "offset": len(first.encode()), "max_bytes": part_bytes},
                ),
                mock.call(
                    "demo",
                    "blob_read",
                    {
                        "id": 7,
                        "offset": len((first + second).encode()),
                        "max_bytes": part_bytes,
                    },
                ),
            ],
        )

    def test_characters_take_the_cells_the_terminal_gives_them(self) -> None:
        screen = self.screenshot.parse_screen(
            ["漢✅❤\N{VARIATION SELECTOR-16}❤e\N{COMBINING ACUTE ACCENT}\x1b[2Cx🇺🇸y"], 1
        )
        self.assertEqual(
            [(cell.column, cell.width) for cell in screen.rows[0]],
            [(0, 2), (2, 2), (4, 2), (6, 1), (7, 1), (10, 1), (11, 2), (13, 1)],
        )

    def test_shade_characters_are_solid_tints(self) -> None:
        drawn = self.drawn("▒\x1b[1;5H", 1)
        self.assertIn("opacity:0.5", drawn)
        self.assertNotIn("▒", drawn)

    def test_the_block_cursor_keeps_a_shade_character_a_tint(self) -> None:
        self.assertNotIn("▒", self.drawn("▒\x1b[1;1H", 1))

    def test_a_tab_the_app_has_shown_is_pictured_as_it_is(self) -> None:
        rex = FakeRex({"demo": size(90, 30, (11, 22), "2026-01-01T10:00:00Z")}, [])
        grid = self.screenshot.grid_tyler_sees(rex, "demo")
        self.assertEqual((grid.columns, grid.rows), (90, 30))
        self.assertEqual(rex.changes, [])

    def test_a_tab_no_app_has_shown_takes_the_usual_size_not_a_zoomed_one(self) -> None:
        rex = FakeRex(
            {
                "demo": size(80, 24, (8, 16), ""),
                "earlier": size(100, 35, (22, 45), "2026-01-01T09:00:00Z"),
                "later": size(107, 38, (22, 45), "2026-01-01T10:00:00Z"),
                "zoomed": size(168, 57, (14, 30), "2026-01-01T11:00:00Z"),
            },
            [
                tab("demo", owned=False),
                tab("earlier", owned=True),
                tab("later", owned=True),
                tab("zoomed", owned=True),
            ],
        )
        grid = self.screenshot.grid_tyler_sees(rex, "demo")
        self.assertEqual(
            (grid.columns, grid.rows, grid.cell_width, grid.cell_height),
            (107, 38, 22, 45),
        )
        self.assertEqual(
            [(block, method) for block, method, _ in rex.changes],
            [("demo", "set_theme"), ("demo", "resize")],
        )
        self.assertEqual(
            rex.changes[1][2],
            {"columns": 107, "rows": 38, "cell_width_px": 22, "cell_height_px": 45},
        )

    def test_a_pane_that_shares_its_tab_is_left_at_its_size(self) -> None:
        rex = FakeRex(
            {"demo": size(40, 24, (8, 16), "")},
            [tab("demo", "beside", owned=False)],
        )
        grid = self.screenshot.grid_tyler_sees(rex, "demo")
        self.assertEqual((grid.columns, grid.rows), (40, 24))
        self.assertEqual(rex.changes, [])

    def test_chrome_can_finish_the_picture_without_exiting(self) -> None:
        fake_chrome = """\
import base64
import sys
import time
from pathlib import Path

picture = Path(sys.argv[1])
written = picture.write_bytes(base64.b64decode(sys.argv[2]))
print(f"{written} bytes written to file {picture}", file=sys.stderr, flush=True)
time.sleep(30)
"""
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(self.screenshot, "CHROME_TIMEOUT", 5),
        ):
            picture = Path(folder) / "screen.png"
            content = self.screenshot.chrome_picture(
                [sys.executable, "-c", fake_chrome, str(picture), PIXEL_PNG], picture
            )
            self.assertEqual(content, base64.b64decode(PIXEL_PNG))


if __name__ == "__main__":
    unittest.main()
