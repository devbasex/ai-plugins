// nd-factory のフロントを、利用者の Chrome の専用のタブ 1 つで読む・操作する部品（Node 22 以降、依存なし）
//   コマンド: node front.mjs look <パス> … / shot <ファイル> / show / close
//   部品:     import { front } from './front.mjs'
// 環境変数: FRONT_ORIGIN（必須。https://…）・FRONT_CDP（既定 http://127.0.0.1:9222）・FRONT_TAB（タブの ID を置くファイル。必須）・
//           FRONT_ALSO（ほかに操作してよい origin。空白区切り。例 https://github.com）
import { lookup } from 'node:dns/promises';
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { isIP } from 'node:net';
import { fileURLToPath } from 'node:url';

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
/** いちばん手前のダイアログ（ページの中の式） */
export const DIALOG = `[...document.querySelectorAll('dialog[open],[role=dialog]')].pop()`;
export const MAIN = `(document.querySelector('main')||document.body)`;

const need = (name) => {
  const value = process.env[name];
  if (!value) throw new Error(`環境変数 ${name} が無い`);
  return value;
};
const NAME = `(e=>(e.getAttribute('aria-label')||e.innerText||e.value||'').trim().replace(/\\s*\\n\\s*/g,' '))`;
const CONTROLS = 'button,a,summary,input,select,textarea,[role=button],[role=menuitem],[role=option]';

const TEXT_LIMIT = 4000;
const CONTROLS_LIMIT = 80;

/** look の出力を組み立てる。上限で切ったときだけ、全体の量・出した量・続きの読み方を 1 行で足す */
export const lookOutput = (at, text, controls) => {
  const cut = [['文字', text.length, TEXT_LIMIT], ['操作できるもの', controls.length, CONTROLS_LIMIT]]
    .filter(([, total, limit]) => total > limit)
    .map(([label, total, limit]) => `${label} ${total.toLocaleString('en-US')} のうち ${limit.toLocaleString('en-US')} まで`);
  const notice = cut.length ? `（切って出した: ${cut.join('・')}。続きは、部品の text(範囲)・controls(範囲) で範囲を絞って読む）\n` : '';
  return `===== ${at}\n${notice}${text.slice(0, TEXT_LIMIT)}\n--- 操作できるもの\n${controls.slice(0, CONTROLS_LIMIT).join('\n')}`;
};

/** 専用のタブにつなぐ。前に開いたタブが残っていれば使い、無ければ背面に作る */
export async function front() {
  const origin = new URL(need('FRONT_ORIGIN')).origin;
  const allowed = [origin, ...(process.env.FRONT_ALSO ?? '').split(/\s+/).filter(Boolean).map((u) => new URL(u).origin)];
  const file = need('FRONT_TAB');
  const base = new URL(process.env.FRONT_CDP ?? 'http://127.0.0.1:9222');
  // Chrome は IP と localhost のほかの Host を拒むので、名前は IP に直す
  if (base.hostname !== 'localhost' && !isIP(base.hostname)) base.hostname = (await lookup(base.hostname, 4)).address;
  const version = await (await fetch(new URL('/json/version', base), { signal: AbortSignal.timeout(5000) })).json();
  const ws = new WebSocket(`ws://${base.host}${new URL(version.webSocketDebuggerUrl).pathname}`);
  await new Promise((ok, ng) => { ws.onopen = ok; ws.onerror = () => ng(new Error('Chrome につながらない')); });
  let seq = 0;
  const waits = new Map();
  ws.onmessage = ({ data }) => { const m = JSON.parse(data); waits.get(m.id)?.(m); waits.delete(m.id); };
  const raw = async (method, params = {}, sessionId) => {
    const id = ++seq;
    const reply = await new Promise((ok, ng) => {
      const timer = setTimeout(() => ng(new Error(`応答が無い: ${method}`)), 30000);
      waits.set(id, (m) => { clearTimeout(timer); ok(m); });
      ws.send(JSON.stringify({ id, method, params, sessionId }));
    });
    if (reply.error) throw new Error(`${method}: ${reply.error.message}`);
    return reply.result;
  };

  let targetId = existsSync(file) ? readFileSync(file, 'utf8').trim() : '';
  if (!(await raw('Target.getTargets')).targetInfos.some((t) => t.targetId === targetId)) {
    ({ targetId } = await raw('Target.createTarget', { url: 'about:blank', background: true }));
    writeFileSync(file, targetId);
  }
  const { sessionId } = await raw('Target.attachToTarget', { targetId, flatten: true });
  const send = (method, params) => raw(method, params, sessionId);
  // 背面のタブは、フォーカスがあると見せないと会話を読み込まない
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });

  const ev = async (expression) => {
    const r = await send('Runtime.evaluate', { returnByValue: true, awaitPromise: true, expression });
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception?.description ?? r.exceptionDetails.text).slice(0, 300));
    return r.result.value;
  };
  const guard = async () => {
    const at = await ev('location.origin');
    if (!allowed.includes(at)) throw new Error(`操作してよい origin ではない: ${at}`);
  };
  // 条件の式が真になるまで待つ。ページの移動の途中の失敗は、まだ真でないとみなす
  const until = async (expression, ms = 15000) => {
    for (const end = Date.now() + ms; Date.now() < end; await sleep(300)) if (await ev(expression).catch(() => false)) return true;
    return false;
  };
  const go = async (to, ms) => {
    const url = new URL(to, origin);
    if (!allowed.includes(url.origin)) throw new Error(`開いてよい origin ではない: ${url.origin}`);
    await send('Page.navigate', { url: url.href });
    // スケルトンだけの瞬間を済んだと取り違えないよう、文字が 3 回続けて同じになるまで見る
    let last = '';
    let same = 0;
    for (const end = Date.now() + (ms ?? 15000); Date.now() < end;) {
      await sleep(400);
      const now = await ev(`document.readyState==='complete'?${MAIN}.innerText.trim():''`).catch(() => '');
      same = now.length > 20 && now === last && !/読み込んでいます/.test(now) ? same + 1 : 0;
      last = now;
      if (same === 2) return true;
    }
    return false;
  };
  const press = async (element) => {
    await guard();
    const p = await ev(`(()=>{const e=${element};if(!e)return null;e.scrollIntoView({block:'center'});const b=e.getBoundingClientRect();
      return{x:b.x+b.width/2,y:b.y+b.height/2,off:!!e.disabled||e.getAttribute('aria-disabled')==='true'}})()`);
    if (!p || p.off) throw new Error(p ? '押せない状態' : '要素が無い');
    for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x: p.x, y: p.y, button: 'left', clickCount: 1 });
    await sleep(500);
  };
  // 名前が完全に一致し、見えている要素が 1 つのときだけ押す
  const click = async (name, scope = 'document') => {
    const found = `[...${scope}.querySelectorAll(${JSON.stringify(CONTROLS)})].filter(e=>e.getClientRects().length&&${NAME}(e)===${JSON.stringify(name)})`;
    const n = await ev(`${found}.length`);
    if (n !== 1) throw new Error(`「${name}」が ${n} 個ある`);
    await press(`${found}[0]`);
  };
  // 欄を選び直して入れ、入った値を確かめる。値は出力しない
  const fill = async (element, text) => {
    await guard();
    await ev(`(()=>{const e=${element};e.focus();e.select?.()})()`);
    await send('Input.insertText', { text });
    await sleep(300);
    if ((await ev(`${element}.value`)) !== text) throw new Error('入った値が違う');
  };
  const text = (scope = MAIN) => ev(`${scope}?.innerText??''`);
  const controls = (scope = MAIN) => ev(`[...(${scope}??document.body).querySelectorAll(${JSON.stringify(CONTROLS)})].filter(e=>e.getClientRects().length).map(e=>{
    const label=e.labels?.length?[...e.labels].map(l=>l.innerText.trim()).join('/'):'';
    const state=['radio','checkbox'].includes(e.type)?(e.checked?'[x]':'[ ]'):e.tagName==='SELECT'?'='+(e.selectedOptions[0]?.text??''):'';
    return e.tagName.toLowerCase()+': '+(label||e.getAttribute('aria-label')||(e.matches('input,textarea')?e.placeholder:${NAME}(e))||'').replace(/\\s+/g,' ').slice(0,70)+state+(e.disabled?'（不可）':'')})`);
  return {
    send, ev, until, go, press, click, fill, text, controls,
    shot: async (path) => writeFileSync(path, Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).data, 'base64')),
    show: () => send('Page.bringToFront'),
    end: () => ws.close(),
    close: async () => { await raw('Target.closeTarget', { targetId }); rmSync(file, { force: true }); ws.close(); },
  };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [, , command, ...args] = process.argv;
  const t = await front();
  if (command === 'look') {
    for (const path of args.length ? args : [null]) {
      if (path !== null && !(await t.go(path))) console.log('（時間内に表示が落ち着かなかった。下は途中の表示）');
      const scope = (await t.ev(`!!${DIALOG}`)) ? DIALOG : MAIN;
      // クエリーには認可のコードが載ることがあるので、出力しない
      console.log(lookOutput(await t.ev('location.origin+location.pathname'), await t.text(scope), await t.controls(scope)));
    }
  } else if (command === 'shot' && args[0]) await t.shot(args[0]);
  else if (command === 'show') await t.show();
  else if (command === 'close') { await t.close(); process.exit(0); }
  else { console.error('使い方: node front.mjs look [パス …] | shot <ファイル> | show | close'); process.exitCode = 2; }
  t.end();
}
