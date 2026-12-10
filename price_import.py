from io import BytesIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from planner import DEFAULT_PACKAGE_NAME
from pricing import parse_price


MAX_FILE_SIZE = 1024 * 1024
MAX_ROWS = 1000
HEADERS = {
    "product": {"продукт"},
    "name": {"марка или магазин", "название упаковки", "магазин", "марка"},
    "grams": {"вес упаковки, г", "вес, г", "объём упаковки, мл", "вес или объём, г/мл"},
    "price": {"цена упаковки, ₽", "цена, ₽", "цена, руб."},
}


def normalize(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def header_columns(cells):
    labels = [normalize(cell.value).casefold() for cell in cells]
    positions = {}
    for field, choices in HEADERS.items():
        matching = [index for index, label in enumerate(labels) if label in choices]
        if len(matching) != 1:
            return None
        positions[field] = matching[0]
    return positions


def price_rows(rows, columns, header_row, products):
    found = {}
    for row_number, cells in enumerate(rows, start=header_row + 1):
        if row_number > header_row + MAX_ROWS:
            raise ValueError(f"В одном файле можно загрузить до {MAX_ROWS} строк после заголовков.")
        selected = [cells[columns[field]] for field in HEADERS]
        product, name, grams, price = (cell.value for cell in selected)
        if all(value is None or isinstance(value, str) and not value.strip() for value in (product, name, grams, price)):
            continue
        if any(cell.data_type == "f" for cell in selected):
            raise ValueError(f"Строка {row_number}. Вставь значения ячеек Excel без формул.")
        product = normalize(product).casefold()
        if product not in products:
            raise ValueError(f"Строка {row_number}. Укажи название продукта из каталога.")
        if name is not None and not isinstance(name, str):
            raise ValueError(f"Строка {row_number}. Укажи название упаковки текстом.")
        name = normalize(name) or DEFAULT_PACKAGE_NAME
        if len(name) > 60:
            raise ValueError(f"Строка {row_number}. В названии упаковки должно быть до 60 символов.")
        if isinstance(grams, float) and grams.is_integer():
            grams = int(grams)
        weight = str(grams).strip()
        if not weight.isascii() or not weight.isdecimal() or len(weight) > 6 or int(weight) == 0:
            raise ValueError(f"Строка {row_number}. Вес должен быть целым числом от 1 до 999999 г.")
        weight = int(weight)
        cost = parse_price(str(price))
        if cost is None:
            raise ValueError(f"Строка {row_number}. Укажи положительную цену, например 120,50.")
        key = (product, weight, name)
        if key in found and cost != found[key]:
            raise ValueError(f"Строка {row_number}. Для этой упаковки в таблице указаны разные цены.")
        found[key] = cost
    if not found:
        raise ValueError("Добавь хотя бы одну строку с ценой.")
    return [(*key, cost) for key, cost in found.items()]


def read_price_table(data, products):
    if len(data) > MAX_FILE_SIZE:
        raise ValueError("Размер файла должен быть до 1 МБ.")

    try:
        from defusedxml.common import DefusedXmlException
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as error:
        raise ValueError("Для импорта установи библиотеки командой python -m pip install -r requirements.txt.") from error

    workbook_file = BytesIO(data)
    try:
        with ZipFile(workbook_file) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 12 * MAX_FILE_SIZE:
                raise ValueError("Таблица слишком большая. Сохрани нужные строки в отдельном файле.")
        workbook = load_workbook(workbook_file, read_only=True, keep_links=False)
        try:
            for sheet in workbook.worksheets:
                sheet.reset_dimensions()
                rows = sheet.iter_rows(max_col=24)
                for row_number in range(1, 13):
                    row = next(rows, None)
                    if row is None:
                        break
                    columns = header_columns(row)
                    if columns is not None:
                        return price_rows(rows, columns, row_number, products)
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError, OSError, RuntimeError) as error:
        raise ValueError("Файл не удалось открыть как таблицу Excel. Сохрани его в формате .xlsx.") from error
    raise ValueError("Заголовки не найдены. Скачай шаблон прайса и заполни его.")
