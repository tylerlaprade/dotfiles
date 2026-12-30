#!/opt/homebrew/bin/python3
"""Usage: rex-screenshot [-S host] <block> [picture.png]

Renders the terminal's visible text grid and prints the PNG path. A full tab no Rex app has shown gets
the size and colors the app normally gives a new tab. <block> accepts rex-tab's `block:...@host`.
"""

from __future__ import annotations

import html
import json
import os
import plistlib
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter, deque
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

HEADLESS = Path(__file__).resolve().parent / "bin/playwright-headless"
REX_RESOURCES = Path("/Applications/Rex.app/Contents/Resources")
THEMES = (
    REX_RESOURCES / "SuperUI_SuperDesignTokens.bundle/Contents/Resources/themes.json"
)
RENDERER_FONTS = REX_RESOURCES / "swift-ghostty_GhosttyRender.bundle/Contents/Resources"
TERMINAL = "com.superlogical.terminal"
PART_BYTES = 983040
UNSHOWN_CELL = (22, 45)
REDRAW_PAUSE_SECONDS = 0.5
REDRAW_CHECKS = 10
CHROME_TIMEOUT = 60
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_END = b"\x00\x00\x00\x00IEND\xae\x42\x60\x82"
THEME_MATCH_COLORS = 8
USAGE_ERROR = 2
FAILED = 1
WIDE = 2
TOKEN = re.compile(
    r"\x1b\](?P<osc>[^\x1b\x07]*)(?:\x1b\\|\x07)"
    r"|\x1b\[(?P<parameters>[0-?]*[ -/]*)(?P<final>[@-~])"
    r"|\x1b(?P<escape>.)"
    r"|(?P<newline>\r?\n)"
    r"|(?P<text>[^\x1b\r\n]+)"
)
PALETTE_ENTRY = re.compile(r"4;(\d+);rgb:(\w\w)/(\w\w)/(\w\w)")
UNDERLINE = 4
UNDERLINES = {
    "0": None,
    "1": "solid",
    "2": "double",
    "3": "wavy",
    "4": "dotted",
    "5": "dashed",
}
CURSOR_SHAPES = {"3": "underline", "4": "underline", "5": "bar", "6": "bar"}
ZERO_WIDTH_JOINER = "\N{ZERO WIDTH JOINER}"
EMOJI_PRESENTATION = "\N{VARIATION SELECTOR-16}"
ZERO_WIDTH_CATEGORIES = {"Mn", "Me", "Cf"}
SKIN_TONES = range(0x1F3FB, 0x1F400)
REGIONAL_INDICATORS = range(0x1F1E6, 0x1F200)
PICTOGRAPHS = range(0x1F000, 0x20000)
BMP_SYMBOLS = range(0x2300, 0x2C00)
QUADRANTS = {
    "▖": ("lower left",),
    "▗": ("lower right",),
    "▘": ("upper left",),
    "▙": ("upper left", "lower left", "lower right"),
    "▚": ("upper left", "lower right"),
    "▛": ("upper left", "upper right", "lower left"),
    "▜": ("upper left", "upper right", "lower right"),
    "▝": ("upper right",),
    "▞": ("upper right", "lower left"),
    "▟": ("upper right", "lower left", "lower right"),
}
QUADRANT_ORIGINS = {
    "upper left": (0.0, 0.0),
    "upper right": (0.5, 0.0),
    "lower left": (0.0, 0.5),
    "lower right": (0.5, 0.5),
}

type Box = tuple[float, float, float, float]
type Area = tuple[float, float, float, float, float]

# Rex draws these itself to fill the cell exactly; a font's glyphs would leave seams between rows.
BLOCK_ELEMENTS: dict[str, tuple[Area, ...]] = {
    "▀": ((0, 0, 1, 0.5, 1),),
    **{
        chr(0x2580 + eighths): ((0, 1 - eighths / 8, 1, eighths / 8, 1),)
        for eighths in range(1, 9)
    },
    **{chr(0x2590 - eighths): ((0, 0, eighths / 8, 1, 1),) for eighths in range(1, 8)},
    "▐": ((0.5, 0, 0.5, 1, 1),),
    "░": ((0, 0, 1, 1, 0.25),),
    "▒": ((0, 0, 1, 1, 0.5),),
    "▓": ((0, 0, 1, 1, 0.75),),
    "▔": ((0, 0, 1, 0.125, 1),),
    "▕": ((0.875, 0, 0.125, 1, 1),),
    **{
        character: tuple((*QUADRANT_ORIGINS[corner], 0.5, 0.5, 1) for corner in corners)
        for character, corners in QUADRANTS.items()
    },
}
parse_json: Callable[[str], object] = json.loads

type ColorLayer = Literal["foreground", "background", "underline_color"]


class StyleChange(TypedDict, total=False, closed=True):
    foreground: str | None
    background: str | None
    underline_color: str | None
    underline: str | None
    bold: bool
    faint: bool
    italic: bool
    inverse: bool
    invisible: bool
    struck: bool
    overlined: bool


STYLE_SWITCHES: dict[int, StyleChange] = {
    1: {"bold": True},
    2: {"faint": True},
    3: {"italic": True},
    5: {},
    6: {},
    7: {"inverse": True},
    8: {"invisible": True},
    9: {"struck": True},
    21: {"underline": "double"},
    22: {"bold": False, "faint": False},
    23: {"italic": False},
    24: {"underline": None},
    25: {},
    27: {"inverse": False},
    28: {"invisible": False},
    29: {"struck": False},
    39: {"foreground": None},
    49: {"background": None},
    53: {"overlined": True},
    55: {"overlined": False},
    59: {"underline_color": None},
}
EXTENDED_COLORS: dict[int, ColorLayer] = {
    38: "foreground",
    48: "background",
    58: "underline_color",
}
PALETTE_COLORS: dict[int, tuple[ColorLayer, int]] = {
    first + index: (layer, index + shade)
    for first, layer, shade in cast(
        "list[tuple[int, ColorLayer, int]]",
        [
            (30, "foreground", 0),
            (40, "background", 0),
            (90, "foreground", 8),
            (100, "background", 8),
        ],
    )
    for index in range(8)
}


class ScreenshotError(Exception):
    pass


class SizeRequest(TypedDict):
    client_id: str | None
    updated_at: str


class Size(TypedDict):
    columns: int
    rows: int
    cell_width_px: int
    cell_height_px: int
    owner: str | None
    desired: list[SizeRequest]


class ClientInfo(TypedDict):
    kind: str


class Client(TypedDict):
    client_id: str
    info: NotRequired[ClientInfo]


class Block(TypedDict):
    block_id: str
    creator_name: str
    owner: NotRequired[str]


class Layer(TypedDict):
    blocks: list[Block]


class Window(TypedDict):
    layers: list[Layer]


class ThemeColors(TypedDict):
    background: str
    foreground: str
    cursor: str
    cursorText: str
    ansi: list[str]


class Theme(TypedDict):
    id: str
    appearance: str
    source: ThemeColors


class FormatReply(TypedDict):
    content: str
    id: NotRequired[int]


class BlobReply(TypedDict):
    data: str
    eof: bool


@dataclass(frozen=True)
class Colors:
    background: str
    foreground: str
    cursor: str
    cursor_text: str
    scheme: str


GHOSTTY_COLORS = Colors("#282c34", "#ffffff", "#ffffff", "#282c34", "dark")


@dataclass(frozen=True)
class Style:
    foreground: str | None = None
    background: str | None = None
    underline_color: str | None = None
    underline: str | None = None
    bold: bool = False
    faint: bool = False
    italic: bool = False
    inverse: bool = False
    invisible: bool = False
    struck: bool = False
    overlined: bool = False


@dataclass(frozen=True)
class Cell:
    column: int
    width: int
    text: str
    style: Style


@dataclass(frozen=True)
class Screen:
    rows: list[list[Cell]]
    palette: dict[int, str]
    cursor: tuple[int, int] | None
    cursor_shape: str


@dataclass(frozen=True)
class Grid:
    columns: int
    rows: int
    cell_width: int
    cell_height: int


@dataclass(frozen=True)
class ShownTab:
    block: str
    grid: Grid
    client: str
    shown_at: datetime


class Rex:
    def __init__(self, host: str | None) -> None:
        found = subprocess.run(
            ["rex-path"], capture_output=True, text=True, check=False
        )
        if found.returncode != 0:
            raise ScreenshotError("Rex is not installed")
        on_host = [] if host is None else ["-S", host]
        self.command = [found.stdout.strip(), *on_host]

    def reply(self, *arguments: str) -> object:
        completed = subprocess.run(
            [*self.command, *arguments], capture_output=True, text=True, check=False
        )
        if completed.returncode != 0:
            raise ScreenshotError(completed.stderr.strip())
        return parse_json(completed.stdout)

    def call(
        self, block: str, method: str, arguments: dict[str, object] | None = None
    ) -> object:
        # A block's own id as -s names the session that holds it.
        extra = [] if arguments is None else [json.dumps(arguments)]
        return self.reply("block", "call", "-s", block, "-b", block, method, *extra)

    def size(self, block: str) -> Size:
        return cast("Size", self.call(block, "size"))

    def app_clients(self) -> set[str]:
        listed = cast("dict[str, list[Client]]", self.reply("client", "ls", "--json"))
        return {
            client["client_id"]
            for client in listed["clients"]
            if "info" in client and client["info"]["kind"] == "app"
        }

    def tabs(self) -> list[Window]:
        listed = cast("dict[str, list[dict[str, str]]]", self.reply("ls", "--json"))
        return [
            window
            for session in listed["sessions"]
            for window in cast(
                "dict[str, list[Window]]",
                self.reply("api", "call", "-s", session["session_id"], "session.view"),
            ).get("windows", [])
        ]

    def terminal(self, block: str) -> Iterator[str]:
        reply = cast(
            "FormatReply",
            self.call(
                block,
                "format",
                {
                    "format": "vt",
                    "extra_cursor": True,
                    "extra_modes": True,
                    "extra_palette": True,
                    "max_bytes": PART_BYTES,
                },
            ),
        )
        content = reply["content"]
        yield content
        if "id" not in reply:
            return
        offset = len(content.encode())
        while True:
            part = cast(
                "BlobReply",
                self.call(
                    block,
                    "blob_read",
                    {"id": reply["id"], "offset": offset, "max_bytes": PART_BYTES},
                ),
            )
            yield part["data"]
            if part["eof"]:
                return
            offset += len(part["data"].encode())


def sole_terminal(window: Window) -> Block | None:
    blocks = [block for layer in window["layers"] for block in layer["blocks"]]
    if len(blocks) != 1 or blocks[0]["creator_name"] != TERMINAL:
        return None
    return blocks[0]


def usual_app_tab(rex: Rex, apps: set[str]) -> ShownTab | None:
    shown: list[ShownTab] = []
    for window in rex.tabs():
        block = sole_terminal(window)
        if block is None or "owner" not in block or block["owner"] not in apps:
            continue
        size = rex.size(block["block_id"])
        shown.extend(
            ShownTab(
                block["block_id"],
                Grid(
                    size["columns"],
                    size["rows"],
                    size["cell_width_px"],
                    size["cell_height_px"],
                ),
                block["owner"],
                datetime.fromisoformat(request["updated_at"]),
            )
            for request in size["desired"]
            if request["client_id"] == block["owner"]
        )
    if len(shown) == 0:
        return None
    latest_app = max(shown, key=lambda tab: tab.shown_at).client
    in_that_app = [tab for tab in shown if tab.client == latest_app]
    # A tab zoomed in or out has its own cell size, and a new tab does not take it.
    usual_cell = Counter(
        (tab.grid.cell_width, tab.grid.cell_height) for tab in in_that_app
    ).most_common(1)[0][0]
    return max(
        (
            tab
            for tab in in_that_app
            if (tab.grid.cell_width, tab.grid.cell_height) == usual_cell
        ),
        key=lambda tab: tab.shown_at,
    )


def wait_for_redraw(rex: Rex, block: str, rows: int) -> None:
    before = parse_screen(rex.terminal(block), rows)
    for _ in range(REDRAW_CHECKS):
        time.sleep(REDRAW_PAUSE_SECONDS)
        now = parse_screen(rex.terminal(block), rows)
        if now == before:
            return
        before = now


def grid_tyler_sees(rex: Rex, block: str) -> Grid:
    size = rex.size(block)
    apps = rex.app_clients()
    if size["owner"] in apps:
        return Grid(
            size["columns"],
            size["rows"],
            size["cell_width_px"],
            size["cell_height_px"],
        )
    own_grid = Grid(size["columns"], size["rows"], *UNSHOWN_CELL)
    as_it_is = f"so the picture is at its own {own_grid.columns}x{own_grid.rows}, which may not be what Tyler's window gives it"
    alone_in_its_tab = {
        sole["block_id"]
        for window in rex.tabs()
        if (sole := sole_terminal(window)) is not None
    }
    if block not in alone_in_its_tab:
        print(
            f"rex-screenshot: no app has shown this pane and it shares its tab, {as_it_is}",
            file=sys.stderr,
        )
        return own_grid
    usual = usual_app_tab(rex, apps)
    if usual is None:
        print(
            f"rex-screenshot: no Rex app has shown a tab on this server, {as_it_is}",
            file=sys.stderr,
        )
        return own_grid
    palette = parse_screen(rex.terminal(usual.block), usual.grid.rows).palette
    colors = colors_of(palette)
    rex.call(
        block,
        "set_theme",
        {
            "background": colors.background,
            "foreground": colors.foreground,
            "cursor": colors.cursor,
            "scheme": colors.scheme,
            "palette": [f"{index}={color}" for index, color in palette.items()],
        },
    )
    rex.call(
        block,
        "resize",
        {
            "columns": usual.grid.columns,
            "rows": usual.grid.rows,
            "cell_width_px": usual.grid.cell_width,
            "cell_height_px": usual.grid.cell_height,
        },
    )
    wait_for_redraw(rex, block, usual.grid.rows)
    print(
        f"rex-screenshot: no app had shown this tab, so it now has the app's usual {usual.grid.columns}x{usual.grid.rows} and colors",
        file=sys.stderr,
    )
    return usual.grid


def graphemes(text: str) -> Iterator[tuple[str, int]]:
    cluster = ""
    for character in text:
        flag = len(cluster) == 1 and ord(cluster) in REGIONAL_INDICATORS
        if cluster != "" and (
            character == ZERO_WIDTH_JOINER
            or unicodedata.category(character) in ZERO_WIDTH_CATEGORIES
            or ord(character) in SKIN_TONES
            or cluster.endswith(ZERO_WIDTH_JOINER)
            or (flag and ord(character) in REGIONAL_INDICATORS)
        ):
            cluster += character
            continue
        if cluster != "":
            yield cluster, cell_width(cluster)
        cluster = character
    if cluster != "":
        yield cluster, cell_width(cluster)


def cell_width(cluster: str) -> int:
    if EMOJI_PRESENTATION in cluster or ord(cluster[0]) in REGIONAL_INDICATORS:
        return 2
    if unicodedata.category(cluster[0]) in ZERO_WIDTH_CATEGORIES:
        return 0
    return 2 if unicodedata.east_asian_width(cluster[0]) in {"W", "F"} else 1


def restyle(style: Style, parameters: str, palette: dict[int, str]) -> Style:
    codes = iter(parameters.split(";"))
    for code in codes:
        head, _, detail = code.partition(":")
        number = int(head) if head != "" else 0
        if number == 0:
            style = Style()
            continue
        if number == UNDERLINE:
            change: StyleChange = {
                "underline": UNDERLINES[detail if detail != "" else "1"]
            }
        elif number in EXTENDED_COLORS:
            change = colored(EXTENDED_COLORS[number], extended_color(codes, palette))
        elif number in PALETTE_COLORS:
            layer, index = PALETTE_COLORS[number]
            change = colored(layer, palette[index])
        elif number in STYLE_SWITCHES:
            change = STYLE_SWITCHES[number]
        else:
            raise ScreenshotError(f"unknown text style {parameters!r}")
        style = replace(style, **change)
    return style


def colored(layer: ColorLayer, color: str) -> StyleChange:
    match layer:
        case "foreground":
            return {"foreground": color}
        case "background":
            return {"background": color}
        case "underline_color":
            return {"underline_color": color}


def count_of(parameter: str) -> int:
    return int(parameter) if parameter.isdigit() else 1


def extended_color(codes: Iterator[str], palette: dict[int, str]) -> str:
    match next(codes):
        case "5":
            return palette[int(next(codes))]
        case "2":
            red, green, blue = (int(next(codes)) for _ in range(3))
            return f"#{red:02x}{green:02x}{blue:02x}"
        case kind:
            raise ScreenshotError(f"unknown color kind {kind!r}")


class Parser:
    def __init__(self, height: int) -> None:
        self.palette: dict[int, str] = {}
        self.rows: deque[list[Cell]] = deque([[]], maxlen=height)
        self.style = Style()
        self.column = 0
        self.cursor = (0, 0)
        self.cursor_visible = True
        self.cursor_shape = "block"

    def feed(self, token: re.Match[str]) -> None:
        match token.lastgroup:
            case "text":
                for cluster, width in graphemes(token["text"]):
                    self.rows[-1].append(Cell(self.column, width, cluster, self.style))
                    self.column += width
            case "newline":
                self.rows.append([])
                self.column = 0
            case "osc":
                if (entry := PALETTE_ENTRY.fullmatch(token["osc"])) is not None:
                    self.palette[int(entry[1])] = f"#{entry[2]}{entry[3]}{entry[4]}"
            case "final":
                self.control(token["parameters"], token["final"], token[0])
            case "escape" if str(token["escape"]) in {"=", ">"}:
                pass
            case _:
                raise ScreenshotError(f"unknown sequence {token[0]!r}")

    def control(self, parameters: str, final: str, sequence: str) -> None:
        match final:
            case "m":
                self.style = restyle(self.style, parameters, self.palette)
            case "C":
                self.column += count_of(parameters)
            case "X":
                self.rows[-1].extend(
                    Cell(self.column + offset, 1, " ", self.style)
                    for offset in range(count_of(parameters))
                )
            case "H":
                row, _, column = parameters.partition(";")
                self.cursor = (count_of(row) - 1, count_of(column) - 1)
            case "h" | "l":
                if parameters == "?25":
                    self.cursor_visible = final == "h"
            case "q":
                self.cursor_shape = CURSOR_SHAPES.get(parameters.strip(), "block")
            case _:
                raise ScreenshotError(f"unknown sequence {sequence!r}")


def parse_screen(chunks: Iterable[str], height: int) -> Screen:
    parser = Parser(height)
    partial = ""
    for chunk in chunks:
        complete, separator, partial = (partial + chunk).rpartition("\r\n")
        for token in TOKEN.finditer(complete + separator):
            parser.feed(token)
    for token in TOKEN.finditer(partial):
        parser.feed(token)
    return Screen(
        list(parser.rows),
        parser.palette,
        parser.cursor if parser.cursor_visible else None,
        parser.cursor_shape,
    )


def preferences() -> dict[str, object]:
    exported = subprocess.run(
        ["defaults", "export", "com.superlogical.rex", "-"],
        capture_output=True,
        check=True,
    )
    return cast("dict[str, object]", plistlib.loads(exported.stdout))


def colors_of(palette: dict[int, str]) -> Colors:
    # The terminal reports no default colors, so they come from the theme whose sixteen base colors it holds.
    chosen = preferences()
    preferred = {
        chosen.get("Workspace.lightThemeID"),
        chosen.get("Workspace.darkThemeID"),
    }
    themes = cast("list[Theme]", parse_json(THEMES.read_text()))

    def likeness(theme: Theme) -> tuple[int, bool]:
        matching = sum(
            color.lower() == palette.get(index)
            for index, color in enumerate(theme["source"]["ansi"])
        )
        return matching, theme["id"] in preferred

    best = max(themes, key=likeness)
    if likeness(best)[0] < THEME_MATCH_COLORS:
        return GHOSTTY_COLORS
    source = best["source"]
    return Colors(
        source["background"],
        source["foreground"],
        source["cursor"],
        source["cursorText"],
        best["appearance"],
    )


def rectangle(box: Box, color: str, opacity: float = 1) -> str:
    left, top, width, height = box
    x, y = round(left), round(top)
    faded = f";opacity:{opacity}" if opacity < 1 else ""
    return f'<i style="left:{x}px;top:{y}px;width:{round(left + width) - x}px;height:{round(top + height) - y}px;background:{color}{faded}"></i>'


def decorations(style: Style) -> list[str]:
    return [
        line
        for line, wanted in (
            ("underline", style.underline is not None),
            ("line-through", style.struck),
            ("overline", style.overlined),
        )
        if wanted
    ]


def letters(cell: Cell, left: int, top: int, grid: Grid, color: str) -> str:
    style = cell.style
    lines = decorations(style)
    declarations = [
        f"left:{left}px",
        f"top:{top}px",
        f"width:{cell.width * grid.cell_width}px",
        f"color:{color}",
    ]
    if style.bold:
        declarations.append("font-weight:700")
    if style.italic:
        declarations.append("font-style:italic")
    if style.faint:
        declarations.append("opacity:0.5")
    if len(lines) > 0:
        line_style = "solid" if style.underline is None else style.underline
        line_color = color if style.underline_color is None else style.underline_color
        declarations.append(
            f"text-decoration:{' '.join(lines)} {line_style} {line_color}"
        )
    first = ord(cell.text[0])
    pictured = (
        EMOJI_PRESENTATION in cell.text
        or first in PICTOGRAPHS
        or (first in BMP_SYMBOLS and cell.width == WIDE)
    )
    kind = "emoji" if pictured else "wide" if cell.width == WIDE else "narrow"
    return f'<b class="{kind}" style="{";".join(declarations)}">{html.escape(cell.text)}</b>'


def draw(cell: Cell, top: int, grid: Grid, colors: Colors) -> Iterator[str]:
    style = cell.style
    foreground = colors.foreground if style.foreground is None else style.foreground
    background = colors.background if style.background is None else style.background
    if style.inverse:
        foreground, background = background, foreground
    left = cell.column * grid.cell_width
    if background != colors.background:
        yield rectangle(
            (left, top, cell.width * grid.cell_width, grid.cell_height), background
        )
    if style.invisible:
        return
    if cell.text in BLOCK_ELEMENTS:
        for x, y, width, height, opacity in BLOCK_ELEMENTS[cell.text]:
            box = (
                left + x * grid.cell_width,
                top + y * grid.cell_height,
                width * grid.cell_width,
                height * grid.cell_height,
            )
            yield rectangle(box, foreground, opacity * (0.5 if style.faint else 1))
    elif cell.text != " " or len(decorations(style)) > 0:
        yield letters(cell, left, top, grid, foreground)


def cursor_marks(screen: Screen, grid: Grid, colors: Colors) -> Iterator[str]:
    if screen.cursor is None:
        return
    row, column = screen.cursor
    left, top = column * grid.cell_width, row * grid.cell_height
    match screen.cursor_shape:
        case "bar":
            yield rectangle((left, top, 4, grid.cell_height), colors.cursor)
        case "underline":
            yield rectangle(
                (left, top + grid.cell_height - 4, grid.cell_width, 4), colors.cursor
            )
        case _:
            under = next(
                (cell for cell in screen.rows[row] if cell.column == column),
                Cell(column, 1, " ", Style()),
            )
            covered = replace(
                under.style,
                foreground=colors.cursor_text,
                background=colors.cursor,
                inverse=False,
            )
            yield from draw(replace(under, style=covered), top, grid, colors)


def page(screen: Screen, grid: Grid, colors: Colors, font: str) -> str:
    marks = [
        mark
        for number, cells in enumerate(screen.rows)
        for cell in cells
        for mark in draw(cell, number * grid.cell_height, grid, colors)
    ]
    marks.extend(cursor_marks(screen, grid, colors))
    family = f'"{font}", RexSymbols, RexText, Menlo'
    return f"""<!DOCTYPE html>
<meta charset="utf-8">
<style>
@font-face {{ font-family: RexSymbols; src: url("{(RENDERER_FONTS / "SymbolsNerdFont-Regular.ttf").as_uri()}"); }}
@font-face {{ font-family: RexText; src: url("{(RENDERER_FONTS / "TextSymbols-Regular.ttf").as_uri()}"); }}
body {{ margin: 0; overflow: hidden; width: {grid.columns * grid.cell_width}px; height: {grid.rows * grid.cell_height}px; background: {colors.background}; font-family: {family}; font-variant-ligatures: none; }}
i, b {{ position: absolute; display: block; }}
b {{ font-weight: 400; font-style: normal; white-space: pre; height: {grid.cell_height}px; line-height: {grid.cell_height}px; }}
.wide {{ text-align: center; }}
.emoji {{ text-align: center; font-family: "Apple Color Emoji"; font-size: 0.9em; }}
</style>
<body>
{"".join(marks)}
<script>
const measure = document.createElement("span");
measure.style.cssText = "position: absolute; white-space: pre; font-size: 100px";
measure.textContent = "0".repeat(10);
document.body.append(measure);
document.body.style.fontSize = {grid.cell_width * 1000} / measure.getBoundingClientRect().width + "px";
measure.remove();
</script>
"""


def read_picture(picture: Path, expected: int | None) -> bytes | None:
    try:
        data = picture.read_bytes()
    except FileNotFoundError:
        return None
    if expected is not None and len(data) != expected:
        return None
    return data if data.startswith(PNG_SIGNATURE) and data.endswith(PNG_END) else None


def completed_picture(channel: int, picture: Path) -> bytes:
    deadline = time.monotonic() + CHROME_TIMEOUT
    suffix = b" bytes written to file " + os.fsencode(picture)
    pending = b""
    diagnostics: deque[bytes] = deque(maxlen=8)
    while (remaining := deadline - time.monotonic()) > 0:
        readable, _, _ = select.select([channel], (), (), remaining)
        if len(readable) == 0:
            break
        chunk = os.read(channel, 65536)
        if chunk == b"":
            if (data := read_picture(picture, None)) is not None:
                return data
            break
        complete, _, pending = (pending + chunk).rpartition(b"\n")
        for line in complete.splitlines():
            diagnostics.append(line)
            if line.endswith(suffix):
                count = line[: -len(suffix)].rpartition(b" ")[2]
                if (
                    count.isdigit()
                    and (data := read_picture(picture, int(count))) is not None
                ):
                    return data
    detail = b"\n".join(diagnostics).decode(errors="replace")
    raise ScreenshotError(f"Chromium wrote no complete picture:\n{detail}")


def chrome_picture(command: list[str], picture: Path) -> bytes:
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as browser:
        messages = browser.stdout
        if messages is None:
            raise ScreenshotError("Chromium output pipe is missing")
        try:
            return completed_picture(messages.fileno(), picture)
        finally:
            # Headless Chrome can hang after writing the PNG on a Mac without an active display.
            with suppress(ProcessLookupError):
                os.killpg(browser.pid, signal.SIGKILL)


def photograph(markup: str, grid: Grid, output: Path) -> None:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "screen.html"
        source.write_text(markup)
        picture = Path(folder) / "screen.png"
        data = chrome_picture(
            [
                str(HEADLESS),
                "--headless",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                "--use-mock-keychain",
                "--no-first-run",
                f"--user-data-dir={folder}/profile",
                f"--window-size={grid.columns * grid.cell_width},{grid.rows * grid.cell_height}",
                "--virtual-time-budget=2000",
                f"--screenshot={picture}",
                source.as_uri(),
            ],
            picture,
        )
        output.write_bytes(data)


def new_picture_path(block: str) -> Path:
    folder = Path(tempfile.gettempdir()) / "rex-screenshot"
    folder.mkdir(exist_ok=True)
    return folder / f"{block[-6:]}-{datetime.now(UTC):%H%M%S}.png"


def take(host: str | None, block: str, output: Path) -> None:
    rex = Rex(host)
    grid = grid_tyler_sees(rex, block)
    screen = parse_screen(rex.terminal(block), grid.rows)
    font = str(preferences().get("Workspace.terminalFontName", "Menlo"))
    photograph(page(screen, grid, colors_of(screen.palette), font), grid, output)


def main(arguments: list[str]) -> int:
    host = None
    if arguments[:1] == ["-S"] and len(arguments) > 1:
        host, arguments = arguments[1], arguments[2:]
    if len(arguments) not in {1, 2} or arguments[0].startswith("-"):
        print("usage: rex-screenshot [-S host] <block> [picture.png]", file=sys.stderr)
        return USAGE_ERROR
    block, _, suffix = arguments[0].partition("@")
    output = Path(arguments[1]) if len(arguments) > 1 else new_picture_path(block)
    try:
        if host is None and suffix != "":
            host = suffix
        take(host, block, output.resolve())
    except ScreenshotError as error:
        print(f"rex-screenshot: {error}", file=sys.stderr)
        return FAILED
    print(output.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
