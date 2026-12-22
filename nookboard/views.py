"""What a plugin may put on the screen: a tree of boxes, texts, icons and bars, drawn by the core.

Plugins are not trusted, so a view is checked completely before anything draws it.
See docs/view-format.md.
"""

from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from .fonts import FONTS
from .notation import COLORS, check_time, path_steps, time_characters

MAX_NODES = 600
MAX_DEPTH = 16


def _known_font(font: str) -> str:
    if font not in FONTS:
        raise ValueError(f"unknown font {font!r}")
    return font


def _known_zone(zone: str) -> str:
    try:
        ZoneInfo(zone)
    except (OSError, ValueError, KeyError):  # ZoneInfoNotFoundError is a KeyError.
        raise ValueError(f"unknown time zone {zone!r}") from None
    return zone


def _valid_path(d: str) -> str:
    path_steps(d)
    return d


Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Length = Annotated[Number, Field(ge=0, le=200)]
Size = Annotated[Number, Field(gt=0, le=100)]
Share = Annotated[Number, Field(ge=0, le=1)]
Color = Annotated[str, Field(pattern=rf"^(#[0-9a-fA-F]{{3}}|#[0-9a-fA-F]{{6}}|#[0-9a-fA-F]{{8}}|{'|'.join(COLORS)})$")]
Text = Annotated[str, Field(max_length=500)]
TimeFormat = Annotated[str, Field(max_length=60), AfterValidator(check_time)]
Font = Annotated[str, AfterValidator(_known_font)]
Zone = Annotated[str, Field(max_length=60), AfterValidator(_known_zone)]
Align = Literal["start", "center", "end", "stretch", "baseline"]
Character = Annotated[str, Field(min_length=1, max_length=1)]
Glyph = Annotated[str, Field(pattern=r"^[01]{1,8}( [01]{1,8}){6}$")]
PathData = Annotated[str, Field(max_length=500), AfterValidator(_valid_path)]


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Node(Part):
    w: Length | None = None
    h: Length | None = None
    grow: Annotated[Number, Field(gt=0, le=100)] | None = None
    cross: Align | None = None
    at: tuple[Share | None, Share | None] | None = None


class Timed(Node):
    """Shows a fixed value or the time, which the core keeps up to date by itself."""

    value: Text | None = None
    time: TimeFormat | None = None
    zone: Zone | None = None

    @model_validator(mode="after")
    def one_content(self):
        if (self.value is None) == (self.time is None):
            raise ValueError("needs either value or time")
        if self.zone and self.time is None:
            raise ValueError("zone needs time")
        return self


class TextNode(Timed):
    type: Literal["text"]
    size: Size
    color: Color = "fg"
    font: Font = "body"
    weight: Annotated[int, Field(strict=True, ge=100, le=900)] = 400
    line: Annotated[Number, Field(ge=0.5, le=3)] = 1.2
    spacing: Annotated[Number, Field(ge=-0.2, le=1)] = 0
    align: Literal["left", "center", "right"] = "left"
    wrap: bool = False


class DotsNode(Timed):
    type: Literal["dots"]
    glyphs: Annotated[dict[Character, Glyph], Field(max_length=64)]
    color: Color = "fg"
    accent: Color = "fg"
    accent_at: Annotated[list[Annotated[int, Field(strict=True, ge=0, le=31)]], Field(max_length=32)] = []
    off: Color = "#262626"

    @model_validator(mode="after")
    def drawable(self):
        for char, glyph in self.glyphs.items():
            if len({len(row) for row in glyph.split(" ")}) != 1:
                raise ValueError(f"glyph {char!r} needs equally long rows")
        if not 1 <= len(self.value or self.time or "") <= 32:
            raise ValueError("dots show 1 to 32 characters")
        needed = set(self.value) if self.time is None else time_characters(self.time)
        if missing := needed - self.glyphs.keys():
            raise ValueError(f"no glyph for {''.join(sorted(missing))!r}")
        return self


class IconPath(Part):
    d: PathData
    accent: bool = False
    width: Annotated[Number, Field(gt=0, le=24)] | None = None


class IconNode(Node):
    type: Literal["icon"]
    size: Size
    paths: Annotated[list[IconPath], Field(min_length=1, max_length=32)]
    color: Color = "fg"
    accent: Color = "fg"
    stroke: Annotated[Number, Field(gt=0, le=24)] = 1.6


class BarNode(Node):
    type: Literal["bar"]
    value: Share
    h: Size
    color: Color = "fg"
    track: Color = "#7f7f7f4d"
    radius: Length = 0
    segment: Annotated[Number, Field(ge=0.5, le=100)] | None = None  # Smaller ones only cost time.


class Gradient(Part):
    stops: Annotated[list[tuple[Share, Color]], Field(min_length=2, max_length=8)]
    angle: Annotated[Number, Field(ge=0, le=360)] = 180


class BoxNode(Node):
    type: Literal["row", "column", "stack"]
    children: list["AnyNode"] = []
    gap: Length = 0
    pad: Length | tuple[Length, Length] = 0
    align: Align = "stretch"
    justify: Literal["start", "center", "end", "between", "evenly"] = "start"
    bg: Color | Gradient | None = None
    radius: Length = 0
    shadow: bool = False


AnyNode = Annotated[TextNode | DotsNode | IconNode | BarNode | BoxNode, Field(discriminator="type")]
BoxNode.model_rebuild()
_adapter = TypeAdapter(AnyNode)


def _check_extent(view: Any) -> None:
    """Before anything recursive runs, make sure the tree is small enough for it."""
    count, level = 0, [view]
    for _ in range(MAX_DEPTH):
        count += len(level)
        if count > MAX_NODES:
            raise ValueError(f"a view can have up to {MAX_NODES} elements")
        level = [
            child for node in level
            if isinstance(node, dict) and isinstance(node.get("children"), list) for child in node["children"]
        ]
        if not level:
            return
    raise ValueError(f"a view can be up to {MAX_DEPTH} levels deep")


def check_view(view: Any) -> dict[str, Any]:
    """Return the view with all defaults filled in, or raise ValueError saying what is wrong and where."""
    _check_extent(view)
    try:
        node = _adapter.validate_python(view)
    except ValidationError as exc:
        error = exc.errors(include_url=False, include_input=False)[0]
        # Pydantic also names the element type at each level, which the plugin's author did not write.
        types = {"text", "dots", "icon", "bar", "row", "column", "stack"}
        where = ".".join(str(p) for p in error["loc"] if p not in types)
        raise ValueError(f"{where or 'view'}: {error['msg'].removeprefix('Value error, ')}") from None
    return node.model_dump(exclude_none=True)
