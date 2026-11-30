'use strict';
(() => {
  let Menu, Tray, dialog, app;
  try {
    const electron = require('electron');
    Menu = electron.Menu;
    Tray = electron.Tray;
    dialog = electron.dialog;
    app = electron.app;
  } catch (e) {
    console.error('[AGY zh-TW] main hook: cannot require electron', e);
    return;
  }
  const fs = require('fs');
  const path = require('path');

  const RUNTIME_DIR = __dirname;
  const GLOSSARY_FILE = path.join(RUNTIME_DIR, 'glossary.runtime.json');
  const CJK = /[\u3400-\u4dbf\u4e00-\u9fff]/;
  const PREFIX = '[AGY zh-TW]';

  let glossary = { entries: {}, patterns: [], protected: [] };
  let mtime = 0;

  function readJson(file) {
    try { return JSON.parse(fs.readFileSync(file, 'utf8')); }
    catch (e) { return null; }
  }

  function loadGlossary(force) {
    try {
      const st = fs.statSync(GLOSSARY_FILE);
      if (!force && st.mtimeMs === mtime) return false;
      const data = readJson(GLOSSARY_FILE);
      if (!data || typeof data !== 'object') return false;
      glossary = {
        entries: data.entries && typeof data.entries === 'object' ? data.entries : {},
        patterns: Array.isArray(data.patterns) ? data.patterns : [],
        protected: Array.isArray(data.protected) ? data.protected : [],
      };
      mtime = st.mtimeMs;
      return true;
    } catch (e) {
      return false;
    }
  }

  function normalize(text) {
    return String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  }

  function translate(raw) {
    const norm = normalize(raw);
    if (!norm) return null;
    const direct = Object.prototype.hasOwnProperty.call(glossary.entries, norm) ? glossary.entries[norm] : null;
    if (typeof direct === 'string' && direct) return direct;
    if (norm.length >= 30) {
      for (const key in glossary.entries) {
        if (key.length < 30) continue;
        const prefix = key.slice(0, Math.min(key.length, 50));
        if (norm.startsWith(prefix)) {
          const zh = glossary.entries[key];
          if (typeof zh === 'string' && zh) return zh;
        }
      }
    }
    if (norm.length >= 30) {
      for (const key in glossary.entries) {
        if (key.length < 30) continue;
        if (norm.indexOf(key) >= 0) {
          const zh = glossary.entries[key];
          if (typeof zh === 'string' && zh) return zh;
        }
      }
    }
    for (const p of glossary.patterns) {
      if (!p || !p.en || !p.zh) continue;
      let re;
      try { re = new RegExp(p.en, p.flags || ''); }
      catch (e) { continue; }
      const m = re.exec(norm);
      if (!m) continue;
      let out = String(p.zh);
      for (let i = 1; i < m.length; i++) {
        out = out.split('{' + i + '}').join(m[i] == null ? '' : m[i]);
      }
      if (out && out !== norm) return out;
    }
    return null;
  }

  function translateMenu(menu) {
    if (!menu) return;
    try {
      if (Array.isArray(menu)) {
        for (const item of menu) translateMenu(item);
        return;
      }
      if (typeof menu.label === 'string') {
        const z = translate(menu.label);
        if (z) menu.label = z;
      }
      if (typeof menu.sublabel === 'string') {
        const z = translate(menu.sublabel);
        if (z) menu.sublabel = z;
      }
      if (menu.submenu) translateMenu(menu.submenu);
      if (Array.isArray(menu.submenuItems)) translateMenu(menu.submenuItems);
      if (Array.isArray(menu.items)) translateMenu(menu.items);
    } catch (e) {
      /* 不讓翻譯錯誤影響選單建立 */
    }
  }

  function translateDialogOptions(options) {
    if (!options || typeof options !== 'object') return;
    for (const key of ['title', 'message', 'detail', 'checkboxLabel']) {
      if (typeof options[key] === 'string') {
        const z = translate(options[key]);
        if (z) options[key] = z;
      }
    }
    if (Array.isArray(options.buttons)) {
      options.buttons = options.buttons.map((b) => {
        if (typeof b !== 'string') return b;
        const z = translate(b);
        return z || b;
      });
    }
  }

  function wrapOptionsMethod(obj, name) {
    const original = obj[name];
    if (typeof original !== 'function') return;
    obj[name] = function (...args) {
      try {
        let idx = 0;
        if (args.length >= 2 && args[0] && typeof args[0] === 'object' && typeof args[0].webContents !== 'undefined') {
          idx = 1;
        }
        if (args[idx] && typeof args[idx] === 'object') translateDialogOptions(args[idx]);
      } catch (e) {
        /* ignore */
      }
      return original.apply(this, args);
    };
  }

  loadGlossary(true);

  try {
    if (Menu && typeof Menu.setApplicationMenu === 'function') {
      const original = Menu.setApplicationMenu.bind(Menu);
      Menu.setApplicationMenu = (menu) => {
        try { translateMenu(menu); } catch (e) { /* ignore */ }
        return original(menu);
      };
    }
  } catch (e) {
    console.error(PREFIX, 'hook Menu.setApplicationMenu failed', e);
  }

  try {
    if (Tray && Tray.prototype) {
      const origContext = Tray.prototype.setContextMenu;
      Tray.prototype.setContextMenu = function (menu) {
        try { translateMenu(menu); } catch (e) { /* ignore */ }
        return origContext.call(this, menu);
      };
      const origTooltip = Tray.prototype.setToolTip;
      if (typeof origTooltip === 'function') {
        Tray.prototype.setToolTip = function (text) {
          try {
            const z = translate(text);
            if (z) text = z;
          } catch (e) { /* ignore */ }
          return origTooltip.call(this, text);
        };
      }
    }
  } catch (e) {
    console.error(PREFIX, 'hook Tray failed', e);
  }

  try {
    if (dialog) {
      for (const name of ['showMessageBox', 'showMessageBoxSync', 'showOpenDialog', 'showOpenDialogSync', 'showSaveDialog', 'showSaveDialogSync']) {
        wrapOptionsMethod(dialog, name);
      }
      const origErrorBox = dialog.showErrorBox;
      if (typeof origErrorBox === 'function') {
        dialog.showErrorBox = (title, content) => {
          const t = translate(title) || title;
          const c = translate(content) || content;
          return origErrorBox(t, c);
        };
      }
    }
  } catch (e) {
    console.error(PREFIX, 'hook dialog failed', e);
  }

  try {
    if (app && typeof app.setName === 'function') {
      // 產品名稱不翻譯，但可讓 about box 使用翻譯後的名稱（不動）
    }
  } catch (e) {
    /* ignore */
  }

  setInterval(() => {
    try {
      if (loadGlossary(false)) {
        const m = Menu && typeof Menu.getApplicationMenu === 'function' ? Menu.getApplicationMenu() : null;
        if (m) translateMenu(m);
      }
    } catch (e) {
      /* ignore */
    }
  }, 3000);

  console.log(PREFIX, 'main process hook ready');
})();
