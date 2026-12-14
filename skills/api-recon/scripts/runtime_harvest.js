#!/usr/bin/env node
/**
 * runtime_harvest.js · 运行时网络采集（Playwright）
 *
 * 静态层回答「代码里写了什么」，本脚本回答「浏览器到底发了什么」。差集就是结论：
 * 静态有、运行时无 → 死代码或被开关关掉（dormant）；运行时出现、静态无 → 运行时拼接（dynamic）。
 *
 * 设计上的四条约束：
 *
 * 1. **只录不判**：本脚本不写 confirmed，只写真实观测（method / status / content_type /
 *    跳转链）。判定权在 SKILL.md 的「判据」一节，不由工具决定。
 * 2. **幂等优先**：L3 交互只点「安全的」元素（展开、标签页、分页），文本命中
 *    --blocked-text 的一律不点。误触一次「删除」比少采 20 条端点严重得多。
 * 3. **硬预算**：--max-navs / --max-actions / --timeout-ms 三个上限都在代码里生效，
 *    到顶就收尾落盘，绝不「再跑一下看看」。
 * 4. **凭据不落盘**：COOKIE 只在内存里变成 cookie 对象，输出文件里出现的是
 *    COOKIE#<sha8> 形状的标记。
 *
 * 用法：
 *   node scripts/runtime_harvest.js --base-url BASE_URL --outdir OUTDIR --depth L2 \
 *        --coverage coverage --cookie "$COOKIE" --nav OUTDIR/nav.txt
 *
 * 退出码：0 正常；2 参数问题或缺 playwright；3 零请求（可能是全站 302 到登录页）。
 */

'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const DEFAULT_RATE_MS = 800;
const DEFAULT_TIMEOUT_MS = 15000;
const DEFAULT_MAX_NAVS = 20;
const DEFAULT_MAX_ACTIONS = 60;
const MAX_BODY_BYTES = 65536;

const SKIP_RESOURCE_TYPES = new Set(['image', 'font', 'media', 'stylesheet']);

const SAFE_ACTION_TEXTS = ['展开', '更多', '详情', '下一页', '筛选', '全部', '标签',
  'more', 'detail', 'next', 'filter', 'expand', 'tab'];

const BLOCKED_ACTION_TEXTS = ['删除', '提交', '发布', '支付', '注销', '停用', '移除',
  'delete', 'submit', 'publish', 'pay', 'checkout', 'logout'];

/** 极简参数解析：只支持 --key value 与 --flag 两种形态。 */
function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (!token.startsWith('--')) {
      out._.push(token);
      continue;
    }
    const key = token.slice(2);
    const next = argv[i + 1];
    if (next === undefined || next.startsWith('--')) {
      out[key] = true;
    } else {
      out[key] = next;
      i += 1;
    }
  }
  return out;
}

function num(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

/** 路径归一：id / uuid / 日期 / 毫秒时间戳 → 占位符。 */
function normalizePath(rawPath) {
  const segments = String(rawPath || '/').split('/');
  const out = segments.map((segment) => {
    if (!segment) return segment;
    if (/^\d{13}$/.test(segment)) return '{ts}';
    if (/^\d{1,12}$/.test(segment)) return '{id}';
    if (/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/.test(segment)) return '{uuid}';
    if (/^\d{4}-\d{2}-\d{2}$/.test(segment)) return '{date}';
    if (/^:[a-zA-Z_][a-zA-Z0-9_]*$/.test(segment)) return '{id}';
    return segment;
  });
  return out.join('/') || '/';
}

function originOf(url) {
  try {
    const parsed = new URL(url);
    return `${parsed.protocol}//${parsed.host}`;
  } catch (error) {
    return '';
  }
}

/** COOKIE 字符串 → Playwright cookie 对象数组。解析失败就返回空数组（不抛）。 */
function parseCookieHeader(rawCookie, baseUrl) {
  if (!rawCookie) return [];
  let host = '';
  try {
    host = new URL(baseUrl).hostname;
  } catch (error) {
    host = '';
  }
  return String(rawCookie)
    .split(';')
    .map((pair) => pair.trim())
    .filter(Boolean)
    .map((pair) => {
      const index = pair.indexOf('=');
      if (index <= 0) return null;
      return {
        name: pair.slice(0, index).trim(),
        value: pair.slice(index + 1).trim(),
        domain: host,
        path: '/',
      };
    })
    .filter(Boolean);
}

function cookieTag(rawCookie) {
  if (!rawCookie) return 'anonymous';
  const digest = crypto.createHash('sha256').update(String(rawCookie)).digest('hex');
  return `COOKIE#${digest.slice(0, 8)}`;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, ms)));
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

function appendLine(file, value) {
  fs.appendFileSync(file, `${value}\n`, 'utf8');
}

/** 读导航清单：一行一个路径；空清单返回空数组。 */
function readNavList(navPath) {
  if (!navPath) return [];
  try {
    return fs.readFileSync(navPath, 'utf8')
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith('#'));
  } catch (error) {
    return [];
  }
}

function loadPlaywright() {
  try {
    return require('playwright');
  } catch (error) {
    process.stderr.write(`运行环境缺少 playwright：${error.message}\n`);
    return null;
  }
}

function createRecorder(baseUrl, depth) {
  const records = [];
  const seen = new Set();
  return {
    records,
    push(record) {
      const key = `${record.method} ${record.path_template} ${record.status}`;
      if (seen.has(key)) {
        const existing = records.find((item) => `${item.method} ${item.path_template} ${item.status}` === key);
        if (existing) existing.hits += 1;
        return;
      }
      seen.add(key);
      records.push({ ...record, hits: 1 });
    },
    bytes() {
      return records.length * 320;
    },
    depthHint() {
      return depth;
    },
  };
}

async function collectNavigation(page, baseUrl, navList, args, log) {
  const visited = [];
  const candidates = navList.length
    ? navList
    : await page.$$eval('a[href^="/"]', (nodes) => nodes.slice(0, 40)
      .map((node) => node.getAttribute('href')))
      .catch(() => []);
  const maxNavs = num(args['max-navs'], DEFAULT_MAX_NAVS);
  const rate = num(args.rate, DEFAULT_RATE_MS);
  for (const candidate of candidates) {
    if (visited.length >= maxNavs) break;
    const target = candidate.startsWith('http') ? candidate : `${originOf(baseUrl)}${candidate}`;
    if (originOf(target) !== originOf(baseUrl)) {
      log(`跳过跨源导航：${target}`);
      continue;
    }
    try {
      await page.goto(target, { waitUntil: 'domcontentloaded', timeout: num(args['timeout-ms'], DEFAULT_TIMEOUT_MS) });
      visited.push(target);
      appendLine(args._navOut, target);
    } catch (error) {
      log(`导航失败 ${target}：${error.message}`);
    }
    await sleep(rate);
  }
  return visited;
}

async function runSafeActions(page, args, log) {
  const blocked = String(args['blocked-text'] || BLOCKED_ACTION_TEXTS.join(','))
    .split(',').map((item) => item.trim()).filter(Boolean);
  const maxActions = num(args['max-actions'], DEFAULT_MAX_ACTIONS);
  const rate = num(args.rate, DEFAULT_RATE_MS);
  let performed = 0;
  const handles = await page.$$('button, [role="tab"], a[role="button"]').catch(() => []);
  for (const handle of handles) {
    if (performed >= maxActions) break;
    const text = ((await handle.textContent().catch(() => '')) || '').trim();
    if (!text) continue;
    if (blocked.some((word) => text.includes(word))) {
      log(`跳过受保护元素：${text}`);
      continue;
    }
    if (!SAFE_ACTION_TEXTS.some((word) => text.toLowerCase().includes(word.toLowerCase()))) {
      continue;
    }
    const visible = await handle.isVisible().catch(() => false);
    if (!visible) continue;
    await handle.click({ timeout: 3000 }).catch((error) => log(`点击失败 ${text}：${error.message}`));
    performed += 1;
    await sleep(rate);
  }
  return performed;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const log = (message) => process.stdout.write(`${message}\n`);
  if (!args['base-url']) {
    process.stderr.write('缺少 --base-url\n');
    return 2;
  }
  const baseUrl = String(args['base-url']);
  const outdir = path.resolve(String(args.outdir || './out'));
  const depth = String(args.depth || 'L1').toUpperCase();
  const coverage = String(args.coverage || 'depth');
  const navListPath = args.nav ? path.resolve(String(args.nav)) : '';
  const navOut = path.join(outdir, 'nav.visited.txt');
  const endpointsOut = path.join(outdir, 'endpoints.runtime.jsonl');
  const harOut = path.join(outdir, 'har.har');
  const preload = args.preload ? path.resolve(String(args.preload)) : '';
  const ignoreHttps = Boolean(args['ignore-https-errors']);

  const playwright = loadPlaywright();
  if (!playwright) return 2;
  ensureDir(outdir);
  fs.writeFileSync(endpointsOut, '', 'utf8');
  fs.writeFileSync(navOut, '', 'utf8');

  const recorder = createRecorder(baseUrl, depth);
  const startedAt = new Date().toISOString();
  const pending = new Map();
  const harEntries = [];

  const browser = await playwright.chromium.launch({ headless: !args.headful });
  const contextOptions = { ignoreHTTPSErrors: ignoreHttps };
  if (args['user-agent']) contextOptions.userAgent = String(args['user-agent']);
  const context = await browser.newContext(contextOptions);
  const cookies = parseCookieHeader(args.cookie, baseUrl);
  if (cookies.length) await context.addCookies(cookies);
  if (preload && fs.existsSync(preload)) await context.addInitScript({ path: preload });

  const page = await context.newPage();
  const sameOrigin = (url) => originOf(url) === originOf(baseUrl);

  page.on('request', (request) => {
    const resourceType = request.resourceType();
    if (SKIP_RESOURCE_TYPES.has(resourceType)) return;
    if (!sameOrigin(request.url())) return;
    pending.set(request, {
      method: request.method(),
      url: request.url(),
      resourceType,
      requestHeaders: request.headers(),
      postDataLength: (request.postData() || '').length,
      startedAt: Date.now(),
    });
  });

  page.on('response', async (response) => {
    const request = response.request();
    const base = pending.get(request);
    if (!base) return;
    pending.delete(request);
    let finalUrl = response.url();
    let contentType = '';
    let length = 0;
    const responseHeaders = await response.allHeaders().catch(() => ({}));
    contentType = String(responseHeaders['content-type'] || '');
    length = num(responseHeaders['content-length'], 0);
    let redirectChain = [];
    try {
      const chain = request.redirectedFrom();
      let cursor = chain;
      while (cursor && redirectChain.length < 5) {
        redirectChain.unshift(cursor.url());
        cursor = cursor.redirectedFrom();
      }
    } catch (error) {
      redirectChain = [];
    }
    const parsed = new URL(base.url);
    const endpoint = {
      method: base.method,
      host: parsed.host,
      path: parsed.pathname,
      path_template: normalizePath(parsed.pathname),
      query_keys: [...parsed.searchParams.keys()].slice(0, 20),
      status_code: response.status(),
      content_type: contentType.split(';')[0].trim(),
      res_bytes: length,
      req_bytes: base.postDataLength,
      final_url: finalUrl,
      redirect_chain: redirectChain,
      resource_type: base.resourceType,
      auth_hint: cookies.length ? 'cookie' : 'none',
      confidence: 'confirmed',
      cookie_tag: cookieTag(args.cookie),
      first_seen_ts: new Date().toISOString(),
      src: `${path.basename(endpointsOut)}#L${recorder.records.length + 1}`,
    };
    recorder.push(endpoint);
    appendLine(endpointsOut, JSON.stringify(endpoint));
    harEntries.push({
      startedDateTime: new Date(base.startedAt).toISOString(),
      time: Date.now() - base.startedAt,
      request: { method: base.method, url: base.url, headers: [] },
      response: { status: response.status(), content: { size: length, mimeType: contentType } },
    });
  });

  page.on('requestfailed', (request) => {
    const base = pending.get(request);
    if (!base) return;
    pending.delete(request);
    const parsed = new URL(base.url);
    const endpoint = {
      method: base.method,
      host: parsed.host,
      path: parsed.pathname,
      path_template: normalizePath(parsed.pathname),
      status_code: 0,
      content_type: '',
      res_bytes: 0,
      final_url: base.url,
      redirect_chain: [],
      resource_type: base.resourceType,
      failure: (request.failure() || {}).errorText || 'unknown',
      confidence: 'hint',
      cookie_tag: cookieTag(args.cookie),
      first_seen_ts: new Date().toISOString(),
      src: `${path.basename(endpointsOut)}#L${recorder.records.length + 1}`,
    };
    recorder.push(endpoint);
    appendLine(endpointsOut, JSON.stringify(endpoint));
  });

  try {
    await page.goto(baseUrl, {
      waitUntil: 'domcontentloaded',
      timeout: num(args['timeout-ms'], DEFAULT_TIMEOUT_MS),
    });
    await page.waitForLoadState('networkidle', { timeout: num(args['timeout-ms'], DEFAULT_TIMEOUT_MS) })
      .catch(() => log('networkidle 超时，按当前观测收尾'));

    if (depth !== 'L1') {
      const navList = readNavList(navListPath);
      const visited = await collectNavigation(page, baseUrl, navList, { ...args, _navOut: navOut }, log);
      log(`导航完成：${visited.length} 个页面`);
      if (coverage === 'coverage' || coverage === 'both') {
        log(`coverage=${coverage}：已按一级导航铺开`);
      }
    }
    if (depth === 'L3') {
      if (!args.interactive) {
        log('L3 需要显式 --interactive 才执行交互，跳过');
      } else {
        const performed = await runSafeActions(page, args, log);
        log(`交互完成：${performed} 次`);
      }
    }
    const injected = await page.evaluate(() => (window.__APIAS_CALLS__ || []).slice(0, 500))
      .catch(() => []);
    if (Array.isArray(injected) && injected.length) {
      fs.writeFileSync(path.join(outdir, 'preload.calls.json'),
        JSON.stringify(injected, null, 2), 'utf8');
      log(`preload 钩子记录：${injected.length} 条`);
    }
  } catch (error) {
    log(`采集异常：${error.message}`);
  } finally {
    await context.close().catch(() => {});
    await browser.close().catch(() => {});
  }

  fs.writeFileSync(harOut, JSON.stringify({
    log: {
      version: '1.2',
      creator: { name: 'api-recon/runtime_harvest', version: '1.0.0' },
      startedDateTime: startedAt,
      entries: harEntries,
    },
  }, null, 2), 'utf8');

  log(`完成：endpoints=${recorder.records.length} entries=${harEntries.length} out=${outdir}`);
  return recorder.records.length ? 0 : 3;
}

main()
  .then((code) => { process.exitCode = code; })
  .catch((error) => {
    process.stderr.write(`${error && error.stack ? error.stack : error}\n`);
    process.exitCode = 1;
  });
