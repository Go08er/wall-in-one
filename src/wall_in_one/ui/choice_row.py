"""A row to choose one of a few, with every text whole.

`Adw.ComboRow` cuts its texts after about 20 letters, in the row and in the
open list, so two choices could look the same. Here they wrap instead, and
only where there is no room.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GObject, Gtk, Pango

from wall_in_one.ui.plain_text import plain


def choice_row(title: str, subtitle: str = "", model: Gtk.StringList | None = None) -> Adw.ComboRow:
    """An `Adw.ComboRow` over a `Gtk.StringList`."""
    row = plain(Adw.ComboRow, title=title, subtitle=subtitle)
    row.set_list_factory(_in_list(row))
    chosen = _label(1.0)
    chosen.set_justify(Gtk.Justification.RIGHT)
    row.add_suffix(chosen)
    end = chosen.get_parent()
    assert isinstance(end, Gtk.Box)
    end.reorder_child_after(chosen, None)
    # It stands in for the row's own, which can't wrap.
    if isinstance(own := chosen.get_next_sibling(), Gtk.ListView):
        own.set_visible(False)

    def say(row: Adw.ComboRow, _param: object) -> None:
        item = row.get_selected_item()
        chosen.set_label(item.get_string() if isinstance(item, Gtk.StringObject) else "")

    row.connect("notify::selected-item", say)
    row.set_model(model)
    return row


def _label(align: float) -> Gtk.Label:
    return Gtk.Label(
        wrap=True,
        wrap_mode=Pango.WrapMode.WORD_CHAR,
        # One line for as long as there is room for it.
        natural_wrap_mode=Gtk.NaturalWrapMode.NONE,
        xalign=align,
    )


def _weakly[Kind: GObject.Object](thing: Kind) -> Callable[[], Kind | None]:
    """``thing`` for as long as somebody else keeps it."""
    # PyGObject's stubs are wrong about it.
    return thing.weak_ref()  # type: ignore[call-arg, return-value]


def _in_list(row: Adw.ComboRow) -> Gtk.SignalListItemFactory:
    """The open list: each text, and a check mark after the chosen one."""
    row_of = _weakly(row)
    handlers: dict[Gtk.ListItem, int] = {}

    def mark(item: Gtk.ListItem) -> None:
        row, line = row_of(), item.get_child()
        if row is not None and isinstance(line, Gtk.Box) and (image := line.get_last_child()):
            image.set_opacity(row.get_selected() == item.get_position())

    def setup(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        text = _label(0.0)
        text.set_hexpand(True)
        line = Gtk.Box(spacing=12)
        line.append(text)
        # The list says which one is chosen: without this, "image" is read after each.
        nothing_to_read = Gtk.AccessibleRole.PRESENTATION
        line.append(Gtk.Image(icon_name="object-select-symbolic", accessible_role=nothing_to_read))
        item.set_child(line)
        if (row := row_of()) is not None:
            # An item stays in the list while another one is chosen.
            handlers[item] = row.connect("notify::selected", lambda *_args: mark(item))

    def bind(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        line, text = item.get_child(), item.get_item()
        assert isinstance(line, Gtk.Box) and isinstance(text, Gtk.StringObject)
        label = line.get_first_child()
        assert isinstance(label, Gtk.Label)
        label.set_label(text.get_string())
        mark(item)

    def teardown(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        handler = handlers.pop(item, None)
        if handler is not None and (row := row_of()) is not None:
            row.disconnect(handler)

    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", setup)
    factory.connect("bind", bind)
    factory.connect("teardown", teardown)
    return factory
