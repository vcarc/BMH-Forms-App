"""Home access contract; browser journeys cover visible navigation."""


def test_home_requires_login(client):
    response = client.get('/home/')
    assert response.status_code == 302
    assert response.location == '/login'


def test_home_access_with_login(authenticated_client):
    response = authenticated_client.get('/home/')
    assert response.status_code == 200
    assert 'href="/dashboard/"' in response.get_data(as_text=True)
