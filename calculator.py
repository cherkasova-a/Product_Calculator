import json
import re
from decimal import Decimal
from pathlib import Path

from recipes import LIQUIDS, PIECE_DISPLAY, PIECE_WEIGHTS, RECIPES


STOCK_FILE = Path(__file__).with_name("stock.json")
UNITS = ("г", "кг", "мл", "л", "шт")
MAX_AMOUNT = 999999


def load_stock():
    try:
        with STOCK_FILE.open(encoding="utf-8") as file:
            stock = json.load(file)
    except FileNotFoundError:
        return {}

    if not isinstance(stock, dict) or any(
        not name.strip() or type(grams) is not int or grams <= 0
        for name, grams in stock.items()
    ):
        raise ValueError("В файле запасов должны быть названия и положительные веса.")

    return stock


def save_stock(stock):
    temporary_file = STOCK_FILE.with_suffix(".tmp")
    with temporary_file.open("w", encoding="utf-8") as file:
        json.dump(stock, file, ensure_ascii=False, indent=2)
    temporary_file.replace(STOCK_FILE)


def parse_amount(product, value, unit):
    if unit not in UNITS:
        return None, "Выбери единицу измерения."
    text = value.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,2})?", text):
        return None, "Укажи положительное количество."
    number = Decimal(text)
    if number <= 0:
        return None, "Количество должно быть больше нуля."

    if unit == "шт":
        piece_weight = PIECE_WEIGHTS.get(product)
        if piece_weight is None:
            if product in LIQUIDS:
                return None, "Для жидкостей укажи количество в мл или л."
            return None, "Для этого продукта укажи количество в г или кг."
        grams = int((number * piece_weight).to_integral_value())
    elif unit in {"кг", "л"}:
        grams = int((number * 1000).to_integral_value())
    else:
        if number != number.to_integral_value():
            return None, "В граммах и миллилитрах укажи целое число."
        grams = int(number)

    if not 1 <= grams <= MAX_AMOUNT:
        return None, "Количество после пересчёта должно быть от 1 до 999 999."
    return grams, ""


def format_decimal(value):
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def format_amount(product, amount):
    if product in LIQUIDS:
        if amount >= 1000 and amount % 100 == 0:
            return f"{format_decimal(amount / 1000)} л"
        return f"{amount} мл"

    if product in PIECE_DISPLAY:
        piece = PIECE_WEIGHTS[product]
        if amount % piece == 0:
            return f"{amount // piece} шт ({amount} г)"
        if (amount * 2) % piece == 0:
            return f"{format_decimal(amount / piece)} шт ({amount} г)"
        pieces = max(0.1, round(amount / piece, 1))
        return f"~{format_decimal(pieces)} шт ({amount} г)"

    if amount >= 1000 and amount % 100 == 0:
        return f"{format_decimal(amount / 1000)} кг"
    return f"{amount} г"


def editable_amount(product, amount):
    if product in LIQUIDS:
        if amount >= 1000 and amount % 10 == 0:
            return format_decimal(amount / 1000) if amount % 100 == 0 else str(amount / 1000).replace(".", ","), "л"
        return str(amount), "мл"

    if product in PIECE_DISPLAY:
        piece = PIECE_WEIGHTS[product]
        if (amount * 2) % piece == 0:
            count = amount / piece
            text = str(int(count)) if amount % piece == 0 else format_decimal(count)
            return text, "шт"

    if amount >= 1000 and amount % 100 == 0:
        return format_decimal(amount / 1000), "кг"
    return str(amount), "г"


def default_unit(product):
    if product in LIQUIDS:
        return "мл"
    if product in PIECE_DISPLAY:
        return "шт"
    return "г"


def calculate_recipes(stock, portions):
    results = []
    for dish, (_, _, ingredients, _) in RECIPES.items():
        required = {product: grams * portions for product, grams in ingredients.items()}
        missing = find_shortages(required, stock)
        results.append((dish, required, missing))
    return sorted(results, key=lambda result: len(result[2]))


def find_shortages(required, stock):
    return {
        product: grams - stock.get(product, 0)
        for product, grams in required.items()
        if grams > stock.get(product, 0)
    }


def cook_recipe(stock, dish, portions):
    recipe = RECIPES.get(dish)
    if recipe is None:
        return None, {}
    required = {product: grams * portions for product, grams in recipe[2].items()}
    missing = find_shortages(required, stock)
    if missing:
        return None, missing
    updated = dict(stock)
    for product, grams in required.items():
        left = updated.get(product, 0) - grams
        if left > 0:
            updated[product] = left
        else:
            updated.pop(product, None)
    return updated, {}


def calculate_week(plan, stock):
    required = {}
    for recipe_name, portions in plan.values():
        recipe = RECIPES.get(recipe_name)
        if recipe is None:
            continue
        for product, grams in recipe[2].items():
            required[product] = required.get(product, 0) + grams * portions
    return required, find_shortages(required, stock)
