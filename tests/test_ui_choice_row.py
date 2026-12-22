"""Every text of a choice row is whole: in the row, and in the list it opens."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import wall_in_one

pytestmark = pytest.mark.gui

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from tests.test_ui_next_window import toolkit  # noqa: E402,F401
from wall_in_one.ui.choice_row import choice_row  # noqa: E402

TEXTS = [
    "Only when it is hidden",
    "Also behind a fullscreen window",
    "Also behind a fullscreen or maximized window",
]


def _labels(widget: Gtk.Widget) -> Iterator[Gtk.Label]:
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label) and child.get_mapped():
            yield child
        yield from _labels(child)
        child = child.get_next_sibling()


def _settle(milliseconds: int = 400) -> None:
    done: list[bool] = []
    GLib.timeout_add(milliseconds, lambda: done.append(True))
    while not done:
        GLib.MainContext.default().iteration(True)


@pytest.mark.parametrize("width", [640, 360])
def test_a_choice_is_whole_in_the_row_and_in_its_list(width: int) -> None:
    row = choice_row("Pause or stop it", "Whether it counts too", Gtk.StringList.new(TEXTS))
    group = Adw.PreferencesGroup()
    group.add(row)
    window = Gtk.Window(child=group, default_width=width, default_height=480)
    window.present()
    try:
        _settle()
        for at, text in enumerate(TEXTS):
            row.set_selected(at)
            _settle(50)
            shown = {label.get_text(): label for label in _labels(row)}
            assert text in shown and not shown[text].get_layout().is_ellipsized()
            assert not set(TEXTS) - {text} & set(shown)
        row.activate()
        _settle()
        listed = {label.get_text(): label for label in _labels(row)}
        for text in TEXTS:
            assert not listed[text].get_layout().is_ellipsized()
        for text in TEXTS:
            check = listed[text].get_next_sibling()
            assert isinstance(check, Gtk.Image)
            assert check.get_opacity() == (text == TEXTS[2])
            # Nothing for a screen reader to say: the list tells what is chosen.
            assert check.get_accessible_role() == Gtk.AccessibleRole.PRESENTATION
        row.set_model(Gtk.StringList.new(["One more", "And another"]))
        _settle()
        assert "One more" in {label.get_text() for label in _labels(row)}
    finally:
        window.destroy()


def test_a_choice_ends_where_it_does_in_a_row_of_libadwaitas_own() -> None:
    rows = [
        choice_row("Ours", model=Gtk.StringList.new(["Short", "Other"])),
        Adw.ComboRow(title="Its own", model=Gtk.StringList.new(["Short", "Other"])),
    ]
    group = Adw.PreferencesGroup()
    for row in rows:
        group.add(row)
    window = Gtk.Window(child=group, default_width=640, default_height=480)
    window.present()
    try:
        _settle()
        ends = []
        for row in rows:
            label = next(label for label in _labels(row) if label.get_text() == "Short")
            _known, bounds = label.compute_bounds(row)
            ends.append(bounds.get_x() + bounds.get_width())
        # Theirs keeps 2 pixels around it; another gap in the row is 6 more.
        assert abs(ends[0] - ends[1]) <= 2
    finally:
        window.destroy()


_ENDS_WITH_A_ROW = """
import gi
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk
from wall_in_one.ui.choice_row import choice_row

Adw.init()
row = choice_row("Order", model=Gtk.StringList.new(["Shuffle", "In order"]))
group = Adw.PreferencesGroup()
group.add(row)
window = Gtk.Window(child=group)
window.present()
loop = GLib.MainLoop()
GLib.timeout_add(400, loop.quit)
loop.run()
window.destroy()
print("ends")
"""


def test_a_program_that_still_holds_a_row_ends_without_a_crash() -> None:
    """GTK takes its list apart when Python has ended already."""
    done = subprocess.run(
        [sys.executable, "-c", _ENDS_WITH_A_ROW],
        env=os.environ | {"PYTHONPATH": str(Path(wall_in_one.__file__).parents[1])},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.stdout == "ends\n", done.stderr
    assert done.returncode == 0
