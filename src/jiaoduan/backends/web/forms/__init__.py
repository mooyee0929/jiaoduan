"""Drivers for web widgets. Each one knows where its widget really keeps its value."""

from jiaoduan.backends.web.forms.choices import (
    ButtonGroupDriver,
    RadioDriver,
    ToggleDriver,
    marked_member,
)
from jiaoduan.backends.web.forms.files import FileDriver
from jiaoduan.backends.web.forms.listbox import ListboxPopupDriver
from jiaoduan.backends.web.forms.selects import ComboboxDriver, SelectDriver
from jiaoduan.backends.web.forms.support import DRIVERS, WebForms
from jiaoduan.backends.web.forms.text import (
    DateDriver,
    NumberDriver,
    RangeDriver,
    RichtextDriver,
    TextDriver,
)

__all__ = [
    "DRIVERS",
    "ButtonGroupDriver",
    "ComboboxDriver",
    "DateDriver",
    "FileDriver",
    "ListboxPopupDriver",
    "NumberDriver",
    "RadioDriver",
    "RangeDriver",
    "RichtextDriver",
    "SelectDriver",
    "TextDriver",
    "ToggleDriver",
    "WebForms",
    "marked_member",
]
