'use strict';
(() => {
  try {
    const fs = require('fs');
    const path = require('path');
    const dir = __dirname;
    const hook = path.join(dir, 'main-hook.js');
    if (fs.existsSync(hook)) require(hook);
  } catch (e) {
    console.error('[AGY zh-TW] main bootstrap failed', e);
  }
})();
