'use strict';
/*
 * AGY zh-TW runtime translator
 * 在 preload 的 isolated world 執行，只替換「詞庫精確命中」的介面文字。
 * 不修改原始碼、不碰使用者輸入內容；新字串會回報給本機收集器。
 */
(() => {
  const fs = require('fs');
  const path = require('path');
  const http = require('http');
  const https = require('https');

  const RUNTIME_DIR = __dirname;
  const CONFIG_FILE = path.join(RUNTIME_DIR, 'config.json');
  const GLOSSARY_FILE = path.join(RUNTIME_DIR, 'glossary.runtime.json');
  const DISABLED_FILE = path.join(RUNTIME_DIR, 'DISABLED');
  const PREFIX = '[AGY zh-TW]';
  const CJK = /[\u3400-\u4dbf\u4e00-\u9fff]/;
  const ATTRS = ['placeholder', 'title', 'aria-label', 'aria-description', 'alt', 'data-tooltip', 'data-title'];
  const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'CODE', 'PRE', 'KBD', 'SAMP', 'SVG', 'CANVAS', 'VIDEO', 'AUDIO']);
  const SKIP_SELECTOR = [
    '[contenteditable="true"]',
    '[data-no-translate]',
    '.monaco-editor',
    '.xterm',
    '.terminal',
    '.markdown-body',
    '.prose',
    '[role="textbox"]',
    '[aria-multiline="true"]',
    '[data-testid*="message"]',
    '[data-testid*="transcript"]',
  ].join(',');

  let config = readJson(CONFIG_FILE) || {};
  let glossary = { entries: {}, patterns: [], protected: [] };
  let glossaryMtime = 0;
  let enabled = config.enabled !== false && !fs.existsSync(DISABLED_FILE);
  let started = false;
  let observer = null;
  let scheduled = false;
  let pendingNodes = [];
  let translatedNodes = new Map();
  let translatedElements = new Set();
  let translatedAttrs = new WeakMap();
  let missing = new Map();
  let reported = new Set();
  let collectorFailures = 0;
  let lastCollectorAttempt = 0;
  let stats = { translated: 0, attributes: 0, missing: 0, scans: 0 };
  let configMtime = 0;

  function readJson(file) {
    try {
      return JSON.parse(fs.readFileSync(file, 'utf8'));
    } catch (e) {
      return null;
    }
  }

  function log(...args) {
    if (config && config.debug) console.log(PREFIX, ...args);
  }

  function warn(...args) {
    console.warn(PREFIX, ...args);
  }

  function normalize(text) {
    return String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  }

  function isCodeLike(text) {
    const t = text.trim();
    if (!t) return true;
    if (t.length > 500) return true;
    if (/[\n\t\x00]/.test(t)) return true;
    if (/^(https?:\/\/|file:\/\/|data:|\/|\\|\.{1,2}\/|~\/|[A-Za-z]:\\)/.test(t)) return true;
    if (/^[{}[\]<>]/.test(t)) return true;
    if (/=>|function\s*\(|\(\);|===|!==|==|&&|\|\||<\/?[a-z]/.test(t)) return true;
    if ((t.match(/[{}]/g) || []).length > 2) return true;
    if (/^[\W_]+$/.test(t)) return true;
    return false;
  }

  function looksLikeUi(text) {
    const t = text.trim();
    if (t.length < 2 || t.length > 200) return false;
    if (!/[A-Za-z]/.test(t)) return false;
    if (isCodeLike(t)) return false;
    if (CJK.test(t)) return false;
    if (/^[a-z][a-zA-Z0-9_]*$/.test(t)) return false;
    if (/^[A-Z0-9_]{4,}$/.test(t)) return false;
    if (/\s/.test(t)) return true;
    return /^[A-Z]/.test(t) && t.length >= 3;
  }

  function loadGlossary(force) {
    try {
      const st = fs.statSync(GLOSSARY_FILE);
      if (!force && st.mtimeMs === glossaryMtime) return false;
      const data = readJson(GLOSSARY_FILE);
      if (!data || typeof data !== 'object') return false;
      const entries = data.entries && typeof data.entries === 'object' ? data.entries : {};
      const patterns = [];
      for (const p of data.patterns || []) {
        if (!p || !p.en || !p.zh) continue;
        try {
          patterns.push({ re: new RegExp(p.en, p.flags || ''), zh: String(p.zh) });
        } catch (e) {
          warn('忽略無效的 pattern', p.en);
        }
      }
      glossary = { entries, patterns, protected: data.protected || [] };
      glossaryMtime = st.mtimeMs;
      log('詞庫已載入', Object.keys(entries).length, '條');
      return true;
    } catch (e) {
      if (e.code !== 'ENOENT') warn('載入詞庫失敗', e.message);
      return false;
    }
  }

  function loadConfig() {
    try {
      const st = fs.statSync(CONFIG_FILE);
      if (st.mtimeMs === configMtime) return;
      const data = readJson(CONFIG_FILE);
      if (data && typeof data === 'object') {
        config = data;
        configMtime = st.mtimeMs;
      }
    } catch (e) {
      /* ignore */
    }
    const next = config.enabled !== false && !fs.existsSync(DISABLED_FILE);
    if (next !== enabled) {
      enabled = next;
      if (!enabled) {
        restoreAll();
      } else {
        scanRoot(document.documentElement);
      }
    }
  }

  function translate(raw) {
    const norm = normalize(raw);
    if (!norm || !enabled) return null;
    const direct = Object.prototype.hasOwnProperty.call(glossary.entries, norm) ? glossary.entries[norm] : null;
    if (typeof direct === 'string' && direct) return direct;
    // 前綴匹配：處理 UI 截斷（ellipsis）的長字串
    if (norm.length >= 30) {
      for (const key in glossary.entries) {
        if (key.length < 30) continue;
        const prefix = key.slice(0, Math.min(key.length, 50));
        if (norm.startsWith(prefix) || norm.indexOf(prefix) === 0) {
          const zh = glossary.entries[key];
          if (typeof zh === 'string' && zh) return zh;
        }
      }
    }
    // 包含匹配：處理前後多餘空白或標點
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
      const m = p.re.exec(norm);
      if (!m) continue;
      let out = p.zh;
      for (let i = 1; i < m.length; i++) {
        out = out.split('{' + i + '}').join(m[i] == null ? '' : m[i]);
      }
      if (out && out !== norm) return out;
    }
    return null;
  }

  function parentElementOf(node) {
    return node && (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement);
  }

  function shouldSkip(node, element) {
    if (!enabled) return true;
    const el = element || parentElementOf(node);
    if (!el || !el.closest) return true;
    if (SKIP_TAGS.has(el.tagName)) return true;
    try {
      if (el.closest(SKIP_SELECTOR)) return true;
    } catch (e) {
      /* ignore */
    }
    return false;
  }

  function contextFor(el) {
    if (!el) return '';
    const bits = [el.tagName ? el.tagName.toLowerCase() : ''];
    try {
      const role = el.getAttribute && el.getAttribute('role');
      if (role) bits.push('role=' + role);
      const testid = el.getAttribute && el.getAttribute('data-testid');
      if (testid) bits.push('testid=' + testid);
      const cls = el.getAttribute && el.getAttribute('class');
      if (cls) bits.push('class=' + cls.split(/\s+/).slice(0, 2).join('.'));
    } catch (e) {
      /* ignore */
    }
    return bits.filter(Boolean).join(' ').slice(0, 80);
  }

  function translateTextNode(node) {
    if (!enabled || !node || node.nodeType !== Node.TEXT_NODE) return;
    const raw = node.nodeValue;
    if (!raw || !raw.trim()) return;
    if (CJK.test(raw)) return;
    const el = parentElementOf(node);
    if (!el || shouldSkip(node, el)) return;

    const prev = translatedNodes.get(node);
    if (prev) {
      if (node.nodeValue === prev.translated) return;
      translatedNodes.delete(node);
    }
    const norm = normalize(raw);
    if (norm.length < 2) return;
    const zh = translate(norm);
    if (zh) {
      const lead = (raw.match(/^\s*/) || [''])[0];
      const trail = (raw.match(/\s*$/) || [''])[0];
      const next = lead + zh + trail;
      if (next !== raw) {
        translatedNodes.set(node, { original: raw, translated: next });
        node.nodeValue = next;
        stats.translated++;
      }
      return;
    }
    if (looksLikeUi(norm)) reportMissing(norm, contextFor(el));
  }

  function translateElementAttrs(el) {
    if (!enabled || !el || el.nodeType !== Node.ELEMENT_NODE) return;
    if (shouldSkip(null, el)) return;
    let map = translatedAttrs.get(el);
    if (!map) {
      map = new Map();
      translatedAttrs.set(el, map);
    }
    for (const attr of ATTRS) {
      if (!el.hasAttribute(attr)) continue;
      const raw = el.getAttribute(attr);
      if (!raw || !raw.trim() || CJK.test(raw)) continue;
      const prev = map.get(attr);
      if (prev && raw === prev.translated) continue;
      const norm = normalize(raw);
      const zh = translate(norm);
      if (zh) {
        map.set(attr, { original: raw, translated: zh });
        el.setAttribute(attr, zh);
        translatedElements.add(el);
        stats.attributes++;
      } else if (looksLikeUi(norm)) {
        reportMissing(norm, contextFor(el) + ' @' + attr);
      }
    }
    const tag = el.tagName;
    if (tag === 'INPUT' && /^(button|submit|reset)$/i.test(el.getAttribute('type') || '')) {
      const raw = el.value;
      if (raw && !CJK.test(raw)) {
        const prev = map.get('value');
        if (!prev || raw !== prev.translated) {
          const zh = translate(normalize(raw));
          if (zh) {
            map.set('value', { original: raw, translated: zh });
            el.value = zh;
            translatedElements.add(el);
            stats.attributes++;
          }
        }
      }
    }
  }

  function scanRoot(root) {
    if (!enabled || !root) return;
    stats.scans++;
    if (root.nodeType === Node.TEXT_NODE) {
      translateTextNode(root);
      return;
    }
    if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE && root.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) {
      return;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, null);
    let n = walker.currentNode;
    while (n) {
      if (n.nodeType === Node.TEXT_NODE) {
        translateTextNode(n);
      } else if (n.nodeType === Node.ELEMENT_NODE) {
        translateElementAttrs(n);
        if (n.shadowRoot) {
          observeRoot(n.shadowRoot);
          scanRoot(n.shadowRoot);
        }
        if (n.tagName === 'IFRAME') hookIframe(n);
      }
      n = walker.nextNode();
    }
  }

  function hookIframe(iframe) {
    if (!iframe || iframe.__agyzhHooked) return;
    iframe.__agyzhHooked = true;
    const run = () => {
      try {
        const doc = iframe.contentDocument;
        if (doc && doc.documentElement) {
          scanRoot(doc.documentElement);
          observeRoot(doc);
        }
      } catch (e) {
        /* cross-origin */
      }
    };
    iframe.addEventListener('load', run, { once: true });
    run();
  }

  function observeRoot(root) {
    if (!root || root.__agyzhObserved) return;
    try {
      root.__agyzhObserved = true;
      const obs = new MutationObserver((mutations) => {
        for (const m of mutations) {
          if (m.type === 'childList') {
            for (const node of m.addedNodes) {
              if (node.nodeType === Node.ELEMENT_NODE || node.nodeType === Node.TEXT_NODE) {
                pendingNodes.push(node);
              }
            }
          } else if (m.type === 'characterData') {
            pendingNodes.push(m.target);
          } else if (m.type === 'attributes') {
            pendingNodes.push(m.target);
          }
        }
        schedule();
      });
      obs.observe(root, {
        childList: true,
        subtree: true,
        characterData: true,
        attributes: true,
        attributeFilter: ATTRS,
      });
      if (root === document) observer = obs;
    } catch (e) {
      warn('無法觀察 DOM', e.message);
    }
  }

  function schedule() {
    if (scheduled) return;
    scheduled = true;
    const run = () => {
      scheduled = false;
      const nodes = pendingNodes;
      pendingNodes = [];
      for (const node of nodes) {
        try {
          if (node.nodeType === Node.TEXT_NODE) translateTextNode(node);
          else if (node.nodeType === Node.ELEMENT_NODE) {
            translateElementAttrs(node);
            scanRoot(node);
          }
        } catch (e) {
          /* 單一節點失敗不影響其他 */
        }
      }
      prune();
    };
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run);
    else setTimeout(run, 30);
  }

  function prune() {
    if (translatedNodes.size > 4000) {
      for (const [node] of translatedNodes) {
        if (!node.isConnected) translatedNodes.delete(node);
      }
    }
    if (translatedElements.size > 2000) {
      for (const el of translatedElements) {
        if (!el.isConnected) translatedElements.delete(el);
      }
    }
  }

  function restoreAll() {
    for (const [node, prev] of translatedNodes) {
      try {
        if (node.isConnected && node.nodeValue === prev.translated) node.nodeValue = prev.original;
      } catch (e) {
        /* ignore */
      }
    }
    translatedNodes = new Map();
    for (const el of translatedElements) {
      try {
        const map = translatedAttrs.get(el);
        if (!map) continue;
        for (const [attr, prev] of map) {
          if (attr === 'value') {
            if (el.value === prev.translated) el.value = prev.original;
          } else if (el.getAttribute(attr) === prev.translated) {
            el.setAttribute(attr, prev.original);
          }
        }
      } catch (e) {
        /* ignore */
      }
    }
    translatedElements = new Set();
    translatedAttrs = new WeakMap();
  }

  // ---------------------------------------------------------------- missing
  function reportMissing(text, context) {
    if (!config || config.report_missing === false) return;
    if (!config.collector || !config.collector.url) return;
    if (reported.has(text) || missing.has(text)) return;
    if (text.length > (config.max_report_length || 300)) return;
    if (isCodeLike(text) || CJK.test(text)) return;
    if (missing.size >= 2000) {
      const first = missing.keys().next().value;
      if (first) missing.delete(first);
    }
    missing.set(text, {
      text,
      count: 1,
      context: context || '',
      url: (typeof location !== 'undefined' ? location.href : '').slice(0, 200),
    });
    stats.missing = missing.size;
  }

  function flushMissing() {
    if (!config || !config.collector || !config.collector.url) return;
    if (!missing.size) return;
    const now = Date.now();
    if (collectorFailures >= 5 && now - lastCollectorAttempt < 60000) return;
    lastCollectorAttempt = now;
    const items = Array.from(missing.values()).slice(0, 100);
    const payload = JSON.stringify({ token: config.collector.token || '', items });
    let url;
    try {
      url = new URL(config.collector.url);
    } catch (e) {
      return;
    }
    const lib = url.protocol === 'https:' ? https : http;
    const req = lib.request(
      {
        protocol: url.protocol,
        hostname: url.hostname,
        port: url.port,
        path: url.pathname + url.search,
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(payload),
          'X-Agyzh-Token': config.collector.token || '',
        },
        timeout: 5000,
      },
      (res) => {
        res.resume();
        if (res.statusCode >= 200 && res.statusCode < 300) {
          for (const item of items) {
            missing.delete(item.text);
            reported.add(item.text);
          }
          collectorFailures = 0;
          stats.missing = missing.size;
        } else {
          collectorFailures++;
        }
      }
    );
    req.on('error', () => {
      collectorFailures++;
    });
    req.on('timeout', () => {
      collectorFailures++;
      req.destroy();
    });
    req.write(payload);
    req.end();
  }

  // ------------------------------------------------------------------ start
  function onReady() {
    if (started) return;
    started = true;
    loadConfig();
    loadGlossary(true);
    scanRoot(document.documentElement);
    observeRoot(document);
    document.querySelectorAll('iframe').forEach(hookIframe);
    setInterval(() => {
      try {
        loadConfig();
        if (loadGlossary(false)) {
          restoreAll();
          scanRoot(document.documentElement);
        }
      } catch (e) {
        warn('熱更新失敗', e.message);
      }
    }, 3000);
    setInterval(flushMissing, 2500);
    window.addEventListener('beforeunload', flushMissing);
    if (document.title && !CJK.test(document.title)) {
      const zh = translate(document.title);
      if (zh) document.title = zh;
    }
    // 對外暴露少量除錯資訊（isolated world）
    window.__AGY_ZH_TW__ = {
      version: '1.0.0',
      stats: () => ({ ...stats, missing: missing.size, entries: Object.keys(glossary.entries).length }),
      rescan: () => scanRoot(document.documentElement),
      reload: () => {
        loadGlossary(true);
        restoreAll();
        scanRoot(document.documentElement);
      },
      flush: flushMissing,
    };
    log('已啟動，詞庫', Object.keys(glossary.entries).length, '條');
  }

  try {
    if (!enabled) {
      log('已停用');
      return;
    }
    loadGlossary(true);
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', onReady, { once: true });
    } else {
      onReady();
    }
  } catch (e) {
    warn('初始化失敗', e && e.stack ? e.stack : e);
  }
})();
