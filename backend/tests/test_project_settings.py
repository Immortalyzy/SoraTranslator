import io
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import project_settings as settings
from Integrators.Chaos_R.chaosr_game import ChaosRGame
from Integrators.Chaos_R.project_output import configure_staging, rename_tree, full_repack, prepare_name_mapping
from .test_chaosr_patch_packaging import build_game, write_translated_file, install_successful_fake_packer
from scriptfile import ScriptFile
from textfile import TextFile
from block import Block


def write_speakers(game, pairs):
    blocks = []
    for i, (original, translated) in enumerate(pairs):
        block = Block(str(i), [])
        block.speaker_original = original
        block.speaker_translated = translated
        block.text_original = 'Dialogue'
        block.text_translated = '对白'
        blocks.append(block)
    table = TextFile.from_blocks(blocks)
    table.generate_textfile(dest=str(Path(game.text_directory)/'dialogue.csv'), replace=True)


def test_infer_names_and_rewrite_result_without_double_replacement(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.source_script_encoding = 'utf-8'
    game.project_settings = settings.defaults(game)
    game.project_settings['names']['mode'] = 'all'
    write_speakers(game, [('香蓮', '香莲'), ('香莲', 'SECOND_PASS')])
    raw = Path(game.rawtext_directory)/'k_others/_sys_names.ks'
    raw.parent.mkdir(parents=True)
    raw.write_text('[macro name="【香蓮】"]', encoding='utf-8')
    game.script_file_list = [SimpleNamespace(script_file_path=str(raw))]
    install_successful_fake_packer(monkeypatch, [])
    for _ in range(2):
        game.generate_translated_files()
        result = Path(game.translated_files_directory)/'k_others/_sys_names.ks'
        assert result.read_text(encoding='utf-8') == '[macro name="【香莲】"]'
        game.pack_patchxp3()
        staged = Path(game.get_patch_staging_directory())/'k_others/_sys_names.ks'
        assert staged.read_text(encoding='utf-8') == result.read_text(encoding='utf-8')


def test_explicit_names_override_inference_and_resolve_conflicts(tmp_path):
    game = build_game(tmp_path)
    game.project_settings = settings.defaults(game)
    write_speakers(game, [('香蓮', '香莲'), ('香蓮', '卡莲')])
    with pytest.raises(ValueError, match='Conflicting speaker'):
        prepare_name_mapping(game)
    game.load_global_name_replacement_mapping = lambda: {'香蓮': '香蓮'}
    assert prepare_name_mapping(game) == {'香蓮': '香蓮'}


def font_bytes(family='Test Chinese'):
    name = family.encode('utf-16-be')
    names = struct.pack('>HHH', 0, 1, 18) + struct.pack('>HHHHHH', 3, 1, 0x409, 1, len(name), 0) + name
    return b'OTTO' + struct.pack('>HHHH', 1, 0, 0, 0) + struct.pack('>4sIII', b'name', 0, 28, len(names)) + names


def test_settings_roundtrip_and_validation(tmp_path):
    game = build_game(tmp_path)
    value = settings.load(game)
    assert value['names']['mode'] == 'protected'
    value['names'].update(mode='all', rename_files=True)
    with pytest.raises(ValueError, match='Full repack'):
        settings.save(game, value)
    value['packing']['mode'] = 'full_repack'
    settings.save(game, value)
    settings.apply(game)
    assert game.patching_mode == 'full_repack'
    assert settings.load(game) == value
    value['packing']['archive_name'] = '../bad.xp3'
    with pytest.raises(ValueError):
        settings.save(game, value)


def test_font_upload_is_local_and_validated(tmp_path):
    game = build_game(tmp_path)
    uploaded = settings.upload_font(game, '../../outside.otf', font_bytes())
    path = settings.font_asset_path(game, uploaded['asset'])
    assert path.read_bytes() == font_bytes()
    assert uploaded['family'] == 'Test Chinese'
    with pytest.raises(ValueError):
        settings.upload_font(game, 'fake.ttf', b'not a font')
    with pytest.raises(ValueError):
        settings.font_asset_path(game, '../outside.otf')
    value = settings.defaults(game)
    value['font'].update(mode='replace', asset=uploaded['asset'], family='Wrong')
    with pytest.raises(ValueError, match='family'):
        settings.save(game, value)


@pytest.mark.parametrize('mode,expected', [
    ('off', '[macro name="【Alice】"][img_c storage="Alice.png"]'),
    ('protected', '[macro name="【艾丽丝】"][img_c storage="Alice.png"]'),
    ('all', '[macro name="【艾丽丝】"][img_c storage="艾丽丝.png"]'),
])
def test_policy_applies_after_overrides(tmp_path, monkeypatch, mode, expected):
    game = build_game(tmp_path)
    game.project_settings = settings.defaults(game)
    game.project_settings['names']['mode'] = mode
    game.load_global_name_replacement_mapping = lambda: {'Alice': '艾丽丝'}
    write_translated_file(game, 'k_others/names.ks', 'stale source')
    override = Path(game.game_resources_directory)/'PatchOverrides/k_others/names.ks'
    override.parent.mkdir(parents=True)
    override.write_text('[macro name="【Alice】"][img_c storage="Alice.png"]', encoding='utf-8')
    install_successful_fake_packer(monkeypatch, [])
    game.pack_patchxp3()
    assert (Path(game.get_patch_staging_directory())/'k_others/names.ks').read_text(encoding='utf-8') == expected
    assert override.read_text(encoding='utf-8').startswith('[macro name="【Alice】"]')


def test_rename_collision_does_not_modify_sources(tmp_path):
    (tmp_path/'Alice.png').write_bytes(b'A')
    (tmp_path/'Bob.png').write_bytes(b'B')
    with pytest.raises(ValueError, match='collision'):
        rename_tree(tmp_path, {'Alice': 'Bob'})
    assert (tmp_path/'Alice.png').read_bytes() == b'A'
    assert (tmp_path/'Bob.png').read_bytes() == b'B'
    with pytest.raises(ValueError, match='invalid filename'):
        rename_tree(tmp_path, {'Alice': '../escape'})


def test_font_is_packaged_and_config_registers_it(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    uploaded = settings.upload_font(game, 'font.otf', font_bytes())
    game.project_settings = settings.defaults(game)
    game.project_settings['font'].update(mode='replace', asset=uploaded['asset'], family=uploaded['family'], fix_clipping=False)
    write_translated_file(game, 'data/system/Config.tjs', ';userFace = "ＭＳ Ｐゴシック";\n;defaultFontSize = 24;')
    install_successful_fake_packer(monkeypatch, [])
    game.pack_patchxp3()
    stage = Path(game.get_patch_staging_directory())
    assert (stage/'sora-font'/uploaded['asset']).read_bytes() == font_bytes()
    config = (stage/'Config.tjs').read_text(encoding='utf-8')
    assert 'System.addFont' in config and 'Test Chinese' in config
    assert 'defaultFontSize = 28' in config


def test_full_repack_renames_media_outside_original_script_list(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    game.project_settings = settings.defaults(game)
    game.project_settings['names'].update(mode='all', rename_files=True)
    game.project_settings['packing']['mode'] = 'full_repack'
    game.load_global_name_replacement_mapping = lambda: {'Alice': '艾丽丝'}
    game.original_encoding = 'utf-8'
    original = Path(game.directory)
    original.mkdir(exist_ok=True)
    (original/'data.xp3').write_bytes(b'data original')
    (original/'s_voice.xp3').write_bytes(b'voice original')
    game.xp3_file_list = [str(original/'data.xp3')]
    write_translated_file(game, 'data/names.ks', '[macro name="【Alice】"]')
    packed = {}
    def fake_packer(_, path):
        path = Path(path)
        if path.is_file():
            folder = path.with_suffix('')
            folder.mkdir()
            (folder/('Alice.ogg' if path.stem == 's_voice' else 'names.ks')).write_bytes(
                b'voice bytes' if path.stem == 's_voice' else b'original script')
        else:
            packed[path.name] = {f.relative_to(path).as_posix(): f.read_bytes() for f in path.rglob('*') if f.is_file()}
            path.with_suffix('.xp3').write_bytes(b'packed')
        return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')
    monkeypatch.setattr(game, 'run_xp3_packer', fake_packer)
    full_repack(game)
    assert packed['s_voice']['艾丽丝.ogg'] == b'voice bytes'
    assert '艾丽丝' in packed['data']['names.ks'].decode('utf-8')
    assert (original/'s_voice.xp3').read_bytes() == b'voice original'
    assert (original/'data.xp3').read_bytes() == b'data original'


def test_settings_api_persists_and_uploads(tmp_path, monkeypatch):
    import app as api
    game = build_game(tmp_path)
    project = SimpleNamespace(game=game, game_engine='ChaosR')
    monkeypatch.setattr(api.Project, 'from_pickle', lambda _: project)
    client = api.app.test_client()
    response = client.post('/project_settings', json={'project_file_path': 'project'})
    assert response.status_code == 200
    value = response.json['settings']
    value['names']['mode'] = 'all'
    assert client.post('/project_settings', json={'project_file_path': 'project', 'settings': value}).status_code == 200
    assert settings.load(game)['names']['mode'] == 'all'
    response = client.post('/project_font', data={'project_file_path': 'project', 'font': (io.BytesIO(font_bytes()), 'font.otf')})
    assert response.status_code == 200
    assert response.json['family'] == 'Test Chinese'


def test_off_preserves_translations_in_memory(tmp_path):
    block = SimpleNamespace(speaker_original='Alice', speaker_translated='艾丽丝')
    def generate():
        block.block_content_translated = [block.speaker_translated + ': translated dialogue']
    block.generate_full_rawblock = generate
    script = ScriptFile.__new__(ScriptFile)
    script.blocks = [block]
    script.translated_script_file_path = ''
    destination = tmp_path/'script.ks'
    script.generate_translated_rawfile(str(destination), replace_names=False)
    assert destination.read_text(encoding='utf-8') == 'Alice: translated dialogue'
    assert block.speaker_translated == '艾丽丝'


def test_settings_override_game_definition_at_integration(tmp_path, monkeypatch):
    game = build_game(tmp_path)
    definition = Path(game.game_resources_directory)/'OriginalFiles/game.py'
    definition.parent.mkdir()
    definition.write_text('PACKAGING_MODE = "full_repack"\nPATCH_ARCHIVE_NAME = "old.xp3"', encoding='utf-8')
    value = settings.defaults(game)
    value['packing'].update(mode='safe_patch', archive_name='chosen.xp3')
    settings.save(game, value)
    monkeypatch.setattr(game, 'generate_translated_files', lambda: None)
    monkeypatch.setattr(game, 'pack_patchxp3', lambda: game.get_patch_archive_path())
    assert 'chosen.xp3' in game.integrate()
    assert game.patching_mode == 'safe_patch'


def test_disabled_font_bypasses_only_owned_overrides(tmp_path):
    game = build_game(tmp_path)
    original = write_translated_file(game, 'data/system/Config.tjs', 'original')
    root = Path(game.game_resources_directory)
    override = root/'PatchOverrides/data/system/Config.tjs'
    override.parent.mkdir(parents=True)
    override.write_text('old font bootstrap', encoding='utf-8')
    (root/'PatchOverrides/custom.tjs').write_text('manual change', encoding='utf-8')
    (root/'PatchPackage').mkdir()
    (root/'PatchPackage/font-patch-manifest.json').write_text(json.dumps({
        'font_family': 'Noto Sans CJK SC', 'overridden_scripts': ['data/system/Config.tjs'], 'assets_sha256': {}}))
    game.project_settings = settings.defaults(game)
    game.project_settings['font']['mode'] = 'disabled'
    mapping = game.build_patch_storage_map(game.select_patch_source_files())
    assert str(original) in mapping and str(override) not in mapping
    assert 'custom.tjs' in mapping.values()


def test_engine_rejects_unavailable_features(tmp_path):
    game = SimpleNamespace(game_resources_directory=str(tmp_path), target_encoding='gbk')
    value = settings.defaults(game)
    assert value['packing']['mode'] == 'full_repack'
    value['names']['mode'] = 'all'
    assert settings.validate(game, value)['names']['mode'] == 'all'
    value['names']['rename_files'] = True
    with pytest.raises(ValueError, match='engine'):
        settings.validate(game, value)
