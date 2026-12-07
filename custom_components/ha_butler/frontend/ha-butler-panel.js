// HA Butler panel: chat, previews of each change, Approva / Rifiuta.
// Plain web component, no build step.

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Minimal Markdown: code blocks, inline code, bold, line breaks.
function md(text) {
  const parts = String(text).split(/```(?:\w+)?\n?/);
  return parts
    .map((part, i) =>
      i % 2
        ? `<pre>${esc(part)}</pre>`
        : esc(part)
            .replace(/`([^`]+)`/g, "<code>$1</code>")
            .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
            .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>")
            .replace(/\n/g, "<br>")
    )
    .join("");
}

// Show tool arguments as readable YAML-like text.
function toYaml(value, indent = "") {
  if (value === null || value === undefined) return "null";
  if (Array.isArray(value)) {
    if (!value.length) return "[]";
    return value
      .map((v) => `\n${indent}- ${typeof v === "object" && v !== null ? toYaml(v, indent + "  ").trimStart() : toYaml(v)}`)
      .join("");
  }
  if (typeof value === "object") {
    const keys = Object.keys(value);
    if (!keys.length) return "{}";
    return keys
      .map((k) => {
        const v = value[k];
        const nested = typeof v === "object" && v !== null && (Array.isArray(v) ? v.length : Object.keys(v).length);
        return `\n${indent}${k}:${nested ? toYaml(v, indent + "  ") : " " + toYaml(v, indent + "  ")}`;
      })
      .join("");
  }
  if (typeof value === "string" && value.includes("\n")) {
    return "|\n" + value.split("\n").map((l) => indent + "  " + l).join("\n");
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

const MANAGE_USAGE_URL = "https://chatgpt.com/";
const CHATGPT_WELCOME_KEY = "ha-butler-chatgpt-welcome-seen";
const CHAT_KEY = "ha-butler-chat";
// "pulisci chat", "cancella la chat", "/pulisci": empty the conversation ("pulisci" alone may mean the vacuum).
const CLEAR_COMMAND = /^\s*(\/(pulisci|clear)|(pulisci|cancella|svuota)\s+(la\s+)?chat|clear\s+chat)\s*[.!]?\s*$/i;

const THINKING = ["Butler sta pensando", "Butler sta controllando la casa"];

function loadChat() {
  try {
    const saved = JSON.parse(localStorage.getItem(CHAT_KEY) || "{}");
    return { items: Array.isArray(saved.items) ? saved.items : [], sessionId: saved.sessionId || null };
  } catch (err) {
    return { items: [], sessionId: null };
  }
}

// Device commands that ran without a prompt are grouped in one summary card.
function pushAction(items, ev) {
  const last = items[items.length - 1];
  const entry = { text: ev.text, ok: ev.ok !== false };
  if (last && last.kind === "actions") last.list.push(entry);
  else items.push({ kind: "actions", list: [entry] });
}

// Turn the transcript kept by Home Assistant into the panel's items.
function itemsFromTranscript(transcript) {
  const items = [];
  for (const ev of transcript) {
    if (ev.type === "user") items.push({ kind: "user", text: ev.text });
    else if (ev.type === "text") items.push({ kind: "assistant", text: ev.text });
    else if (ev.type === "error") items.push({ kind: "error", text: ev.message });
    else if (ev.type === "action") pushAction(items, ev);
    else if (ev.type === "approval_request") items.push({ kind: "approval", id: ev.request_id, tool: ev.tool, args: ev.args });
    else if (ev.type === "approval_result") {
      const item = items.find((i) => i.kind === "approval" && i.id === ev.request_id);
      if (item) item.approved = ev.approved;
    }
  }
  return items;
}

const TOOL_LABELS = {
  ha_config_set_automation: "Crea o modifica un'automazione",
  ha_config_remove_automation: "Elimina un'automazione",
  ha_config_set_dashboard: "Crea o modifica una dashboard",
  ha_config_delete_dashboard: "Elimina una dashboard",
  ha_config_set_script: "Crea o modifica uno script",
  ha_config_set_scene: "Crea o modifica una scena",
  ha_config_set_helper: "Crea o modifica un helper",
  ha_set_integration: "Aggiunge o configura un'integrazione",
  ha_set_device: "Modifica un dispositivo",
  ha_set_entity: "Modifica un'entità",
  ha_call_service: "Esegue un'azione",
  ha_restart: "Riavvia Home Assistant",
};

class HaButlerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // The chat is saved in the browser and resumed from Home Assistant,
    // so it survives switching to another page and back.
    const saved = loadChat();
    this._items = saved.items; // {kind: user|assistant|approval|error, ...}
    this._sessionId = saved.sessionId;
    this._busy = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._rendered) {
      this._render();
      this._loadInfo();
      this._loadSetup();
      this._resume();
    }
    this._syncMenu();
  }

  set narrow(v) {
    this._narrow = v;
    this._syncMenu();
  }

  _syncMenu() {
    const menu = this.shadowRoot.getElementById("menu");
    if (!menu) return;
    menu.hass = this._hass;
    menu.narrow = this._narrow;
    menu.style.display = this._narrow ? "" : "none";
  }

  _render() {
    this._rendered = true;
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: flex; min-width: 0; overflow: hidden; flex-direction: column; height: 100%; background: var(--primary-background-color); color: var(--primary-text-color); font-family: var(--paper-font-body1_-_font-family, sans-serif); }
        header { display: flex; align-items: center; gap: 12px; padding: 0 16px; height: 56px; background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff); }
        header h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
        header button { background: none; border: 1px solid currentColor; color: inherit; border-radius: 6px; padding: 6px 10px; cursor: pointer; }
        #log { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px; max-width: 900px; width: 100%; margin: 0 auto; box-sizing: border-box; }
        .msg { box-sizing: border-box; padding: 10px 14px; border-radius: 12px; max-width: 85%; line-height: 1.45; overflow-wrap: anywhere; }
        .user { align-self: flex-end; background: var(--primary-color); color: var(--text-primary-color, #fff); }
        .assistant { align-self: flex-start; background: var(--card-background-color); box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.15)); }
        .tool { align-self: flex-start; font-size: 12px; color: var(--secondary-text-color); }
        .error { align-self: stretch; background: var(--error-color, #db4437); color: #fff; }
        .approval { align-self: stretch; background: var(--card-background-color); border: 2px solid var(--warning-color, #ffa600); border-radius: 12px; padding: 12px 14px; }
        .approval.done { border-color: var(--divider-color); opacity: .8; }
        .approval h3 { margin: 0 0 4px; font-size: 15px; }
        .approval small { color: var(--secondary-text-color); }
        pre { white-space: pre-wrap; word-break: break-word; background: var(--code-editor-background-color, rgba(127,127,127,.12)); padding: 10px; border-radius: 8px; overflow-x: auto; font-size: 12.5px; max-height: 360px; }
        code { background: rgba(127,127,127,.15); padding: 1px 4px; border-radius: 4px; }
        .actions { display: flex; gap: 8px; margin-top: 8px; }
        .actions button { border: none; border-radius: 6px; padding: 8px 16px; cursor: pointer; font-size: 14px; }
        .ok { background: var(--success-color, #43a047); color: #fff; }
        .no { background: var(--secondary-background-color); color: var(--primary-text-color); }
        form { display: flex; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--divider-color); max-width: 900px; width: 100%; margin: 0 auto; box-sizing: border-box; }
        textarea { flex: 1; resize: none; min-height: 44px; max-height: 160px; padding: 10px; border-radius: 8px; border: 1px solid var(--divider-color); background: var(--card-background-color); color: inherit; font: inherit; }
        form button { border: none; border-radius: 8px; padding: 0 18px; background: var(--primary-color); color: var(--text-primary-color, #fff); cursor: pointer; }
        form button:disabled { opacity: .5; cursor: default; }
        .badge { font-size: 12px; opacity: .9; border: 1px solid currentColor; border-radius: 10px; padding: 2px 8px; }
        .plan { max-width: 900px; width: 100%; margin: 0 auto; box-sizing: border-box; padding: 6px 16px 0; font-size: 12px; color: var(--secondary-text-color); display: none; }
        .plan a { color: var(--primary-color); }
        .modal { position: fixed; inset: 0; background: rgba(0,0,0,.45); display: none; align-items: center; justify-content: center; z-index: 10; }
        .modal div { background: var(--card-background-color); color: var(--primary-text-color); border-radius: 12px; padding: 20px; max-width: 420px; margin: 16px; line-height: 1.45; }
        .modal h2 { margin: 0 0 8px; font-size: 18px; }
        .modal button { margin-top: 12px; border: none; border-radius: 6px; padding: 8px 16px; background: #000; color: #fff; cursor: pointer; }
        .setup { max-width: 900px; width: 100%; margin: 8px auto 0; box-sizing: border-box; padding: 0 16px; display: none; }
        .setup > div { background: var(--card-background-color); border-left: 4px solid var(--info-color, #039be5); border-radius: 8px; padding: 10px 14px; font-size: 14px; line-height: 1.45; box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.15)); }
        .setup button { margin-top: 8px; border: none; border-radius: 6px; padding: 8px 14px; background: var(--primary-color); color: var(--text-primary-color, #fff); cursor: pointer; }
        .setup button:disabled { opacity: .6; cursor: default; }
        .setup .err { color: var(--error-color, #db4437); margin-top: 6px; }
        .setup a { color: var(--primary-color); }
        .actions-done { align-self: flex-start; max-width: 85%; box-sizing: border-box; background: var(--card-background-color); border-left: 4px solid var(--success-color, #43a047); border-radius: 10px; padding: 8px 14px; font-size: 14px; box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.15)); }
        .actions-done ul { margin: 4px 0 0; padding: 0; list-style: none; }
        .actions-done li { padding: 2px 0; }
        .actions-done .mark { color: var(--success-color, #43a047); font-weight: 700; margin-right: 4px; }
        .actions-done li.done-ko, .actions-done li.done-ko .mark { color: var(--error-color, #db4437); }
        .thinking { align-self: flex-start; display: flex; align-items: center; gap: 10px; color: var(--secondary-text-color); font-size: 14px; padding: 4px 2px; }
        .dots { display: inline-flex; gap: 4px; background: var(--card-background-color); box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.15)); border-radius: 12px; padding: 10px 12px; }
        .dots i { width: 7px; height: 7px; border-radius: 50%; background: var(--secondary-text-color); opacity: .35; animation: blink 1.2s infinite ease-in-out; }
        .dots i:nth-child(2) { animation-delay: .2s; }
        .dots i:nth-child(3) { animation-delay: .4s; }
        @keyframes blink { 0%, 80%, 100% { opacity: .35; transform: translateY(0); } 40% { opacity: 1; transform: translateY(-3px); } }
        .empty { color: var(--secondary-text-color); text-align: center; margin-top: 15vh; }
      </style>
      <header>
        <ha-menu-button id="menu"></ha-menu-button>
        <h1>HA Butler</h1>
        <span class="badge" id="badge" hidden></span>
        <button id="new" title="Oppure scrivi: pulisci chat">Pulisci chat</button>
      </header>
      <div class="setup" id="setup"></div>
      <div id="log"></div>
      <div class="plan" id="plan">Using ChatGPT plan · <a href="${MANAGE_USAGE_URL}" target="_blank" rel="noreferrer">Manage usage</a></div>
      <div class="modal" id="welcome"><div>
        <h2>Stai usando il tuo piano ChatGPT</h2>
        Le richieste idonee di HA Butler usano il tuo piano ChatGPT e contano sui suoi limiti di utilizzo. Puoi gestirlo nelle impostazioni di ChatGPT
        (<a href="${MANAGE_USAGE_URL}" target="_blank" rel="noreferrer">Manage usage</a>).
        HA Butler non ha abbonamenti propri.
        <br><button id="gotit">Got it</button>
      </div></div>
      <form id="form">
        <textarea id="input" placeholder="Chiedi qualcosa: &quot;crea un'automazione che spegne le luci alle 23&quot;"></textarea>
        <button id="send" type="submit">Invia</button>
      </form>`;
    this._log = this.shadowRoot.getElementById("log");
    this._input = this.shadowRoot.getElementById("input");
    this._send = this.shadowRoot.getElementById("send");
    this.shadowRoot.getElementById("form").addEventListener("submit", (e) => {
      e.preventDefault();
      this._submit();
    });
    this._input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        this._submit();
      }
    });
    this.shadowRoot.getElementById("gotit").addEventListener("click", () => {
      localStorage.setItem(CHATGPT_WELCOME_KEY, "1");
      this.shadowRoot.getElementById("welcome").style.display = "none";
    });
    this.shadowRoot.getElementById("new").addEventListener("click", () => this._reset());
    this.shadowRoot.getElementById("setup").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (btn) this._setupAction(btn.dataset.act);
    });
    this._log.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-req]");
      if (btn) this._answer(btn.dataset.req, btn.dataset.ok === "1");
    });
    this._draw();
  }

  async _loadSetup() {
    clearTimeout(this._setupTimer);
    try {
      this._setup = await this._hass.callWS({ type: "ha_butler/ha_mcp/status" });
    } catch (err) {
      return; // Older backend: no automatic ha-mcp setup.
    }
    this._drawSetup();
    if (this._setup.state === "starting") {
      this._setupTimer = setTimeout(() => this._loadSetup(), 5000);
    }
  }

  _drawSetup() {
    const box = this.shadowRoot.getElementById("setup");
    const st = this._setup || {};
    const link = `<a href="${st.repo_url}" target="_blank" rel="noreferrer">ha-mcp</a>`;
    const busy = this._setupBusy ? "disabled" : "";
    let html = "";
    if (st.state === "not_installed") {
      html = `<b>Attiva gli strumenti completi.</b> Per creare automazioni, dashboard e gestire i dispositivi HA Butler usa ${link} (open source, licenza MIT). Lo scarico e lo installo io, poi serve un riavvio.
        <br><button data-act="install" ${busy}>${this._setupBusy ? "Installazione…" : "Installa ha-mcp"}</button>`;
    } else if (st.state === "needs_restart") {
      html = `<b>Manca solo un riavvio.</b> ${link} ${st.installed_version || ""} è pronto: riavvia Home Assistant per attivarlo.
        <br><button data-act="restart" ${busy}>${this._setupBusy ? "Riavvio…" : "Riavvia Home Assistant"}</button>`;
    } else if (st.state === "needs_setup") {
      html = `<b>Ultimo passo.</b> Collego ${link} a Home Assistant con un token del tuo account amministratore, solo in locale e senza accesso remoto. Di solito lo faccio da solo all'avvio: se vedi questo riquadro, premi il pulsante.
        <br><button data-act="configure" ${busy}>${this._setupBusy ? "Configurazione…" : "Completa la configurazione"}</button>`;
    } else if (st.state === "starting") {
      html = `${link} si sta avviando (la prima volta può volerci qualche minuto)…`;
    } else if (st.state === "unsupported") {
      html = `${link} richiede Home Assistant ${st.min_ha} o successivo (hai ${st.ha_version}). Finché non aggiorni posso solo comandare i dispositivi.`;
    } else if (st.state === "ready" && st.update_available) {
      html = `È disponibile ${link} ${st.pinned_version} (hai ${st.installed_version}).
        <br><button data-act="install" ${busy}>${this._setupBusy ? "Aggiornamento…" : "Aggiorna ha-mcp"}</button>`;
    }
    if (html && this._setupError) html += `<div class="err">${esc(this._setupError)}</div>`;
    box.innerHTML = html ? `<div>${html}</div>` : "";
    box.style.display = html ? "block" : "none";
  }

  async _setupAction(act) {
    if (this._setupBusy) return;
    this._setupBusy = true;
    this._setupError = null;
    this._drawSetup();
    try {
      if (act === "restart") {
        await this._hass.callService("homeassistant", "restart", {});
        return; // The page reconnects after the restart and loads the status again.
      }
      this._setup = await this._hass.callWS({ type: `ha_butler/ha_mcp/${act}` });
    } catch (err) {
      this._setupError = err.message || String(err);
    } finally {
      this._setupBusy = false;
    }
    this._loadSetup();
  }

  async _loadInfo() {
    try {
      const info = await this._hass.callWS({ type: "ha_butler/info" });
      if (!info.configured) return;
      const badge = this.shadowRoot.getElementById("badge");
      badge.textContent = info.model ? `${info.label} · ${info.model}` : info.label;
      badge.hidden = false;
      if (info.provider === "chatgpt") {
        this.shadowRoot.getElementById("plan").style.display = "block";
        if (!localStorage.getItem(CHATGPT_WELCOME_KEY)) {
          this.shadowRoot.getElementById("welcome").style.display = "flex";
        }
      }
    } catch (err) {
      // Older backend without ha_butler/info: no badge.
    }
  }

  _draw() {
    if (!this._items.length) {
      this._log.innerHTML = `<div class="empty">Ciao! Posso leggere i sensori, creare automazioni e dashboard e aiutarti ad aggiungere dispositivi.<br>Ogni modifica ti verrà mostrata prima di essere applicata.</div>`;
    } else {
      this._log.innerHTML = this._items.map((it) => this._itemHtml(it)).join("");
    }
    if (this._busy && !this._items.some((i) => i.kind === "approval" && i.approved === undefined && !i.stale)) {
      const label = THINKING[Math.min(this._steps || 0, THINKING.length - 1)];
      this._log.insertAdjacentHTML(
        "beforeend",
        `<div class="thinking"><span class="dots"><i></i><i></i><i></i></span>${label}…</div>`
      );
    }
    this._save();
    this._scrollToEnd();
    this._send.disabled = this._busy;
  }

  // Always show the latest message, also when the panel opens: the first draw
  // can happen before the page has its size, so scroll again once it has one.
  _scrollToEnd() {
    const go = () => (this._log.scrollTop = this._log.scrollHeight);
    go();
    requestAnimationFrame(() => requestAnimationFrame(go));
    if (!this._sizeWatch && window.ResizeObserver) {
      this._sizeWatch = new ResizeObserver(() => go());
      this._sizeWatch.observe(this._log);
    }
  }

  _itemHtml(it) {
    switch (it.kind) {
      case "user":
        return `<div class="msg user">${esc(it.text)}</div>`;
      case "assistant":
        return `<div class="msg assistant">${md(it.text)}</div>`;
      case "error":
        return `<div class="msg error">${esc(it.text)}</div>`;
      case "actions":
        return `<div class="actions-done"><b>${it.list.length === 1 ? "Azione eseguita" : `Azioni eseguite (${it.list.length})`}</b><ul>${it.list
          .map((a) => `<li class="${a.ok ? "done-ok" : "done-ko"}"><span class="mark">${a.ok ? "✓" : "✗"}</span> ${esc(a.text)}${a.ok ? "" : " (non riuscita)"}</li>`)
          .join("")}</ul></div>`;
      case "approval": {
        const label = TOOL_LABELS[it.tool] || "Modifica richiesta";
        const state = it.stale
          ? `<small>Non più valida: la conversazione è stata interrotta</small>`
          : it.approved === undefined
            ? `<div class="actions"><button class="ok" data-req="${it.id}" data-ok="1">Approva</button><button class="no" data-req="${it.id}" data-ok="0">Rifiuta</button></div>`
            : `<small>${it.approved ? "Approvata" : "Rifiutata"}</small>`;
        return `<div class="approval ${it.approved === undefined && !it.stale ? "" : "done"}">
          <h3>${esc(label)}</h3><small>${esc(it.tool)}</small>
          <pre>${esc(toYaml(it.args).trim())}</pre>${state}</div>`;
      }
      default:
        return "";
    }
  }

  async _submit() {
    const text = this._input.value.trim();
    if (!text || this._busy) return;
    if (CLEAR_COMMAND.test(text)) {
      this._input.value = "";
      this._reset();
      return;
    }
    this._input.value = "";
    this._items.push({ kind: "user", text });
    this._busy = true;
    this._steps = 0;
    this._draw();
    try {
      const msg = { type: "ha_butler/chat", message: text };
      if (this._sessionId) msg.session_id = this._sessionId;
      await this._follow(msg);
    } catch (err) {
      this._items.push({ kind: "error", text: err.message || String(err) });
      this._busy = false;
      this._draw();
    }
  }

  async _follow(msg) {
    this._stopFollow();
    let unsub;
    let finished = false;
    const stop = () => {
      finished = true;
      if (unsub) unsub();
      if (this._unsub === unsub) this._unsub = null;
    };
    unsub = await this._hass.connection.subscribeMessage((ev) => this._onEvent(ev, stop), msg);
    if (finished) unsub();
    else this._unsub = unsub;
  }

  _stopFollow() {
    if (this._unsub) {
      this._unsub();
      this._unsub = null;
    }
  }

  // Leaving the page only stops the updates: Butler keeps working in Home Assistant.
  disconnectedCallback() {
    this._stopFollow();
    this._resumed = false;
  }

  connectedCallback() {
    if (this._hass && this._rendered) this._resume();
  }

  async _resume() {
    if (this._resumed) return;
    this._resumed = true;
    if (!this._sessionId) return;
    try {
      await this._follow({ type: "ha_butler/session", session_id: this._sessionId });
    } catch (err) {
      // Home Assistant was restarted: keep the messages, start a new conversation.
      this._sessionId = null;
      this._busy = false;
      for (const it of this._items) if (it.kind === "approval" && it.approved === undefined) it.stale = true;
      this._draw();
    }
  }

  _save() {
    try {
      localStorage.setItem(CHAT_KEY, JSON.stringify({ sessionId: this._sessionId, items: this._items.slice(-200) }));
    } catch (err) {
      // Storage full or disabled: the chat still works, it just is not kept.
    }
  }

  _onEvent(ev, stop) {
    switch (ev.type) {
      case "session":
        this._sessionId = ev.session_id;
        break;
      case "snapshot":
        this._items = itemsFromTranscript(ev.transcript);
        this._busy = ev.busy;
        break;
      case "text":
        this._items.push({ kind: "assistant", text: ev.text });
        break;
      case "tool":
        this._steps = (this._steps || 0) + 1;
        break;
      case "action":
        pushAction(this._items, ev);
        break;
      case "approval_request":
        this._items.push({ kind: "approval", id: ev.request_id, tool: ev.tool, args: ev.args });
        break;
      case "approval_result": {
        const item = this._items.find((i) => i.kind === "approval" && i.id === ev.request_id);
        if (item) item.approved = ev.approved;
        break;
      }
      case "error":
        this._items.push({ kind: "error", text: ev.message });
        break;
      case "done":
        this._sessionId = ev.session_id;
        this._busy = false;
        stop();
        break;
    }
    this._draw();
  }

  async _answer(requestId, approved) {
    try {
      await this._hass.callWS({ type: "ha_butler/approve", request_id: requestId, approved });
    } catch (err) {
      this._items.push({ kind: "error", text: err.message || String(err) });
      this._draw();
    }
  }

  async _reset() {
    this._stopFollow();
    if (this._sessionId) {
      await this._hass.callWS({ type: "ha_butler/reset", session_id: this._sessionId }).catch(() => {});
    }
    this._sessionId = null;
    this._items = [];
    this._busy = false;
    this._draw();
    this._input.focus();
  }
}

customElements.define("ha-butler-panel", HaButlerPanel);
