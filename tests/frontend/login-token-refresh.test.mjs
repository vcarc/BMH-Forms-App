import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

// The module reads window.debugLogger on load and is otherwise only exercised in a browser.
globalThis.window = { debugLogger: { log() {}, warn() {}, info() {}, error() {} } };
globalThis.document = { getElementById: () => null, querySelector: () => null, addEventListener() {} };
// Browser modules are loaded from source; the countdown component is not part of what is tested here.
const source = readFileSync(resolve('app/static/js/utils/formSubmissionHandler.js'), 'utf8')
  .replace(/^import \{ CountdownTimer \}.*$/m, 'class CountdownTimer {}');
const { FormSubmissionHandler } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);

function loginForm(url = '/csrf-token') {
  const input = { value: 'token-in-the-page' };
  const form = {
    getAttribute: name => (name === 'data-csrf-url' ? url : null),
    querySelector: selector => (selector === 'input[name="csrf_token"]' ? input : null),
  };
  const handler = Object.create(FormSubmissionHandler.prototype);
  handler.form = form;
  handler.submitBtn = { insertAdjacentElement() { throw new Error('no error element may be added'); } };
  return { handler, input };
}

async function withFetch(implementation, run) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = (...args) => { calls.push(args); return implementation(...args); };
  try { await run(calls); } finally { globalThis.fetch = original; }
}

const json = (status, body) => Promise.resolve({ ok: status < 400, status, json: async () => body });

test('a reachable server gives the form a current token', async () => {
  const { handler, input } = loginForm();
  await withFetch(() => json(200, { csrf_token: 'fresh-token' }), async calls => {
    await handler.refreshCsrfToken();
    assert.equal(input.value, 'fresh-token');
    assert.equal(calls[0][0], '/csrf-token');
    assert.equal(calls[0][1].cache, 'no-store');
  });
});

test('a form without a token endpoint does not ask for one', async () => {
  const { handler, input } = loginForm(null);
  await withFetch(() => assert.fail('no request expected'), async calls => {
    await handler.refreshCsrfToken();
    assert.equal(calls.length, 0);
    assert.equal(input.value, 'token-in-the-page');
  });
});

for (const [name, answer] of [
  ['the network is down (offline)', () => Promise.reject(new TypeError('Failed to fetch'))],
  ['the server answers 503', () => json(503, {})],
  ['the answer carries no token', () => json(200, {})],
  ['the answer is not JSON', () => Promise.resolve({ ok: true, status: 200, json: async () => { throw new SyntaxError('x'); } })],
]) {
  test(`the refresh is best effort: ${name}, so the form keeps its token and submits as a plain form`, async () => {
    const { handler, input } = loginForm();
    await withFetch(answer, async () => {
      await handler.refreshCsrfToken();              // resolves: the caller goes on to submit natively
      assert.equal(input.value, 'token-in-the-page');
    });
  });
}

test('a refresh that hangs is abandoned after ten seconds and the form still submits', async () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const { handler, input } = loginForm();
    await withFetch((url, { signal }) => new Promise((resolve, reject) =>
      signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))), async () => {
      const pending = handler.refreshCsrfToken();
      mock.timers.tick(10000);
      await pending;
      assert.equal(input.value, 'token-in-the-page');
    });
  } finally { mock.timers.reset(); }
});

test('a login double-click while the token is being refreshed submits the form once', async () => {
  const { handler } = loginForm();
  let submissions = 0;
  handler.isProcessing = false;
  handler.options = { autoSubmit: true, customHandler: null };
  handler.setLoadingState = () => {};
  handler.setFallbackTimeout = () => {};
  handler.recaptcha = { executeRecaptcha: async () => true };
  handler.form.submit = () => { submissions += 1; };
  let release;
  await withFetch(() => new Promise(resolve => { release = () => resolve({ ok: true, status: 200, json: async () => ({ csrf_token: 'fresh' }) }); }), async () => {
    const event = () => ({ preventDefault() {} });
    const first = handler.handleSubmit(event());
    const second = handler.handleSubmit(event());          // the second click arrives while the refresh is pending
    release();
    await Promise.all([first, second]);
  });
  assert.equal(submissions, 1);
});

test('after an offline refresh the form is still submitted exactly once, with the token it had', async () => {
  const { handler, input } = loginForm();
  let submissions = 0;
  handler.isProcessing = false;
  handler.options = { autoSubmit: true, customHandler: null };
  handler.setLoadingState = () => {};
  handler.setFallbackTimeout = () => {};
  handler.recaptcha = { executeRecaptcha: async () => true };
  handler.form.submit = () => { submissions += 1; };
  await withFetch(() => Promise.reject(new TypeError('Failed to fetch')), async () => {
    await handler.handleSubmit({ preventDefault() {} });
  });
  assert.equal(submissions, 1);
  assert.equal(input.value, 'token-in-the-page');
});
