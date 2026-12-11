/* Bookmarklet source. Runs only on chatgpt.com; never sends tokens elsewhere.
 * Arm it, then submit a message. The intercepted browser chat is NOT sent.
 * Reload the page after exporting to restore browser chat behavior.
 */
(() => {
  if (location.origin !== 'https://chatgpt.com') {
    alert('Open https://chatgpt.com first.');
    return;
  }
  const key = '__chatgptTokenBundleCapture';
  if (window[key]) {
    window[key].focus();
    return;
  }
  const original = window.fetch;
  const panel = document.createElement('div');
  panel.style.cssText = 'position:fixed;right:20px;top:20px;z-index:2147483647;background:#15181e;color:#fff;padding:20px;border:1px solid #697386;border-radius:12px;max-width:420px;font:14px/1.5 system-ui;box-shadow:0 8px 32px #0008';
  const title = document.createElement('strong');
  title.textContent = 'Capture token bundle';
  const status = document.createElement('p');
  status.textContent = 'Armed. Submit a message in ChatGPT. This capture will stop the browser chat request before it is sent.';
  const copy = document.createElement('button');
  copy.textContent = 'Copy JSON';
  copy.disabled = true;
  const close = document.createElement('button');
  close.textContent = 'Cancel / restore browser';
  const textarea = document.createElement('textarea');
  textarea.readOnly = true;
  textarea.hidden = true;
  textarea.setAttribute('aria-label', 'Captured token bundle JSON');
  textarea.style.cssText = 'display:block;width:100%;height:160px;margin-top:12px;color:#fff;background:#252b35';
  // hidden must remain effective even with the display style above.
  textarea.style.display = 'none';
  const cookieLabel = document.createElement('label');
  cookieLabel.textContent = 'Optional: paste the full Cookie request header from DevTools. Otherwise only JavaScript-visible cookies are exported; HttpOnly cookies are omitted.';
  cookieLabel.style.cssText = 'display:block;margin-top:12px;font-size:12px';
  const cookieInput = document.createElement('textarea');
  cookieInput.setAttribute('aria-label', 'Optional full Cookie header');
  cookieInput.setAttribute('autocomplete', 'off');
  cookieInput.spellcheck = false;
  cookieInput.style.cssText = 'display:block;width:100%;height:60px;margin-top:6px;color:#fff;background:#252b35';
  for (const button of [copy, close]) {
    button.style.cssText = 'padding:8px 12px;margin-right:8px;border:1px solid #697386;border-radius:6px;color:white;background:#303846;cursor:pointer';
  }
  panel.append(title, status, copy, close, textarea, cookieLabel, cookieInput);
  document.documentElement.append(panel);
  let bundle = null;
  const stop = () => {
    clearTimeout(timer);
    if (window.fetch === intercept) window.fetch = original;
    if (window[key]?.panel === panel) delete window[key];
    textarea.value = '';
    cookieInput.value = '';
    bundle = null;
    panel.remove();
  };
  const abort = () => Promise.reject(new DOMException('Browser send paused for token export', 'AbortError'));
  function intercept(input, init) {
    let url;
    try {
      url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
    } catch {
      return original.apply(this, arguments);
    }
    const method = String(init?.method ?? input?.method ?? 'GET').toUpperCase();
    if (url.origin !== location.origin || url.pathname !== '/backend-api/f/conversation' || method !== 'POST') {
      return original.apply(this, arguments);
    }
    // Keep retries paused until the user explicitly restores/reloads the page.
    if (bundle) return abort();
    const headers = new Headers(init?.headers ?? input?.headers);
    const chatreq = headers.get('OpenAI-Sentinel-Chat-Requirements-Token');
    const turnstile = headers.get('OpenAI-Sentinel-Turnstile-Token');
    const proof = headers.get('OpenAI-Sentinel-Proof-Token');
    const auth = headers.get('Authorization');
    if (!chatreq || !turnstile || !proof || !auth) {
      status.textContent = 'Stopped the browser send, but this request lacks Authorization or the three expected token headers. Reload and try again; this page may use a different Sentinel flow.';
      return abort();
    }
    let cookie = '';
    try { cookie = document.cookie; } catch {}
    bundle = {
      // Acquisition time for the local file provider, NOT a claim about server mint time.
      issued_at: Date.now() / 1000,
      chatreq,
      turnstile,
      proof,
      auth,
      cookie,
      cookie_scope: 'javascript-visible; HttpOnly cookies omitted',
      headers: {}
    };
    for (const [field, header] of Object.entries({
      device: 'OAI-Device-Id', session: 'OAI-Session-Id',
      version: 'OAI-Client-Version', build: 'OAI-Client-Build-Number',
      lang: 'OAI-Language', echo: 'OAI-Echo-Logs', telemetry: 'OAI-Telemetry',
      genui: 'oai-genui-client-actions', account: 'chatgpt-account-id'
    })) {
      if (headers.has(header)) bundle[field] = headers.get(header);
    }
    for (const name of ['X-OAI-IS-Pending-Updates', 'X-OAI-IS-Client-Observation']) {
      if (headers.has(name)) bundle.headers[name] = headers.get(name);
    }
    clearTimeout(timer);
    copy.disabled = false;
    status.textContent = 'Captured tokens, Authorization and visible cookies. Paste a full Cookie header below if needed, then Copy JSON. Browser chat stays paused until you reload or restore it.';
    copy.focus();
    return abort();
  }
  copy.onclick = async () => {
    if (!bundle) return;
    const fullCookie = (cookieInput.value || '').trim().replace(/^cookie:\s*/i, '');
    const exported = fullCookie ? {...bundle, cookie: fullCookie, cookie_scope: 'user-supplied-header'} : bundle;
    const json = JSON.stringify(exported, null, 2);
    try {
      await navigator.clipboard.writeText(json);
      status.textContent = 'Copied auth, cookies and tokens. ' + (fullCookie ? 'Using your supplied Cookie header. ' : 'HttpOnly cookies are NOT included. ') + 'Save the JSON and use it promptly. Reload this page before browser chat.';
    } catch {
      textarea.hidden = false;
      textarea.style.display = 'block';
      textarea.value = json;
      textarea.focus();
      textarea.select();
      status.textContent = 'Clipboard permission was denied. The JSON is selected below: press Ctrl+C (Cmd+C on macOS).';
    }
  };
  close.onclick = stop;
  window[key] = {panel, focus: () => {panel.scrollIntoView(); (bundle ? copy : close).focus();}};
  window.fetch = intercept;
  const timer = setTimeout(() => {
    if (!bundle) {
      if (window.fetch === intercept) window.fetch = original;
      status.textContent = 'No matching chat request captured within two minutes. Close this panel, reload the page, and arm the bookmarklet again.';
    }
  }, 120000);
})();
