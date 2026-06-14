from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Integrators.Chaos_R.chaosr_game import ChaosRGame, PatchPackagingError


def build_paths(tmp_path: Path) -> dict:
    project_path = tmp_path / "project"
    rawtext_path = project_path / "RawText"
    text_path = project_path / "Text"
    translated_path = project_path / "TranslatedFiles"
    for path in (project_path, rawtext_path, text_path, translated_path):
        path.mkdir(parents=True, exist_ok=True)

    return {
        "project_path": str(project_path),
        "rawtext_directory": str(rawtext_path),
        "text_directory": str(text_path),
        "translated_files_directory": str(translated_path),
    }


def build_game(tmp_path: Path) -> ChaosRGame:
    paths = build_paths(tmp_path)
    game = ChaosRGame(paths=paths, name="Chaos_R")
    game.directory = str(tmp_path / "game")
    game.post_init()
    return game


def write_translated_file(game: ChaosRGame, relative_path: str, text: str = "script") -> Path:
    file_path = Path(game.translated_files_directory) / relative_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(text, encoding="utf_8")
    return file_path


def install_successful_fake_packer(monkeypatch, calls):
    def fake_run_xp3_packer(xp3_packer, input_directory):
        calls.append(Path(input_directory))
        Path(f"{input_directory}.xp3").write_bytes(b"xp3")
        return SimpleNamespace(returncode=0, stdout=b"packed", stderr=b"")

    monkeypatch.setattr(ChaosRGame, "run_xp3_packer", staticmethod(fake_run_xp3_packer))


def test_safe_patch_stages_all_script_like_files_flat_at_patch_root(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.set_patch_archive_name("custom_patch.xp3")
    managed_files = [
        "scripts/a.func",
        "k_scenario/01_main/verse001.ks",
        "data/system/words.txt",
        "data/system/config.ini",
        "tables/choices.csv",
        "data/system/Initialize.tjs",
        "plugin/plugin.asd",
    ]
    for relative_path in managed_files:
        write_translated_file(game, relative_path, text=relative_path)
    write_translated_file(game, "image/background.png", text="not managed")

    packer_calls = []
    install_successful_fake_packer(monkeypatch, packer_calls)

    archive_path = Path(game.pack_patchxp3())
    staging_directory = Path(game.get_patch_staging_directory())

    assert archive_path == Path(game.game_resources_directory) / "PatchPackage" / "custom_patch.xp3"
    assert archive_path.read_bytes() == b"xp3"
    assert packer_calls == [staging_directory]
    assert sorted(path.name for path in staging_directory.iterdir()) == sorted(
        Path(relative_path).name for relative_path in managed_files
    )
    assert all(path.parent == staging_directory for path in staging_directory.iterdir())
    assert not (staging_directory / "background.png").exists()


def test_from_pythonfile_loads_patch_archive_name_and_packaging_mode(tmp_path):
    paths = build_paths(tmp_path)
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    (game_dir / "data.xp3").write_bytes(b"xp3")
    definition = tmp_path / "game_definition.py"
    definition.write_text(
        "\n".join(
            [
                'GAME_NAME = "CHAOSVERSEE"',
                f"DIRECTORY = {str(game_dir)!r}",
                'GAME_ENGINE = "ChaosR"',
                'XP3_FILE_LIST = ["data.xp3"]',
                'PATCH_ARCHIVE_NAME = "CHAOS_VERSE_patch.xp3"',
                'PACKAGING_MODE = "full-repack"',
            ]
        ),
        encoding="utf_8",
    )

    game = ChaosRGame.from_pythonfile(paths=paths, python_file=str(definition))

    assert game.patch_archive_name == "CHAOS_VERSE_patch.xp3"
    assert game.patching_mode == ChaosRGame.PATCHING_MODE_FULL_REPACK


def test_duplicate_patch_storage_name_fails_before_invoking_packer(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    first = write_translated_file(game, "a/dup.ks")
    second = write_translated_file(game, "b/dup.ks")
    packer_calls = []

    def fake_run_xp3_packer(xp3_packer, input_directory):
        packer_calls.append(input_directory)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(ChaosRGame, "run_xp3_packer", staticmethod(fake_run_xp3_packer))

    with pytest.raises(ValueError) as exc_info:
        game.pack_patchxp3()

    message = str(exc_info.value)
    assert "Duplicate patch storage filenames detected" in message
    assert "dup.ks" in message
    assert str(first) in message
    assert str(second) in message
    assert packer_calls == []


def test_patch_packer_failure_reports_stdout_stderr_and_exit_code(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    write_translated_file(game, "scenario.ks")

    def fake_run_xp3_packer(xp3_packer, input_directory):
        return SimpleNamespace(returncode=7, stdout=b"packer stdout", stderr=b"packer stderr")

    monkeypatch.setattr(ChaosRGame, "run_xp3_packer", staticmethod(fake_run_xp3_packer))

    with pytest.raises(PatchPackagingError) as exc_info:
        game.pack_patchxp3()

    message = str(exc_info.value)
    assert "XP3 packer failed" in message
    assert "Exit code: 7" in message
    assert "packer stdout" in message
    assert "packer stderr" in message
    assert str(Path(game.get_patch_archive_path())) in message
    assert "place patch.xp3" not in message


def test_patch_missing_expected_xp3_output_fails(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    write_translated_file(game, "scenario.ks")

    def fake_run_xp3_packer(xp3_packer, input_directory):
        return SimpleNamespace(returncode=0, stdout=b"packed without file", stderr=b"")

    monkeypatch.setattr(ChaosRGame, "run_xp3_packer", staticmethod(fake_run_xp3_packer))

    with pytest.raises(PatchPackagingError) as exc_info:
        game.pack_patchxp3()

    message = str(exc_info.value)
    assert "did not produce the expected patch archive" in message
    assert "packed without file" in message
    assert str(Path(game.get_patch_archive_path())) in message


def test_safe_patch_integration_returns_patch_instruction_without_repack(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.set_patch_archive_name("CHAOS_VERSE_patch.xp3")
    calls = []

    def fake_generate_translated_files(self):
        calls.append("generate")

    def fake_pack_patchxp3(self):
        calls.append("pack_patch")
        return self.get_patch_archive_path()

    def fail_sync(self):
        raise AssertionError("safe patch mode must not sync into the temp unpack tree")

    def fail_repack(self):
        raise AssertionError("safe patch mode must not repack original XP3 archives")

    monkeypatch.setattr(ChaosRGame, "generate_translated_files", fake_generate_translated_files)
    monkeypatch.setattr(ChaosRGame, "pack_patchxp3", fake_pack_patchxp3)
    monkeypatch.setattr(ChaosRGame, "sync_translated_files_to_temp_unpack", fail_sync)
    monkeypatch.setattr(ChaosRGame, "repack_all_files", fail_repack)

    message = game.integrate()

    assert calls == ["generate", "pack_patch"]
    assert "CHAOS_VERSE_patch.xp3" in message
    assert str(Path(game.game_resources_directory) / "PatchPackage") in message
    assert "beside the game executable" in message
    assert "full_repack mode" in message


def test_integration_backfills_legacy_packaging_fields_from_project_definition(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.patching_mode = "patching"
    del game.patch_archive_name

    original_files_directory = Path(game.game_resources_directory) / "OriginalFiles"
    original_files_directory.mkdir()
    (original_files_directory / "game.py").write_text(
        "\n".join(
            [
                'PACKAGING_MODE = "safe_patch"',
                'PATCH_ARCHIVE_NAME = "CHAOS_VERSE_patch.xp3"',
            ]
        ),
        encoding="utf_8",
    )
    calls = []

    def fake_generate_translated_files(self):
        calls.append("generate")

    def fake_pack_patchxp3(self):
        calls.append("pack_patch")
        assert self.patching_mode == ChaosRGame.PATCHING_MODE_SAFE_PATCH
        assert self.patch_archive_name == "CHAOS_VERSE_patch.xp3"
        return self.get_patch_archive_path()

    monkeypatch.setattr(ChaosRGame, "generate_translated_files", fake_generate_translated_files)
    monkeypatch.setattr(ChaosRGame, "pack_patchxp3", fake_pack_patchxp3)

    message = game.integrate()

    assert calls == ["generate", "pack_patch"]
    assert "CHAOS_VERSE_patch.xp3" in message


def test_full_repack_mode_keeps_existing_sync_and_repack_path(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.set_patching_mode("full_repack")
    calls = []

    def fake_generate_translated_files(self):
        calls.append("generate")

    def fake_sync_translated_files_to_temp_unpack(self):
        calls.append("sync")

    def fake_repack_all_files(self):
        calls.append("repack")

    def fail_pack_patchxp3(self):
        raise AssertionError("full_repack mode must not build a patch archive")

    monkeypatch.setattr(ChaosRGame, "generate_translated_files", fake_generate_translated_files)
    monkeypatch.setattr(ChaosRGame, "sync_translated_files_to_temp_unpack", fake_sync_translated_files_to_temp_unpack)
    monkeypatch.setattr(ChaosRGame, "repack_all_files", fake_repack_all_files)
    monkeypatch.setattr(ChaosRGame, "pack_patchxp3", fail_pack_patchxp3)

    message = game.integrate()

    assert calls == ["generate", "sync", "repack"]
    assert game.temp_unpack_directory in message
