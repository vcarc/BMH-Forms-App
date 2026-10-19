"""PDF permissions preserve the report while restricting editor operations."""
from io import BytesIO

from pypdf import PdfReader, PdfWriter, PasswordType
from pypdf.constants import UserAccessPermissions

from app.blueprints.results.pdf_utils import restrict_pdf_editing


def test_pdf_restrictions_preserve_pages_and_do_not_require_open_password():
    source = PdfWriter()
    source.add_blank_page(width=595, height=842)
    source.add_blank_page(width=595, height=842)
    buffer = BytesIO()
    source.write(buffer)
    first = restrict_pdf_editing(buffer.getvalue())
    second = restrict_pdf_editing(buffer.getvalue())
    assert first != second  # Each export has an independent owner password/key.
    reader = PdfReader(BytesIO(first))
    assert reader.is_encrypted
    assert reader.decrypt('') == PasswordType.USER_PASSWORD
    assert reader.decrypt('owner') == PasswordType.NOT_DECRYPTED
    reader = PdfReader(BytesIO(first))
    assert len(reader.pages) == 2
    assert tuple(reader.pages[0].mediabox) == (0, 0, 595, 842)
    assert reader.trailer['/Encrypt']['/V'] == 5
    permissions = reader.user_access_permissions
    for flag in (UserAccessPermissions.PRINT, UserAccessPermissions.EXTRACT,
                 UserAccessPermissions.EXTRACT_TEXT_AND_GRAPHICS,
                 UserAccessPermissions.PRINT_TO_REPRESENTATION):
        assert permissions & flag
    for flag in (UserAccessPermissions.MODIFY, UserAccessPermissions.ADD_OR_MODIFY,
                 UserAccessPermissions.FILL_FORM_FIELDS, UserAccessPermissions.ASSEMBLE_DOC):
        assert not permissions & flag
