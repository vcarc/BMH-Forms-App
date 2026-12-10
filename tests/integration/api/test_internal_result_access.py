"""Only the application's own PDF renderer, connecting from this machine, may open a result without signing in."""
from tests.integration.api.test_results import completed_result  # noqa: F401  (the fixture)

LOOPBACK, NGINX, OTHER_CONTAINER = '127.0.0.1', '172.18.0.2', '172.18.0.7'


def open_result(client, short_id, peer, forwarded_for=None):
    headers = {'X-Forwarded-For': forwarded_for} if forwarded_for else {}
    return client.get(f'/resultados/{short_id}?print_mode=1', headers=headers, environ_overrides={'REMOTE_ADDR': peer})


def test_the_renderer_on_this_machine_still_opens_the_result_for_the_pdf(client, completed_result, sample_patient):
    response = open_result(client, completed_result.short_id, LOOPBACK)
    assert response.status_code == 200
    assert sample_patient.name in response.get_data(as_text=True)


def test_another_container_cannot_claim_to_be_the_renderer_with_a_forwarded_address(client, completed_result, sample_patient):
    for forwarded in ('127.0.0.1', 'localhost', '10.0.0.1, 127.0.0.1'):
        response = open_result(client, completed_result.short_id, OTHER_CONTAINER, forwarded)
        assert response.status_code == 302 and response.location == '/login', forwarded
        assert sample_patient.name not in response.get_data(as_text=True)


def test_a_client_of_nginx_cannot_claim_it_either(client, completed_result):
    """Nginx overwrites X-Forwarded-For with the client's address; if a client still wrote one, the peer is still nginx."""
    response = open_result(client, completed_result.short_id, NGINX, '127.0.0.1')
    assert response.status_code == 302 and response.location == '/login'


def test_the_pdf_route_never_trusts_the_internal_address(client, completed_result):
    response = client.get(f'/resultados/{completed_result.short_id}/pdf?print_mode=1', environ_overrides={'REMOTE_ADDR': LOOPBACK})
    assert response.status_code == 302 and response.location == '/login'
