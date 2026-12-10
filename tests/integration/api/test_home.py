"""Home access contract; browser journeys cover visible navigation."""


def test_home_requires_login(client):
    response = client.get('/home/')
    assert response.status_code == 302
    assert response.location == '/login'


def test_home_access_with_login(authenticated_client):
    response = authenticated_client.get('/home/')
    assert response.status_code == 200
    content = response.get_data(as_text=True)
    for path in ('/dashboard/', '/avaliacoes/', '/paciente-zero/', '/comparativo/'):
        assert f'href="{path}"' in content


def test_greeting_name_is_written_to_the_script_as_json(authenticated_client):
    for name, expected in [("D'Ávila Souza", 'window.timeGreetingUserName = "D\\u0027\\u00c1vila";'),
                           ("Ana-Maria da Silva", 'window.timeGreetingUserName = "Ana-Maria";'),
                           ('</script><script>alert(1)', None)]:
        with authenticated_client.session_transaction() as session:
            session['full_name'] = name
        page = authenticated_client.get('/home/').get_data(as_text=True)
        assert '&#39;' not in page.split('window.timeGreetingUserName')[1].split(';')[0]
        assert '</script><script>alert(1)' not in page
        if expected:
            assert expected in page
