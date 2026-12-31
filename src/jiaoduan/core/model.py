"""The platform-neutral vocabulary: what a UI looks like and what an action did.

Roles use ARIA names as the canonical vocabulary; each backend maps its native roles onto them.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING, Any, NewType, Protocol, runtime_checkable

if TYPE_CHECKING:
    from jiaoduan.core.humancheck import HumanCheck
    from jiaoduan.forms.schema import FormSupport

Ref = NewType("Ref", str)
SurfaceId = NewType("SurfaceId", str)
Handle = Hashable


class Role(StrEnum):
    WINDOW = "window"
    DOCUMENT = "document"
    BUTTON = "button"
    LINK = "link"
    TEXTBOX = "textbox"
    SEARCHBOX = "searchbox"
    COMBOBOX = "combobox"
    LISTBOX = "listbox"
    OPTION = "option"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    RADIOGROUP = "radiogroup"
    SWITCH = "switch"
    SLIDER = "slider"
    SPINBUTTON = "spinbutton"
    TAB = "tab"
    TABLIST = "tablist"
    TABPANEL = "tabpanel"
    MENU = "menu"
    MENUBAR = "menubar"
    MENUITEM = "menuitem"
    TREE = "tree"
    TREEITEM = "treeitem"
    TABLE = "table"
    ROW = "row"
    CELL = "cell"
    COLUMNHEADER = "columnheader"
    LIST = "list"
    LISTITEM = "listitem"
    HEADING = "heading"
    TEXT = "text"
    IMAGE = "image"
    GROUP = "group"
    FORM = "form"
    REGION = "region"
    NAVIGATION = "navigation"
    MAIN = "main"
    DIALOG = "dialog"
    ALERT = "alert"
    STATUS = "status"
    TOOLBAR = "toolbar"
    SCROLLAREA = "scrollarea"
    FRAME = "frame"
    OTHER = "other"


class State(StrEnum):
    CHECKED = "checked"
    MIXED = "mixed"
    PRESSED = "pressed"
    SELECTED = "selected"
    EXPANDED = "expanded"
    COLLAPSED = "collapsed"
    FOCUSED = "focused"
    DISABLED = "disabled"
    READONLY = "readonly"
    REQUIRED = "required"
    INVALID = "invalid"
    EDITABLE = "editable"
    MULTILINE = "multiline"
    SECURE = "secure"
    MODAL = "modal"
    SCROLLABLE = "scrollable"
    CLICKABLE = "clickable"
    HASPOPUP = "haspopup"


# Named ancestors of these roles tell otherwise identical elements apart.
SCOPE_ROLES = frozenset({
    Role.WINDOW, Role.FORM, Role.DIALOG, Role.REGION, Role.GROUP, Role.RADIOGROUP, Role.ROW,
    Role.TABPANEL, Role.TABLE, Role.NAVIGATION, Role.LISTITEM,
})
SCOPE_DEPTH = 3


@dataclass(frozen=True)
class Locator:
    """A description of an element that survives re-rendering.

    Rebinding, the trace, adapters and form fields all use this one concept. ``ordinal`` is
    only set when an adapter author writes it; rebinding ignores it because positions shifting
    is exactly how the wrong element gets clicked.
    """

    role: Role
    name: str
    scope: tuple[tuple[Role, str], ...] = ()
    ordinal: int | None = None

    def key(self) -> tuple[Role, str, tuple[tuple[Role, str], ...]]:
        return (self.role, self.name, self.scope)


@dataclass
class RawNode:
    """One element as a backend reads it, before pruning."""

    handle: Handle | None
    role: Role
    native_role: str
    name: str = ""
    value: str | None = None
    states: frozenset[State] = frozenset()
    actionable: bool = False
    children: list[RawNode] = field(default_factory=list)


@dataclass
class Node:
    """One element shown to an agent, in document order."""

    handle: Handle | None
    role: Role
    native_role: str
    name: str
    value: str | None
    states: frozenset[State]
    depth: int
    actionable: bool
    container: bool
    locator: Locator
    ref: Ref | None = None
    hidden_children: int = 0

    @property
    def wants_ref(self) -> bool:
        return self.handle is not None and (self.actionable or (self.container and bool(self.name)))


@dataclass(frozen=True)
class Surface:
    """A tab or an app window set that one agent can own."""

    id: SurfaceId
    kind: str
    title: str
    location: str


class Delivery(StrEnum):
    NOT_DELIVERED = "not_delivered"  # safe to retry
    DELIVERED = "delivered"
    UNCERTAIN = "uncertain"  # read the UI before doing anything else


class Evidence(IntEnum):
    NONE = 0  # the input was delivered and nothing more is known
    TREE = 1  # the accessibility tree shows the intended state
    DRIVER = 2  # the widget's own source of truth shows it
    NETWORK = 3  # the app's own request returned success

    @property
    def label(self) -> str:
        return self.name.lower()


class ActionKind(StrEnum):
    PRESS = "press"
    DOUBLE = "double"
    RIGHT = "right"
    HOVER = "hover"
    FOCUS = "focus"
    SET = "set"
    APPEND = "append"
    TOGGLE = "toggle"
    SELECT = "select"
    SCROLL = "scroll"
    SCROLL_TO = "scroll_to"
    DRAG = "drag"
    UPLOAD = "upload"
    DIALOG = "dialog"


@dataclass(frozen=True)
class Action:
    kind: ActionKind
    text: str | None = None
    direction: str = "down"
    paths: tuple[str, ...] = ()
    target_handle: Handle | None = None
    offset: tuple[float, float] | None = None


@dataclass(frozen=True)
class Mark:
    """A point in time on one surface; settling looks only at what happened after it."""

    sequence: int
    at: float


@dataclass(frozen=True)
class RequestRecord:
    method: str
    path: str
    status: int | None
    error: str = ""
    body: str = ""


@dataclass(frozen=True)
class DialogInfo:
    kind: str
    message: str
    default_prompt: str = ""


@dataclass(frozen=True)
class DownloadRecord:
    guid: str
    filename: str
    path: str
    total_bytes: int = 0
    received_bytes: int = 0
    state: str = "inProgress"


@dataclass(frozen=True)
class Settle:
    settled: bool
    elapsed_ms: int
    navigated_to: str | None = None
    requests: tuple[RequestRecord, ...] = ()
    notes: tuple[str, ...] = ()
    opened_surfaces: tuple[Surface, ...] = ()
    downloads: tuple[DownloadRecord, ...] = ()
    dialog: DialogInfo | None = None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommitFacts:
    """What a backend knows about whether pressing an element commits something."""

    submit_button: bool = False
    search_form: bool = False


@dataclass(frozen=True)
class KeyContext:
    """Would this key press commit? Only Return in a single-line field of a form can."""

    implicit_submit: bool = False
    detail: str = ""


class Backend(Protocol):
    """One platform. Everything above this works on any backend."""

    name: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def surfaces(self) -> list[Surface]: ...

    async def open(self, target: str, *, guard: bool = True) -> Surface: ...

    async def navigate(self, surface: SurfaceId, target: str) -> None: ...

    def form_support(self) -> FormSupport | None: ...

    async def describe(self, surface: SurfaceId) -> Surface: ...

    async def read_tree(self, surface: SurfaceId) -> list[RawNode]: ...

    async def perform(self, surface: SurfaceId, handle: Handle, action: Action) -> Delivery: ...

    async def key(self, surface: SurfaceId, keys: str) -> Delivery: ...

    async def key_context(self, surface: SurfaceId, keys: str) -> KeyContext: ...

    async def commit_facts(self, surface: SurfaceId, handle: Handle) -> CommitFacts: ...

    async def arm_commit(self, surface: SurfaceId, milliseconds: int) -> None: ...

    def begin(self, surface: SurfaceId) -> Mark: ...

    async def settle(self, surface: SurfaceId, mark: Mark, budget: float) -> Settle: ...

    async def close_surface(self, surface: SurfaceId) -> None: ...


@runtime_checkable
class BrowserBackend(Backend, Protocol):
    """Extended browser capabilities (contexts, history, dialogs, downloads, extraction)."""

    async def open_context(
        self, target: str, *, guard: bool = True, context: str | None = None
    ) -> Surface: ...

    async def history(self, surface: SurfaceId, action: str) -> str: ...

    async def respond_dialog(
        self, surface: SurfaceId, accept: bool, prompt_text: str | None = None
    ) -> DialogInfo: ...

    def downloads(self, surface: SurfaceId | None = None) -> tuple[DownloadRecord, ...]: ...

    async def wait_stable(self, surface: SurfaceId, quiet_ms: int, timeout: float) -> bool: ...

    async def extract_raw(self, surface: SurfaceId, full: bool = False) -> dict[str, Any]: ...


@runtime_checkable
class HumanCheckBackend(Protocol):
    """A backend that can tell when a page is asking for proof of a person."""

    async def human_check(self, surface: SurfaceId) -> HumanCheck | None: ...


@runtime_checkable
class WindowBackend(Protocol):
    """A backend whose surfaces a person can be shown on screen."""

    async def show(self, surface: SurfaceId) -> None: ...


@dataclass(frozen=True)
class Frame:
    """Where an image from look sits: its top-left on screen in points, and its scale.

    A pointer coordinate is a pixel of that image; on screen it is origin + pixel / scale.
    """

    surface: SurfaceId
    window: int
    x: float
    y: float
    width: float
    height: float
    scale: float

    @property
    def pixels(self) -> tuple[int, int]:
        return max(1, round(self.width * self.scale)), max(1, round(self.height * self.scale))

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        return self.x + x / self.scale, self.y + y / self.scale

    def contains(self, x: float, y: float) -> bool:
        width, height = self.pixels
        return 0 <= x < width and 0 <= y < height


@dataclass(frozen=True)
class Picture:
    """A JPEG of a surface, base64 encoded, and the frame its pixels map to."""

    jpeg: str
    frame: Frame


class GestureKind(StrEnum):
    CLICK = "click"
    DOUBLE = "double"
    RIGHT = "right"
    HOVER = "hover"
    DRAG = "drag"
    SCROLL = "scroll"


@dataclass(frozen=True)
class Gesture:
    """Real pointer input at image pixels of a frame. ``to`` ends a drag; ``lines`` scrolls."""

    kind: GestureKind
    x: float
    y: float
    to: tuple[float, float] | None = None
    lines: int = 0


@runtime_checkable
class Looking(Protocol):
    """A backend that can show an agent what a surface looks like."""

    async def look(self, surface: SurfaceId, width: int) -> Picture: ...


@runtime_checkable
class Pointing(Protocol):
    """A backend that can send real pointer input to a surface it has looked at."""

    async def handles_at(self, frame: Frame, x: float, y: float) -> list[Handle]:
        """The element under an image pixel and its nearest ancestors, nearest first."""
        ...

    async def point(self, frame: Frame, gesture: Gesture) -> Delivery: ...


Backends = Mapping[str, Backend]
