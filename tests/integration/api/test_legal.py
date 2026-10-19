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
