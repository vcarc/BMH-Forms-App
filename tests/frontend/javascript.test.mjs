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
  const document = new EventTarget();
  document.getElementById = id => ({
    'question-form': form, 'back-button': back, 'next-button': {},
    'current-question': { value: '2' },
  })[id];
  document.querySelectorAll = () => [];
  document.querySelector = selector => selector === 'input[name="answer"]:checked'
    ? { value: '3' } : null;
  back.getAttribute = () => 'false';
  globalThis.document = document;
  try {
    const navigation = new NavigationComponent();
    const submissions = [];
    const backwards = [];
    document.addEventListener('formSubmit', event => submissions.push(event.detail));
    document.addEventListener('navigateToQuestion', event => backwards.push(event.detail));
    navigation.reinitialize();
    navigation.reinitialize();
    const submit = new Event('submit', { cancelable: true });
    const click = new Event('click', { cancelable: true });
    form.dispatchEvent(submit);
    back.dispatchEvent(click);
    assert.equal(submit.defaultPrevented, true, 'Submission must stay in the questionnaire');
    assert.equal(click.defaultPrevented, true, 'Back navigation must stay in the questionnaire');
    assert.deepEqual(submissions, [{ answer: '3', questionId: 2 }],
      'One submit must save the selected answer once');
    assert.deepEqual(backwards, [{ questionNumber: 1 }],
      'One back click must navigate to the previous question once');
  } finally {
    if (previousDocument === undefined) delete globalThis.document;
    else globalThis.document = previousDocument;
  }
});

test('the Form 3 chart without segments shows only its message, never the raw data', async () => {
  const source = readFileSync(resolve('app/static/js/components/forms/form3/SegmentChart.js'), 'utf8');
  const { default: SegmentChart } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
  const previousDocument = globalThis.document;
  const shown = [];
  globalThis.document = { createElement: () => ({ innerHTML: '' }) };
  try {
    SegmentChart.prototype.renderChart.call({
      segments: [], segmentData: { raw_marker: 1 }, container: { appendChild: element => shown.push(element.innerHTML) },
    });
  } finally {
    if (previousDocument === undefined) delete globalThis.document;
    else globalThis.document = previousDocument;
  }
  assert.equal(shown.length, 1);
  assert.equal(shown[0].replace(/<[^>]+>/g, '').trim(), 'Nenhum dado de segmento disponível');
});
