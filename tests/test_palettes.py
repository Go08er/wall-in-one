from __future__ import annotations

import errno
import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from wall_in_one import file_io
from wall_in_one.theme import palettes
from wall_in_one.theme.palette import MAX_PALETTE_BYTES, Mode, PaletteError
from wall_in_one.theme.palettes import Origin, PaletteWriteError

#: The shape a real palette file has, cut down to what the parser needs. Keys,
#: nesting and casing are copied from a cached community palette rather than
#: invented, because the whole point of this module is to read those.
_VARIANT: dict[str, Any] = {
    "mPrimary": "#1E9177",
    "mOnPrimary": "#B8C8C4",
    "mSecondary": "#167A63",
    "mOnSecondary": "#B8C8C4",
    "mTertiary": "#26A589",
    "mOnTertiary": "#B8C8C4",
    "mError": "#933636",
    "mOnError": "#B8C8C4",
    "mSurface": "#081512",
    "mOnSurface": "#A6B5B1",
    "mSurfaceVariant": "#0F251F",
    "mOnSurfaceVariant": "#99A8A4",
    "mOutline": "#1B6352",
    "mShadow": "#040A09",
    "mHover": "#26A589",
    "mOnHover": "#B8C8C4",
    "terminal": {
        "foreground": "#dadada",
        "background": "#141b1e",
        "cursor": "#dadada",
        "cursorText": "#141b1e",
        "selectionFg": "#dadada",
        "selectionBg": "#141b1e",
        "normal": {
            "black": "#232a2d",
            "red": "#e57474",
            "green": "#8ccf7e",
            "yellow": "#e5c76b",
            "blue": "#67b0e8",
            "magenta": "#c47fd5",
            "cyan": "#6cbfbf",
            "white": "#b3b9b8",
        },
        "bright": {
            "black": "#464e50",
            "red": "#ef7e7e",
            "green": "#96d988",
            "yellow": "#f4d67a",
            "blue": "#71baf2",
            "magenta": "#ce89df",
            "cyan": "#67cbe7",
            "white": "#bdc3c2",
        },
    },
}


def _document(**overrides: str) -> dict[str, Any]:
    dark = dict(_VARIANT) | overrides
    return {"dark": dark, "light": dict(_VARIANT)}


def _write(path: Path, document: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point every default directory lookup inside tmp_path.

    `discover` falls back to the real Noctalia directories for any source the
    caller does not name, and this machine has palettes in all of them. Nothing
    in this file may read the user's own files, so the fallbacks are moved
    rather than each test being trusted to pass every path.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture
def directories(tmp_path: Path) -> tuple[Path, Path]:
    """A custom and a community directory, both empty and both under tmp_path."""
    custom = tmp_path / "config" / "noctalia" / "palettes"
    community = tmp_path / "state" / "noctalia" / "community-palettes"
    custom.mkdir(parents=True)
    community.mkdir(parents=True)
    return custom, community


@pytest.fixture
def legacy(tmp_path: Path) -> Path:
    """A pre-5.x `colorschemes` directory, empty, under tmp_path."""
    directory = tmp_path / "config" / "noctalia" / "colorschemes"
    directory.mkdir(parents=True)
    return directory


def _legacy_scheme(root: Path, scheme: str, stem: str | None = None) -> Path:
    """Write one `<scheme>/<stem>.json`, defaulting to the matching name."""
    return _write(root / scheme / f"{stem if stem is not None else scheme}.json", _document())


# -- parsing -------------------------------------------------------------


def test_file_format_maps_onto_canonical_tokens() -> None:
    pair = palettes.parse_document(json.dumps(_document()))

    # The core keys that survive the map exactly, measured against what
    # `noctalia theme --theme-json <file> --both` expands the same file into.
    assert pair.dark["primary"].hex == "#1e9177"
    assert pair.dark["surface"].hex == "#081512"
    assert pair.dark["background"].hex == "#081512"
    assert pair.dark["surface_container"].hex == "#0f251f"
    assert pair.dark["scrim"].hex == "#040a09"
    # ...and the terminal block, which maps one-for-one.
    assert pair.dark["terminal_normal_red"].hex == "#e57474"
    assert pair.dark["terminal_bright_white"].hex == "#bdc3c2"
    assert pair.dark["terminal_cursor_text"].hex == "#141b1e"


def test_a_recursive_json_decoder_failure_is_an_ordinary_palette_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "nested.json"
    path.write_text("{}", encoding="utf-8")

    def recurse(_document: object) -> object:
        raise RecursionError("pathological nesting")

    monkeypatch.setattr(json, "loads", recurse)

    with pytest.raises(PaletteError, match="not valid JSON"):
        palettes.read_document(path)


def test_derived_tokens_are_left_missing_rather_than_guessed() -> None:
    """Noctalia computes the tonal ramps; inventing them would look like a bug."""
    pair = palettes.parse_document(json.dumps(_document()))
    missing = set(pair.dark.missing_tokens)
    assert "surface_container_high" in missing
    assert "primary_container" in missing
    # `Palette.get` is what makes a partial palette usable, so check it lands.
    assert pair.dark.get("surface_container_high", "surface").hex == "#081512"


def test_a_variant_with_no_recognised_keys_is_rejected() -> None:
    with pytest.raises(PaletteError):
        palettes.parse_document(json.dumps({"dark": {"nope": "#ffffff"}, "light": _VARIANT}))


def test_a_missing_dark_variant_is_rejected() -> None:
    with pytest.raises(PaletteError, match="missing a 'dark' object"):
        palettes.parse_document(json.dumps({"light": _VARIANT}))


# -- discovery -----------------------------------------------------------


def test_discovery_finds_all_three_sources(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    _write(community / "Osaka%20jade.json", _document())
    _write(custom / "Mine.json", _document())

    found = palettes.discover(custom=custom, community=community)

    assert found.skipped == ()
    assert [entry.name for entry in found.of_origin(Origin.BUILTIN)] == list(palettes.BUILTIN_NAMES)
    # Community files are cached under a percent-encoded name; the id Noctalia
    # wants back is the decoded one.
    assert [entry.name for entry in found.of_origin(Origin.COMMUNITY)] == ["Osaka jade"]
    assert [entry.name for entry in found.of_origin(Origin.CUSTOM)] == ["Mine"]


def test_missing_directories_are_an_empty_source_not_an_error(tmp_path: Path) -> None:
    found = palettes.discover(custom=tmp_path / "nope", community=tmp_path / "also-nope")
    assert found.skipped == ()
    assert found.of_origin(Origin.COMMUNITY) == ()
    assert found.of_origin(Origin.CUSTOM) == ()
    assert len(found.of_origin(Origin.BUILTIN)) == len(palettes.BUILTIN_NAMES)


def test_builtins_are_listed_with_colours_but_without_a_file() -> None:
    """They are compiled into the Noctalia binary, so the colours are a copy (`builtin_schemes`)."""
    found = palettes.discover(custom=Path("/nonexistent"), community=Path("/nonexistent"))
    builtin = found.find(Origin.BUILTIN, "Nord")
    assert builtin is not None
    assert builtin.colours is not None
    assert builtin.path is None
    dark = builtin.for_mode("dark")
    assert dark is not None and dark.colours["primary"].hex == "#8fbcbb"
    assert not builtin.is_editable


def test_malformed_json_is_skipped_not_raised(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    (custom / "Broken.json").write_text("{ not json", encoding="utf-8")
    _write(custom / "Good.json", _document())

    found = palettes.discover(custom=custom, community=community)

    assert [entry.name for entry in found.of_origin(Origin.CUSTOM)] == ["Good"]
    assert any("Broken.json" in note for note in found.skipped)


def test_a_bad_colour_is_skipped_not_raised(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    _write(custom / "Bad.json", _document(mPrimary="not-a-colour"))

    found = palettes.discover(custom=custom, community=community)

    assert found.of_origin(Origin.CUSTOM) == ()
    assert any("Bad.json" in note for note in found.skipped)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_an_unreadable_file_is_skipped_not_raised(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    unreadable = _write(custom / "Locked.json", _document())
    unreadable.chmod(0)
    try:
        found = palettes.discover(custom=custom, community=community)
    finally:
        unreadable.chmod(stat.S_IRUSR | stat.S_IWUSR)

    assert found.of_origin(Origin.CUSTOM) == ()
    assert any("Locked.json" in note for note in found.skipped)


def test_oversized_files_are_skipped(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    padded = _document()
    padded["padding"] = "x" * (2 * 256 * 1024)
    _write(custom / "Huge.json", padded)

    found = palettes.discover(custom=custom, community=community)

    assert found.of_origin(Origin.CUSTOM) == ()
    assert any("limit" in note for note in found.skipped)


def test_dotfiles_and_the_catalog_directory_are_ignored(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    _write(community / ".catalog" / "palettes.json", [{"name": "ADW"}])
    (community / ".hidden.json").write_text("{}", encoding="utf-8")
    _write(community / "Oxocarbon.json", _document())

    found = palettes.discover(custom=custom, community=community)

    assert [entry.name for entry in found.of_origin(Origin.COMMUNITY)] == ["Oxocarbon"]
    assert found.skipped == ()


def test_discovery_is_bounded(
    directories: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    custom, community = directories
    monkeypatch.setattr(palettes, "MAX_ENTRIES", 2)
    for index in range(4):
        _write(custom / f"P{index}.json", _document())

    found = palettes.discover(custom=custom, community=community)

    assert len(found.of_origin(Origin.CUSTOM)) == 2
    assert any("stopped at 2 palettes" in note for note in found.skipped)


# -- the pre-5.x colorschemes layout -------------------------------------


def test_a_legacy_scheme_directory_is_discovered(legacy: Path) -> None:
    _legacy_scheme(legacy, "Oasis Abyss")

    found = palettes.discover(legacy=legacy)

    entries = found.of_origin(Origin.LEGACY)
    assert [entry.name for entry in entries] == ["Oasis Abyss"]
    assert entries[0].colours is not None
    assert entries[0].path == legacy / "Oasis Abyss" / "Oasis Abyss.json"
    assert found.skipped == ()


def test_a_legacy_inner_filename_may_disagree_about_case(legacy: Path) -> None:
    """The real `NaySayer/` holds `Naysayer.json`; the directory is the scheme."""
    _legacy_scheme(legacy, "NaySayer", stem="Naysayer")

    found = palettes.discover(legacy=legacy)

    assert [entry.name for entry in found.of_origin(Origin.LEGACY)] == ["NaySayer"]
    assert found.skipped == ()


def test_a_legacy_directory_with_no_palette_file_is_skipped_and_recorded(legacy: Path) -> None:
    (legacy / "Empty").mkdir()
    (legacy / "Empty" / "notes.txt").write_text("nothing here", encoding="utf-8")
    _legacy_scheme(legacy, "Cream Autumn")

    found = palettes.discover(legacy=legacy)

    assert [entry.name for entry in found.of_origin(Origin.LEGACY)] == ["Cream Autumn"]
    assert any("Empty: holds no palette file" in note for note in found.skipped)


def test_a_symlinked_legacy_palette_is_refused(legacy: Path, tmp_path: Path) -> None:
    """A symlink would let a file outside the scheme directory define the scheme."""
    elsewhere = _write(tmp_path / "elsewhere.json", _document())
    (legacy / "Linked").mkdir()
    (legacy / "Linked" / "Linked.json").symlink_to(elsewhere)

    found = palettes.discover(legacy=legacy)

    assert found.of_origin(Origin.LEGACY) == ()
    assert any("Linked.json is a symlink" in note for note in found.skipped)


@pytest.mark.parametrize("kind", ["symlink", "fifo"])
def test_custom_palette_special_files_are_reported_without_being_read(
    directories: tuple[Path, Path], tmp_path: Path, kind: str
) -> None:
    custom, community = directories
    candidate = custom / "Unsafe.json"
    if kind == "symlink":
        outside = _write(tmp_path / "outside.json", _document())
        candidate.symlink_to(outside)
    else:
        os.mkfifo(candidate)

    found = palettes.discover(custom=custom, community=community, legacy=tmp_path / "none")

    assert found.find(Origin.CUSTOM, "Unsafe") is None
    assert any("Unsafe.json" in note for note in found.skipped)


def test_a_symlinked_legacy_scheme_directory_is_refused(legacy: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "Outside.json", _document())
    (legacy / "Outside").symlink_to(outside, target_is_directory=True)

    found = palettes.discover(legacy=legacy)

    assert found.of_origin(Origin.LEGACY) == ()
    assert any("Outside: is a symlink" in note for note in found.skipped)


def test_stray_files_beside_the_legacy_scheme_directories_are_ignored(legacy: Path) -> None:
    (legacy / "README").write_text("not a scheme", encoding="utf-8")
    _write(legacy / "Loose.json", _document())
    _legacy_scheme(legacy, "One Dark Two")

    found = palettes.discover(legacy=legacy)

    assert [entry.name for entry in found.of_origin(Origin.LEGACY)] == ["One Dark Two"]
    assert found.skipped == ()


def test_an_oversized_legacy_palette_is_skipped(legacy: Path) -> None:
    padded = _document()
    padded["padding"] = "x" * (2 * 256 * 1024)
    _write(legacy / "Huge" / "Huge.json", padded)

    found = palettes.discover(legacy=legacy)

    assert found.of_origin(Origin.LEGACY) == ()
    assert any("limit" in note for note in found.skipped)


def test_legacy_discovery_is_bounded(legacy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(palettes, "MAX_ENTRIES", 2)
    for index in range(4):
        _legacy_scheme(legacy, f"P{index}")

    found = palettes.discover(legacy=legacy)

    assert len(found.of_origin(Origin.LEGACY)) == 2
    assert any("stopped at 2 palettes" in note for note in found.skipped)


def test_legacy_palettes_are_readable_but_neither_applicable_nor_writable(legacy: Path) -> None:
    """Noctalia 5.x does not read this layout, so an apply would be a broken promise."""
    _legacy_scheme(legacy, "Oasis Abyss")
    entry = palettes.discover(legacy=legacy).of_origin(Origin.LEGACY)[0]

    assert not entry.origin.is_applicable
    assert not entry.origin.is_writable
    assert not entry.is_editable
    assert entry.for_mode("dark") is not None
    with pytest.raises(PaletteWriteError):
        palettes.target_for(entry)


def test_every_other_origin_stays_applicable() -> None:
    applicable = {origin for origin in Origin if origin.is_applicable}
    assert applicable == {Origin.BUILTIN, Origin.COMMUNITY, Origin.CUSTOM}


def test_duplicating_a_legacy_palette_is_how_it_comes_forward(
    legacy: Path, directories: tuple[Path, Path]
) -> None:
    custom, _ = directories
    original = _legacy_scheme(legacy, "NaySayer", stem="Naysayer")
    before = original.read_bytes()

    entry = palettes.discover(legacy=legacy).of_origin(Origin.LEGACY)[0]
    copy = palettes.duplicate(entry, entry.name, directory=custom)

    assert copy.origin is Origin.CUSTOM
    assert copy.path == custom / "NaySayer.json"
    assert original.read_bytes() == before


# -- names ---------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "../../.config/noctalia/palettes/evil",
        "sub/dir",
        "back\\slash",
        ".hidden",
        "",
        "   ",
        "with\nnewline",
        "nul\x00byte",
        "x" * 65,
    ],
)
def test_names_that_could_escape_the_directory_are_refused(name: str) -> None:
    with pytest.raises(PaletteWriteError):
        palettes.validate_name(name)


def test_a_refused_name_never_reaches_the_filesystem(tmp_path: Path) -> None:
    custom = tmp_path / "palettes"
    custom.mkdir()
    outside = tmp_path / "escape.json"

    with pytest.raises(PaletteWriteError):
        palettes.write_custom("../escape", _document(), custom)

    assert not outside.exists()
    assert list(custom.iterdir()) == []


def test_accepted_names_stay_inside_the_directory(tmp_path: Path) -> None:
    target = palettes.custom_path("Osaka jade (mine)", tmp_path)
    assert target.parent == tmp_path
    assert target.name == "Osaka jade (mine).json"


# -- writing -------------------------------------------------------------


def test_writing_a_custom_palette_round_trips(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    entry = palettes.write_custom("Mine", _document(), custom)

    assert entry.origin is Origin.CUSTOM
    assert entry.path == custom / "Mine.json"
    assert entry.is_editable
    assert palettes.discover(custom=custom, community=community).find(Origin.CUSTOM, "Mine")


def test_writing_leaves_no_temporary_behind(directories: tuple[Path, Path]) -> None:
    custom, _ = directories
    palettes.write_custom("Mine", _document(), custom)
    assert [path.name for path in custom.iterdir()] == ["Mine.json"]


def test_writing_ignores_the_predictable_legacy_temporary_symlink(tmp_path: Path) -> None:
    custom = tmp_path / "custom"
    custom.mkdir()
    target = custom / "Mine.json"
    sentinel = tmp_path / "outside"
    sentinel.write_text("do not overwrite", encoding="utf-8")
    legacy_temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    legacy_temporary.symlink_to(sentinel)

    palettes.write_custom("Mine", _document(), custom)

    assert target.is_file()
    assert sentinel.read_text(encoding="utf-8") == "do not overwrite"
    assert legacy_temporary.is_symlink()


def test_a_document_that_would_not_parse_is_never_written(directories: tuple[Path, Path]) -> None:
    custom, _ = directories
    with pytest.raises(PaletteError):
        palettes.write_custom("Mine", {"dark": {"mPrimary": "nonsense"}, "light": {}}, custom)
    assert list(custom.iterdir()) == []


def test_an_edit_that_would_outgrow_the_palette_reader_is_never_written(
    directories: tuple[Path, Path],
) -> None:
    """An edit keeps every field of its source. A compact source within the
    reader's MAX_PALETTE_BYTES can grow past it once written indented, and
    this app then could not read it back. It is refused, nothing written."""
    custom, community = directories
    source = _document() | {"notes": [[0]] * 60_000}
    compact = json.dumps(source, separators=(",", ":"))
    assert len(compact.encode()) < MAX_PALETTE_BYTES < len(json.dumps(source, indent=2))
    source_path = community / "Roomy.json"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text(compact, encoding="utf-8")
    roomy = palettes.discover(custom=custom, community=community).find(Origin.COMMUNITY, "Roomy")
    assert roomy is not None, "the compact source reads back"

    with pytest.raises(PaletteError, match="this version can read back"):
        palettes.write_custom("Mine", source, custom)

    assert list(custom.iterdir()) == []


def test_an_edit_preserves_everything_it_does_not_touch(directories: tuple[Path, Path]) -> None:
    custom, _ = directories
    entry = palettes.write_custom("Mine", _document(), custom)

    document = palettes.read_document(entry.path or Path())
    edited = palettes.with_overrides(document, {"dark": {"mPrimary": "#ff0000"}})
    palettes.save_edits(entry, edited, opened=document)

    written = palettes.read_document(custom / "Mine.json")
    dark = written["dark"]
    assert isinstance(dark, dict)
    assert dark["mPrimary"] == "#ff0000"
    # The keys we do not model survive an edit untouched.
    assert dark["mHover"] == _VARIANT["mHover"]
    assert dark["terminal"] == _VARIANT["terminal"]
    assert written["light"] == _VARIANT


def test_overrides_refuse_keys_outside_the_editable_set() -> None:
    with pytest.raises(PaletteWriteError):
        palettes.with_overrides(_document(), {"dark": {"mSomethingElse": "#ffffff"}})


def test_editable_keys_are_exactly_what_overrides_accept() -> None:
    document = _document()
    overrides: dict[Mode, dict[str, str]] = {
        "dark": {key: "#123456" for key, _ in palettes.EDITABLE_KEYS}
    }
    updated = palettes.with_overrides(document, overrides)
    dark = updated["dark"]
    assert isinstance(dark, dict)
    assert all(dark[key] == "#123456" for key, _ in palettes.EDITABLE_KEYS)


# -- read-only enforcement -----------------------------------------------


def test_builtin_and_community_palettes_have_no_writable_target(
    directories: tuple[Path, Path],
) -> None:
    custom, community = directories
    _write(community / "Oxocarbon.json", _document())
    found = palettes.discover(custom=custom, community=community)

    for origin in (Origin.BUILTIN, Origin.COMMUNITY):
        entry = found.of_origin(origin)[0]
        assert not entry.origin.is_writable
        assert not entry.is_editable
        with pytest.raises(PaletteWriteError):
            palettes.target_for(entry)


def _opened_and_edited(entry: palettes.PaletteEntry) -> tuple[dict[str, object], dict[str, object]]:
    assert entry.path is not None
    opened = palettes.read_document(entry.path)
    return opened, palettes.with_overrides(opened, {"dark": {"mPrimary": "#ff0000"}})


def test_an_edit_is_not_saved_over_a_file_changed_since_it_was_opened(
    directories: tuple[Path, Path],
) -> None:
    """An editor holds the whole document from when it opened. Saving rewrites the
    file from it, so what another program wrote there since would be undone."""
    custom, _ = directories
    entry = palettes.write_custom("Mine", _document(), custom)
    opened, edited = _opened_and_edited(entry)
    theirs = _document(mPrimary="#abcdef") | {"terminal": {"note": "theirs"}}
    _write(custom / "Mine.json", theirs)
    before = (custom / "Mine.json").read_bytes()

    with pytest.raises(palettes.PaletteChangedError) as refused:
        palettes.save_edits(entry, edited, opened=opened)

    assert str(refused.value) == (
        "Mine changed on disk since it was opened, and saving would undo that change; "
        "open it again to edit it as it is now"
    )
    assert (custom / "Mine.json").read_bytes() == before
    assert sorted(path.name for path in custom.iterdir()) == ["Mine.json"]


def test_an_edit_is_saved_over_the_same_document_spelled_another_way(
    directories: tuple[Path, Path],
) -> None:
    custom, _ = directories
    entry = palettes.write_custom("Mine", _document(), custom)
    opened, edited = _opened_and_edited(entry)
    (custom / "Mine.json").write_text(json.dumps(opened, sort_keys=True), encoding="utf-8")

    palettes.save_edits(entry, edited, opened=opened)

    assert palettes.read_document(custom / "Mine.json") == edited


def test_an_edit_is_not_saved_over_a_file_that_can_no_longer_be_read(
    directories: tuple[Path, Path],
) -> None:
    """What it holds now is not known, so it is left alone."""
    custom, _ = directories
    entry = palettes.write_custom("Mine", _document(), custom)
    opened, edited = _opened_and_edited(entry)
    (custom / "Mine.json").write_text("{ half a palette", encoding="utf-8")

    with pytest.raises(palettes.PaletteChangedError, match="could not be read back"):
        palettes.save_edits(entry, edited, opened=opened)

    assert (custom / "Mine.json").read_text(encoding="utf-8") == "{ half a palette"


def test_an_edit_puts_back_a_palette_whose_file_is_gone(directories: tuple[Path, Path]) -> None:
    """Nothing is there to lose."""
    custom, _ = directories
    entry = palettes.write_custom("Mine", _document(), custom)
    opened, edited = _opened_and_edited(entry)
    (custom / "Mine.json").unlink()

    palettes.save_edits(entry, edited, opened=opened)

    assert palettes.read_document(custom / "Mine.json") == edited


def test_saving_over_a_community_palette_leaves_the_file_alone(
    directories: tuple[Path, Path],
) -> None:
    custom, community = directories
    original = _write(community / "Oxocarbon.json", _document())
    before = original.read_bytes()

    found = palettes.discover(custom=custom, community=community)
    entry = found.of_origin(Origin.COMMUNITY)[0]
    with pytest.raises(PaletteWriteError):
        palettes.save_edits(entry, _document(mPrimary="#ff0000"), opened=_document())

    assert original.read_bytes() == before


def test_duplicating_a_read_only_palette_is_the_way_in(
    directories: tuple[Path, Path],
) -> None:
    custom, community = directories
    original = _write(community / "Oxocarbon.json", _document())
    before = original.read_bytes()

    found = palettes.discover(custom=custom, community=community)
    entry = found.of_origin(Origin.COMMUNITY)[0]
    copy = palettes.duplicate(
        entry, "Oxocarbon mine", overrides={"dark": {"mPrimary": "#ff0000"}}, directory=custom
    )

    assert copy.origin is Origin.CUSTOM
    assert copy.path == custom / "Oxocarbon mine.json"
    assert copy.colours is not None
    assert copy.colours.dark["primary"].hex == "#ff0000"
    assert original.read_bytes() == before


def test_duplicating_a_builtin_fails_because_there_is_no_file() -> None:
    entry = palettes.PaletteEntry(name="Nord", origin=Origin.BUILTIN, path=None, colours=None)
    with pytest.raises(PaletteWriteError):
        palettes.duplicate(entry, "Nord mine")


# -- round trip through the canonical token set --------------------------


def test_a_generated_pair_can_be_saved_as_a_palette_file(
    directories: tuple[Path, Path],
) -> None:
    """The way back out: keep a scheme preview as a named palette."""
    custom, _ = directories
    pair = palettes.parse_document(json.dumps(_document()))

    document = palettes.document_from_pair(pair)
    entry = palettes.write_custom("Round trip", document, custom)

    assert entry.colours is not None
    for token in ("primary", "surface", "outline", "terminal_normal_red"):
        assert entry.colours.dark[token] == pair.dark[token]


def test_a_failed_link_names_the_temporary_file_never_its_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new palette is linked in from an unnamed temporary file through this
    process's descriptor; when the link fails (no space left, as the kernel would
    say it), the error says "a temporary file", not ``/proc/self/fd/N`` (nor the
    folder stand-in: it isn't a folder)."""
    real_link = os.link

    def no_space(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
        if str(source).startswith("/proc/self/fd/"):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(source), None, str(target))
        real_link(source, target, *args, **kwargs)

    monkeypatch.setattr(os, "link", no_space)
    with pytest.raises(palettes.PaletteWriteError) as raised:
        palettes.write_custom("Mine", _document())

    said = str(raised.value)
    # Failed on 67e9c57: "... No space left on device: '/proc/self/fd/<n>' -> ...".
    assert "/proc/" not in said, said
    assert file_io.DESCRIPTOR_STAND_IN not in said, said
    assert "'a temporary file' -> " in said, said


# -- format 2, which Noctalia 5.8 writes ---------------------------------


def _format_2() -> dict[str, Any]:
    """`_document` as Noctalia 5.8 spells it: other names, a version, and no shadow."""
    variant = {
        "primary": "#1E9177",
        "on_primary": "#B8C8C4",
        "secondary": "#167A63",
        "on_secondary": "#B8C8C4",
        "tertiary": "#26A589",
        "on_tertiary": "#B8C8C4",
        "error": "#933636",
        "on_error": "#B8C8C4",
        "surface": "#081512",
        "on_surface": "#A6B5B1",
        "surface_container": "#0F251F",
        "on_surface_variant": "#99A8A4",
        "outline_variant": "#1B6352",
        "hover": "#26A589",
        "on_hover": "#B8C8C4",
        "terminal": {
            "foreground": "#dadada",
            "background": "#141b1e",
            "cursor": "#dadada",
            "cursor_text": "#141b1e",
            "selection_fg": "#dadada",
            "selection_bg": "#141b1e",
            "normal": _VARIANT["terminal"]["normal"],
            "bright": _VARIANT["terminal"]["bright"],
        },
    }
    return {"version": 2, "base": "Osaka jade", "dark": variant, "light": dict(variant)}


@pytest.mark.parametrize("document", [_document, _format_2])
def test_a_palette_without_a_light_variant_is_dark_in_both(
    document: Callable[[], dict[str, Any]], directories: tuple[Path, Path]
) -> None:
    custom, community = directories
    dark_only = document()
    del dark_only["light"]

    pair = palettes.parse_document(json.dumps(dark_only))
    assert pair.light.colours == pair.dark.colours
    assert pair.dark["primary"].hex == "#1e9177"

    entry = palettes.load_entry(_write(community / "Night.json", dark_only), Origin.COMMUNITY)
    palettes.duplicate(
        entry, "Mine", overrides={"light": {"mSurface": "#ffffff"}}, directory=custom
    )
    written = json.loads((custom / "Mine.json").read_text(encoding="utf-8"))
    assert written["light"] == written["dark"] | {"mSurface": "#ffffff"}


@pytest.mark.parametrize("dark", [{}, {"primary": None}])
def test_a_format_2_palette_without_colours_is_refused(dark: dict[str, object]) -> None:
    with pytest.raises(palettes.PaletteError, match="dark variant defines no recognised colours"):
        palettes.parse_document(json.dumps({"version": 2, "dark": dark, "light": {}}))


def test_a_format_2_palette_reads_like_the_same_palette_in_format_1(tmp_path: Path) -> None:
    black = {"mShadow": "#000000"}
    same = {"base": "Osaka jade", "dark": _VARIANT | black, "light": _VARIANT | black}

    assert palettes.read_document(_write(tmp_path / "New.json", _format_2())) == same
    assert palettes.parse_document(json.dumps(_format_2())) == palettes.parse_document(
        json.dumps(same)
    )


def test_a_format_2_palette_can_be_edited_and_copied(directories: tuple[Path, Path]) -> None:
    custom, community = directories
    source = _write(community / "Osaka%20jade.json", _format_2())
    entry = palettes.load_entry(source, Origin.COMMUNITY)

    copy = palettes.duplicate(
        entry, "Mine", overrides={"dark": {"mSurfaceVariant": "#ff0000"}}, directory=custom
    )

    written = json.loads((custom / "Mine.json").read_text(encoding="utf-8"))
    assert "version" not in written, "a file without a version is format 1, for every Noctalia 5"
    assert written["dark"]["mSurfaceVariant"] == "#ff0000"
    assert not set(written["dark"]) & {"surface_container", "surface"}
    assert copy.colours is not None
    assert copy.colours.dark.colours["surface_container"].hex == "#ff0000"


def test_a_newer_palette_format_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "Newer.json", _format_2() | {"version": 3})
    with pytest.raises(PaletteError, match="format 3"):
        palettes.read_document(path)
