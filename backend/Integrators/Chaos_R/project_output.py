"""Project settings applied to disposable output, never original game assets."""
import json
import hashlib
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

from global_name_replacement import apply_name_replacement_to_text
from project_settings import font_asset_path
from .name_replacement import apply_chaosr_name_replacement_to_text
from textfile import TextFile
from global_name_replacement import is_global_name_replacement_file


def prepare_name_mapping(game):
    """Use consistent translated speakers unless the explicit table overrides them."""
    explicit = game.load_global_name_replacement_mapping()
    candidates = {}
    if game.project_settings['names']['mode'] != 'off':
        for path in Path(game.text_directory).rglob('*.csv'):
            if is_global_name_replacement_file(str(path)):
                continue
            for block in TextFile.from_textfile(str(path)).blocks:
                source = block.speaker_original.strip()
                target = block.speaker_translated.strip()
                if source and target and source != target and source not in explicit:
                    candidates.setdefault(source, set()).add(target)
    ambiguous = {source: sorted(targets) for source, targets in candidates.items() if len(targets) > 1}
    if ambiguous:
        details = '; '.join(f'{source}: {", ".join(targets)}' for source, targets in ambiguous.items())
        raise ValueError('Conflicting speaker translations. Set explicit Global Name Replacement entries for: ' + details)
    mapping = {source: next(iter(targets)) for source, targets in candidates.items()}
    mapping.update(explicit)
    game._output_name_mapping = mapping
    return mapping


def output_name_mapping(game):
    if not hasattr(game, '_output_name_mapping'):
        return prepare_name_mapping(game)
    return game._output_name_mapping


def name_signature(game):
    return json.dumps([game.project_settings['names']['mode'], output_name_mapping(game)], sort_keys=True, ensure_ascii=False)


def already_named(game, source):
    record = getattr(game, '_name_replacement_outputs', {})
    return (record.get('signature') == name_signature(game) and
            record.get('hashes', {}).get(str(Path(source).resolve())) == hashlib.sha256(Path(source).read_bytes()).hexdigest())


def read_script(path, encoding):
    data = Path(path).read_bytes()
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16').replace('\r\n', '\n')
    if data.startswith(b'\xef\xbb\xbf'):
        return data.decode('utf-8-sig').replace('\r\n', '\n')
    return data.decode(encoding).replace('\r\n', '\n')


def read_source(game, path):
    encoding = game.target_encoding
    if Path(path).resolve().is_relative_to((Path(game.game_resources_directory)/'PatchOverrides').resolve()):
        encoding = getattr(game, 'source_script_encoding', encoding)
    return read_script(path, encoding)


def legacy_font_paths(game):
    if getattr(game, 'project_settings', {}).get('font', {}).get('mode', 'keep') == 'keep':
        return set()
    manifest = Path(game.game_resources_directory) / 'PatchPackage/font-patch-manifest.json'
    if not manifest.exists():
        return set()
    data = json.loads(manifest.read_text(encoding='utf-8'))
    # Only the known earlier font-builder manifest owns these overrides.
    if data.get('font_family') != 'Noto Sans CJK SC' or 'assets_sha256' not in data:
        return set()
    return set(data['overridden_scripts']) | {
        name if name == 'addFont.dll' else 'fonts/' + name for name in data['assets_sha256']
    }


def name_transform(game, text):
    mode = game.project_settings['names']['mode']
    if mode == 'off':
        return text
    mapping = output_name_mapping(game)
    transform = apply_chaosr_name_replacement_to_text if mode == 'protected' else apply_name_replacement_to_text
    return transform(text, mapping)


def clipping_fix(text):
    if 'getLineLayerBottomPadding' in text:
        return text
    changes = {
        'function getLineLayerTopOffset()':
            'function getLineLayerBottomPadding(size = void)\n\t{\n'
            '\t\tif(size === void) size = lineSize;\n'
            '\t\treturn vertical ? 0 : ((size + 1) >> 1);\n\t}\n\n\tfunction getLineLayerTopOffset()',
        'newlinelayersize += 8;': 'newlinelayersize += 8 + getLineLayerBottomPadding(newlinesize);',
        'return -(lineLayer.imageHeight - 4 - lineSize - lineSpacing);':
            'return -(lineLayer.imageHeight - 4 - getLineLayerBottomPadding() - lineSize - lineSpacing);',
        'var oldsize = lineLayer.imageHeight;':
            'var oldsize = lineLayer.imageHeight;\n\t\t\t\tvar oldbase = lineLayerBase;',
        'var d = lineLayer.imageHeight - oldsize;': 'var d = lineLayerBase - oldbase;',
        'links[n].y[l] += lineLayer.imageHeight - oldsize;': 'links[n].y[l] += lineLayerBase - oldbase;',
    }
    for old, new in changes.items():
        if text.count(old) != 1:
            raise ValueError('This MessageLayer version does not support automatic clipping repair. Disable that option.')
        text = text.replace(old, new, 1)
    return text


def font_transform(text, filename, font):
    family = font['family']
    # Escape for both TJS strings and KAG quoted attributes.
    if any(c in family for c in '\\"\'[]'):
        raise ValueError('Font family contains unsupported script delimiters')
    bold = 'true' if font['bold'] else 'false'
    text = re.sub(r'ＭＳ [Ｐ]?(?:ゴシック|明朝)|Noto Sans CJK SC', lambda _: family, text)
    text = re.sub(r'(\b(?:userFace|fontName|sf\.userfont|sf\.data_font|sf\.dialog_def_FontFace)\s*=\s*)([\"\'])(.*?)\2',
                  lambda m: m[1] + m[2] + family + m[2], text)
    text = re.sub(r'(\bface=)([\"\'])([^\"\']+)\2',
                  lambda m: m[0] if m[3].startswith('&') or m[3] in ('user', 'default') else m[1]+m[2]+family+m[2], text)
    text = re.sub(r'(\b(?:defaultBold|fontBold|sf\.data_bold|sf\.sel_text_bold|sf\.dialog_text_bold|sf\.dialog_def_FontBold)\s*=\s*)([\"\']?)(?:true|false)\2',
                  lambda m: m[1]+m[2]+bold+m[2], text)
    text = re.sub(r'\bbold=([\"\']?)(?:true|false)\1', lambda m: 'bold='+m[1]+bold+m[1], text)
    text = re.sub(r'(\.bold\s*=\s*)(?:true|false)', lambda m: m[1]+bold, text)
    text = text.replace('.bold = elm.bold === void ? false: +elm.bold;',
                        '.bold = elm.bold === void ? '+bold+': +elm.bold;')
    text = re.sub(r'(\bdefaultFontSize\s*=\s*)\d+', lambda m: m[1]+str(font['size']), text)
    text = re.sub(r'(\[deffont\s+size=)\d+', lambda m: m[1]+str(font['size']), text)
    if filename == 'MainWindow.tjs':
        anchor = 'function setMessageLayerUserFont()\n\t{'
        if anchor not in text:
            raise ValueError('This MainWindow version does not support automatic font replacement')
        text = text.replace(anchor, anchor + '\n\t\tchDefaultFace = global.soraProjectFontFace;\n'
                            '\t\tsflags.userfont = chDefaultFace;', 1)
    if filename == 'MessageLayer.tjs':
        text = text.replace('defaultFace = dic.defaultFace if dic.defaultFace !== void;', "defaultFace = 'user';")
        text = text.replace('defaultBold = dic.defaultBold if dic.defaultBold !== void;', 'defaultBold = '+bold+';')
        if font['fix_clipping']:
            text = clipping_fix(text)
    if filename == 'ButtonLinkPlugin.ks':
        anchor = 'textLayer.font.height = elm.fontsize !== void ? elm.fontsize : window.fore.messages[0].defaultFontSize;'
        text = text.replace(anchor, anchor+'\n\t\ttextLayer.font.bold = '+bold+';')
    return text


def renamed_path(relative, mapping):
    """Replace each filename component, disallowing traversal and Windows aliases."""
    parts = []
    for part in PurePosixPath(relative).parts:
        new = apply_name_replacement_to_text(part, mapping)
        if (new in ('', '.', '..') or new.endswith((' ', '.')) or
                any(c in new for c in '/\\:<>"|?*') or any(ord(c) < 32 for c in new) or
                new.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}):
            raise ValueError(f'Name replacement produced an invalid filename: {new!r}')
        parts.append(new)
    return '/'.join(parts)


def rename_tree(root, mapping, preserve_package=False):
    plan = []
    seen = set()
    for source in root.rglob('*'):
        if not source.is_file():
            continue
        relative = source.relative_to(root)
        if preserve_package and len(relative.parts) > 1:
            target = relative.parts[0] + '/' + renamed_path(PurePosixPath(*relative.parts[1:]).as_posix(), mapping)
        else:
            target = renamed_path(relative.as_posix(), mapping)
        key = target.lower()
        if key in seen:
            raise ValueError(f'Filename replacement collision: {target}')
        seen.add(key)
        plan.append((source, root / target))
    # Preflight all destinations before any copy; swap names without clobbering.
    with tempfile.TemporaryDirectory(prefix='rename-', dir=root.parent) as temporary:
        for i, (source, destination) in enumerate(plan):
            shutil.copy2(source, Path(temporary)/str(i))
        for source, _ in plan:
            source.unlink()
        for i, (_, destination) in enumerate(plan):
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(temporary)/str(i), destination)


def configure_staging(game, staging, already_replaced=()):
    settings = game.project_settings
    font = settings['font']
    for path in staging.rglob('*'):
        if path.is_file() and path.suffix.lower() in game.script_extensions:
            # Bundled license text is not executable script; preserve it verbatim.
            if path.parts[len(staging.parts)] == 'fonts':
                continue
            text = read_script(path, game.target_encoding)
            if path.relative_to(staging).as_posix() not in already_replaced:
                text = name_transform(game, text)
            if font['mode'] == 'replace' and path.suffix.lower() in ('.tjs', '.ks'):
                text = font_transform(text, path.name, font)
            path.write_text(text, encoding=game.target_encoding)
    if settings['names']['rename_files']:
        rename_tree(staging, output_name_mapping(game), preserve_package=True)
    if font['mode'] != 'replace':
        return
    source = font_asset_path(game, font['asset'])
    destination = staging/'sora-font'/source.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    loader = Path(__file__).resolve().parents[1]/'utils/font/addFont.dll'
    if not loader.exists():
        raise ValueError('Bundled Kirikiri font loader is missing')
    shutil.copy2(loader, staging/'sora-addFont.dll')
    shutil.copy2(loader.with_name('readme.txt'), staging/'sora-font/addFont-license.txt')
    shutil.copy2(loader.with_name('kirikiri-license.txt'), staging/'sora-font/kirikiri-license.txt')
    quote = lambda s: json.dumps(s, ensure_ascii=False)
    prefix = game.patch_archive_name + '>'
    registration = ('if(typeof global.soraProjectFontLoaded == "undefined") {\n'
                    f' Plugins.link(System.exePath + {quote(prefix+"sora-addFont.dll")});\n'
                    f' var n = System.addFont(System.exePath + {quote(prefix+"sora-font/"+source.name)}, true);\n'
                    ' if(n === void || n <= 0) throw new Exception("Project font registration failed");\n'
                    ' global.soraProjectFontLoaded = true;\n}\n'
                    f'global.soraProjectFontFace = {quote(font["family"])};\n')
    for config in staging.rglob('Config.tjs'):
        config.write_text(registration + read_script(config, game.target_encoding), encoding=game.target_encoding)


def full_repack(game):
    """Extract fresh copies of every game XP3, then overlay and optionally rename."""
    output_root = Path(game.get_patch_output_directory())/'FullRepack'
    output_root.mkdir(parents=True, exist_ok=True)
    originals = sorted(Path(game.directory).glob('*.xp3'))
    patch_names = re.compile(re.escape(Path(game.patch_archive_name).stem) + r'\d*\.xp3$', re.I)
    originals = [p for p in originals if not patch_names.fullmatch(p.name)]
    if not originals:
        raise ValueError('No original XP3 archives found for full repack')
    if game.project_settings['names']['rename_files']:
        for archive in originals:
            if name_transform(game, archive.name) != archive.name:
                raise ValueError(f'Name table would change archive name {archive.name}; restrict mappings to character names inside archives')
    # Patch output contains the same settings and provides the early Config hook.
    patch = Path(game.pack_patchxp3())
    overlay = Path(game.get_patch_staging_directory())
    mapping = output_name_mapping(game)
    rename = game.project_settings['names']['rename_files']
    with tempfile.TemporaryDirectory(prefix='full-build-', dir=output_root.parent) as temporary:
        work = Path(temporary)
        for original in originals:
            archive = work/original.name
            shutil.copy2(original, archive)
            result = game.run_xp3_packer(game.unpacker, str(archive))
            folder = archive.with_suffix('')
            if result.returncode or not folder.is_dir():
                raise ValueError(f'Could not extract {original.name}')
            # All archives, including media archives absent from the original
            # script extraction list, participate in filename replacement.
            if game.project_settings['names']['mode'] != 'off':
                for path in folder.rglob('*'):
                    if path.is_file() and path.suffix.lower() in game.script_extensions:
                        text = read_script(path, game.original_encoding)
                        path.write_text(name_transform(game, text), encoding=game.target_encoding)
            if rename:
                rename_tree(folder, mapping)
            replacement = overlay/original.stem
            if replacement.exists():
                shutil.copytree(replacement, folder, dirs_exist_ok=True)
            archive.unlink()  # only the disposable copy, after successful extraction
            result = game.run_xp3_packer(game.unpacker, str(folder))
            if result.returncode or not archive.exists():
                raise ValueError(f'Could not pack {original.name}')
        # Publish only after every archive builds successfully.
        output = Path(tempfile.mkdtemp(prefix='build-', dir=output_root))
        for original in originals:
            shutil.copy2(work/original.name, output/original.name)
        shutil.copy2(patch, output/patch.name)
    return f'Full package created in {output}. Copy all XP3 files from this folder together into a copy of the game.'
