"""Validated, project-local integration settings (also works with old pickles)."""
import codecs
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

SETTINGS_FILE = "project-settings.json"


def defaults(game):
    chaos = hasattr(game, "set_patch_archive_name")
    return {
        "version": 1,
        "names": {"mode": "protected" if chaos else "off", "rename_files": False},
        "packing": {"mode": getattr(game, "patching_mode", "full_repack"),
                    "archive_name": getattr(game, "patch_archive_name", "patch.xp3")},
        "font": {"mode": "keep", "asset": "", "family": "", "bold": True,
                 "size": 28, "fix_clipping": True},
        "output_encoding": getattr(game, "target_encoding", "utf_16"),
    }


def validate(game, value):
    base = defaults(game)
    if not isinstance(value, dict) or set(value) - set(base):
        raise ValueError("Unknown project settings")
    for key, item in value.items():
        if isinstance(base[key], dict):
            if not isinstance(item, dict) or set(item) - set(base[key]):
                raise ValueError(f"Unknown {key} settings")
            base[key].update(item)
        else:
            base[key] = item
    if base["version"] != 1:
        raise ValueError("Unsupported settings version")
    names, packing, font = base["names"], base["packing"], base["font"]
    if names["mode"] not in ("off", "protected", "all"):
        raise ValueError("Unknown name replacement mode")
    if packing["mode"] not in ("safe_patch", "full_repack"):
        raise ValueError("Unknown packing mode")
    for flag in (names["rename_files"], font["bold"], font["fix_clipping"]):
        if type(flag) is not bool:
            raise ValueError("Settings switches must be booleans")
    if names["rename_files"] and (names["mode"] != "all" or packing["mode"] != "full_repack"):
        raise ValueError("Filename replacement requires All occurrences and Full repack")
    if font["mode"] not in ("keep", "disabled", "replace"):
        raise ValueError("Unknown font mode")
    if type(font["size"]) is not int or not 8 <= font["size"] <= 96:
        raise ValueError("Font size must be between 8 and 96 pixels")
    name = packing["archive_name"]
    if not isinstance(name, str) or not name.lower().endswith(".xp3") or any(c in name for c in '/\\:<>"|?*'):
        raise ValueError("Patch archive name must be an XP3 filename")
    try:
        codec = codecs.lookup(base["output_encoding"])
        "test".encode(codec.name)
    except (LookupError, TypeError):
        raise ValueError("Unknown text output encoding") from None
    if hasattr(game, "set_patch_archive_name"):
        if font["mode"] == "replace":
            asset = font_asset_path(game, font["asset"])
            family = inspect_font(asset.read_bytes())
            if font["family"] != family:
                raise ValueError("Font family does not match the uploaded font")
    elif names["mode"] == "protected" or names["rename_files"] or font["mode"] != "keep" or packing["mode"] != "full_repack":
        raise ValueError("This engine supports script name replacement and full repack only")
    return base


def load(game):
    path = Path(game.game_resources_directory) / SETTINGS_FILE
    return validate(game, json.loads(path.read_text(encoding="utf-8"))) if path.exists() else defaults(game)


def save(game, value):
    settings = validate(game, value)
    root = Path(game.game_resources_directory)
    root.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="settings-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, root / SETTINGS_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return settings


def apply(game):
    if not (Path(game.game_resources_directory) / SETTINGS_FILE).exists():
        return
    settings = load(game)
    game.project_settings = settings
    if not hasattr(game, "source_script_encoding"):
        game.source_script_encoding = game.target_encoding
    game.target_encoding = settings["output_encoding"]
    if hasattr(game, "set_patch_archive_name"):
        game.set_patch_archive_name(settings["packing"]["archive_name"])
        game.set_patching_mode(settings["packing"]["mode"])


def payload(project):
    game = project.game
    if game is None:
        raise ValueError("Initialize the project before editing integration settings")
    chaos = hasattr(game, "set_patch_archive_name")
    if chaos:
        game.ensure_packaging_defaults()
        game.refresh_packaging_config_from_project_definition()
    return {"settings": load(game), "engine": project.game_engine,
            "capabilities": {"font": chaos, "protected_names": chaos, "rename_files": chaos, "patch": chaos},
            "details": {"source_encoding": getattr(game, "original_encoding", ""),
                        "archives": [Path(p).name for p in getattr(game, "xp3_file_list", [])],
                        "script_extensions": getattr(game, "script_extensions", []),
                        "content_patterns": getattr(game, "content_indicators", []),
                        "overrides": str(Path(game.game_resources_directory) / "PatchOverrides")}}


def font_asset_path(game, asset):
    if not isinstance(asset, str) or Path(asset).name != asset or any(c in asset for c in '/\\:') or not asset:
        raise ValueError("Invalid font asset")
    root = (Path(game.game_resources_directory) / "ProjectAssets/fonts").resolve()
    if not root.is_relative_to(Path(game.game_resources_directory).resolve()):
        raise ValueError("Font asset directory escapes the project")
    path = (root / asset).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Font asset escapes the project")
    return path


def inspect_font(data):
    """Validate a static SFNT and read its Windows family name without executing it."""
    if len(data) < 12 or data[:4] not in (b"OTTO", b"\x00\x01\x00\x00"):
        raise ValueError("Upload a static TTF or OTF font")
    try:
        tables = {}
        for i in range(struct.unpack_from(">H", data, 4)[0]):
            tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
            if offset + length > len(data):
                raise ValueError("Truncated font table")
            tables[tag] = (offset, length)
        if b"fvar" in tables:
            raise ValueError("Variable fonts are not supported by this engine; upload a static font")
        offset, length = tables[b"name"]
        names = data[offset:offset + length]
        _, count, strings = struct.unpack_from(">HHH", names)
        candidates = []
        for i in range(count):
            platform, encoding, language, name_id, size, start = struct.unpack_from(">HHHHHH", names, 6 + 12*i)
            if name_id == 1 and platform in (0, 3):
                end = strings + start + size
                if end > len(names):
                    raise ValueError("Truncated font name")
                family = names[strings+start:end].decode("utf-16-be")
                if family and not any(ord(c) < 32 for c in family):
                    candidates.append((language != 0x409, family))
        if not candidates:
            raise ValueError("Font has no Unicode family name")
        return sorted(candidates)[0][1]
    except (struct.error, KeyError, UnicodeError):
        raise ValueError("Invalid font file") from None


def upload_font(game, filename, data):
    if not hasattr(game, "set_patch_archive_name"):
        raise ValueError("Font replacement is not supported for this engine")
    if len(data) > 64 * 1024 * 1024:
        raise ValueError("Font must be smaller than 64 MiB")
    family = inspect_font(data)
    suffix = ".otf" if data[:4] == b"OTTO" else ".ttf"
    asset = hashlib.sha256(data).hexdigest() + suffix
    path = font_asset_path(game, asset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"asset": asset, "family": family, "filename": Path(filename).name}
