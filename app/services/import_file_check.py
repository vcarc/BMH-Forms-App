"""An import file can be a few kilobytes on disk and need gigabytes once read: compressed text, repeated XML entities or a cell far from the others."""
import zipfile
from xml.parsers import expat

import openpyxl
import xlrd

# Far above what an upload of 1 MB (the Nginx limit) holds in a real spreadsheet.
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_CELLS = 5_000_000
MAX_ROWS = 1_048_576  # of an Excel sheet


class ImportFileTooLarge(ValueError):
    pass


def check_import_file(path):
    """Raise ImportFileTooLarge when reading the file would fill the server's memory. The rows are counted one at a time, never kept."""
    if not path.lower().endswith(('.xlsx', '.xls')):
        with open(path, encoding='utf-8-sig', errors='replace') as lines:
            _check_table(line.split(';') for line in lines)
    elif zipfile.is_zipfile(path):
        _check_package(path)
        sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        sheet.reset_dimensions()  # the size the file declares may be false
        _check_table(sheet.iter_rows(values_only=True))
    else:
        sheet = xlrd.open_workbook(path, on_demand=True, ragged_rows=True).sheet_by_index(0)
        if sheet.nrows * sheet.ncols > MAX_CELLS:
            raise ImportFileTooLarge('too many cells')


def _check_package(path):
    with zipfile.ZipFile(path) as package:
        # A false size does not help: zipfile never reads more than the size it declares.
        if sum(member.file_size for member in package.infolist()) > MAX_UNPACKED_BYTES:
            raise ImportFileTooLarge('too much compressed content')
        for member in package.infolist():
            parser = expat.ParserCreate()
            parser.StartDoctypeDeclHandler = _refuse_doctype
            try:
                with package.open(member) as content:
                    parser.ParseFile(content)
            except expat.ExpatError:
                pass  # an image, for example


def _refuse_doctype(*_):
    raise ImportFileTooLarge('declares XML entities')  # Excel never writes a document type


def _check_table(rows):
    """pandas makes every row as wide as the widest one, down to the last row with a value."""
    last = width = 0
    for number, row in enumerate(rows, 1):
        filled = next((index for index in range(len(row), 0, -1) if row[index - 1] not in (None, '')), 0)
        if filled:
            last, width = number, max(width, filled)
        if number > MAX_ROWS or last * width > MAX_CELLS:
            raise ImportFileTooLarge('too many cells')
