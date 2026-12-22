from collections.abc import Iterable, Iterator
from pathlib import Path
from zipfile import BadZipFile

import openpyxl
import xlrd
from openpyxl.utils.exceptions import InvalidFileException

from kobo_courier.constants import XLSFORM_SUFFIXES
from kobo_courier.exceptions import XlsFormError


def get_settings(path: Path) -> dict[str, str]:
    """
    Return the `settings` sheet of an XLSForm.

    KPI is the one that reads the rest of the file. The settings are needed
    before it is sent, to know whether the form already has a public key.
    """

    try:
        rows = list(
            _iterate_xls_rows(path)
            if path.suffix.lower() == '.xls'
            else _iterate_xlsx_rows(path)
        )
    except OSError as e:
        raise XlsFormError(f'{path} cannot be read: {e.strerror or e}') from e
    except (BadZipFile, InvalidFileException, KeyError, xlrd.XLRDError) as e:
        raise XlsFormError(f'{path} is not an Excel file') from e

    if len(rows) < 2:
        return {}
    return {
        _to_text(name).lower(): _to_text(value)
        for name, value in zip(rows[0], rows[1], strict=False)
        if _to_text(name) and _to_text(value)
    }


def is_xlsform(text: str) -> bool:
    """
    Tell the path of an XLSForm from the UID of a project.
    """

    return text.lower().endswith(XLSFORM_SUFFIXES)


def _find_settings(sheet_names: Iterable[str]) -> str | None:
    return next((n for n in sheet_names if n.strip().lower() == 'settings'), None)


def _iterate_xls_rows(path: Path) -> Iterator[tuple]:
    with xlrd.open_workbook(str(path)) as workbook:
        if name := _find_settings(workbook.sheet_names()):
            sheet = workbook.sheet_by_name(name)
            yield from (tuple(sheet.row_values(i)) for i in range(sheet.nrows))


def _iterate_xlsx_rows(path: Path) -> Iterator[tuple]:
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if name := _find_settings(workbook.sheetnames):
            yield from workbook[name].iter_rows(values_only=True)
    finally:
        workbook.close()


def _to_text(value: object) -> str:
    return '' if value is None else str(value).strip()
