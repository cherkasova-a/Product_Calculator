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


def calculate_week(plan, stock):
    required = {}
    for recipe_name, portions in plan.values():
        recipe = RECIPES.get(recipe_name)
        if recipe is None:
            continue
        for product, grams in recipe[2].items():
            required[product] = required.get(product, 0) + grams * portions
    return required, find_shortages(required, stock)
