#!/usr/bin/env node

const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');

const PLUGIN_ROOT = process.env.PLUGIN_ROOT || process.env.CODEX_PLUGIN_ROOT || process.env.CLAUDE_PLUGIN_ROOT || __dirname;
const FLAG_FILE = path.join(os.homedir(), '.claude-playwright-installed');
const BROWSER_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), '.cache', 'ms-playwright');
const TIMEOUT_MS = 5 * 60 * 1000; // 5分タイムアウト
// インストール済みのとき、npm registry へ最新のバージョンを確かめに行く間隔
const CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000;
const PLAYWRIGHT_VERSION_PATTERN = /^[~^]?\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/;
const EXEC_FILE_OPTIONS = process.platform === 'win32' ? { shell: true } : {};
// BROWSER_PATH の中のブラウザのディレクトリの名前（<種類>-<リビジョン>。例: chromium-1148, chromium_headless_shell-1148）
const BROWSER_DIR_PATTERN = /^([a-z][a-z0-9_]*)-(\d+)$/;

function listBrowserDirs() {
  try {
    return fs.readdirSync(BROWSER_PATH).filter((name) => BROWSER_DIR_PATTERN.test(name));
  } catch {
    return [];
  }
}

function browserKind(dirName) {
  return dirName.match(BROWSER_DIR_PATTERN)[1];
}

// このプラグインが前に入れたディレクトリのうち、今回同じ種類の新しいリビジョンを入れたものを消す。
// ほかのツールが入れたディレクトリ（ownedDirs に無いもの）は消さない。残ったものを返す
function removeReplacedBrowserDirs(ownedDirs, addedDirs) {
  const replacedKinds = new Set(addedDirs.map(browserKind));
  const kept = [];
  const failures = [];
  for (const dirName of ownedDirs) {
    if (addedDirs.includes(dirName) || !BROWSER_DIR_PATTERN.test(dirName) || !replacedKinds.has(browserKind(dirName))) {
      kept.push(dirName);
      continue;
    }
    try {
      fs.rmSync(path.join(BROWSER_PATH, dirName), { recursive: true, force: true });
    } catch (error) {
      failures.push(`${dirName}: ${error.message}`);
      kept.push(dirName);
    }
  }
  if (failures.length > 0) {
    console.error(`⚠️ 古いバージョンのブラウザを消せませんでした（${failures.length} 件。次の入れ直しでまた消します）: ${failures.slice(0, 3).join(', ')}`);
  }
  return kept;
}

function hasChromiumDir() {
  return listBrowserDirs().some((name) => browserKind(name) === 'chromium');
}

// 記録があっても、置き場に Chromium のディレクトリが無ければ（キャッシュの掃除など）、記録が無いものとして扱う
function readInstalledFlag() {
  if (!fs.existsSync(FLAG_FILE) || !hasChromiumDir()) {
    return null;
  }
  try {
    const flagData = JSON.parse(fs.readFileSync(FLAG_FILE, 'utf-8'));
    if (!flagData || typeof flagData !== 'object' || flagData.browserPath !== BROWSER_PATH) {
      return null;
    }
    return flagData;
  } catch {
    return null;
  }
}

function writeInstalledFlag(flagData) {
  fs.writeFileSync(FLAG_FILE, JSON.stringify(flagData, null, 2));
}

// 最後に確かめた時刻から CHECK_INTERVAL_MS が経っていなければ真（checkedAt が無い古いフラグは installed で見る）
function checkedRecently(flagData, now) {
  const checkedAt = Date.parse(flagData.checkedAt || flagData.installed);
  return Number.isFinite(checkedAt) && now - checkedAt >= 0 && now - checkedAt < CHECK_INTERVAL_MS;
}

// @playwright/mcp が依存する Playwright のバージョンを npm registry から取る
function fetchPlaywrightVersion() {
  const depsOutput = execFileSync('npm', ['view', '@playwright/mcp@latest', 'dependencies', '--json'], {
    encoding: 'utf-8',
    cwd: PLUGIN_ROOT,
    timeout: 30000,
    stdio: ['ignore', 'pipe', 'pipe'],
    ...EXEC_FILE_OPTIONS
  });

  const deps = JSON.parse(depsOutput);
  const playwrightVersion = deps.playwright || deps['playwright-core'];

  if (!playwrightVersion) {
    throw new Error('@playwright/mcpの依存関係からPlaywrightバージョンを取得できませんでした');
  }
  if (!PLAYWRIGHT_VERSION_PATTERN.test(playwrightVersion)) {
    throw new Error(`不正なPlaywrightバージョンです: ${playwrightVersion}`);
  }
  return playwrightVersion;
}

function installChromium(playwrightVersion, previousFlag) {
  const dirsBefore = new Set(listBrowserDirs());
  console.log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━');
  console.log('🎭 Playwright MCP Plugin: セットアップ');
  console.log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━');
  console.log('');
  console.log(`📦 Playwright ${playwrightVersion} でChromiumをインストール中...`);
  console.log('ネットワーク環境により1-2分かかる場合があります。');
  console.log('');
  execFileSync('npx', ['-y', `playwright@${playwrightVersion}`, 'install', 'chromium'], {
    stdio: 'inherit',
    cwd: PLUGIN_ROOT,
    timeout: TIMEOUT_MS,
    ...EXEC_FILE_OPTIONS,
    env: {
      ...process.env,
      PLAYWRIGHT_BROWSERS_PATH: BROWSER_PATH,
      // Playwright の GC は、ほかのツールが入れたブラウザも消しうるので止め、このプラグインが入れた分だけを自分で片付ける
      PLAYWRIGHT_SKIP_BROWSER_GC: '1'
    }
  });

  const addedDirs = listBrowserDirs().filter((name) => !dirsBefore.has(name));
  const previousOwned = Array.isArray(previousFlag && previousFlag.ownedBrowserDirs) ? previousFlag.ownedBrowserDirs : [];
  const keptDirs = removeReplacedBrowserDirs(previousOwned, addedDirs);

  const now = new Date().toISOString();
  writeInstalledFlag({
    installed: now,
    checkedAt: now,
    plugin: 'playwright',
    browser: 'chromium',
    browserPath: BROWSER_PATH,
    playwrightVersion: playwrightVersion,
    // このプラグインが入れたブラウザのディレクトリ。版上げで置き換わったものだけを消すのに使う
    ownedBrowserDirs: [...new Set([...keptDirs, ...addedDirs])].sort()
  });

  console.log('');
  console.log('✅ セットアップ完了！Playwright Chromiumの準備ができました。');
  console.log(`   Playwrightバージョン: ${playwrightVersion}`);
  console.log(`   ブラウザパス: ${BROWSER_PATH}`);
  console.log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━');
}

function reportInstallFailure(error) {
  console.error('');
  console.error('❌ Playwright Chromiumのインストールに失敗しました');
  console.error('');
  console.error('エラー:', error.message);
  console.error('');
  console.error('手動でインストールするには以下を実行してください:');
  console.error(`  npm view @playwright/mcp@latest dependencies`);
  console.error(`  PLAYWRIGHT_BROWSERS_PATH=${BROWSER_PATH} npx playwright@<version> install chromium`);
  console.error('');
  console.error('トラブルシューティング:');
  console.error('  https://playwright.dev/docs/browsers');
  console.error('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━');
}

function main() {
  const installedFlag = readInstalledFlag();
  if (installedFlag && checkedRecently(installedFlag, Date.now())) {
    return 0;
  }

  let playwrightVersion;
  try {
    playwrightVersion = fetchPlaywrightVersion();
  } catch (error) {
    if (installedFlag) {
      // インストール済みなので、確かめられなくても今のブラウザで続ける（次のセッションでまた確かめる）
      console.log(`⚠️ Playwright の最新バージョンを確かめられなかったため、インストール済みの Playwright ${installedFlag.playwrightVersion} で続けます（${error.message.split('\n')[0]}）`);
      return 0;
    }
    reportInstallFailure(error);
    return 1;
  }

  if (installedFlag && installedFlag.playwrightVersion === playwrightVersion) {
    writeInstalledFlag({ ...installedFlag, checkedAt: new Date().toISOString() });
    return 0;
  }

  try {
    installChromium(playwrightVersion, installedFlag);
    return 0;
  } catch (error) {
    reportInstallFailure(error);
    return 1;
  }
}

process.exit(main());
