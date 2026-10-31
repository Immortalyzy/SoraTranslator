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


def test_patch_overrides_preserve_binary_assets_and_bootstrap_overridden_config(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    original = write_translated_file(game, "data/system/Config.tjs", "original config")
    overrides = Path(game.game_resources_directory) / "PatchOverrides"
    config = overrides / "data/system/Config.tjs"
    config.parent.mkdir(parents=True)
    config.write_text("font registration;", encoding="utf_8")
    font = overrides / "fonts/chinese.otf"
    font.parent.mkdir()
    font.write_bytes(b"OTTO\x00\xff\x80")
    (overrides / "addFont.dll").write_bytes(b"MZ\x00\xff")
    install_successful_fake_packer(monkeypatch, [])
    for _ in range(2):
        game.pack_patchxp3()
        staged = Path(game.get_patch_staging_directory())
        assert (staged / "fonts/chinese.otf").read_bytes() == font.read_bytes()
        assert (staged / "addFont.dll").read_bytes() == b"MZ\x00\xff"
        root_config = (staged / "Config.tjs").read_text(encoding="utf_8")
        assert "patch.xp3>fonts/" in root_config
        assert root_config.endswith("font registration;")
        assert "original config" not in root_config
    assert original.read_text(encoding="utf_8") == "original config"


def test_patch_overrides_reject_unsupported_assets(tmp_path):
    game = build_game(tmp_path)
    write_translated_file(game, "scenario.ks")
    overrides = Path(game.game_resources_directory) / "PatchOverrides"
    overrides.mkdir()
    (overrides / "unexpected.exe").write_bytes(b"MZ")
    with pytest.raises(ValueError, match="Unsupported patch override asset"):
        game.build_patch_storage_map(game.select_patch_source_files())


def test_safe_patch_stages_all_script_like_files_with_relative_storage_paths(tmp_path, monkeypatch):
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
    for relative_path in managed_files:
        assert (staging_directory / relative_path).read_text(encoding="utf_8") == relative_path
        assert not (staging_directory / Path(relative_path).name).exists()
    assert not (staging_directory / "background.png").exists()


def test_safe_patch_config_bootstrap_registers_patch_relative_directories(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.set_patch_archive_name("CHAOS_VERSE_patch.xp3")
    config_body = "var config_version = kagVersion;\n"
    write_translated_file(game, "data/system/Config.tjs", text=config_body)
    write_translated_file(game, "data/system/Utils.tjs", text="utils")
    write_translated_file(game, "k_scenario/01_本編/verse_01.ks", text="scenario")
    write_translated_file(game, "k_others/first.ks", text="first")
    packer_calls = []
    install_successful_fake_packer(monkeypatch, packer_calls)

    game.pack_patchxp3()
    staging_directory = Path(game.get_patch_staging_directory())

    assert (staging_directory / "data/system/Config.tjs").read_text(encoding="utf_8") == config_body
    assert (staging_directory / "k_scenario/01_本編/verse_01.ks").read_text(encoding="utf_8") == "scenario"
    root_config = staging_directory / "Config.tjs"
    root_config_text = root_config.read_text(encoding="utf_8")
    assert 'Storages.addAutoPath(System.exePath + "CHAOS_VERSE_patch.xp3>data/system/");' in root_config_text
    assert 'Storages.addAutoPath(System.exePath + "CHAOS_VERSE_patch.xp3>k_others/");' in root_config_text
    assert 'Storages.addAutoPath(System.exePath + "CHAOS_VERSE_patch.xp3>k_scenario/01_本編/");' in root_config_text
    assert root_config_text.endswith(config_body)
    assert not (staging_directory / "verse_01.ks").exists()


def test_safe_patch_config_bootstrap_replays_original_resource_paths(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.set_patch_archive_name("CV_append_01_patch.xp3")
    write_translated_file(game, "data/system/Config.tjs", text="var config_version = kagVersion;\n")
    write_translated_file(
        game,
        "data/system/Initialize.tjs",
        "\n".join(
            [
                'Storages.addAutoPath("g_image2/99_汎用/");',
                'useArchiveIfExists("g_image2.xp3");',
                'if(Storages.isExistentStorage(System.exePath + "g_image2.xp3"))',
                "{",
                '    Storages.addAutoPath(System.exePath  + "g_image2.xp3>99_汎用/");',
                "}",
            ]
        ),
    )
    write_translated_file(game, "k_scenario/01_本編/verse_81.ks", text="scenario")
    packer_calls = []
    install_successful_fake_packer(monkeypatch, packer_calls)

    game.pack_patchxp3()
    root_config_text = (Path(game.get_patch_staging_directory()) / "Config.tjs").read_text(encoding="utf_8")

    assert 'Storages.addAutoPath("g_image2/99_汎用/");' in root_config_text
    assert (
        'if(Storages.isExistentStorage(System.exePath + "g_image2.xp3")) '
        'Storages.addAutoPath(System.exePath + "g_image2.xp3>");'
    ) in root_config_text
    assert (
        'if(Storages.isExistentStorage(System.exePath + "g_image2.xp3")) '
        'Storages.addAutoPath(System.exePath + "g_image2.xp3>99_汎用/");'
    ) in root_config_text


def test_safe_patch_resource_bootstrap_skips_scope_dependent_expressions(tmp_path):
    game = build_game(tmp_path)
    initialize_text = "\n".join(
        [
            'Storages.addAutoPath(arcname + ">");',
            'Storages.addAutoPath(System.exePath + "CHAOS_VERSE_patch" + i + ".xp3>");',
            'Storages.addAutoPath(System.exePath + "movie/");',
            'Storages.addAutoPath("g_image2/99_汎用/");',
        ]
    )

    lines = game.collect_resource_bootstrap_lines(initialize_text)

    assert 'Storages.addAutoPath(System.exePath + "movie/");' in lines
    assert 'Storages.addAutoPath("g_image2/99_汎用/");' in lines
    assert all("arcname" not in line for line in lines)
    assert all('"CHAOS_VERSE_patch" + i' not in line for line in lines)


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


def test_duplicate_patch_storage_path_fails_before_invoking_packer(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    source = write_translated_file(game, "a/dup.ks")
    packer_calls = []

    def fake_run_xp3_packer(xp3_packer, input_directory):
        packer_calls.append(input_directory)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(ChaosRGame, "run_xp3_packer", staticmethod(fake_run_xp3_packer))

    with pytest.raises(ValueError) as exc_info:
        game.build_patch_storage_map([str(source), str(source)])

    message = str(exc_info.value)
    assert "Duplicate patch storage paths detected" in message
    assert "a/dup.ks" in message
    assert str(source) in message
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
