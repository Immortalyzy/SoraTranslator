<template>
  <div class="project-settings">
    <header>
      <h2>Project settings</h2>
      <p>{{ project.name || 'No project open' }} <span v-if="engine">· {{ engine }}</span></p>
    </header>
    <p v-if="!projectPath">Open and initialize a project to configure its output.</p>
    <p role="alert" class="error" v-if="error">{{ error }}</p>
    <p role="status" v-if="message">{{ message }}</p>
    <p v-if="loading">Loading project settings…</p>
    <form v-if="settings" @submit.prevent="save">
      <fieldset :disabled="busy">
        <section>
          <h3>Names</h3>
          <label for="name-mode">Replace names in output scripts</label>
          <select id="name-mode" v-model="settings.names.mode" @change="validateRename">
            <option value="off">Off — keep original speaker identifiers</option>
            <option v-if="capabilities.protected_names" value="protected">Protected replacement — preserve media commands</option>
            <option value="all">All occurrences — include macros and media references</option>
          </select>
          <p v-if="capabilities.protected_names">Uses consistent speaker translations from Text. Non-empty Global Name Replacement entries take priority; enter the original name as its replacement to keep it unchanged. Conflicting translations require an explicit entry. Translated dialogue remains translated when name replacement is off.</p>
          <p v-else>Uses the Global Name Replacement table in Text. Translated dialogue remains translated when name replacement is off.</p>
          <label v-if="capabilities.rename_files" class="check">
            <input type="checkbox" v-model="settings.names.rename_files" :disabled="!canRename" />
            Rename matching files and folders in the output archives
          </label>
          <p v-if="capabilities.rename_files">Filename renaming requires All occurrences and Full repack. All original XP3 archives, including media, are rebuilt. Conflicting filenames stop the build.</p>
          <p v-if="settings.names.mode === 'all' && !settings.names.rename_files" class="notice">Media references can change in this mode. If the referenced filenames contain character names, enable filename renaming and Full repack.</p>
        </section>
        <section>
          <h3>Font</h3>
          <p v-if="!capabilities.font">Font replacement is not supported by the {{ engine }} integrator.</p>
          <template v-else>
            <label for="font-mode">Font replacement</label>
            <select id="font-mode" v-model="settings.font.mode">
              <option value="keep">Keep current project font overrides</option>
              <option value="disabled">Disabled — use the original script fonts</option>
              <option value="replace">Use an uploaded font</option>
            </select>
            <template v-if="settings.font.mode === 'replace'">
              <label for="font-file">Upload a static TTF or OTF font (up to 64 MiB)</label>
              <input id="font-file" type="file" accept=".ttf,.otf" @change="uploadFont" />
              <p>{{ settings.font.family ? `Selected font: ${settings.font.family}` : 'Upload a font before saving.' }}</p>
              <label for="font-size">Default dialogue size (pixels)</label>
              <input id="font-size" type="number" v-model.number="settings.font.size" min="8" max="96" required />
              <label class="check"><input type="checkbox" v-model="settings.font.bold" /> Bold text</label>
              <label class="check"><input type="checkbox" v-model="settings.font.fix_clipping" /> Add bottom padding for tall glyphs (standard KAG message layers)</label>
              <p>The font is bundled with the output. UI text keeps its existing sizes. Use a font whose license permits sharing it with your patch.</p>
            </template>
          </template>
        </section>
        <section>
          <h3>Packing</h3>
          <label for="packing-mode">Output package</label>
          <select id="packing-mode" v-model="settings.packing.mode" @change="validateRename">
            <option v-if="capabilities.patch" value="safe_patch">Patch archive</option>
            <option value="full_repack">Full repack</option>
          </select>
          <template v-if="capabilities.patch">
            <label for="archive-name">Patch archive filename</label>
            <input id="archive-name" v-model.trim="settings.packing.archive_name" required />
            <p>Must match the patch name loaded by the game. Full repacks include this patch alongside the rebuilt archives.</p>
          </template>
          <label for="encoding">Output script encoding</label>
          <input id="encoding" v-model.trim="settings.output_encoding" required list="encodings" />
          <datalist id="encodings"><option>utf_16</option><option>utf_8</option><option>cp932</option><option>gbk</option></datalist>
          <p>Choose an encoding the game can read. UTF-16 supports Chinese in Kirikiri.</p>
        </section>
        <section>
          <h3>Extraction configuration</h3>
          <p>These values come from the game definition. Changing them requires editing the definition and reinitializing the project.</p>
          <dl>
            <dt>Source encoding</dt><dd>{{ details.source_encoding }}</dd>
            <dt>Script extensions</dt><dd>{{ details.script_extensions.join(', ') || 'Engine defined' }}</dd>
            <dt>Content patterns</dt><dd>{{ details.content_patterns.join(', ') || 'Engine defined' }}</dd>
            <dt>Selected source archives</dt><dd>{{ details.archives.join(', ') || 'Engine defined' }}</dd>
          </dl>
        </section>
        <footer>
          <button type="submit">{{ saving ? 'Saving…' : 'Save settings' }}</button>
          <button type="button" @click="load">Reload saved settings</button>
          <span>Changes apply on the next integration.</span>
        </footer>
      </fieldset>
    </form>
  </div>
</template>

<script>
import { apiPost } from '@/utils/apiClient';

export default {
  name: 'ProjectSettings',
  data() {
    return { settings: null, capabilities: {}, details: {}, engine: '', loading: false,
      saving: false, uploading: false, error: '', message: '', requestId: 0 };
  },
  computed: {
    project() { return this.$store.state.project; },
    projectPath() { return this.project.project_file_path; },
    busy() { return this.loading || this.saving || this.uploading || this.$store.state.currentTranslation.translating; },
    canRename() { return this.settings.names.mode === 'all' && this.settings.packing.mode === 'full_repack'; }
  },
  watch: { projectPath: { immediate: true, handler() { this.load(); } } },
  methods: {
    validateRename() { if (!this.canRename) this.settings.names.rename_files = false; },
    errorText(error) { return error.response?.data?.error || error.message; },
    async load() {
      const id = ++this.requestId;
      this.settings = null; this.error = ''; this.message = ''; this.loading = false;
      if (!this.projectPath) return;
      this.loading = true;
      try {
        const { data } = await apiPost('/project_settings', { project_file_path: this.projectPath });
        if (id !== this.requestId) return;
        this.settings = data.settings; this.capabilities = data.capabilities;
        this.details = data.details; this.engine = data.engine;
      } catch (error) { if (id === this.requestId) this.error = this.errorText(error); }
      finally { if (id === this.requestId) this.loading = false; }
    },
    async save() {
      const id = this.requestId;
      this.saving = true; this.error = ''; this.message = '';
      try {
        const { data } = await apiPost('/project_settings', { project_file_path: this.projectPath, settings: this.settings });
        if (id !== this.requestId) return;
        this.settings = data.settings; this.message = 'Saved. These settings will be used on the next integration.';
      } catch (error) { if (id === this.requestId) this.error = this.errorText(error); }
      finally { this.saving = false; }
    },
    async uploadFont(event) {
      const file = event.target.files[0];
      if (!file) return;
      const id = this.requestId;
      this.uploading = true; this.error = ''; this.message = '';
      const form = new FormData();
      form.append('project_file_path', this.projectPath); form.append('font', file);
      try {
        const { data } = await apiPost('/project_font', form);
        if (id !== this.requestId) return;
        this.settings.font.asset = data.asset; this.settings.font.family = data.family;
        this.message = 'Font uploaded. Save settings to use it.';
      } catch (error) { if (id === this.requestId) this.error = this.errorText(error); }
      finally { this.uploading = false; }
    }
  }
};
</script>

<style scoped>
.project-settings { box-sizing: border-box; padding: 24px 32px; overflow: auto; color: #eee; font-family: 'Segoe UI', sans-serif; background: rgba(25, 22, 26, .94); }
h2 { margin: 0; } h3 { margin-top: 0; color: #f4cf94; }
header p, section p, footer span { color: #c2bfc6; font-size: 14px; line-height: 1.5; }
fieldset { border: 0; padding: 0; min-width: 0; }
section { padding: 22px; margin: 20px 0; border: 1px solid #51454a; border-radius: 8px; }
label { display: block; margin: 14px 0 6px; }
input:not([type=checkbox]), select { box-sizing: border-box; display: block; width: 100%; max-width: 620px; padding: 10px; color: #fafafa; background: #302a31; border: 1px solid #796572; border-radius: 4px; font: inherit; }
input[type=number] { max-width: 140px; }
.check { display: flex; align-items: center; gap: 9px; }
input[type=checkbox] { width: 18px; height: 18px; }
button { padding: 10px 18px; margin: 0 12px 12px 0; cursor: pointer; border: 1px solid #aa8262; border-radius: 4px; background: #4b3528; color: #fff; font: inherit; }
button:disabled, fieldset:disabled { opacity: .6; }
.error { color: #ffb3b3; } .notice { color: #f5cd8f; }
dt { color: #c2bfc6; margin-top: 12px; } dd { margin: 4px 0; overflow-wrap: anywhere; }
footer { padding-bottom: 24px; } footer span { display: block; }
</style>
