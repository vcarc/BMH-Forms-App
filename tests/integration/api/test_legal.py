"""Public legal pages render their actual heading and HTML response contract."""
import pytest


@pytest.mark.parametrize('path,heading', [
    ('/termos-de-uso', 'Termos de Uso'),
    ('/privacidade', 'Privacidade'),
])
def test_public_legal_page(client, path, heading):
    response = client.get(path)
    assert response.status_code == 200
    assert response.content_type == 'text/html; charset=utf-8'
    assert f'>{heading}</h2>' in response.get_data(as_text=True)


@pytest.mark.parametrize('path', ['/termos-de-uso', '/privacidade'])
def test_legal_pages_send_nothing_to_the_browser_console(client, path):
    html = client.get(path).get_data(as_text=True)
    import re
    active = [line for line in html.splitlines()
              if re.search(r'\bconsole\.(log|debug|info|trace)\(', line) and not line.lstrip().startswith('//')]
    assert active == [] and 'DEBUGGING' not in html
    # The accordions still work: their markup and the shared component that drives them are unchanged.
    assert 'data-accordion-trigger' in html and 'data-accordion-target' in html


def test_no_template_prints_to_the_browser_console():
    """Debug output must not return: a console statement in any template (other than a commented-out one) fails here."""
    import re
    from pathlib import Path
    offenders = []
    for template in Path('app/templates').rglob('*.html'):
        for number, line in enumerate(template.read_text(encoding='utf-8').splitlines(), 1):
            if re.search(r'\bconsole\.(log|debug|info|trace)\(', line) and not line.lstrip().startswith('//'):
                offenders.append(f'{template}:{number}')
    assert offenders == []
