import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from demo_prices import DEMO_NAMES, DEMO_PRICES
from recipes import RECIPES


DAYS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
MEALS = ("Завтрак", "Обед", "Ужин")
DATABASE = Path(__file__).with_name("menu.sqlite3")
DEMO_MENU = [
    (0, 0, "Овсянка с бананом", 2),
    (0, 2, "Рис с овощами", 2),
    (2, 1, "Овощной суп", 2),
    (3, 2, "Курица с рисом", 2),
    (5, 1, "Макароны с сыром", 2),
]
DEFAULT_PACKAGE_NAME = "Без названия"


@contextmanager
def open_database():
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS menu (
                day INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),
                meal INTEGER NOT NULL CHECK (meal BETWEEN 0 AND 2),
                recipe TEXT NOT NULL,
                portions INTEGER NOT NULL CHECK (portions BETWEEN 1 AND 99),
                PRIMARY KEY (day, meal)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS named_packages (
                product TEXT NOT NULL,
                grams INTEGER NOT NULL CHECK (grams > 0),
                name TEXT NOT NULL,
                kopecks INTEGER NOT NULL CHECK (kopecks > 0),
                PRIMARY KEY (product, grams, name)
            )
        """)
        migrate_packages(connection)
        yield connection


def migrate_packages(connection):
    for table in ("package_options", "package_prices"):
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if exists:
            connection.execute("""
                INSERT OR IGNORE INTO named_packages (product, grams, name, kopecks)
                SELECT product, grams, ?, kopecks FROM """ + table, (DEFAULT_PACKAGE_NAME,))
            connection.execute("DROP TABLE " + table)


def load_plan():
    with open_database() as connection:
        rows = connection.execute("SELECT day, meal, recipe, portions FROM menu").fetchall()
    return {(day, meal): (recipe, portions) for day, meal, recipe, portions in rows}


def save_meal(day, meal, recipe, portions):
    if recipe not in RECIPES:
        raise ValueError("Выбери рецепт из каталога.")
    with open_database() as connection:
        connection.execute("""
            INSERT INTO menu (day, meal, recipe, portions) VALUES (?, ?, ?, ?)
            ON CONFLICT (day, meal) DO UPDATE
            SET recipe = excluded.recipe, portions = excluded.portions
        """, (day, meal, recipe, portions))


def delete_meal(day, meal):
    with open_database() as connection:
        connection.execute("DELETE FROM menu WHERE day = ? AND meal = ?", (day, meal))


def clear_menu():
    with open_database() as connection:
        connection.execute("DELETE FROM menu")


def fill_demo_menu():
    with open_database() as connection:
        connection.executemany("""
            INSERT INTO menu (day, meal, recipe, portions) VALUES (?, ?, ?, ?)
            ON CONFLICT (day, meal) DO NOTHING
        """, DEMO_MENU)


def load_prices():
    with open_database() as connection:
        rows = connection.execute(
            "SELECT product, grams, name, kopecks FROM named_packages ORDER BY product, grams, name"
        ).fetchall()
    prices = {}
    for product, grams, name, kopecks in rows:
        prices.setdefault(product, {})[grams, name] = kopecks
    return prices


def save_price(product, grams, name, kopecks):
    save_prices([(product, grams, name, kopecks)])


def save_prices(prices):
    with open_database() as connection:
        connection.executemany("""
            INSERT INTO named_packages (product, grams, name, kopecks) VALUES (?, ?, ?, ?)
            ON CONFLICT (product, grams, name) DO UPDATE SET kopecks = excluded.kopecks
        """, prices)


def delete_price(product, grams, name):
    with open_database() as connection:
        connection.execute(
            "DELETE FROM named_packages WHERE product = ? AND grams = ? AND name = ?",
            (product, grams, name),
        )


def fill_demo_prices():
    examples = (
        (product, grams, name, kopecks)
        for product, options in DEMO_PRICES.items()
        for name, (grams, kopecks) in zip(DEMO_NAMES, options)
    )
    with open_database() as connection:
        connection.executemany("""
            INSERT INTO named_packages (product, grams, name, kopecks) VALUES (?, ?, ?, ?)
            ON CONFLICT (product, grams, name) DO NOTHING
        """, examples)
