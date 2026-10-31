"""Game class for Chaos_R games."""

import importlib.util
import os
import re
import subprocess
import shutil
from logging import getLogger
from pathlib import Path

from config import CONFIG
from game import Game
from scriptfile import ScriptFile, update_script_filelist
from ..utils.encoding_fix import fix_allfiles
from global_name_replacement import (
    compile_name_replacement_pattern,
)
from .name_replacement import apply_chaosr_name_replacement_to_text
from .parser import guess_file_type, parse_file, possible_content_re_default

logger = getLogger(__name__)


class PatchPackagingError(RuntimeError):
    """Raised when safe patch XP3 packaging fails."""


class ChaosRGame(Game):
    """Game class for Chaos_R games."""

    PATCHING_MODE_SAFE_PATCH = "safe_patch"
    PATCHING_MODE_FULL_REPACK = "full_repack"
    PATCHING_MODE_ALIASES = {
        "safe_patch": PATCHING_MODE_SAFE_PATCH,
        "patch": PATCHING_MODE_SAFE_PATCH,
        "patching": PATCHING_MODE_SAFE_PATCH,
        "full_repack": PATCHING_MODE_FULL_REPACK,
        "repack": PATCHING_MODE_FULL_REPACK,
        "replace": PATCHING_MODE_FULL_REPACK,
    }
    DEFAULT_PATCH_ARCHIVE_NAME = "patch.xp3"
    PATCH_OUTPUT_DIRECTORY_NAME = "PatchPackage"
    PATCH_STAGING_DIRECTORY_NAME = "_staging"

    def __init__(self, paths, name="Chaos_R"):
        super().__init__(paths=paths, name=name)
        self.unpacker = CONFIG.xp3_unpacker
        # extensions of the script files
        self.script_extensions = [
            ".func",
            ".ks",
            ".txt",
            ".ini",
            ".csv",
            ".tjs",
            ".asd",
        ]
        self.content_indicators = []

        # encoding fix for Chaos_R
        self.original_encoding = "cp932"
        self.target_encoding = "utf_8"
        self.is_encoding_fixed = False  # if the encoding of the files are fixed set to True

        # xp3 file list, stores string of FULL file path
        self.xp3_file_list = []

        # temp file info storage
        self.temp_unpack_directory = ""

        # configurations
        self.patch_archive_name = self.DEFAULT_PATCH_ARCHIVE_NAME
        self.patching_mode = self.PATCHING_MODE_SAFE_PATCH

    @classmethod
    def from_pythonfile(cls, paths, python_file):
        """
        Create an Game object from a python file. This is the recommended way since you can select which files to upzip.
        """
        # verify the existence of the python file
        if not os.path.exists(python_file):
            raise FileNotFoundError("The python file does not exist.")

        module = cls.load_python_module(python_file)

        if hasattr(module, "GAME_NAME"):
            name = module.GAME_NAME
        else:
            name = "Chaos_R"

        instance = cls(paths=paths, name=name)

        # get the variables
        if hasattr(module, "GAME_RESOURCES_DIRECTORY"):
            instance.game_resources_directory = module.GAME_RESOURCES_DIRECTORY

        # DIRECTORY is required
        instance.directory = module.DIRECTORY

        if hasattr(module, "XP3_FILE_LIST"):
            for file in module.XP3_FILE_LIST:
                # complete to full path
                file_path = Path(instance.directory) / file

                # verify the existence of the file
                # todo: create just a warning instead of raising an error
                if not file_path.exists():
                    raise FileNotFoundError("The file does not exist.")
                else:
                    # add the file to file list
                    instance.xp3_file_list.append(str(file_path))
        else:
            # no FILE_LIST is provided, get the file list from the directory
            instance.xp3_file_list = instance.get_xp3file_list(instance.directory)

        if hasattr(module, "CONTENT_INDICATORS"):
            instance.content_indicators = module.CONTENT_INDICATORS
        else:
            instance.content_indicators = possible_content_re_default

        # get original encoding
        if hasattr(module, "ORIGINAL_ENCODING"):
            instance.original_encoding = module.ORIGINAL_ENCODING
        else:
            instance.original_encoding = "cp932"

        # get target encoding
        if hasattr(module, "TARGET_ENCODING"):
            instance.target_encoding = module.TARGET_ENCODING
        else:
            instance.target_encoding = "utf_8"

        instance.apply_packaging_config_from_module(module)

        # verify the existence of the directory
        if not os.path.exists(instance.directory):
            raise FileNotFoundError("The directory does not exist.")

        instance.post_init()
        return instance

    @classmethod
    def from_directory(cls, paths, name, directory):
        """
        Create an EncodingFix object from a directory.
        """
        instance = cls(paths=paths, name=name)
        instance.directory = directory
        # verify the existence of the directory
        if not os.path.exists(instance.directory):
            raise FileNotFoundError("The directory does not exist.")

        instance.xp3_file_list = instance.get_xp3file_list(instance.directory)
        # verify the game engine by checking the existence of .xp3 files
        if len(instance.xp3_file_list) == 0:
            raise ValueError(".xp3 files not found. ")

        instance.post_init()
        return instance

    def post_init(self):
        """Post init."""
        self.temp_unpack_directory = os.path.join(self.directory, "SoraTranslatorTemp")
        # create temp unpack directory
        self.create_temp_unpack_directory(clear=False)
        # initiate script file list file path
        self.scriptfile_list_file = os.path.join(self.temp_unpack_directory, "script_file_list.csv")
        self.to_translate_file_list_file = os.path.join(self.temp_unpack_directory, "to_translate_file_list.csv")

    # ==== high level methods ===============================
    def prepare_raw_text(self, replace=False):
        """
        Prepare the raw text for Chaos_R games. This method will put all script files into the SoraTranslator/RawText folder.
        """
        # unpack files
        self.unpack_allfiles(replace=True)

        # read script files
        self.read_script_files()

        # fix encoding
        self.fix_encoding()

        # copy raw text
        self.copy_raw_text(replace=replace)

    def prepare_translation(self, replace=False):
        """
        This function will generate all the files that are required by the translation process.
        """
        # guess file types (chaos-R only)
        self.prepare_raw_text(replace=replace)
        # chaos-R game permits the auto detection of file types
        for scriptfile in self.script_file_list:
            scriptfile.file_type = guess_file_type(scriptfile, possible_content_re=self.content_indicators)
        self.update_script_filelist()

        provisional_to_translate = []
        self.to_translate_file_list = []
        self.dangerous_file_list = []
        for script_file in self.script_file_list:
            if script_file.is_to_translate():
                provisional_to_translate.append(script_file)

        # generate text files for all to_translate files
        for script_file in provisional_to_translate:
            # parsing
            try:
                logger.info(f"Parsing {script_file.script_file_path}")
                script_file.parse(parse_file_function=parse_file, force_single=True)
            except Exception as e:
                logger.error(f"Failed to parse {script_file.script_file_path}. Error: {e}")
                continue
            # generate text file
            # generate the destination path for the text file
            # remove file extension from original package
            relative_path = os.path.relpath(script_file.script_file_path, self.rawtext_directory)
            text_path = os.path.join(self.text_directory, relative_path)
            text_path = os.path.splitext(text_path)[0] + ".csv"

            script_file.generate_textfiles(dest=text_path, replace=replace)
            if not script_file.has_generated_textfiles():
                logger.warning(
                    "Skipping %s because parsing found no exportable text.",
                    script_file.script_file_path,
                )
                continue

            self.to_translate_file_list.append(script_file)
            if script_file.is_Hcontent():
                self.dangerous_file_list.append(script_file)

            # update the names list
            for i, name in enumerate(script_file.name_list_original):
                if name not in self.name_list_original:
                    self.name_list_original.append(name)
                    self.name_list_translated.append(script_file.name_list_translated[i])
                    self.name_list_count.append(script_file.name_list_count[i])
                else:
                    index = self.name_list_original.index(name)
                    self.name_list_count[index] += script_file.name_list_count[i]

        logger.info(f"Identified {len(self.to_translate_file_list)} files to translate.")
        self.update_to_translate_filelist()
        self.refresh_global_name_replacement_table()
        self.update_script_filelist()
        return True

    def copy_raw_text(self, replace=False):
        """copy the raw text from the temp_unpack_directory to the RawText directory
        after running this function, the script_file_path of the ScriptFile instances will be updated to the new location
        """

        # copy script files to the RawText folder (KEEPING the directory structure)
        for scriptfile in self.script_file_list:
            # duplicate directory structure of temp_unpack_directory in the RawText directory
            # get the relative path of the script file
            relative_path = os.path.relpath(scriptfile.script_file_path, self.temp_unpack_directory)

            full_desitnation_path = os.path.join(self.rawtext_directory, relative_path)
            destination_directory = os.path.dirname(full_desitnation_path)
            # create the directory if it does not exist
            if not os.path.exists(destination_directory):
                os.makedirs(destination_directory, exist_ok=True)

            # check if the file already exists
            if os.path.exists(full_desitnation_path):
                if replace:
                    os.remove(full_desitnation_path)
                else:
                    print(f"Skipping {scriptfile.script_file_path} since it already exists.")
                    scriptfile.script_file_path = full_desitnation_path
                    continue
            shutil.copy2(scriptfile.script_file_path, full_desitnation_path)
            # update the script file information
            scriptfile.script_file_path = full_desitnation_path
        logger.info(f"{len(self.script_file_list):d} raw text files are copied to {self.rawtext_directory}.")

    def integrate(self):
        """Integrate the text into the game."""
        self.ensure_packaging_defaults()
        self.refresh_packaging_config_from_project_definition()
        from project_settings import apply
        apply(self)
        self.generate_translated_files()

        if self.patching_mode == self.PATCHING_MODE_SAFE_PATCH:
            patch_archive_path = self.pack_patchxp3()
            patch_output_directory = os.path.dirname(patch_archive_path)
            return (
                f"Patch archive {self.patch_archive_name} was created in {patch_output_directory}. "
                f"For security reasons, place {self.patch_archive_name} beside the game executable in a disposable "
                "copy of the game directory. Patch mode packages files from TranslatedFiles and cannot repair "
                "bootstrap scripts loaded before the patch archive is registered; use full_repack mode for those games."
            )

        if self.patching_mode == self.PATCHING_MODE_FULL_REPACK:
            if hasattr(self, "project_settings"):
                from .project_output import full_repack
                return full_repack(self)
            self.sync_translated_files_to_temp_unpack()
            self.repack_all_files()
            return f"For security reasons, please replace the original files with the .xp3 files in {self.temp_unpack_directory}."

        raise ValueError(f"Unsupported Chaos-R packaging mode: {self.patching_mode}")

    def generate_translated_files(self):
        """Generate TranslatedFiles content shared by patch and full-repack packaging."""
        if hasattr(self, "project_settings"):
            from .project_output import prepare_name_mapping
            prepare_name_mapping(self)
        for script_file in self.to_translate_file_list:
            script_file.update_from_textfiles()

            # generate file destination path
            relative_path = os.path.relpath(script_file.script_file_path, self.rawtext_directory)
            translated_path = os.path.join(self.translated_files_directory, relative_path)

            script_file.generate_translated_rawfile(
                dest=translated_path, replace=True, encoding=self.target_encoding,
                replace_names=getattr(self, "project_settings", {}).get("names", {}).get("mode") != "off",
                encoding_errors="strict" if hasattr(self, "project_settings") else "ignore")

        self.populate_untranslated_script_files()
        self.apply_global_name_replacement_to_translated_files()

    # ==== methods for packeging ==================================================================
    def unpack_allfiles(self, replace=True):
        """unpack all files in the file list to temp_unpack_directory"""
        # unpack all files
        for file in self.xp3_file_list:
            # extract the .xp3 file
            try:
                success = self.unpack_xp3(self.unpacker, file)
            except Exception as e:
                logger.error(f"Failed to unpack {file}: {e}")

            # move the files to the temp_unpack_directory
            ## get file name without extension
            base_file_name = os.path.splitext(os.path.basename(file))[0]
            ## join the name with its directory
            file_path = os.path.join(self.directory, base_file_name)
            ## !! this moves the entire directory with the name file_name
            # check if target directory exists to avoid overwriting
            after_file_name = os.path.join(self.temp_unpack_directory, base_file_name)
            if os.path.exists(after_file_name):
                if replace:
                    shutil.rmtree(after_file_name)
                else:
                    logger.warning(f"Skipping {file_path} since it already exists.")
                    continue
            shutil.move(file_path, self.temp_unpack_directory)

        # now all the files are unpacked and stored in the temp_unpack_directory
        return

    def repack_all_files(self):
        """repack all files in the temp_unpack_directory, results files will be put under that directory"""

        for file in self.xp3_file_list:
            # get the name of the directory = the name of the file without extension
            directory_name = os.path.splitext(os.path.basename(file))[0]
            # join the name with its directory to get full directory name
            directory_name = os.path.join(self.temp_unpack_directory, directory_name)
            # pack the directory
            self.repack_xp3(self.unpacker, directory_name)

    def replace_translated_rawfiles(self):
        """this method will copy the translated raw files to the SoratranslatorTemp directory"""
        # read the to_translate_file_list

    def pack_patchxp3(self):
        """Create one safe patch XP3 from TranslatedFiles script-like files."""
        self.ensure_packaging_defaults()
        if hasattr(self, "project_settings"):
            from .project_output import prepare_name_mapping
            prepare_name_mapping(self)
        patch_source_files = self.select_patch_source_files()
        patch_storage_map = self.build_patch_storage_map(patch_source_files)

        patch_output_directory = self.get_patch_output_directory()
        patch_archive_path = self.get_patch_archive_path()
        self._ensure_project_owned_path(patch_output_directory)
        self._ensure_project_owned_path(patch_archive_path)
        os.makedirs(patch_output_directory, exist_ok=True)
        if os.path.exists(patch_archive_path):
            os.remove(patch_archive_path)

        staging_directory = self.create_patch_staging_directory()
        self.stage_patch_files(patch_storage_map, staging_directory)

        packer_result = self.run_xp3_packer(self.unpacker, staging_directory)
        if getattr(packer_result, "returncode", 1) != 0:
            raise PatchPackagingError(
                self.format_packer_failure(
                    "XP3 packer failed while creating the patch archive.",
                    packer_result,
                    staging_directory,
                    patch_archive_path,
                )
            )

        generated_archive_path = f"{staging_directory}.xp3"
        if not os.path.exists(patch_archive_path) and os.path.exists(generated_archive_path):
            shutil.move(generated_archive_path, patch_archive_path)

        if not os.path.exists(patch_archive_path):
            raise PatchPackagingError(
                self.format_packer_failure(
                    "XP3 packer finished but did not produce the expected patch archive.",
                    packer_result,
                    staging_directory,
                    patch_archive_path,
                )
            )

        return patch_archive_path

    def set_unpacker(self, unpacker):
        """Set the unpacker."""
        self.unpacker = unpacker
        return

    def set_patching_mode(self, patching_mode):
        """Set Chaos-R packaging mode using a normalized public value."""
        normalized_mode = str(patching_mode).strip().lower().replace("-", "_").replace(" ", "_")
        if normalized_mode not in self.PATCHING_MODE_ALIASES:
            supported_modes = ", ".join(sorted({self.PATCHING_MODE_SAFE_PATCH, self.PATCHING_MODE_FULL_REPACK}))
            raise ValueError(f"Unsupported Chaos-R packaging mode {patching_mode!r}. Use one of: {supported_modes}.")
        self.patching_mode = self.PATCHING_MODE_ALIASES[normalized_mode]

    def set_patch_archive_name(self, patch_archive_name):
        """Set the generated patch archive filename."""
        if not isinstance(patch_archive_name, str):
            raise ValueError("PATCH_ARCHIVE_NAME must be a filename string.")

        archive_name = patch_archive_name.strip()
        if (
            not archive_name
            or os.path.basename(archive_name) != archive_name
            or "/" in archive_name
            or "\\" in archive_name
        ):
            raise ValueError("PATCH_ARCHIVE_NAME must be a filename, not a path.")

        if not archive_name.lower().endswith(".xp3"):
            raise ValueError("PATCH_ARCHIVE_NAME must end with .xp3.")

        self.patch_archive_name = archive_name

    def ensure_packaging_defaults(self):
        """Backfill and normalize packaging fields for older saved projects."""
        if not hasattr(self, "patch_archive_name"):
            self.patch_archive_name = self.DEFAULT_PATCH_ARCHIVE_NAME

        self.set_patching_mode(getattr(self, "patching_mode", self.PATCHING_MODE_SAFE_PATCH))

    def apply_packaging_config_from_module(self, module):
        """Apply optional Chaos-R packaging settings from a game definition module."""
        if hasattr(module, "PATCH_ARCHIVE_NAME"):
            self.set_patch_archive_name(module.PATCH_ARCHIVE_NAME)

        if hasattr(module, "PACKAGING_MODE"):
            self.set_patching_mode(module.PACKAGING_MODE)
        elif hasattr(module, "PATCHING_MODE"):
            self.set_patching_mode(module.PATCHING_MODE)

    def refresh_packaging_config_from_project_definition(self):
        """Refresh packaging settings from the copied project game definition if present."""
        definition_path = os.path.join(self.game_resources_directory, "OriginalFiles", "game.py")
        if not os.path.exists(definition_path):
            return

        try:
            module = self.load_python_module(definition_path)
        except Exception as exc:
            logger.warning("Could not load Chaos-R packaging settings from %s: %s", definition_path, exc)
            return

        self.apply_packaging_config_from_module(module)

    def fix_encoding(self):
        """fix the encoding of the script files for the game, can only be called after unpacking the collection of the script files"""
        fix_allfiles(
            self.script_file_list,
            replace=True,
            original_encoding=self.original_encoding,
            target_encoding=self.target_encoding,
        )
        self.is_encoding_fixed = True

    # ==== methods for script files management ====================================================
    def create_temp_unpack_directory(self, clear=False):
        """
        Create the temp_unpack_directory.
        """
        # if exists delete it
        if os.path.exists(self.temp_unpack_directory) and clear:
            shutil.rmtree(self.temp_unpack_directory)
        # create empty directory
        if not os.path.exists(self.temp_unpack_directory):
            os.makedirs(self.temp_unpack_directory)

        # generate a readme.txt if there is none
        readme_file = os.path.join(self.temp_unpack_directory, "readme.txt")
        if not os.path.exists(readme_file):
            with open(readme_file, "w", encoding="utf_8") as f:
                f.write("This directory is used to store unpacked files by SoraTranslator. ")
                f.write("Do not delete this directory unless you are fully certain the translation has finished.")
        return

    def read_script_files(self):
        """select script files from the temp_unpack_directory"""
        # get all files with the given extensions
        for xp3_file in self.xp3_file_list:
            base_xp3_file_name = os.path.splitext(os.path.basename(xp3_file))[0]
            path_of_unpacked_xp3 = os.path.join(self.temp_unpack_directory, base_xp3_file_name)
            script_filepath_list_xp3 = self.select_files(path_of_unpacked_xp3, self.script_extensions)
            # create instances of ScriptFile for each file, note the original package
            for filepath in script_filepath_list_xp3:
                scriptfile = ScriptFile.from_originalfile(filepath)
                scriptfile.original_package = base_xp3_file_name

                # do not try to separate chaosr files
                scriptfile.force_single = True
                self.script_file_list.append(scriptfile)
        # todo: set the paths for various files of the script file to avoid problems

        # save the script file list to a .csv file under the temp_unpack_directory
        update_script_filelist(self.scriptfile_list_file, self.script_file_list)
        return

    def update_script_filelist(self):
        """update the script file list to the local from memory"""
        # ! warning: this function is loaded only when scriptfile.py is loaded,
        # ! possiblity of not having this function in memory when this function is called
        update_script_filelist(self.scriptfile_list_file, self.script_file_list)

    def update_to_translate_filelist(self):
        """update the to_translate_file_list to the local from memory"""
        update_script_filelist(self.to_translate_file_list_file, self.to_translate_file_list)

    def apply_global_name_replacement_to_translated_files(self):
        """
        Apply global name replacement to translated decoded script files.
        Empty replacements are treated as no replacement.
        """
        if hasattr(self, "project_settings"):
            from .project_output import name_transform, name_signature, read_script
            import hashlib
            hashes = {}
            updated = 0
            for path in self.select_files(self.translated_files_directory, self.script_extensions):
                source = Path(path)
                original = read_script(source, self.target_encoding)
                replaced = name_transform(self, original)
                if replaced != original:
                    source.write_text(replaced, encoding=self.target_encoding)
                    updated += 1
                hashes[str(source.resolve())] = hashlib.sha256(source.read_bytes()).hexdigest()
            self._name_replacement_outputs = {"signature": name_signature(self), "hashes": hashes}
            return updated
        mapping = self.load_global_name_replacement_mapping()
        if not mapping:
            logger.info("Skipping global name replacement because no valid mappings were found.")
            return 0

        pattern = compile_name_replacement_pattern(mapping)
        if pattern is None:
            logger.info("Skipping global name replacement because mapping pattern is empty.")
            return 0

        translated_file_paths = self.select_files(self.translated_files_directory, self.script_extensions)
        updated_file_count = 0
        for translated_path in translated_file_paths:
            if not os.path.exists(translated_path):
                continue

            with open(translated_path, "r", encoding=self.target_encoding, errors="ignore") as file:
                original_text = file.read()

            replaced_text = apply_chaosr_name_replacement_to_text(original_text, mapping, pattern)
            if replaced_text == original_text:
                continue

            with open(translated_path, "w", encoding=self.target_encoding, errors="ignore") as file:
                file.write(replaced_text)
            updated_file_count += 1

        logger.info(
            "Applied global name replacement with %d mappings to %d files.",
            len(mapping),
            updated_file_count,
        )
        return updated_file_count

    def sync_translated_files_to_temp_unpack(self):
        """Copy translated files (already globally rewritten) to temp unpack directory."""
        translated_file_paths = self.select_files(self.translated_files_directory, self.script_extensions)
        for translated_path in translated_file_paths:
            if not os.path.exists(translated_path):
                continue

            relative_path = os.path.relpath(translated_path, self.translated_files_directory)
            destination_path = os.path.join(self.temp_unpack_directory, relative_path)
            destination_directory = os.path.dirname(destination_path)
            if not os.path.exists(destination_directory):
                os.makedirs(destination_directory, exist_ok=True)
            shutil.copyfile(translated_path, destination_path)

    def populate_untranslated_script_files(self):
        """
        Ensure TranslatedFiles contains all decoded script files.
        Non-translated files are copied from RawText so global replacement can touch them.
        """
        to_translate_paths = {file.script_file_path for file in self.to_translate_file_list}
        for script_file in self.script_file_list:
            if script_file.script_file_path in to_translate_paths:
                continue

            relative_path = os.path.relpath(script_file.script_file_path, self.rawtext_directory)
            translated_path = os.path.join(self.translated_files_directory, relative_path)
            translated_directory = os.path.dirname(translated_path)
            if not os.path.exists(translated_directory):
                os.makedirs(translated_directory, exist_ok=True)

            if hasattr(self, "project_settings"):
                from .project_output import read_script
                text = read_script(script_file.script_file_path, self.source_script_encoding)
                Path(translated_path).write_text(text, encoding=self.target_encoding)
            else:
                shutil.copyfile(script_file.script_file_path, translated_path)

    def select_patch_source_files(self):
        """Select all managed script-like files from TranslatedFiles for safe patch packaging."""
        if not os.path.isdir(self.translated_files_directory):
            raise FileNotFoundError(f"TranslatedFiles directory does not exist: {self.translated_files_directory}")

        source_files = self.select_files(self.translated_files_directory, self.script_extensions)
        if not source_files:
            raise FileNotFoundError(
                f"No managed script-like files were found in TranslatedFiles: {self.translated_files_directory}"
            )

        return source_files

    def build_patch_storage_map(self, source_files):
        """Map source files to patch archive storage paths and reject unsafe duplicates."""
        source_by_storage_name = {}
        for source_file in source_files:
            storage_name = self.get_patch_storage_name(source_file)
            source_by_storage_name.setdefault(storage_name.lower(), []).append(source_file)

        duplicate_entries = {
            storage_key: paths for storage_key, paths in source_by_storage_name.items() if len(paths) > 1
        }
        if duplicate_entries:
            message_lines = ["Duplicate patch storage paths detected:"]
            for storage_key, paths in duplicate_entries.items():
                message_lines.append(f"- {storage_key}:")
                for path in paths:
                    message_lines.append(f"  {path}")
            raise ValueError("\n".join(message_lines))

        storage_map = {source_file: self.get_patch_storage_name(source_file) for source_file in source_files}
        return self.apply_patch_overrides(storage_map)

    def apply_patch_overrides(self, storage_map):
        """Overlay explicit project assets/scripts without passing binaries through translation."""
        override_root = Path(self.game_resources_directory) / "PatchOverrides"
        if not override_root.exists():
            return storage_map
        resolved_root = override_root.resolve()
        if not resolved_root.is_relative_to(Path(self.game_resources_directory).resolve()):
            raise ValueError("PatchOverrides escapes the project directory")
        allowed = set(self.script_extensions) | {".ttf", ".otf", ".ttc", ".tft", ".dll"}
        overrides = {}
        from .project_output import legacy_font_paths
        ignored = legacy_font_paths(self)
        for source in sorted(override_root.rglob("*")):
            if not source.resolve().is_relative_to(resolved_root):
                raise ValueError(f"Patch override escapes PatchOverrides: {source}")
            if not source.is_file():
                continue
            if source.suffix.lower() not in allowed:
                raise ValueError(f"Unsupported patch override asset: {source}")
            storage = source.relative_to(override_root).as_posix()
            if storage in ignored:
                continue
            key = storage.lower()
            if key in overrides:
                raise ValueError(f"Duplicate patch override storage path: {storage}")
            overrides[key] = (str(source), storage)
        result = {
            source: storage for source, storage in storage_map.items()
            if storage.lower() not in overrides
        }
        result.update({source: storage for source, storage in overrides.values()})
        return result

    def get_patch_output_directory(self):
        """Return the project-owned directory where patch archives are written."""
        return os.path.join(self.game_resources_directory, self.PATCH_OUTPUT_DIRECTORY_NAME)

    def get_patch_archive_path(self):
        """Return the expected patch archive path."""
        return os.path.join(self.get_patch_output_directory(), self.patch_archive_name)

    def get_patch_staging_directory(self):
        """Return the clean staging directory used as XP3 packer input."""
        archive_stem = os.path.splitext(self.patch_archive_name)[0]
        return os.path.join(
            self.get_patch_output_directory(),
            self.PATCH_STAGING_DIRECTORY_NAME,
            archive_stem,
        )

    def create_patch_staging_directory(self):
        """Create a clean project-owned patch staging directory for this build."""
        staging_root = os.path.join(self.get_patch_output_directory(), self.PATCH_STAGING_DIRECTORY_NAME)
        self._ensure_project_owned_path(staging_root)
        if os.path.exists(staging_root):
            shutil.rmtree(staging_root)

        staging_directory = self.get_patch_staging_directory()
        self._ensure_project_owned_path(staging_directory)
        os.makedirs(staging_directory, exist_ok=True)
        return staging_directory

    def stage_patch_files(self, patch_storage_map, staging_directory):
        """Copy patch source files into staging using archive storage paths."""
        for source_file, storage_name in patch_storage_map.items():
            destination_path = os.path.join(staging_directory, *storage_name.split("/"))
            os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            shutil.copy2(source_file, destination_path)
            if hasattr(self, "project_settings") and Path(source_file).suffix.lower() in self.script_extensions:
                if Path(source_file).resolve().is_relative_to((Path(self.game_resources_directory)/"PatchOverrides").resolve()) and not storage_name.startswith("fonts/"):
                    from .project_output import read_source
                    Path(destination_path).write_text(read_source(self, source_file), encoding=self.target_encoding)
        self.stage_patch_config_bootstrap(patch_storage_map, staging_directory)
        if hasattr(self, "project_settings"):
            from .project_output import configure_staging, already_named
            already_replaced = {storage for source, storage in patch_storage_map.items() if already_named(self, source)}
            config_source = self.find_patch_config_source(patch_storage_map)
            if config_source and already_named(self, config_source):
                already_replaced.add("Config.tjs")
            configure_staging(self, Path(staging_directory), already_replaced)

    def get_patch_storage_name(self, source_file):
        """Return the relative archive storage path for a TranslatedFiles source file."""
        translated_root = os.path.abspath(self.translated_files_directory)
        source_path = os.path.abspath(source_file)
        if os.path.commonpath([translated_root, source_path]) != translated_root:
            raise ValueError(f"Patch source path escapes TranslatedFiles: {source_file}")

        relative_path = os.path.relpath(source_path, translated_root)
        storage_name = relative_path.replace(os.sep, "/")
        if storage_name.startswith("../") or storage_name == ".." or storage_name.startswith("/"):
            raise ValueError(f"Invalid patch storage path: {source_file}")
        return storage_name

    def stage_patch_config_bootstrap(self, patch_storage_map, staging_directory):
        """Create a root Config.tjs that registers relative paths inside the patch archive."""
        config_source = self.find_patch_config_source(patch_storage_map)
        if config_source is None:
            return

        initialize_source = self.find_patch_initialize_source(patch_storage_map)
        resource_bootstrap_lines = []
        if initialize_source is not None:
            from .project_output import read_source
            resource_bootstrap_lines = self.collect_resource_bootstrap_lines(
                read_source(self, initialize_source))

        patch_directories = self.collect_patch_storage_directories(patch_storage_map.values())
        if not patch_directories:
            return

        from .project_output import read_source
        config_text = read_source(self, config_source)

        root_config_path = os.path.join(staging_directory, "Config.tjs")
        bootstrap_text = self.format_patch_config_bootstrap(patch_directories, resource_bootstrap_lines)
        with open(root_config_path, "w", encoding=self.target_encoding, errors="ignore") as file:
            file.write(bootstrap_text)
            file.write(config_text)

    @staticmethod
    def find_patch_config_source(patch_storage_map):
        """Find the translated Config.tjs source used as the safe-patch bootstrap host."""
        config_sources = [
            source_file
            for source_file, storage_name in patch_storage_map.items()
            if os.path.basename(storage_name).lower() == "config.tjs"
        ]
        if not config_sources:
            return None
        return sorted(config_sources, key=lambda path: (len(Path(path).parts), path.lower()))[0]

    @staticmethod
    def find_patch_initialize_source(patch_storage_map):
        """Find the translated Initialize.tjs source that contains Chaos-R resource setup."""
        initialize_sources = [
            source_file
            for source_file, storage_name in patch_storage_map.items()
            if os.path.basename(storage_name).lower() == "initialize.tjs"
        ]
        if not initialize_sources:
            return None
        return sorted(initialize_sources, key=lambda path: (len(Path(path).parts), path.lower()))[0]

    def collect_resource_bootstrap_lines(self, initialize_text):
        """Translate original Initialize.tjs resource path setup into bootstrap-safe lines."""
        lines = []
        seen = set()
        for raw_line in initialize_text.splitlines():
            bootstrap_line = self.translate_resource_bootstrap_line(raw_line)
            if bootstrap_line is None or bootstrap_line in seen:
                continue
            seen.add(bootstrap_line)
            lines.append(bootstrap_line)
        return lines

    def translate_resource_bootstrap_line(self, line):
        """Return a single TJS bootstrap statement for supported resource path setup lines."""
        archive_match = re.match(r'^\s*useArchiveIfExists\("([^"]+\.xp3)"\)\s*;', line)
        if archive_match:
            archive_name = self.escape_tjs_string(archive_match.group(1))
            return (
                f'if(Storages.isExistentStorage(System.exePath + "{archive_name}")) '
                f'Storages.addAutoPath(System.exePath + "{archive_name}>");'
            )

        autopatch_match = re.match(r"^\s*Storages\.addAutoPath\((.+?)\)\s*;", line)
        if autopatch_match is None:
            return None

        expression = autopatch_match.group(1).strip()
        literal_match = re.match(r'^"([^"]+)"$', expression)
        if literal_match:
            path = self.escape_tjs_string(literal_match.group(1))
            return f'Storages.addAutoPath("{path}");'

        archive_path_match = re.match(r'^System\.exePath\s*\+\s*"([^"]+\.xp3>[^"]*)"$', expression)
        if archive_path_match:
            storage_path = archive_path_match.group(1)
            archive_name = storage_path.split(">", 1)[0]
            escaped_archive_name = self.escape_tjs_string(archive_name)
            escaped_storage_path = self.escape_tjs_string(storage_path)
            return (
                f'if(Storages.isExistentStorage(System.exePath + "{escaped_archive_name}")) '
                f'Storages.addAutoPath(System.exePath + "{escaped_storage_path}");'
            )

        system_path_match = re.match(r'^System\.exePath\s*\+\s*"([^"]+)"$', expression)
        if system_path_match:
            path = self.escape_tjs_string(system_path_match.group(1))
            return f'Storages.addAutoPath(System.exePath + "{path}");'

        return None

    @staticmethod
    def collect_patch_storage_directories(storage_names):
        """Collect all parent storage directories needed for basename resource lookup."""
        directories = set()
        for storage_name in storage_names:
            parts = storage_name.split("/")[:-1]
            for index in range(1, len(parts) + 1):
                directories.add("/".join(parts[:index]) + "/")
        return sorted(directories, key=lambda value: (value.count("/"), value.lower()))

    def format_patch_config_bootstrap(self, patch_directories, resource_bootstrap_lines=None):
        """Return TJS code that maps original resource preparation to this patch archive."""
        patch_archive_name = self.escape_tjs_string(self.patch_archive_name)
        lines = [
            "/* SoraTranslator safe patch path bootstrap. */\n",
            "/* Replays original resource paths, then registers translated archive directories. */\n",
        ]
        if resource_bootstrap_lines:
            for resource_line in resource_bootstrap_lines:
                lines.append(f"{resource_line}\n")
            lines.append("\n")

        for directory in patch_directories:
            escaped_directory = self.escape_tjs_string(directory)
            lines.append(
                f'Storages.addAutoPath(System.exePath + "{patch_archive_name}>{escaped_directory}");\n'
            )
        lines.append("\n")
        return "".join(lines)

    @staticmethod
    def escape_tjs_string(value):
        """Escape a value for a double-quoted TJS string literal."""
        return str(value).replace("\\", "\\\\").replace('"', '\\"')

    def _ensure_project_owned_path(self, path):
        """Ensure generated patch paths stay within the Sora project directory."""
        project_path = os.path.abspath(self.game_resources_directory)
        target_path = os.path.abspath(path)
        if os.path.commonpath([project_path, target_path]) != project_path:
            raise ValueError(f"Patch packaging path escapes project directory: {path}")

    def format_packer_failure(self, message, packer_result, staging_directory, patch_archive_path):
        """Return a user-facing packer failure message with process output."""
        stdout = self.decode_process_output(getattr(packer_result, "stdout", ""))
        stderr = self.decode_process_output(getattr(packer_result, "stderr", ""))
        returncode = getattr(packer_result, "returncode", "unknown")
        return (
            f"{message}\n"
            f"Packer: {self.unpacker}\n"
            f"Input directory: {staging_directory}\n"
            f"Expected archive: {patch_archive_path}\n"
            f"Exit code: {returncode}\n"
            f"stdout:\n{stdout or '<empty>'}\n"
            f"stderr:\n{stderr or '<empty>'}"
        )

    # ==== utility methods =========================================================================
    @staticmethod
    def load_python_module(python_file):
        """Load a Python game definition file as a module."""
        spec = importlib.util.spec_from_file_location("module.name", python_file)
        module = importlib.util.module_from_spec(spec)

        with open(python_file, "r", encoding="utf-8") as file:
            code = file.read()

        exec(code, module.__dict__)
        return module

    @staticmethod
    def get_xp3file_list(directory):
        """
        Get the file list (.xp3 files only) of the directory.
        """
        xp3_file_list = []
        for root, _, files in os.walk(directory):
            for file in files:
                # get the file extension
                file_extension = os.path.splitext(file)[1]
                # if the file extension is .xp3, add it to the file list
                if file_extension == ".xp3":
                    # create the full file path
                    xp3_file_list.append(os.path.join(root, file))

        return xp3_file_list

    @staticmethod
    def unpack_xp3(xp3_unpacker, input_file):
        """Extract the .xp3 file, xp3_u"""
        # extract the .xp3 file
        logger.debug(f'Running unpack command: {xp3_unpacker} "{input_file}"')
        result = subprocess.run([xp3_unpacker, input_file], capture_output=True)
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        if stdout:
            logger.debug(f"Returned: {stdout}")
        if stderr:
            logger.error(f"Error: {stderr}")
        return result.returncode == 0

    @staticmethod
    def repack_xp3(xp3_packer, input_directory):
        """repack a directory to a .xp3 file"""
        os.system(f'{xp3_packer} "{input_directory}"')
        return

    @staticmethod
    def run_xp3_packer(xp3_packer, input_directory):
        """Run the XP3 packer and capture its output."""
        return subprocess.run([xp3_packer, input_directory], capture_output=True)

    @staticmethod
    def decode_process_output(output):
        """Decode subprocess output for failure messages."""
        if isinstance(output, bytes):
            return output.decode("utf-8", errors="replace").strip()
        return str(output or "").strip()

    @staticmethod
    def select_files(directory, extensions):
        """return a list of files with the given extensions"""
        file_list = []
        for root, _, files in os.walk(directory):
            for file in files:
                # get the file extension
                file_extension = os.path.splitext(file)[1]
                # if the file extension is .xp3, add it to the file list
                if file_extension.lower() in extensions:
                    # create the full file path
                    file_list.append(os.path.join(root, file))

        return sorted(file_list)
