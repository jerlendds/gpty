// Browser environment for the challenge interpreter captured in the supplied HAR.
// No application HTTP traffic uses Chromium: intercepted navigation is local.
import {spawn} from 'node:child_process';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createInterface} from 'node:readline';

let browser, profile, socket, session, serial = 0;
const pending = new Map();
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
function call(method, params = {}, target = session) {
  const id = ++serial;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {pending.delete(id); reject(Error('Browser operation timed out'));}, 15000);
    pending.set(id, {resolve, reject, timer});
    socket.send(JSON.stringify({id, method, params, ...(target ? {sessionId: target} : {})}));
  });
}
async function evaluate(expression) {
  const r = await call('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
  if (r.exceptionDetails) throw Error('Captured challenge interpreter failed');
  return r.result.value;
}
async function initialize(input) {
  profile = await mkdtemp(join(tmpdir(), 'chatgpt-challenge-'));
  browser = spawn(process.env.CHATGPT_CHROMIUM || 'chromium', [
    '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-background-networking', '--disable-component-update',
    '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0',
    `--user-data-dir=${profile}`, 'about:blank',
  ], {stdio: 'ignore'});
  browser.on('error', () => {});
  let info;
  for (let i = 0; i < 150; i++) {
    if (browser.exitCode !== null) throw Error('Chromium exited before startup');
    try {info = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).trim().split('\n'); break;} catch {}
    await delay(100);
  }
  if (!info) throw Error('Chromium startup timed out');
  socket = new WebSocket(`ws://127.0.0.1:${info[0]}${info[1]}`);
  await new Promise((resolve, reject) => {socket.onopen = resolve; socket.onerror = () => reject(Error('Browser connection failed'));});
  socket.onmessage = ({data}) => {
    const message = JSON.parse(data);
    if (message.id) {
      const p = pending.get(message.id);
      if (!p) return;
      pending.delete(message.id); clearTimeout(p.timer);
      if (message.error) p.reject(Error('Browser command failed')); else p.resolve(message.result);
    } else if (message.method === 'Fetch.requestPaused') {
      // Never issue a browser HTTP request or execute page application scripts.
      call('Fetch.fulfillRequest', {requestId: message.params.requestId,
        responseCode: 200, responseHeaders: [{name:'Content-Type',value:'text/html'}],
        body: Buffer.from('<!doctype html><html><head></head><body></body></html>').toString('base64')
      }, message.sessionId).catch(() => {});
    }
  };
  const target = await call('Target.createTarget', {url:'about:blank'}, null);
  session = (await call('Target.attachToTarget', {targetId:target.targetId,flatten:true}, null)).sessionId;
  await call('Fetch.enable', {patterns:[{urlPattern:'*'}]});
  await call('Network.setUserAgentOverride', {userAgent:input.userAgent,acceptLanguage:input.language});
  if (input.cookies.length) await call('Network.setCookies', {cookies:input.cookies});
  await call('Page.navigate', {url:'https://chatgpt.com/'});
  for(let i=0;i<100;i++) {
    if (await evaluate('location.origin === "https://chatgpt.com" && document.readyState === "complete"')) break;
    await delay(50);
  }
  await evaluate(`document.documentElement.setAttribute('data-build',${JSON.stringify(input.build)});
    for (const src of ${JSON.stringify(input.scripts)}) {
      const s=document.createElement('script');s.type='text/plain';s.src=src;document.head.appendChild(s);
    }`);
  await evaluate(input.source);
  return {ready:true};
}
async function close() {
  socket?.close();
  if (browser && browser.exitCode === null) {
    const exited = new Promise(resolve => browser.once('exit', resolve));
    browser.kill();
    await Promise.race([exited, delay(2000)]);
    if (browser.exitCode === null) browser.kill('SIGKILL');
  }
  if(profile) await rm(profile, {recursive:true,force:true,maxRetries:5,retryDelay:100});
}
try {
  for await (const line of createInterface({input:process.stdin,terminal:false})) {
    try {
      const input=JSON.parse(line);
      let result;
      if(input.op==='init') result=await initialize(input);
      else if(input.op==='requirements') result=await evaluate('window.__challenge.requirements()');
      else if(input.op==='solve') result=await evaluate(`window.__challenge.solve(${JSON.stringify(input.prepared)},${JSON.stringify(input.p)})`);
      else if(input.op==='close') break;
      else throw Error('Unknown browser operation');
      process.stdout.write(JSON.stringify({result})+'\n');
    } catch {
      // Challenge data, auth, and cookies must never appear in diagnostics.
      process.stdout.write(JSON.stringify({error:'Challenge browser operation failed'})+'\n');
    }
  }
} finally {await close();}
