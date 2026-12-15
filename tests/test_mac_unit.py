"""The macOS backend's pure parts, against a scripted AX tree (no real apps)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest

from jiaoduan.backends.mac import apps, keys
from jiaoduan.backends.mac import tree as axtree
from jiaoduan.backends.mac.ax import AX_SUCCESS
from jiaoduan.core.errors import LayerError
from jiaoduan.core.model import Role, State


class Element:
    def __init__(self, role: str, actions: Sequence[str] = (), settable: bool = False,
                 **attributes: Any) -> None:
        self.attributes = {"AXRole": role, **attributes}
        self.action_names = list(actions)
        self.value_settable = settable

    def __repr__(self) -> str:
        return f"Element({self.attributes['AXRole']})"


class FakeAX:
    def trusted(self) -> bool:
        return True

    def app(self, pid: int) -> Any:
        raise AssertionError("not used here")

    def attribute(self, element: Any, name: str) -> Any:
        return element.attributes.get(name)

    def attributes(self, element: Any, names: Sequence[str]) -> dict[str, Any]:
        return {name: element.attributes.get(name) for name in names}

    def settable(self, element: Any, name: str) -> bool:
        return name == "AXValue" and element.value_settable

    def set(self, element: Any, name: str, value: Any) -> int:
        element.attributes[name] = value
        return AX_SUCCESS

    def actions(self, element: Any) -> list[str]:
        return element.action_names

    def perform(self, element: Any, action: str) -> int:
        return AX_SUCCESS


def window() -> Element:
    title = Element("AXStaticText", AXValue="Recipient")
    sheet = Element("AXSheet", AXChildren=[Element("AXButton", ["AXPress"], AXTitle="Replace")])
    return Element("AXWindow", AXTitle="Mail", AXChildren=[
        Element("AXTextField", settable=True, AXValue="ada@example.com", AXTitleUIElement=title),
        Element("AXTextField", subrole := "AXSecureTextField", settable=True,
                AXSubrole=subrole, AXValue="hunter2", AXDescription="Password"),
        Element("AXCheckBox", ["AXPress"], AXTitle="Remember me", AXValue=1),
        Element("AXPopUpButton", ["AXPress"], AXTitle="Account", AXValue="Work"),
        Element("AXButton", ["AXPress"], AXSubrole="AXCloseButton"),
        Element("AXScrollBar"),
        Element("AXGroup", ["AXPress"], AXIdentifier="send-row"),
        Element("AXGroup", AXIdentifier="_NS:42"),
        sheet,
    ])


def test_the_tree_maps_roles_names_and_states() -> None:
    nodes = axtree.read(FakeAX(), 7, [window()])
    root = nodes[0]
    assert root.role is Role.WINDOW and root.name == "Mail"
    children = root.children
    assert children[0].role is Role.DIALOG, "a sheet is listed first"
    email, password, remember, account, close, clickable, unnamed = children[1:]
    assert (email.role, email.name, email.value) == (Role.TEXTBOX, "Recipient", "ada@example.com")
    assert State.EDITABLE in email.states
    assert password.value is None and State.SECURE in password.states
    assert State.CHECKED in remember.states and remember.value is None
    assert account.role is Role.COMBOBOX and account.value == "Work"
    assert State.HASPOPUP in account.states
    assert close.name == "close"
    assert clickable.actionable and State.CLICKABLE in clickable.states
    assert clickable.name == "#send-row"
    assert unnamed.name == "", "generated identifiers are not names"
    assert all(n.native_role != "AXScrollBar" for n in children)


def test_reading_stops_at_the_visit_budget() -> None:
    rows = [Element("AXStaticText", AXValue=f"row {i}") for i in range(50)]
    nodes = axtree.read(FakeAX(), 7, [Element("AXGroup", AXChildren=rows)], max_visit=10)
    assert len(nodes[0].children) == 9


def test_tables_read_only_visible_rows() -> None:
    visible = [Element("AXRow", AXChildren=[Element("AXCell")])]
    table = Element("AXTable", AXChildren=[*visible, Element("AXRow")] * 100, AXVisibleRows=visible)
    nodes = axtree.read(FakeAX(), 7, [table])
    assert len(nodes[0].children) == 1


def test_key_chords_map_to_virtual_key_codes() -> None:
    stroke = keys.parse_chord("cmd+shift+z")
    assert stroke.keycode == 6 and stroke.flags == (1 << 20) | (1 << 17)
    assert keys.parse_chord("Enter").is_return
    assert [s.keycode for s in keys.parse_keys("tab escape")] == [48, 53]


@pytest.mark.parametrize("chord, words", [
    ("cmd+q", "quit or close"), ("cmd+w", "quit or close"), ("hyper+a", "unknown modifier"),
    ("cmd+f13", "unknown key"),
])
def test_dangerous_or_unknown_chords_are_refused(chord: str, words: str) -> None:
    with pytest.raises(LayerError) as caught:
        keys.parse_chord(chord)
    assert words in caught.value.message


RUNNING = [
    apps.RunningApp(10, "Notes", "com.apple.Notes", "/System/Applications/Notes.app", True),
    apps.RunningApp(11, "Notes Helper", "com.apple.Notes.helper", "", False),
    apps.RunningApp(12, "Visual Studio Code", "com.microsoft.VSCode", "/Applications/VSC.app",
                    True),
    apps.RunningApp(13, "Code Helper", "com.microsoft.VSCode.helper", "", False),
]


def test_apps_are_found_by_exact_name_unique_substring_or_pid() -> None:
    assert apps.find_app("notes", RUNNING).pid == 10
    assert apps.find_app("Studio", RUNNING).pid == 12
    assert apps.find_app("pid:13", RUNNING).pid == 13
    with pytest.raises(LayerError) as several:
        apps.find_app("code", RUNNING)
    assert several.value.code == "AMBIGUOUS"
    with pytest.raises(LayerError) as missing:
        apps.find_app("Mail", RUNNING)
    assert missing.value.code == "NOT_FOUND"


def test_chromium_browsers_are_recognised_by_bundle_id() -> None:
    chrome = apps.RunningApp(1, "Google Chrome", "com.google.Chrome", "/Applications/C.app", True)
    assert apps.renderer(chrome) == "chromium"
    assert apps.renderer(RUNNING[0]) is None


def menubar() -> Element:
    def item(title: str, **attributes: Any) -> Element:
        return Element("AXMenuItem", ["AXPress"], AXTitle=title, **attributes)

    export = item("Export", AXChildren=[Element("AXMenu", AXChildren=[item("PDF")])])
    separator = Element("AXMenuItem", AXTitle="", AXEnabled=False)
    file_menu = Element("AXMenu", AXChildren=[item("New Note"), export, separator, item(
        "Close", AXMenuItemCmdChar="W", AXMenuItemCmdModifiers=0)])
    return Element("AXMenuBar", AXChildren=[
        Element("AXMenuBarItem", ["AXPress"], AXTitle="Apple",
                AXChildren=[Element("AXMenu", AXChildren=[item("Shut Down…")])]),
        Element("AXMenuBarItem", ["AXPress"], AXTitle="File", AXChildren=[file_menu]),
        Element("AXMenuBarItem", ["AXPress"], AXTitle="Edit", AXChildren=[Element("AXMenu")]),
    ])


def names(nodes: Sequence[Any]) -> list[str]:
    found: list[str] = []
    for node in nodes:
        found.append(node.name)
        found.extend(names(node.children))
    return [n for n in found if n]


def test_closed_menus_show_only_their_titles_and_the_apple_menu_is_left_out() -> None:
    nodes = axtree.read(FakeAX(), 7, [menubar()])
    assert names(nodes) == ["File", "Edit"]
    file_title = nodes[0].children[0]
    assert State.COLLAPSED in file_title.states and file_title.actionable


def test_an_open_menu_lists_its_items_and_its_submenus_stay_closed() -> None:
    bar = menubar()
    file_title = bar.attributes["AXChildren"][1]
    nodes = axtree.read(FakeAX(), 7, [bar], open_menus=[file_title])
    assert names(nodes) == ["File", "New Note", "Export", "Close", "Edit"]
    assert State.EXPANDED in nodes[0].children[0].states
    items = nodes[0].children[0].children[0].children
    assert len(items) == 3, "the separator is left out, not shown as an unnamed item"


def test_menus_outside_the_menu_bar_are_read_as_before() -> None:
    menu = Element("AXMenu", AXChildren=[Element("AXMenuItem", ["AXPress"], AXTitle="More",
        AXChildren=[Element("AXMenu", AXChildren=[Element("AXMenuItem", AXTitle="Deep")])])])
    assert names(axtree.read(FakeAX(), 7, [menu])) == ["More", "Deep"]


@pytest.mark.parametrize("char, modifiers, refused", [
    ("Q", 0, True), ("w", 0, True), ("Q", 2, True), ("Q", 8, False), ("S", 0, False),
    (None, None, False),
])
def test_menu_items_that_quit_or_close_are_refused(
    char: str | None, modifiers: int | None, refused: bool
) -> None:
    assert keys.refuses_menu_item(char, modifiers) is refused


class AppAX(FakeAX):
    """FakeAX with an app element, parent links, and a record of what was performed."""

    def __init__(self, app: Element, settable: Sequence[str] = ()) -> None:
        self.root = app
        self.writable = set(settable)
        self.performed: list[tuple[str, str]] = []
        self.selections: list[tuple[int, int]] = []
        self._link(app)

    def _link(self, element: Element) -> None:
        for child in element.attributes.get("AXChildren") or ():
            child.attributes["AXParent"] = element
            self._link(child)
        for name in ("AXMenuBar",):
            if name in element.attributes:
                element.attributes[name].attributes["AXParent"] = element
                self._link(element.attributes[name])

    def app(self, pid: int) -> Any:
        return self.root

    def settable(self, element: Any, name: str) -> bool:
        return super().settable(element, name) or name in self.writable

    def perform(self, element: Any, action: str) -> int:
        self.performed.append((element.attributes.get("AXTitle", ""), action))
        return AX_SUCCESS

    def select_range(self, element: Any, location: int, length: int) -> int:
        self.selections.append((location, length))
        return AX_SUCCESS


def mac_backend(api: AppAX) -> tuple[Any, Any]:
    from jiaoduan.backends.mac.backend import MacBackend
    from jiaoduan.core.model import SurfaceId

    backend = MacBackend(api)
    surface = SurfaceId("mac:7")
    backend._surfaces[surface] = apps.RunningApp(7, "Notes", "com.apple.Notes", "", True)
    backend._woken.add(7)
    return backend, surface


def press(backend: Any, surface: Any, element: Element) -> Any:
    from jiaoduan.backends.mac.tree import MacHandle
    from jiaoduan.core.model import Action, ActionKind

    return asyncio.run(backend.perform(surface, MacHandle(7, element), Action(ActionKind.PRESS)))


def write(backend: Any, surface: Any, element: Element, text: str, append: bool = False) -> Any:
    from jiaoduan.backends.mac.tree import MacHandle
    from jiaoduan.core.model import Action, ActionKind

    kind = ActionKind.APPEND if append else ActionKind.SET
    return asyncio.run(backend.perform(surface, MacHandle(7, element), Action(kind, text=text)))


def notes_app() -> Element:
    return Element("AXApplication", AXWindows=[window()], AXMenuBar=menubar())


def test_pressing_a_menu_title_opens_it_in_the_tree_without_touching_the_app() -> None:
    api = AppAX(notes_app())
    backend, surface = mac_backend(api)
    bar = api.root.attributes["AXMenuBar"]
    file_title = bar.attributes["AXChildren"][1]
    export = file_title.attributes["AXChildren"][0].attributes["AXChildren"][1]

    press(backend, surface, file_title)
    press(backend, surface, export)
    shown = names(asyncio.run(backend.read_tree(surface)))
    assert shown[shown.index("File") + 1:][:4] == ["New Note", "Export", "PDF", "Close"]
    assert api.performed == [], "opening a menu sends nothing to the app"

    press(backend, surface, file_title)
    assert "New Note" not in names(asyncio.run(backend.read_tree(surface)))


def test_pressing_a_menu_item_sends_it_and_closes_the_menus() -> None:
    api = AppAX(notes_app())
    backend, surface = mac_backend(api)
    file_title = api.root.attributes["AXMenuBar"].attributes["AXChildren"][1]
    new_note = file_title.attributes["AXChildren"][0].attributes["AXChildren"][0]

    press(backend, surface, file_title)
    press(backend, surface, new_note)
    assert api.performed == [("New Note", "AXPress")]
    assert "New Note" not in names(asyncio.run(backend.read_tree(surface)))


def test_a_menu_item_that_closes_the_window_is_refused() -> None:
    api = AppAX(notes_app())
    backend, surface = mac_backend(api)
    file_title = api.root.attributes["AXMenuBar"].attributes["AXChildren"][1]
    close = file_title.attributes["AXChildren"][0].attributes["AXChildren"][3]

    with pytest.raises(LayerError) as caught:
        press(backend, surface, close)
    assert caught.value.code == "INVALID_ARGS" and "quit or close" in caught.value.message
    assert api.performed == []


def test_a_slider_is_given_a_number() -> None:
    slider = Element("AXSlider", settable=True, AXValue=20)
    backend, surface = mac_backend(AppAX(Element("AXApplication", AXWindows=[slider])))
    write(backend, surface, slider, "35")
    assert slider.attributes["AXValue"] == 35
    with pytest.raises(LayerError) as caught:
        write(backend, surface, slider, "loud")
    assert caught.value.code == "INVALID_ARGS"


def test_a_text_view_with_a_read_only_value_takes_text_through_its_selection() -> None:
    body = Element("AXTextArea", AXValue="héllo 👋", AXNumberOfCharacters=None)
    api = AppAX(Element("AXApplication", AXWindows=[body]), settable=["AXSelectedText"])
    backend, surface = mac_backend(api)

    write(backend, surface, body, " world", append=True)
    write(backend, surface, body, "replaced")
    assert api.selections == [(8, 0), (0, 8)], "ranges count UTF-16 units, as AX does"
    assert body.attributes["AXSelectedText"] == "replaced"
    assert body.attributes["AXFocused"] is True


def test_a_field_with_no_writable_text_is_not_supported() -> None:
    label = Element("AXTextArea", AXValue="fixed")
    backend, surface = mac_backend(AppAX(Element("AXApplication", AXWindows=[label])))
    with pytest.raises(LayerError) as caught:
        write(backend, surface, label, "x")
    assert caught.value.code == "NOT_SUPPORTED"


def test_a_sparse_tree_gets_the_renderer_switch_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from jiaoduan.backends.mac import backend as mac

    monkeypatch.setattr(mac, "_RENDERER_SETTLE", 0.0)
    app = Element("AXApplication", AXWindows=[Element("AXWindow", AXTitle="Slack")])
    backend, surface = mac_backend(AppAX(app))
    backend._woken.clear()

    asyncio.run(backend.read_tree(surface))
    assert app.attributes["AXManualAccessibility"] is True
    app.attributes["AXManualAccessibility"] = "untouched"
    asyncio.run(backend.read_tree(surface))
    assert app.attributes["AXManualAccessibility"] == "untouched", "only tried once"
