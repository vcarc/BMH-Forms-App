"""Capture real app pages with synthetic data and compare CSS migration screenshots.

Run in the development image (Chromium is already installed), without AWS or a
production database. See docs/TESTING.md for the visual comparison command.
"""
import argparse
from contextlib import contextmanager
import base64
import importlib
import json
import hashlib
import platform
from importlib.metadata import version
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
from unittest.mock import patch

from tests.support.artifacts import reset_artifacts

BROWSER_ARGS = ['--no-sandbox']


# One UTC instant for server and browser. Fixture records are dated October 17,
# so the approved dashboard references correctly display yesterday's activity.
VISUAL_NOW = datetime(2026, 10, 18, 10, 10, tzinfo=timezone.utc)


@contextmanager
def fixed_visual_time(instant=VISUAL_NOW):
    """Freeze the source clock, keeping real timezone and relative-date logic."""
    if instant.tzinfo is None:
        raise ValueError('Visual clock must be timezone-aware')
    with patch('app.services.time_service.datetime', wraps=datetime) as clock:
        clock.now.side_effect = lambda tz=None: (
            instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)
        )
        yield


def render_pages(output):
    from app import create_app
    from app.extensions import db
    from app.models import User, Patient, FormResult, UserResponse

    app = create_app({
        'TESTING': True, 'SECRET_KEY': 'visual-test-only',
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'SQLALCHEMY_TRACK_MODIFICATIONS': False, 'WTF_CSRF_ENABLED': False,
        'SESSION_TYPE': 'sqlalchemy', 'CACHE_TYPE': 'NullCache',
        'RATELIMIT_ENABLED': False, 'SCHEDULER_ENABLED': False,
        'MAIL_SUPPRESS_SEND': True, 'RECAPTCHA_SITE_KEY': None,
        'RECAPTCHA_SECRET_KEY': None,
    })
    pages = {}

    def save(client, name, path, status=200):
        response = client.get(path)
        assert response.status_code == status, (name, response.status_code, response.location)
        (output / f'{name}.html').write_bytes(response.data)
        pages[name] = path

    with app.app_context(), patch(
        'app.services.greeting_service.GreetingService.get_current_time_period',
        return_value='morning',
    ), fixed_visual_time():
        db.create_all()
        user = User(id=1, email='visual@example.test', full_name='Dra. Ana Silva',
                    cpf='12345678901', is_confirmed=True, is_cvs_member=True, is_admin=True)
        user.set_password('Synthetic-test-only-123!')
        db.session.add(user)
        db.session.flush()
        created = datetime(2026, 10, 17, 10, 0)
        for number in range(1, 5):
            name = f'form{number}'
            patient = Patient(name=f'Paciente Exemplo {number}',
                              email=f'patient{number}@example.test', professional_id=user.id)
            db.session.add(patient)
            db.session.flush()
            db.session.add(FormResult(
                form_name=name, short_id=f'pending{number}', form_token=f'visual-token-{number}',
                user_identifier=patient.email, patient_id=patient.id,
                professional_id='1', submission_status='pending',
                created_at=created + timedelta(minutes=number),
            ))
            questions = importlib.import_module(f'app.blueprints.forms.{name}.questions').QUESTIONS
            answers = {str(i): (i % (4 if number in (3, 4) else 5)) + (0 if number in (3, 4) else 1)
                       for i in range(1, len(questions) + 1)}
            scorer = importlib.import_module(f'app.blueprints.forms.{name}.scoring')
            db.session.add(FormResult(
                form_name=name, short_id=f'result0{number}', form_token=f'completed-token-{number}',
                share_id=f'00000000-0000-0000-0000-00000000000{number}', recipient_email=patient.email,
                user_identifier=patient.email, patient_id=patient.id,
                professional_id='1', submission_status='completed', created_at=created,
                result_data=json.dumps(scorer.process_responses(answers)),
            ))
            for question, answer in answers.items():
                db.session.add(UserResponse(
                    user_identifier=patient.email, professional_id='1', form_name=name,
                    form_token=f'completed-token-{number}', question_id=int(question), answer=str(answer),
                ))
        db.session.commit()

        public = app.test_client()
        for name, path in [('login', '/login'), ('register', '/criar-conta'),
                           ('forgot-password', '/esqueci-senha'),
                           ('terms', '/termos-de-uso'), ('privacy', '/privacidade')]:
            save(public, name, path)
        for number in range(1, 5):
            client = app.test_client()
            query = f'?token=visual-token-{number}&prof=1'
            save(client, f'form{number}-intro', f'/form{number}/intro{query}&show_intro=true')
            save(client, f'form{number}-question', f'/form{number}/question/1{query}')

        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=user.id, user_email=user.email, full_name=user.full_name,
                           is_cvs_member=True, is_admin=True)
        for name, path in [('home', '/home/'), ('dashboard', '/dashboard/'),
                           ('form-selection', '/avaliacoes/'), ('self-evaluation', '/paciente-zero/'),
                           ('admin-settings', '/admin/configuracoes'),
                           ('admin-security', '/admin/seguranca')]:
            save(client, name, path)
        for number in range(1, 5):
            save(client, f'result{number}', f'/resultados/result0{number}')
            save(client, f'result{number}-print', f'/resultados/result0{number}?print_mode=1')
        save(public, 'shared-verification', '/verify-share/00000000-0000-0000-0000-000000000001')
        save(client, 'compare-selection', '/comparativo/')
        for number in range(1, 5):
            form_client = app.test_client()
            query = f'?token=visual-token-{number}&prof=1'
            assert form_client.get(f'/form{number}/intro{query}&show_intro=true').status_code == 200
            questions = importlib.import_module(f'app.blueprints.forms.form{number}.questions').QUESTIONS
            for question in range(1, len(questions) + 1):
                response = form_client.post(f'/form{number}/save-answer{query}',
                                            json={'question_id': question, 'answer': 2})
                assert response.status_code == 200
            response = form_client.post(f'/form{number}/complete{query}', json={})
            assert response.status_code == 200, response.data
            save(form_client, f'form{number}-completion', f'/form{number}/completion{query}')
            comparison_id = f'10000000-0000-0000-0000-00000000000{number}'
            forms = FormResult.query.filter_by(form_name=f'form{number}', submission_status='completed').all()
            with client.session_transaction() as session:
                comparisons = session.get('comparisons', {})
                comparisons[comparison_id] = {
                    'form_ids': [form.id for form in forms], 'patient_id': forms[0].patient_id,
                    'is_self_evaluation': False, 'user_id': user.id,
                }
                session['comparisons'] = comparisons
            save(client, f'compare{number}', f'/comparativo/{comparison_id}')
        # Secondary screens are part of the UI contract too, not just the main forms.
        for name, path in [
            ('admin-database', '/admin/database-manager'),
            ('admin-import', '/admin/importar'),
            ('admin-cache', '/admin/cache-manager'),
            ('admin-email', '/admin/testar-email'),
            ('admin-scheduler', '/admin/scheduler'),
            ('result-send', '/resultados/result01/enviar'),
        ]:
            save(client, name, path)
        from app.services.auth_helpers import generate_reset_token
        reset_token = generate_reset_token(user)
        save(public, 'reset-password', f'/reset-password/{reset_token}')
        save(public, 'error-403', '/errors/403', status=403)
        save(public, 'error-500', '/errors/500', status=500)
        # Duplicate-form confirmation stops before sending or modifying results.
        response = client.post('/avaliacoes/', data={
            'form_type': 'existing_patient', 'recipient_email': 'patient1@example.test',
            'forms': 'form1',
        })
        assert response.status_code == 200, ('form-resend', response.status_code, response.location)
        (output / 'form-resend.html').write_bytes(response.data)
        pages['form-resend'] = '/avaliacoes/'
        db.session.remove()
        db.drop_all()
    (output / 'pages.json').write_text(json.dumps(pages, indent=2))


DIFF_IMAGES = """async ({before, after}) => {
  /* PIXELMATCH_SOURCE */
  async function load(data) {
    const image = new Image(); image.src = 'data:image/png;base64,' + data;
    await image.decode(); return image;
  }
  const a = await load(before), b = await load(after);
  const width = Math.max(a.width,b.width), height = Math.max(a.height,b.height);
  function pixels(image) {
    const canvas = document.createElement('canvas'); canvas.width=width; canvas.height=height;
    const ctx=canvas.getContext('2d'); ctx.drawImage(image,0,0);
    return ctx.getImageData(0,0,width,height);
  }
  const x=pixels(a), y=pixels(b); let rawChanged=0;
  const diffData = new Uint8ClampedArray(x.data.length);
  const changed = pixelmatch(x.data, y.data, diffData, width, height,
                            {threshold:0, includeAA:false});
  let roundingPixels=0;
  for (let i=0;i<x.data.length;i+=4) {
    if ([0,1,2,3].some(c => x.data[i+c] !== y.data[i+c])) {
      rawChanged++;
      // Keep strict differences reported; recognize only sparse 8-bit rounding.
      if (diffData[i] === 255 && diffData[i+1] === 0 && diffData[i+2] === 0 &&
          [0,1,2,3].every(c => Math.abs(x.data[i+c]-y.data[i+c]) <= 1)) roundingPixels++;
    }
  }
  const roundingOnly = changed > 0 && changed <= 8 && roundingPixels === changed && rawChanged <= 32;
  const canvas=document.createElement('canvas'); canvas.width=width; canvas.height=height;
  canvas.getContext('2d').putImageData(new ImageData(diffData,width,height),0,0);
  return {changed, rawChanged, roundingPixels, roundingOnly, antialiased:rawChanged-changed, pixels:width*height, sameSize:a.width===b.width&&a.height===b.height,
          diff:rawChanged ? canvas.toDataURL('image/png').split(',')[1] : null};
}"""

PIXELMATCH_SOURCE = (Path(__file__).parent / "vendor/pixelmatch.js").read_text().replace(
    "export default function pixelmatch", "function pixelmatch", 1)
DIFF_IMAGES = DIFF_IMAGES.replace("/* PIXELMATCH_SOURCE */", PIXELMATCH_SOURCE)



# Shared navigation needs public, professional, form, result and admin contexts.
MENU_PAGES = {'login', 'dashboard', 'form1-question', 'result1', 'admin-settings'}


def required_capture(name):
    if name.endswith('-mobile-menu.png'):
        return name.removesuffix('-mobile-menu.png') in MENU_PAGES
    if name.startswith(('form2-intro-', 'form3-intro-', 'form4-intro-',
                        'form2-completion-', 'form3-completion-', 'form4-completion-',
                        'error-403-')):
        return False
    return '-print-mobile-' not in name


def required_baselines(names):
    return {name for name in names if required_capture(name)}


def select_pages(pages, only=None):
    if not pages:
        raise ValueError('No pages available for visual capture')
    if only:
        unknown = set(only) - set(pages)
        if unknown:
            raise ValueError(f"Unknown visual pages: {', '.join(sorted(unknown))}")
        return [name for name in pages if name in only]
    return list(pages)


def capture(output, css, baseline=None, only=None, extra_states=False):
    names = select_pages(json.loads((output / 'pages.json').read_text()), only)
    from playwright.sync_api import sync_playwright
    import app

    static_root = Path(app.__file__).parent / 'static'

    class Handler(SimpleHTTPRequestHandler):
        def translate_path(self, path):
            from urllib.parse import urlsplit, unquote
            path = unquote(urlsplit(path).path)
            if path.startswith('/static/'):
                return str(static_root / path.removeprefix('/static/'))
            return super().translate_path(path)

        def log_message(self, *args):
            pass

    css_content = css.read_bytes()
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(output)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    report = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=BROWSER_ARGS)
            environment = {
                'browser': browser.version, 'playwright': version('playwright'),
                'system': platform.system(), 'machine': platform.machine(),
                'browser_args': BROWSER_ARGS,
                # Equal Chromium versions can still render different layouts
                # when production and test images contain different fonts.
                'fonts_sha256': hashlib.sha256(b''.join(
                    str(font.relative_to('/usr/share/fonts')).encode() +
                    hashlib.sha256(font.read_bytes()).digest()
                    for font in sorted(Path('/usr/share/fonts').rglob('*'))
                    if font.is_file()
                )).hexdigest(),
            }
            (output / 'environment.json').write_text(json.dumps(environment, indent=2))
            context = browser.new_context(locale='pt-BR', timezone_id='UTC', reduced_motion='reduce')
            origin = f'http://127.0.0.1:{server.server_port}'
            # No external analytics, email, CAPTCHA, CDN, or real user data.
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(origin + '/')
                          else route.abort())
            context.route('**/static/dist/css/output.css*', lambda route: route.fulfill(
                body=css_content, content_type='text/css'))
            page = context.new_page()
            page.clock.install(time=VISUAL_NOW)
            page.clock.set_fixed_time(VISUAL_NOW)
            cdp = context.new_cdp_session(page)
            for name in names:
                for device, width, height in [('desktop', 1440, 1000), ('mobile', 390, 844)]:
                    if not required_capture(f'{name}-{device}-default.png'):
                        continue
                    page.set_viewport_size({'width': width, 'height': height})
                    page.emulate_media(media='print' if name.endswith('-print') else 'screen')
                    page.goto(f'{origin}/{name}.html', wait_until='networkidle')
                    page.evaluate('document.fonts.ready')
                    # JS chart animations include staggered timers up to 1.4s.
                    # Advance the browser clock consistently instead of racing them.
                    page.clock.run_for(3000)
                    page.add_style_tag(content='*,*::before,*::after {transition:none!important;'
                                       'caret-color:transparent!important}')
                    states = ['default']
                    if name == 'login':
                        states += ['focus', 'hover']
                        if extra_states:
                            states += ['modal']
                    if name == 'register' and extra_states:
                        states += ['register-details', 'register-password']
                    if name.endswith('-question'):
                        states += ['selected']
                    if name == 'dashboard':
                        states += ['filters', 'expanded']
                    if device == 'mobile' and name in MENU_PAGES:
                        states += ['menu']
                    for state in states:
                        if state == 'focus':
                            page.locator('input:not([type=hidden])').first.focus()
                        elif state == 'hover':
                            page.locator('button[type=submit]').first.hover()
                        elif state == 'modal':
                            page.evaluate("""window.Modal.show({title:'Confirmar ação',
                                description:'Deseja continuar com esta ação?', iconType:'warning',
                                confirmText:'Confirmar', cancelText:'Cancelar', showInput:true,
                                inputLabel:'Digite CONFIRMAR', inputText:'CONFIRMAR'});""")
                        elif state.startswith('register-'):
                            step = 'step2' if state == 'register-details' else 'step3'
                            page.evaluate("""step => {
                                for (const e of document.querySelectorAll('.step-content'))
                                    e.classList.toggle('hidden', e.id !== step);
                                document.querySelector('#cvs-badge').classList.remove('hidden');
                            }""", step)
                        elif state == 'selected':
                            page.locator('input[type=radio]').first.check()
                        elif state == 'filters':
                            page.locator('[data-accordion-target="#filter-form-container"]').click()
                        elif state == 'expanded':
                            page.locator('[data-accordion-target^="#client-tests-patient-"]').first.click()
                        elif state == 'menu':
                            button = page.locator('#mobile-menu-button')
                            if not button.is_visible():
                                continue
                            button.click()
                        if state != 'default':
                            page.clock.run_for(2000)
                        # Finish finite CSS/Web Animations before freezing JS.
                        # A stable screenshot can otherwise capture the completion
                        # circle halfway through its 1.1x scale animation.
                        page.evaluate("""() => {
                            for (const animation of document.getAnimations()) {
                                if (Number.isFinite(animation.effect.getComputedTiming().endTime)
                                        && animation.playbackRate !== 0) animation.finish();
                            }
                        }""")
                        filename = f'{name}-{device}-{state}.png'
                        # Wait for the compositor too: clocks settle JS timers, but
                        # backdrop blur/shadow layers can paint on a later frame.
                        previous = None
                        # Full-page capture can resize the viewport internally.
                        # Freeze application callbacks while photographing the
                        # already-settled, interactive DOM, so chart resize
                        # handlers cannot start fresh animations during capture.
                        cdp.send('Emulation.setScriptExecutionDisabled', {'value': True})
                        try:
                            penultimate = None
                            for attempt in range(6):
                                penultimate = previous
                                current = page.screenshot(full_page=True, animations='disabled')
                                if current == previous:
                                    break
                                previous = current
                            else:
                                (output / filename.replace('.png', '-unstable-before.png')).write_bytes(penultimate)
                                (output / filename.replace('.png', '-unstable-after.png')).write_bytes(current)
                                raise AssertionError(f'Unstable screenshot: {filename}')
                        finally:
                            cdp.send('Emulation.setScriptExecutionDisabled', {'value': False})
                        (output / filename).write_bytes(current)
                        print(filename, flush=True)
                        report.append({'image': filename})
                        if state == 'modal':
                            page.evaluate('window.Modal.hide()')
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    (output / 'report.json').write_text(json.dumps(report, indent=2))
    if baseline:
        return compare_captures(output, baseline, allow_subset=bool(only))
    print(json.dumps({'screenshots': len(report), 'captured': True}, indent=2))
    return False


def compare_captures(output, baseline, allow_subset=False):
    report = json.loads((output / 'report.json').read_text())
    if (baseline / 'environment.json').exists():
        expected_environment = json.loads((baseline / 'environment.json').read_text())
        actual_environment = json.loads((output / 'environment.json').read_text())
        assert actual_environment == expected_environment, (
            'Browser environment differs from the approved baseline; use the same '
            'container/browser/architecture or review a new baseline.',
            expected_environment, actual_environment,
        )
    expected = required_baselines(item['image'] for item in json.loads((baseline / 'report.json').read_text()))
    actual = {item['image'] for item in report}
    assert actual, 'No screenshots captured; comparison cannot pass'
    assert actual <= expected if allow_subset else actual == expected, 'Capture sets differ'
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=BROWSER_ARGS)
        page = browser.new_page()
        for item in report:
            filename = item['image']
            diff = page.evaluate(DIFF_IMAGES, {
                'before': base64.b64encode((baseline / filename).read_bytes()).decode(),
                'after': base64.b64encode((output / filename).read_bytes()).decode(),
            })
            image = diff.pop('diff')
            if image:
                (output / filename.replace('.png', '-diff.png')).write_bytes(base64.b64decode(image))
            else:
                (output / filename.replace('.png', '-diff.png')).unlink(missing_ok=True)
            item.update(diff)
        browser.close()
    # report.json stays the plain list of captured images (the baseline inventory); the comparison results go to their own file.
    (output / 'comparison.json').write_text(json.dumps(report, indent=2))
    failures = [item for item in report if
                (item.get('changed') and not item.get('roundingOnly')) or item.get('sameSize') is False]
    print(json.dumps({'screenshots': len(report), 'different': len(failures), 'rounding_only_screenshots': sum(bool(item.get('roundingOnly')) for item in report), 'antialiased_screenshots': sum(bool(item.get('antialiased')) for item in report), 'details': failures}, indent=2))
    return bool(failures)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('test-artifacts/visual'))
    parser.add_argument('--css', type=Path, help='Compiled stylesheet to render with; not used by --compare-only')
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--pages', nargs='+', help='Optional subset for diagnosing a failed comparison')
    parser.add_argument('--extra-states', action='store_true', help='Also expose the confirmation modal and registration panels')
    parser.add_argument('--compare-only', action='store_true', help='Compare existing capture directories without re-rendering pages')
    args = parser.parse_args()
    if args.compare_only:
        if not args.baseline:
            parser.error('--compare-only requires --baseline')
        raise SystemExit(compare_captures(args.output, args.baseline))
    if not args.css:
        parser.error('--css is required unless --compare-only is used')
    reset_artifacts(args.output, protected=[args.baseline] if args.baseline else [])
    render_pages(args.output)
    raise SystemExit(capture(args.output, args.css, args.baseline, args.pages, args.extra_states))
