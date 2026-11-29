import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from . import config


def label_of(text: str) -> str:
    """What a label says, case, numbers and punctuation aside: "2-4% savings" and "10-20% savings" say the same.
    One icon stands for one label in a deck, and a label repeated on other slides gets the same icon."""
    return " ".join(re.findall(r"[^\W\d_]+", text.lower())) or " ".join(text.lower().split())


def headline(text: str, n: int = 40) -> str:
    """A label's first line, for messages."""
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return " ".join(first.split())[:n]


def allowed_styles(style: str, allow_filled: bool = False) -> set[str]:
    """The icon styles a run may use: the deck's, plus the opt-in ones (filled) once the designer okays them."""
    return {style} | (set(config.OPT_IN_STYLES) if allow_filled else set())


def style_set(style: str | Iterable[str]) -> set[str]:
    """One style or several, as a set (a lone string is one style, not its letters)."""
    return {style} if isinstance(style, str) else set(style)


@dataclass
class IconRecord:
    """One row of icons.json. See library-maintenance.md for what each field means."""
    id: str
    file: str
    style: str
    category: str
    tags: list[str]
    status: str = "approved"            # approved | sample | deprecated
    family: str = ""                    # visual family (simple | detailed): one per slide's set of icons
    description: str = ""
    description_ar: str = ""
    tags_ar: list[str] = field(default_factory=list)
    preferred_for: list[str] = field(default_factory=list)  # concepts where this is the house pick
    avoid_for: list[str] = field(default_factory=list)
    contexts: list[str] = field(default_factory=list)
    metaphor_strength: str = "strong"   # strong | weak
    pairs_with: list[str] = field(default_factory=list)
    rtl_flip: bool = False
    source: str = ""
    license: str = ""


@dataclass
class Item:
    """One thing that may get an icon: a bullet, card, column, step or KPI tile."""
    slide: int
    shape_id: int
    text: str
    kind: str                   # list | card | column | hero
    left: float                 # inches
    top: float
    w: float
    h: float
    font_pt: float = 16
    set_id: Optional[str] = None  # items decided together (a row of cards)
    rtl: bool = False
    paragraph: int = 0          # for list items inside one text box
    line: int = 0               # the paragraph's first line in its box, counting wrapped lines (estimated)
    concept: Optional[str] = None
    concepts: list[str] = field(default_factory=list)   # Claude's ideas for its icon, best first (concept = the one used)
    icon_pick: Optional[str] = None   # Claude's icon for it ("" = nothing fits); None = keyword matching instead
    unsure: Optional[tuple] = None    # (icon, fit): Claude's pick when it rated the fit below ICON_MIN_FIT
    pick_from: Optional[int] = None   # the slide whose answer for the same label icon_pick took (repeated labels)
    reads_as: str = ""          # how Claude read it before picking (the prompt enhancement), and what its icon
    show: list[str] = field(default_factory=list)   # could draw, best first
    # Where the item's first line of text sits (inches, estimated), so an icon goes next to the text itself.
    # None: not measured (fall back to the box's edges).
    tx_left: Optional[float] = None
    tx_right: Optional[float] = None
    tx_top: Optional[float] = None
    line_h: Optional[float] = None
    align: str = "l"            # l | ctr | r
    in_shape: bool = False      # the text sits in a drawn shape (a node, tile or filled card)
    room: float = 0.0           # how far its text can move over (inches) without wrapping onto more lines
    rank: int = 0               # -1 labels of icon holders, 0 drawn components / heroes, 1 short labels,
                                # 2 longer text, 3 bullet lists
    slide_title: str = ""
    rows: list = field(default_factory=list)   # (left, top, right, bottom) of every line of its shape's text (estimated)
    holder: Optional[tuple] = None   # (center x, center y, largest icon size): the empty holder its icon goes in
    placeholder: Optional[dict] = None   # the PL logo its icon replaces: {"id", "box" (l, t, w, h), "ids", "slot"}
    family: str = ""            # its set's structure: sets with the same family on different slides look alike


@dataclass
class DeckSettings:
    style: str
    color_hex: str              # the deck color's hex in this theme
    tiers: dict
    sources: dict               # where each setting came from, for the report
    color_slot: str = "accent1"  # the deck color: always a theme slot (accent1, tx1, bg1, ...)
    allow_filled: bool = False   # the designer okayed filled icons (config.OPT_IN_STYLES) for this run

    @property
    def styles(self) -> set[str]:
        return allowed_styles(self.style, self.allow_filled)


@dataclass
class Pick:
    item: Item
    icon: IconRecord
    reason: str
    alternatives: list[str]
    left: float = 0
    top: float = 0
    size: float = 0
    flip: bool = False
    position: str = ""          # "above" or "beside" its text (one per set)
    indent: float = 0.0         # inches the text was moved over to make room for the icon (a layout change)
    color_slot: str = ""        # theme slot for this icon, chosen for contrast with what is behind it
    color_hex: str = ""
    color_note: str = ""        # why this color, for the report


@dataclass
class Flag:
    item: Item
    reason: str
    options: list[str] = field(default_factory=list)
    # A flagged PL placeholder, which a designer can fill (from its options or the library): where that icon goes,
    # its color, and what's behind it ({"left", "top", "size", "color_slot", "color_hex", "color_note", "bg": hex,
    # or None on a picture}). None: not choosable.
    spot: Optional[dict] = None


@dataclass
class Report:
    mode: str
    settings: DeckSettings
    picks: list[Pick] = field(default_factory=list)
    flags: list[Flag] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    output_file: Optional[str] = None
    slide_size: tuple = (13.333, 7.5)   # inches (width, height)
    existing: list = field(default_factory=list)   # library icons already in the deck: {"slide", "icon_id"}
