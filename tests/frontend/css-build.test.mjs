import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const root = resolve(import.meta.dirname, '../..');

async function waitFor(predicate, message, output) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    if (await predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`${message}\n${output()}`);
}

test('CSS watcher runs without stdin and rebuilds template and JavaScript classes', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'bmh-css-watch-'));
  const output = join(dir, 'output.css');
  const template = join(root, 'app/templates', `.css-watch-test-${process.pid}.html`);
  const javascript = join(root, 'app/static/js', `.css-watch-test-${process.pid}.js`);
  let logs = '';
  const child = spawn(join(root, 'node_modules/.bin/tailwindcss'), [
    '-i', 'app/static/src/css/input.css', '-o', output, '--watch=always',
  ], { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.on('data', data => { logs += data; });
  child.stderr.on('data', data => { logs += data; });
  child.on('error', error => { logs += String(error); });
  const cssContains = async value => {
    try { return (await readFile(output, 'utf8')).includes(value); }
    catch (error) { if (error.code === 'ENOENT') return false; throw error; }
  };
  try {
    await waitFor(() => cssContains('--color-primary: #eee651'), 'Initial CSS did not build', () => logs);
    await writeFile(template, '<div class="bg-[#123abc]"></div>\n');
    await waitFor(() => cssContains('background-color: #123abc'), 'Template change did not rebuild', () => logs);
    await writeFile(javascript, 'export const className = "text-[#456def]";\n');
    await waitFor(() => cssContains('color: #456def'), 'JavaScript change did not rebuild', () => logs);
    await writeFile(template, '<div class="bg-[#987fed]"></div>\n');
    await waitFor(() => cssContains('background-color: #987fed'), 'Second template change did not rebuild', () => logs);
    assert.equal(child.exitCode, null, 'Watcher exited when stdin was closed');
  } finally {
    child.kill('SIGTERM');
    await new Promise(resolve => {
      if (child.exitCode !== null || child.signalCode !== null) return resolve();
      child.once('exit', resolve);
    });
    await Promise.all([rm(template, { force: true }), rm(javascript, { force: true }),
                       rm(dir, { force: true, recursive: true })]);
  }
});
