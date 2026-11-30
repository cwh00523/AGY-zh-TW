'use strict';
(() => {
  try {
    const fs = require('fs');
    const path = require('path');
    const dir = __dirname;
    const cfg = (function () {
      try { return JSON.parse(fs.readFileSync(path.join(dir, 'config.json'), 'utf8')); }
      catch (e) { return {}; }
    })();
    if (cfg && cfg.enabled === false) return;
    const boot = path.join(dir, 'translator.js');
    if (fs.existsSync(boot)) require(boot);
  } catch (e) {
    console.error('[AGY zh-TW] preload bootstrap failed', e);
  }
})();
