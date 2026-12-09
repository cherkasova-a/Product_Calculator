import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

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


@contextmanager
def open_database():
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS menu (
                day INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),
                meal INTEGER NOT NULL CHECK (meal BETWEEN 0 AND 2),
                recipe TEXT NOT NULL,
                portions INTEGER NOT NULL CHECK (portions BETWEEN 1 AND 99),
                PRIMARY KEY (day, meal)
            )
        """)
        yield connection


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


def fill_demo_menu():
    with open_database() as connection:
        connection.executemany("""
            INSERT INTO menu (day, meal, recipe, portions) VALUES (?, ?, ?, ?)
            ON CONFLICT (day, meal) DO NOTHING
        """, DEMO_MENU)
