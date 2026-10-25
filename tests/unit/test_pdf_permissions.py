"""PDF permissions preserve the report while restricting editor operations."""
from io import BytesIO

from pypdf import PdfReader, PdfWriter, PasswordType
from pypdf.constants import UserAccessPermissions
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.blueprints.results.pdf_utils import restrict_pdf_editing


def test_pdf_restrictions_preserve_pages_and_do_not_require_open_password():
    source = PdfWriter()
    page = source.add_blank_page(width=595, height=842)
    font = DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'),
    })
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font}),
    })
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 50 750 Td (Synthetic report content) Tj ET')
    page[NameObject('/Contents')] = content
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
    assert reader.pages[0].extract_text() == "Synthetic report content"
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
