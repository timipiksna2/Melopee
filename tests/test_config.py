"""The settings file: whatever is in it, the app starts, and a save never loses what was there."""

import dataclasses
import json
import math
import os
import shutil
import threading
import types

import pytest

from melopee import brand, config
from melopee.config import CHOICES, Config

FIELDS = [f.name for f in dataclasses.fields(Config)]


def load(text: str) -> Config:
    config.CONFIG_PATH.write_text(text, encoding="utf-8")
    return Config.load()


def is_sound(cfg: Config) -> None:
    """Everything the app relies on without looking."""
    for name, allowed in CHOICES.items():
        assert getattr(cfg, name) in allowed, name
    for f in dataclasses.fields(cfg):
        value, default = getattr(cfg, f.name), getattr(Config(), f.name)
        assert not isinstance(value, float) or math.isfinite(value), f.name
        if isinstance(default, (bool, str)):
            assert type(value) is type(default), f.name
        if isinstance(default, list) and f.name != "custom_colors":
            assert len(value) == 6, f.name
    for name in ("led_brightness", "fx_brightness"):
        assert 0 <= getattr(cfg, name) <= 100 and isinstance(getattr(cfg, name), int), name
    for name in ("led_key_bright", "reactive_color_bright", "play_color_bright", "pause_color_bright"):
        assert all(isinstance(v, int) and 0 <= v <= 100 for v in getattr(cfg, name)), name
    assert 0 <= cfg.night_start <= 23 and 0 <= cfg.night_end <= 23 and 0 <= cfg.idle_minutes <= 24 * 60
    for name, size in (("knob_fw", 3), ("window_pos", 2)):
        value = getattr(cfg, name)
        assert value is None or (len(value) == size and all(isinstance(v, int) for v in value)), name
    json.loads(json.dumps(dataclasses.asdict(cfg), allow_nan=False))  # can be saved, as real JSON


def test_round_trip():
    cfg = Config(client_id="abc", led_mode="per_key", led_keys=["#010203"] * 6, window_pos=[-1200, 40],
                 knob_fw=[4000, 700, 12], idle_minutes=15, custom_colors=["#ABCDEF"], update_checked_at=1.5e9)
    cfg.save()
    assert Config.load() == cfg


def test_no_file_gives_the_defaults():
    assert Config.load() == Config()


@pytest.mark.parametrize("value", [
    "[]", "{}", "null", "true", "-1", "7.5", '"2"', '""', "NaN", "Infinity", "-Infinity", "1" + "0" * 400,
    '["#FFFFFF"]', "[[], [], [], [], [], []]", "[NaN, NaN, NaN]", "[Infinity, 1]", "[1e300, 1e300]", "[1, 2, 3]",
    "[NaN, 1, 1, 1, 1, 1]", "[1e300, 1, 1, 1, 1, 1]", "[true, true, true]"])
def test_any_value_in_any_field_leaves_sound_settings(value):
    wrong = {}
    for field in FIELDS:
        try:
            is_sound(load(f'{{"{field}": {value}}}'))
        except Exception as e:  # noqa: BLE001
            wrong[field] = repr(e)
    assert not wrong


@pytest.mark.parametrize("text", ['{"led_mode": []}', '{"led_mode": {}}', '{"led_mode": "disco"}'])
def test_invalid_mode_uses_the_default(text):
    assert load(text).led_mode == Config().led_mode


@pytest.mark.parametrize("version", ['"2"', "[]", "NaN", "null", "-3"])
def test_invalid_version_uses_the_default(version):
    assert load(f'{{"config_version": {version}}}').config_version == Config().config_version


def test_one_bad_value_leaves_the_others_alone():
    cfg = load('{"client_id": "mine", "led_mode": [], "led_brightness": 35, "add_playlist_id": "p1"}')
    assert (cfg.client_id, cfg.led_brightness, cfg.add_playlist_id) == ("mine", 35, "p1")


def test_numbers_out_of_range_go_to_the_nearest_end():
    cfg = load('{"led_brightness": 250, "fx_brightness": -5, "led_key_bright": [150, -1, 50, 50, 50, 50], '
               '"night_start": 25}')
    assert (cfg.led_brightness, cfg.fx_brightness, cfg.led_key_bright, cfg.night_start) == (100, 0, [100, 0, 50, 50, 50, 50], 1)


@pytest.mark.parametrize("content", [b"", b"{", b"[1, 2]", b"\0" * 900, b"\xff\xfe\x00", b'"text"'])
def test_a_damaged_file_is_kept_and_the_app_starts(content):
    config.CONFIG_PATH.write_bytes(content)
    assert Config.load() == Config()
    assert config.CONFIG_PATH.with_suffix(".damaged.json").read_bytes() == content


def test_very_deep_nesting_is_a_damaged_file():
    assert load("[" * 100_000) == Config()


def test_settings_of_a_newer_version_are_not_a_problem():
    cfg = load('{"config_version": 3, "client_id": "x", "something_new": {"a": 1}}')
    assert cfg.client_id == "x"


# ---- from older versions ----

def test_the_old_default_for_cyrillic_was_not_a_choice():
    assert load('{"text_cyrillic": "latin"}').text_cyrillic == "auto"
    assert load('{"config_version": 2, "text_cyrillic": "latin"}').text_cyrillic == "latin"


def test_a_keyboard_that_has_been_working_is_not_asked_about():
    assert load('{"client_id": "x"}').kind_chosen is True
    assert load("{}").kind_chosen is False


@pytest.mark.parametrize("content, lost", [("{", True), ("[]", True), ('{"client_id": "x"}', False), (None, False)])
def test_the_window_can_tell_that_settings_are_missing(content, lost):
    if content is not None:
        config.CONFIG_PATH.write_text(content)
    Config.load()
    assert Config.lost is lost
    Config().save()
    Config.load()
    assert Config.lost is False


@pytest.fixture
def old_folder(monkeypatch):
    monkeypatch.setattr(brand, "OLD_SLUG", "BeforeThat")
    folder = config.APP_DIR.with_name("BeforeThat")
    folder.mkdir()
    (folder / "config.json").write_text('{"client_id": "old"}')
    (folder / "token.json").write_text("{}")
    return folder


def test_settings_and_login_come_over_from_the_old_name(old_folder):
    assert config.bring_over() is True
    assert Config.load().client_id == "old"
    assert config.TOKEN_CACHE.exists()
    assert (old_folder / "config.json").exists(), "the old folder stays as a backup"
    assert config.bring_over() is False, "only once"


def test_settings_under_the_new_name_are_not_replaced(old_folder):
    Config(client_id="new").save()
    assert config.bring_over() is False
    assert Config.load().client_id == "new"


# ---- copies ----

def test_a_copy_shares_nothing_that_can_change():
    """The window changes its settings while the keyboard's thread reads its copy."""
    cfg = Config(knob_fw=[1, 2, 3], window_pos=[4, 5], custom_colors=["#000000"])
    other = cfg.copy()
    assert other == cfg
    for name in FIELDS:
        value = getattr(cfg, name)
        if isinstance(value, list):
            assert getattr(other, name) is not value, name
            value.append("changed")
    assert other.led_keys == Config().led_keys and other.knob_fw == [1, 2, 3]


# ---- saving ----

def test_a_failed_save_leaves_the_old_file(monkeypatch):
    Config(client_id="first").save()

    def full(*_a, **_kw):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(config.os, "fsync", full)
        with pytest.raises(OSError):
            Config(client_id="second").save()
    assert Config.load().client_id == "first"
    assert [p.name for p in config.APP_DIR.iterdir()] == ["config.json"]


def test_a_file_held_by_another_program_for_a_moment_is_no_problem(monkeypatch):
    """Virus scanners and backup programs open files right after they change."""
    Config(client_id="first").save()
    real, tries = config.os.replace, []

    def busy(src, dst):
        tries.append(dst)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(config.os, "replace", busy)
    Config(client_id="second").save()
    assert Config.load().client_id == "second"


def test_settings_that_can_not_be_read_for_a_moment_are_not_lost(monkeypatch):
    Config(client_id="mine").save()
    real, tries = config.Path.read_text, []

    def busy(path, *a, **kw):
        tries.append(path)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
        return real(path, *a, **kw)

    monkeypatch.setattr(config.Path, "read_text", busy)
    assert Config.load().client_id == "mine"


def test_saves_at_the_same_time_leave_one_whole_file():
    def save(k: int) -> None:
        for _ in range(10):
            Config(client_id=str(k) * 500).save()

    threads = [threading.Thread(target=save, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(Config.load().client_id)) == 1
    assert [p.name for p in config.APP_DIR.iterdir()] == ["config.json"]


# ---- a good file that can't be read ----

@pytest.fixture
def locked(monkeypatch):
    """Another program has the settings file open: as long as .till says, reading, moving and replacing it fail."""
    now = [0.0]
    lock = types.SimpleNamespace(till=0.0, now=now)
    monkeypatch.setattr(config, "time", types.SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))

    def unless_locked(do):
        def tried(*args, **kw):
            if now[0] < lock.till and any(str(a) == str(config.CONFIG_PATH) for a in args[:2]):
                raise PermissionError(13, "The process cannot access the file because it is being used by another process")
            return do(*args, **kw)
        return tried

    monkeypatch.setattr(type(config.CONFIG_PATH), "read_text", unless_locked(type(config.CONFIG_PATH).read_text))
    monkeypatch.setattr(os, "replace", unless_locked(os.replace))
    return lock


@pytest.mark.parametrize("seconds", [0.5, 3, 9])
def test_a_backup_program_reads_the_settings_at_sign_in(locked, seconds):
    """After 0.8 s the app went on with its defaults, and the next save wrote them over the good file."""
    Config(client_id="mine").save()
    locked.till = locked.now[0] + seconds
    assert Config.load().client_id == "mine"


def test_settings_that_can_not_be_read_at_all_are_not_overwritten(locked):
    Config(client_id="mine").save()
    good = config.CONFIG_PATH.read_bytes()
    locked.till = locked.now[0] + 60
    cfg = Config.load()
    assert cfg == Config() and locked.now[0] < 15
    with pytest.raises(OSError):
        cfg.save()
    locked.till = 0
    assert config.CONFIG_PATH.read_bytes() == good, "still in its place, for the next start"
    cfg.led_brightness = 7
    cfg.save()
    assert config.CONFIG_PATH.with_suffix(".damaged.json").read_bytes() == good
    assert Config.load().led_brightness == 7
    cfg.save()
    assert config.CONFIG_PATH.with_suffix(".damaged.json").read_bytes() == good, "only the first save moves it"


def test_a_damaged_file_that_can_not_be_moved_yet(locked, monkeypatch):
    config.CONFIG_PATH.write_bytes(b"{ half")
    replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")))
    cfg = Config.load()
    monkeypatch.setattr(os, "replace", replace)
    cfg.save()
    assert config.CONFIG_PATH.with_suffix(".damaged.json").read_bytes() == b"{ half"


def test_a_file_saved_with_an_editor():
    """Some put three bytes in front of UTF-8."""
    config.CONFIG_PATH.write_bytes(b"\xef\xbb\xbf" + b'{"client_id": "mine"}')
    assert Config.load().client_id == "mine"


# ---- the old name again ----

def test_the_old_name_does_not_come_back_after_a_damaged_file(old_folder):
    """The settings and the login of months ago replaced today's."""
    config.CONFIG_PATH.write_bytes(b"{")
    config.TOKEN_CACHE.write_text("of today")
    assert config.bring_over() is False
    Config.load()  # puts it aside, and the PC is turned off before anything is saved
    assert config.bring_over() is False
    assert config.TOKEN_CACHE.read_text() == "of today"


def test_the_login_of_today_stays_when_the_settings_are_deleted(old_folder):
    config.TOKEN_CACHE.write_text("of today")
    config.bring_over()
    assert config.TOKEN_CACHE.read_text() == "of today"


def test_bringing_over_goes_on_after_an_interruption(old_folder, monkeypatch):
    copy = shutil.copy2

    def full(source, to):
        if source.name == "config.json":
            raise OSError(28, "No space left on device")
        return copy(source, to)

    monkeypatch.setattr(shutil, "copy2", full)
    with pytest.raises(OSError):
        config.bring_over()
    monkeypatch.setattr(shutil, "copy2", copy)
    assert config.bring_over() is True
    assert Config.load().client_id == "old" and config.TOKEN_CACHE.exists()
