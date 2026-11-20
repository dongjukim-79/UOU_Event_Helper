// 시험용 가짜 playwright — 가짜 엔진 폴더의 node_modules/playwright/index.js로 복사해 쓴다.
// 실행 파일 위치는 PLAYWRIGHT_BROWSERS_PATH(없으면 엔진 폴더 안 .fake-cache) 아래 chromium-fake/chrome.
const path = require('node:path');

exports.chromium = {
  executablePath() {
    const base = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(__dirname, '..', '..', '.fake-cache');
    return path.join(base, 'chromium-fake', 'chrome');
  },
  async launch() {
    return { close: async () => {} };
  },
};
