## Chaos-R Parser


### Explaination of the Chaos-R script format 

In Chaos-R games, all text that are displayed together in the game is stored in a single *block*. It starts with a \* symbol with a number after it without apparent end indicator. There will be multiple of lines in a block, recording the information of performation around this text (like the voice to play etc.). 

Some common macros:
- [fc]: This is used to stored functions of changing color for the "alread-read" text. 
- [pcms]: This is used to change the page, clear the text and stop the voice.

### Methods of extraction 
- Speaker (if any) : The speaker of a block is stored in the *[【speaker】]* format. *[]* is the same with all other macros used in the script but *【】* is unique to the speaker.
- Content : The content is the text in the block that has nothing around them. It has usually a *[pcms]* macro after it. 

### Methods of integration
For the replacement of the translated text, it is simple. When extracting the speaker and content, the start-end places will be recorded. The original text will first be deleted and then the translated text will be inserted.
Note that since we are not certain about the case of others games, we'll for now assume that the main text will possibly be in stored in multiple lines. The positions of the text will include the start and end line number. (Multi-line conditions are not considered here so a mere check will be written but full mechanism will not be implemented.)

This method of extraction will omit the text outside any blocks. In the case of Chaos-R, it is only the text at the beginning of the script file. But for general purpose, the ScriptFile class should have a list storing all the text BEFORE any blocks. 

### Patch packaging

Chaos-R integration defaults to `PACKAGING_MODE = "safe_patch"`. This mode writes a single script-only XP3 to `<project>/PatchPackage/<PATCH_ARCHIVE_NAME>` from the already generated `TranslatedFiles` tree. It stages managed script-like files using their `TranslatedFiles` relative paths so the patch archive keeps the same resource layout as the decoded scripts.

When `Config.tjs` is present, safe patch also creates a root-level `Config.tjs` bootstrap copy. The bootstrap replays supported resource search paths from `Initialize.tjs`, including `useArchiveIfExists(...)` archive roots and guarded `Storages.addAutoPath(...)` archive subdirectories, then registers each staged patch subdirectory before the rest of the Chaos-R system scripts load. Duplicate archive storage paths are rejected before packing.

Set `PATCH_ARCHIVE_NAME` in the game definition when the game loads a specific patch filename, such as `CHAOS_VERSE_patch.xp3`.

Patch packaging cannot fix scripts that the engine loads before it registers patch archives. Use `PACKAGING_MODE = "full_repack"` when a game needs bootstrap scripts decoded or rewritten in the original XP3 load path before a patch archive can take effect.

### Bundled fonts and persistent overrides

### Project Settings page

The Settings tab above Raw stores engine-specific integration choices in `project-settings.json` beside the project file. Existing projects retain their current behavior until settings are saved. Saved choices take precedence over packaging values in `OriginalFiles/game.py` at integration time.

For Chaos-R, name replacement has three modes: Off keeps original speaker identifiers, Protected uses the existing exclusions for media commands, and All occurrences also rewrites those command payloads. Consistent translated speakers in Text supply default mappings; non-empty Global Name Replacement entries take priority. An explicit identity mapping keeps an individual name unchanged. Conflicting speaker translations require an explicit entry rather than choosing one arbitrarily. Result/TranslatedFiles includes name replacement, including system name-macro scripts. Packaging processes override scripts too, and uses content fingerprints to avoid applying replacements a second time to generated results. Inspect `PatchPackage/_staging` for the final font and override configuration. In patch mode, `SoraTranslatorTemp` and original game archives are intentionally unchanged.

Filename replacement requires All occurrences plus Full repack. Full repack extracts fresh workspace copies of all game XP3 archives, including media archives not selected for text extraction. It rewrites script references and paths inside archives, rejects invalid or colliding filenames, and produces rebuilt archives plus the patch in `PatchPackage/FullRepack`. Distribute those files together. Original game archives are not overwritten. This can require substantial additional disk space. Archive container names themselves must remain unchanged by the name table.

Font replacement accepts static TTF/OTF uploads, reads the internal family name, and stores the file under `ProjectAssets/fonts`. It bundles the private font loader, applies the chosen dialogue size and bold policy, and optionally repairs standard KAG line-layer clipping. Other UI text retains its role-specific size. Keep preserves existing manual font overrides; Disabled or Replace bypasses overrides owned by the earlier CLAYEDPAIN font-builder manifest without deleting them. Arbitrary manual overrides remain user-managed. Uploading does not enable the font until settings are saved.

NScript exposes output encoding and Off/All script name replacement; font injection, media renaming, and XP3 patch mode are not supported by that integrator. Source encoding, selected archives, and extraction patterns are shown read-only because changing them requires editing the definition and reinitializing extraction.

### Manual overrides

Safe patch builds also read an optional `<project>/PatchOverrides` directory. Its paths are archive-relative, and override matching `TranslatedFiles` paths (case-insensitive). It accepts managed script extensions plus `.ttf`, `.otf`, `.ttc`, `.tft`, and `.dll`; binary assets are copied unchanged. Unsupported files, duplicate override paths, and links escaping the override directory are rejected. The root Config bootstrap uses the overridden configuration and registers asset directories too. Keep license text alongside bundled fonts. Full repack mode does not apply these overrides.

`scripts/build_clayedpain_font_patch.py PROJECT ASSETS` prepares the CLAYEDPAIN-specific overrides and builds `PatchPackage/CLAYEDPAIN_patch.xp3`. Run it with the backend Python environment. It expects the official Kirikiri 2 `addFont.dll`, its readme, Noto Sans CJK SC Regular/Bold OTF files, and `OFL.txt`; hashes are pinned in the script. The DLL and fonts are embedded in the XP3 and registered privately before KAG creates text layers. It keeps sizes by text role, aligns the dialogue default to 28 px, and prevents old saved font preferences from restoring Japanese faces. It does not install the patch into the game directory.

Overrides are full script copies. Rerun the preparation script after changing translations in an overridden UI script so its newer text is included. Ordinary dialogue scenario scripts are not copied into overrides.

