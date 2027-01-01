// Shows the page inside Home Assistant and feeds it over the connection of
// the logged-in user. There is no token or data in these files.
import { mount } from "./app.js";

const REFRESH = 10 * 60 * 1000, PROGRESS = 5000;
const file = (name) => fetch(new URL(name, import.meta.url)).then((r) => { if (!r.ok) throw new Error(name); return r.text(); });

class TrackRadarPanel extends HTMLElement {
  set hass(hass) {
    this._hass = hass; this.style.colorScheme = hass.themes?.darkMode ? "dark" : "light";
    if (this.isConnected) this._start();
    if (this._page) this._follow();
  }
  // Genres and kinds can be changed at the entities too, so show that at once.
  _follow() {
    const { entities, states } = this._hass; if (!entities || !states) return;
    if (this._entities !== entities) { this._entities = entities; this._choices = Object.values(entities).filter((e) => e.platform === "track_radar" && /^(switch|select)\./.test(e.entity_id)).map((e) => e.entity_id); }
    const now = this._choices.map((id) => states[id]?.state).join(); if (now === this._chosen) return;
    const first = this._chosen == null; this._chosen = now; if (first) return;
    clearTimeout(this._soon); this._soon = setTimeout(() => this._started && this._load(), 300);
  }
  connectedCallback() {
    if (this._hass) this._start();
    this._timer = setInterval(() => document.hidden || this._load(), REFRESH);
    this._look = setInterval(() => this._progress(), PROGRESS);
  }
  disconnectedCallback() { clearInterval(this._timer); clearInterval(this._look); clearTimeout(this._soon); clearTimeout(this._again); this._page?.destroy(); this._page = this._started = undefined; }

  async _start() {
    if (this._started) return; this._started = true;
    const root = this.shadowRoot ?? this.attachShadow({ mode: "open" });
    try { this._css ??= await file("style.css"); } catch { this._css = ""; }
    if (!this._started) return;
    root.innerHTML = `<style>${this._css}</style>`; this._message("…"); await this._load();
  }
  _message(text) {
    let el = this.shadowRoot.querySelector(".message"); if (text == null) return el?.remove();
    if (!el) { el = document.createElement("div"); el.className = "app message"; el.style.cssText = "display:grid;place-items:center;padding:24px;text-align:center"; this.shadowRoot.append(el); }
    el.textContent = text;
  }
  _call(type, data) { return this._hass.callWS({ type: `track_radar/${type}`, ...data, ...(this._entry ? { entry_id: this._entry } : {}) }); }
  // Only asks while the page shows a search that is not finished.
  async _progress() {
    if (document.hidden || this._asking || !this._page?.waits()) return; this._asking = true;
    try { if (this._page.follow(await this._call("progress"))) await this._load(); } catch { /* the next try follows */ } finally { this._asking = false; }
  }
  async _load() {
    const de = this._hass.language?.startsWith("de"); let data;
    try { data = await this._call("page"); }
    catch (err) { if (!this._page && this._started) this._message(err?.code === "not_loaded" ? (de ? "Track Radar startet noch. Die Seite versucht es gleich wieder." : "Track Radar is still starting. The page will try again.") : de ? "Die Daten konnten nicht geladen werden. Die Seite versucht es gleich wieder." : "The data could not be loaded. The page will try again."); if (this._started && !this._page) setTimeout(() => this._started && this._load(), 10000); return; }
    if (!this._started) return; this._message(null);
    if (this._page) this._page.update(data);
    else { const edit = data.can_edit ? { onKind: (track, kind) => this._call("kind", { track, kind }), onGenres: (track, genres) => this._call("genres", { track, genres }), onDone: (key) => this._call("done", { key }), onUnsent: (row) => this._call("unsent", { row }), onSent: (sent) => this._call("sent", sent) } : {}; this._page = mount(this.shadowRoot, { data, lang: de ? "de" : "en", source: async () => ({ css: this._css, code: await file("app.js") }), onMenu: () => this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true })), onPlan: (plan) => this._call("plan", plan), ...edit, onReload: () => { clearTimeout(this._again); this._again = setTimeout(() => this._started && this._load(), 20000); return this._load(); }, onProfile: (id) => { this._entry = id; this._load(); } }); }
  }
}
if (!customElements.get("track-radar-panel")) customElements.define("track-radar-panel", TrackRadarPanel);
