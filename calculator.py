import json
from pathlib import Path

from recipes import RECIPES


STOCK_FILE = Path(__file__).with_name("stock.json")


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


def calculate_recipes(stock, portions):
    results = []
    for dish, (_, _, ingredients, _) in RECIPES.items():
        required = {}
        missing = {}
        for product, grams_per_portion in ingredients.items():
            required[product] = grams_per_portion * portions
            shortage = required[product] - stock.get(product, 0)
            if shortage > 0:
                missing[product] = shortage
        results.append((dish, required, missing))
    return sorted(results, key=lambda result: len(result[2]))
