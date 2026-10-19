import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { spawnSync } from 'node:child_process';

function modules(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? modules(path) : entry.name.endsWith('.js') ? [path] : [];
  });
}

test('all application JavaScript modules parse successfully', () => {
  const files = modules(resolve('app/static/js'));
  assert.ok(files.length > 0, 'No application JavaScript found');
  for (const file of files) {
    const checked = spawnSync(process.execPath, ['--check', '--input-type=module'], {
      input: readFileSync(file, 'utf8'), encoding: 'utf8',
    });
    assert.equal(checked.status, 0, `${file}: ${checked.stderr}`);
  }
});

test('questionnaire navigation reinitialization keeps one handler per action', async () => {
  const source = readFileSync(resolve('app/static/js/components/NavigationComponent.js'), 'utf8');
  const { NavigationComponent } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
  const form = new EventTarget();
  const back = new EventTarget();
  const previousDocument = globalThis.document;
  globalThis.document = { getElementById: id => ({
    'question-form': form, 'back-button': back, 'next-button': {},
  })[id] };
  try {
    const navigation = new NavigationComponent();
    let submissions = 0;
    let backwards = 0;
    navigation.handleFormSubmit = () => { submissions += 1; };
    navigation.handleBackNavigation = () => { backwards += 1; };
    navigation.reinitialize();
    navigation.reinitialize();
    form.dispatchEvent(new Event('submit'));
    back.dispatchEvent(new Event('click'));
    assert.equal(submissions, 1, 'One submit must not trigger duplicate saves');
    assert.equal(backwards, 1, 'One back click must not navigate twice');
  } finally {
    if (previousDocument === undefined) delete globalThis.document;
    else globalThis.document = previousDocument;
  }
});
