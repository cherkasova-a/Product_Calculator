import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import HTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from openpyxl import Workbook

import calculator
import main
import planner
from price_import import MAX_FILE_SIZE, read_price_table
from pricing import best_single_size_cost, calculate_cost, cheapest_packages, format_price, parse_price


class PricingTests(unittest.TestCase):
    def test_parse_and_format_price(self):
        self.assertEqual(parse_price("120,50"), 12050)
        self.assertEqual(parse_price("85.5"), 8550)
        self.assertIsNone(parse_price("0"))
        self.assertIsNone(parse_price("-10"))
        self.assertIsNone(parse_price("12.345"))
        self.assertIsNone(parse_price("abc"))
        self.assertEqual(format_price(12050), "120,50 ₽")
        self.assertEqual(format_price(120500, with_currency=False), "1205,00")

    def test_cheapest_packages_rice_example(self):
        prices = {
            "рис": {
                (400, "Лавка"): 8500,
                (400, "Маркет"): 9800,
                (750, "Склад"): 13500,
            }
        }
        costs, total = calculate_cost({"рис": 1100, "соль": 10}, prices)
        self.assertEqual(total, 22000)
        self.assertEqual(costs["рис"][0], {(400, "Лавка"): 1, (750, "Склад"): 1})
        self.assertEqual(best_single_size_cost(1100, prices["рис"]), 25500)

    def test_cheapest_packages_tie_breakers(self):
        weights, cost = cheapest_packages(500, {250: 1000, 500: 2000, 600: 2000})
        self.assertEqual(cost, 2000)
        self.assertEqual(weights, {500: 1})


class CalculatorTests(unittest.TestCase):
    def test_parse_and_format_units(self):
        self.assertEqual(calculator.parse_amount("яйцо", "10", "шт"), (500, ""))
        self.assertEqual(calculator.parse_amount("брокколи", "1", "шт"), (400, ""))
        self.assertEqual(calculator.parse_amount("капуста", "1", "шт"), (1000, ""))
        self.assertEqual(calculator.parse_amount("молоко", "1,5", "л"), (1500, ""))
        self.assertEqual(calculator.parse_amount("картофель", "1.2", "кг"), (1200, ""))
        self.assertEqual(calculator.parse_amount("рис", "250", "г"), (250, ""))

        grams, error = calculator.parse_amount("рис", "2", "шт")
        self.assertIsNone(grams)
        self.assertIn("г или кг", error)

        grams, error = calculator.parse_amount("молоко", "2", "шт")
        self.assertIsNone(grams)
        self.assertIn("мл или л", error)

        grams, error = calculator.parse_amount("рис", "1.5", "г")
        self.assertIsNone(grams)
        self.assertTrue(error)

        self.assertEqual(calculator.format_amount("яйцо", 100), "2 шт (100 г)")
        self.assertEqual(calculator.format_amount("яйцо", 25), "0,5 шт (25 г)")
        self.assertEqual(calculator.format_amount("брокколи", 400), "1 шт (400 г)")
        self.assertEqual(calculator.format_amount("молоко", 1000), "1 л")
        self.assertEqual(calculator.format_amount("молоко", 180), "180 мл")
        self.assertEqual(calculator.format_amount("картофель", 1500), "1,5 кг")
        self.assertEqual(calculator.editable_amount("яйцо", 300), ("6", "шт"))
        self.assertEqual(calculator.editable_amount("молоко", 1500), ("1,5", "л"))

    def test_recipes_week_and_cook(self):
        stock = {"яйцо": 200, "молоко": 100, "сыр": 60, "масло": 10}
        results = calculator.calculate_recipes(stock, 2)
        self.assertEqual(results[0][0], "Омлет с сыром")
        self.assertEqual(results[0][2], {})

        updated, missing = calculator.cook_recipe(stock, "Омлет с сыром", 2)
        self.assertEqual(missing, {})
        self.assertEqual(updated, {})

        untouched, missing = calculator.cook_recipe({"яйцо": 50}, "Омлет с сыром", 2)
        self.assertIsNone(untouched)
        self.assertEqual(missing["яйцо"], 150)

        plan = {(0, 0): ("Овсянка с бананом", 2), (0, 2): ("Рис с овощами", 2)}
        required, week_missing = calculator.calculate_week(plan, {"рис": 200})
        self.assertEqual(required["рис"], 160)
        self.assertNotIn("рис", week_missing)
        self.assertEqual(week_missing["молоко"], 360)

    def test_stock_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            stock_path = Path(folder) / "stock.json"
            with patch.object(calculator, "STOCK_FILE", stock_path):
                self.assertEqual(calculator.load_stock(), {})
                calculator.save_stock({"рис": 400, "яйцо": 150})
                self.assertEqual(calculator.load_stock(), {"рис": 400, "яйцо": 150})


class PlannerTests(unittest.TestCase):
    def test_menu_and_prices_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "menu.sqlite3"
            with patch.object(planner, "DATABASE", db_path):
                planner.save_meal(0, 0, "Овсянка с бананом", 2)
                planner.save_meal(0, 0, "Гренки", 3)
                self.assertEqual(planner.load_plan(), {(0, 0): ("Гренки", 3)})

                planner.delete_meal(0, 0)
                self.assertEqual(planner.load_plan(), {})

                planner.fill_demo_menu()
                self.assertEqual(len(planner.load_plan()), 5)
                planner.clear_menu()
                self.assertEqual(planner.load_plan(), {})

                planner.save_price("рис", 400, "Лавка", 8500)
                planner.save_price("рис", 400, "Лавка", 8200)
                self.assertEqual(planner.load_prices(), {"рис": {(400, "Лавка"): 8200}})
                planner.delete_price("рис", 400, "Лавка")
                self.assertEqual(planner.load_prices(), {})

                planner.fill_demo_prices()
                prices = planner.load_prices()
                self.assertEqual(sum(len(items) for items in prices.values()), 91)

    def test_legacy_table_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "legacy.sqlite3"
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.execute(
                    "CREATE TABLE package_prices (product TEXT, grams INTEGER, kopecks INTEGER)"
                )
                connection.execute("INSERT INTO package_prices VALUES ('рис', 500, 9000)")
            with patch.object(planner, "DATABASE", db_path):
                prices = planner.load_prices()
                self.assertEqual(prices, {"рис": {(500, planner.DEFAULT_PACKAGE_NAME): 9000}})


class PriceImportTests(unittest.TestCase):
    @staticmethod
    def build_workbook(rows):
        workbook = Workbook()
        sheet = workbook.active
        for row in rows:
            sheet.append(row)
        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    def test_read_valid_workbook_and_template(self):
        data = self.build_workbook([
            ["Продукт", "Марка или магазин", "Вес упаковки, г", "Цена упаковки, ₽"],
            ["Рис", "Лавка", 400, "85,50"],
            ["Яйцо", "", 500, 120],
        ])
        rows = read_price_table(data, main.PRODUCTS)
        self.assertEqual(
            rows,
            [("рис", 400, "Лавка", 8550), ("яйцо", 500, planner.DEFAULT_PACKAGE_NAME, 12000)],
        )

        template = (Path(__file__).with_name("web") / "prices-template.xlsx").read_bytes()
        template_rows = read_price_table(template, main.PRODUCTS)
        self.assertEqual(len(template_rows), 5)

    def test_import_validation_errors(self):
        cases = [
            [["Продукт", "Марка или магазин", "Вес упаковки, г", "Цена упаковки, ₽"], ["неизвестный", "А", 100, 50]],
            [["Продукт", "Марка или магазин", "Вес упаковки, г", "Цена упаковки, ₽"], ["рис", "А", 400, "=40+45"]],
            [["Продукт", "Марка или магазин", "Вес упаковки, г", "Цена упаковки, ₽"], ["рис", "А", 0, 50]],
            [
                ["Продукт", "Марка или магазин", "Вес упаковки, г", "Цена упаковки, ₽"],
                ["рис", "А", 400, 80],
                ["рис", "А", 400, 90],
            ],
            [["Неверные", "Колонки"]],
        ]
        for rows in cases:
            with self.assertRaises(ValueError):
                read_price_table(self.build_workbook(rows), main.PRODUCTS)

        with self.assertRaises(ValueError):
            read_price_table(b"0" * (MAX_FILE_SIZE + 1), main.PRODUCTS)


class HttpServerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.stock_path = Path(self.folder.name) / "stock.json"
        self.db_path = Path(self.folder.name) / "menu.sqlite3"
        self.patches = [
            patch.object(calculator, "STOCK_FILE", self.stock_path),
            patch.object(planner, "DATABASE", self.db_path),
        ]
        for item in self.patches:
            item.start()

        self.server = HTTPServer(("127.0.0.1", 0), main.CalculatorHandler)
        self.server.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        for item in reversed(self.patches):
            item.stop()
        self.folder.cleanup()

    def post(self, path, data, origin=None):
        body = urlencode(data).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if origin is not None:
            headers["Origin"] = origin
        request = Request(self.server.url + path, data=body, headers=headers, method="POST")
        with urlopen(request) as response:
            return response.status, response.read().decode("utf-8")

    def test_end_to_end_flows(self):
        with urlopen(self.server.url + "/") as response:
            self.assertEqual(response.status, 200)
            html = response.read().decode("utf-8")
            self.assertIn("Калькулятор продуктов", html)

        with self.assertRaises(HTTPError) as context:
            self.post("/stock", {"action": "demo"})
        self.assertEqual(context.exception.code, 403)

        self.post("/stock", {"action": "add", "product": "яйцо", "amount": "4", "unit": "шт"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "молоко", "amount": "0,5", "unit": "л"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "сыр", "amount": "60", "unit": "г"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "масло", "amount": "10", "unit": "мл"}, self.server.url)
        self.assertEqual(calculator.load_stock(), {"яйцо": 200, "молоко": 500, "сыр": 60, "масло": 10})

        self.post("/stock", {"action": "set", "product": "молоко", "amount": "100", "unit": "мл"}, self.server.url)
        self.assertEqual(calculator.load_stock()["молоко"], 100)

        with urlopen(self.server.url + "/?edit=%D1%8F%D0%B9%D1%86%D0%BE") as response:
            edit_html = response.read().decode("utf-8")
            self.assertIn('value="4"', edit_html)
            self.assertIn('value="set">Сохранить</button>', edit_html)

        self.post("/stock", {"action": "cook", "recipe": "Омлет с сыром", "portions": "2"}, self.server.url)
        self.assertEqual(calculator.load_stock(), {})

        self.post("/stock", {"action": "demo"}, self.server.url)
        self.assertTrue(calculator.load_stock())
        self.post("/stock", {"action": "clear"}, self.server.url)
        self.assertEqual(calculator.load_stock(), {})

        self.post("/stock", {"action": "add", "product": "яйцо", "amount": "4", "unit": "шт"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "молоко", "amount": "100", "unit": "мл"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "сыр", "amount": "60", "unit": "г"}, self.server.url)
        self.post("/stock", {"action": "add", "product": "масло", "amount": "10", "unit": "мл"}, self.server.url)
        self.post("/week", {"action": "save", "day": "0", "meal": "0", "recipe": "Омлет с сыром", "portions": "2"}, self.server.url)
        self.post("/week", {"action": "cook", "day": "0", "meal": "0"}, self.server.url)
        self.assertEqual(calculator.load_stock(), {})
        self.assertEqual(planner.load_plan(), {})

        self.post(
            "/prices",
            {"action": "save", "product": "молоко", "package_name": "Ферма", "package_amount": "1", "package_unit": "л", "package_price": "115,00"},
            self.server.url,
        )
        self.assertEqual(planner.load_prices(), {"молоко": {(1000, "Ферма"): 11500}})

        self.post("/week", {"action": "demo"}, self.server.url)
        with urlopen(self.server.url + "/week") as response:
            week_html = response.read().decode("utf-8")
            self.assertIn("1 × 1 л «Ферма»", week_html)
            self.assertIn("Очистить меню", week_html)
        with urlopen(self.server.url + "/shopping-list.txt") as response:
            text = response.read().decode("utf-8")
            self.assertIn("молоко — 360 мл · 1 × 1 л «Ферма» · 115,00 ₽", text)
        self.post(
            "/prices",
            {"action": "delete", "product": "молоко", "package_name": "Ферма", "package_grams": "1000"},
            self.server.url,
        )
        self.assertEqual(planner.load_prices(), {})
        self.post("/week", {"action": "clear"}, self.server.url)
        self.assertEqual(planner.load_plan(), {})


if __name__ == "__main__":
    unittest.main()
