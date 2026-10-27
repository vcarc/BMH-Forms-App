"""Real PDF rendering on the packaged browser; run explicitly in a built image."""
import os
from io import BytesIO
from pathlib import Path

from tests.support.artifacts import reset_artifacts

from pypdf import PdfReader
from pypdf.constants import UserAccessPermissions
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_browser
except ImportError:
    pass


@unittest.skipUnless(os.getenv('BMH_TEST_PDF_RUNTIME') == '1', 'Requires packaged Chromium')
class TestPDFRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifacts = reset_artifacts(os.getenv('BMH_PDF_ARTIFACTS', 'test-artifacts/pdf'))

    def test_application_pdf_subprocess_renders_synthetic_page(self):
        from app.blueprints.results.pdf_utils import run_playwright_in_process

        print_css = (Path(__file__).resolve().parents[3] / 'app/static/css/print.css').read_text()

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                html = ('<html><meta charset="utf-8"><style>' + print_css +
                        '</style><body><h1>Resultado sintético</h1><p>Olá, teste de PDF.</p>'
                        '<div style="break-before:page"><h1>Segunda página</h1></div>'
                        '<script>document.body.dataset.rendered="yes";</script></body></html>')
                self.wfile.write(html.encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Page)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = run_playwright_in_process(f'http://127.0.0.1:{server.server_port}/')
            (self.artifacts / 'runtime-report.pdf').write_bytes(result)
            self.assertTrue(result.startswith(b'%PDF-'))
            self.assertTrue(result.rstrip().endswith(b'%%EOF'))
            reader = PdfReader(BytesIO(result))
            self.assertTrue(reader.is_encrypted)
            self.assertEqual(len(reader.pages), 2)
            for number, page in enumerate(reader.pages, 1):
                text = page.extract_text()
                self.assertEqual(text.count('Confidencial - Uso Profissional'), 1, text)
                self.assertEqual(text.count(f'Página {number} de 2'), 1, text)
            self.assertIn('Olá, teste de PDF.', reader.pages[0].extract_text())
            self.assertFalse(reader.get_fields())
            allowed = reader.user_access_permissions
            for permission in (UserAccessPermissions.PRINT, UserAccessPermissions.EXTRACT,
                               UserAccessPermissions.PRINT_TO_REPRESENTATION):
                self.assertTrue(allowed & permission)
            for permission in (UserAccessPermissions.MODIFY, UserAccessPermissions.ADD_OR_MODIFY,
                               UserAccessPermissions.FILL_FORM_FIELDS, UserAccessPermissions.ASSEMBLE_DOC):
                self.assertFalse(allowed & permission)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
