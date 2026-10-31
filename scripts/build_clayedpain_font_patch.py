"""Prepare persistent CLAYEDPAIN font overrides and build its safe XP3 patch.

Run with backend/.venv/Scripts/python.exe. Assets are downloaded separately from
the official krkrz/krkr2 and notofonts/noto-cjk repositories; no network or game
installation is performed here. Installation of the resulting XP3 is separate.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from Integrators.Chaos_R.chaosr_game import ChaosRGame

FACE = "Noto Sans CJK SC"
ARCHIVE = "CLAYEDPAIN_patch.xp3"
ASSETS = {
    "addFont.dll": "66dcecbeb7980746a877670f64deb0201f0bf78cc97d70b190e077927d0be0e0",
    "NotoSansCJKsc-Regular.otf": "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
    "NotoSansCJKsc-Bold.otf": "b5f0d1a190a7f9b43c310a8850630af12553df32c4c050543f9059732d9b4c0a",
    "OFL.txt": "6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2",
    "addFont-readme.txt": "50c0e0102eaa0fa2047d200e95d31b6c5094b9ccbb27f03962a718c19f4271b7",
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one script anchor: {old!r}")
    return text.replace(old, new, 1)


def prepare(project, assets):
    for name, digest in ASSETS.items():
        if hashlib.sha256((assets / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected asset contents: {name}")
    translated = project / "TranslatedFiles"
    overrides = project / "PatchOverrides"
    scripts = {}
    for source in translated.rglob("*"):
        if source.suffix.lower() not in {".tjs", ".ks"}:
            continue
        relative = source.relative_to(translated).as_posix()
        original = source.read_text(encoding="utf-16")
        text = original
        for old in ("ＭＳ Ｐゴシック", "ＭＳ ゴシック", "ＭＳ Ｐ明朝", "ＭＳ 明朝"):
            text = text.replace(old, FACE)
        if relative == "data/system/Config.tjs":
            text = replace_once(text, ";defaultFontSize = 24;", ";defaultFontSize = 28;")
            text = '''// SoraTranslator: register bundled fonts before creating any layers.
if(typeof global.soraChineseFontLoaded == "undefined")
{
    Plugins.link(System.exePath + "CLAYEDPAIN_patch.xp3>addFont.dll");
    var soraRegular = System.addFont(System.exePath + "CLAYEDPAIN_patch.xp3>fonts/NotoSansCJKsc-Regular.otf", true);
    var soraBold = System.addFont(System.exePath + "CLAYEDPAIN_patch.xp3>fonts/NotoSansCJKsc-Bold.otf", true);
    if(soraRegular === void || soraRegular <= 0 || soraBold === void || soraBold <= 0)
        throw new Exception("Sora Chinese font registration failed.");
    global.soraChineseFontLoaded = true;
}
global.soraChineseFontFace = "Noto Sans CJK SC";
''' + text
        elif relative == "data/system/MainWindow.tjs":
            text = replace_once(
                text, "function setMessageLayerUserFont()\n\t{",
                "function setMessageLayerUserFont()\n\t{\n"
                "\t\t// Keep old system preferences from restoring an unavailable face.\n"
                "\t\tchDefaultFace = global.soraChineseFontFace;\n"
                "\t\tsflags.userfont = chDefaultFace;",
            )
        elif relative == "data/system/MessageLayer.tjs":
            text = replace_once(text,
                "defaultFace = dic.defaultFace if dic.defaultFace !== void;",
                "defaultFace = 'user'; // migrate fonts from existing saves")
            text = replace_once(text,
                "defaultBold = dic.defaultBold if dic.defaultBold !== void;",
                "defaultBold = true; // consistent Chinese weight after loading")
            # KAG reserves only four pixels below the nominal em. Noto's GDI
            # cell extends farther. Grow the buffer downward without changing
            # the screen baseline or the logical line advance. Merely enlarging
            # imageHeight would move the baseline too and still clip the glyphs.
            text = replace_once(text,
                "function getLineLayerTopOffset()",
                "function getLineLayerBottomPadding(size = void)\n\t{\n"
                "\t\tif(size === void) size = lineSize;\n"
                "\t\treturn vertical ? 0 : ((size + 1) >> 1);\n\t}\n\n"
                "\tfunction getLineLayerTopOffset()")
            text = replace_once(text,
                "newlinelayersize += 8;",
                "newlinelayersize += 8 + getLineLayerBottomPadding(newlinesize);")
            text = replace_once(text,
                "return -(lineLayer.imageHeight - 4 - lineSize - lineSpacing);",
                "return -(lineLayer.imageHeight - 4 - getLineLayerBottomPadding() - lineSize - lineSpacing);")
            text = replace_once(text,
                "var oldsize = lineLayer.imageHeight;",
                "var oldsize = lineLayer.imageHeight;\n\t\t\t\tvar oldbase = lineLayerBase;")
            text = replace_once(text,
                "var d = lineLayer.imageHeight - oldsize;",
                "var d = lineLayerBase - oldbase;")
            text = replace_once(text,
                "links[n].y[l] += lineLayer.imageHeight - oldsize;",
                "links[n].y[l] += lineLayerBase - oldbase;")
        elif relative == "data/system/AfterInit.tjs":
            text += '''
// Refresh font-specific settings without deleting saves or other preferences.
sf.userfont = global.soraChineseFontFace;
sf.data_font = global.soraChineseFontFace;
sf.dialog_def_FontFace = global.soraChineseFontFace;
kag.setMessageLayerUserFont();
'''
        elif relative == "data/system/AnimationLayer.tjs":
            text = replace_once(text, ".bold = elm.bold === void ? false: +elm.bold;",
                                ".bold = elm.bold === void ? true: +elm.bold;")
        elif relative == "plugin/ButtonLinkPlugin.ks":
            text = replace_once(text,
                "textLayer.font.height = elm.fontsize !== void ? elm.fontsize : window.fore.messages[0].defaultFontSize;",
                "textLayer.font.height = elm.fontsize !== void ? elm.fontsize : window.fore.messages[0].defaultFontSize;\n"
                "\t\ttextLayer.font.bold = true;")
        if text != original:
            scripts[relative] = text
    required = {"data/system/Config.tjs", "data/system/MainWindow.tjs",
                "data/system/MessageLayer.tjs", "data/system/AfterInit.tjs"}
    if not required.issubset(scripts):
        raise ValueError("This is not the expected CLAYEDPAIN script tree")
    # Validate every transformation before writing any overrides.
    for relative, text in scripts.items():
        destination = overrides / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-16")
    for name in ASSETS:
        relative = name if name == "addFont.dll" else "fonts/" + name
        destination = overrides / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(assets / name, destination)
    return scripts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("assets", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    scripts = prepare(project, args.assets.resolve())
    paths = {
        "project_path": str(project),
        "rawtext_directory": str(project / "RawText"),
        "text_directory": str(project / "Text"),
        "translated_files_directory": str(project / "TranslatedFiles"),
    }
    game = ChaosRGame(paths=paths)
    game.directory = str(project.parent)
    game.post_init()
    game.target_encoding = "utf_16"
    game.set_patch_archive_name(ARCHIVE)
    game.unpacker = str(ROOT / "backend/Integrators/utils/xp3_upk.exe")
    archive = Path(game.pack_patchxp3())
    result = {
        "archive": str(archive), "font_family": FACE,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "bytes": archive.stat().st_size, "overridden_scripts": sorted(scripts),
        "assets_sha256": ASSETS,
    }
    (project / "PatchPackage/font-patch-manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
