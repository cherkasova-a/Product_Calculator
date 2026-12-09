import argparse
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from sqlite3 import Error as DatabaseError
from string import Template
from urllib.parse import parse_qs, urlencode, urlsplit

from calculator import calculate_recipes, calculate_week, load_stock, save_stock
from planner import DAYS, MEALS, delete_meal, fill_demo_menu, load_plan, save_meal
from recipes import DEMO_PRODUCTS, RECIPES


WEB = Path(__file__).with_name("web")
CATEGORIES = list(dict.fromkeys(recipe[0] for recipe in RECIPES.values()))
CATEGORY_ICONS = {
    "Завтраки": "🍳", "Салаты": "🥗", "Супы": "🥣",
    "Горячее": "🍝", "Гарниры": "🍚", "Десерты": "🍎",
}
PRODUCTS = sorted({product for _, _, ingredients, _ in RECIPES.values() for product in ingredients})
ASSETS = {"/styles.css": ("styles.css", "text/css"), "/hero.png": ("hero.png", "image/png")}
PAGE = Template((WEB / "index.html").read_text(encoding="utf-8"))
WEEK_PAGE = Template((WEB / "week.html").read_text(encoding="utf-8"))


def number(value, lower, upper):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if lower <= parsed <= upper else None


def settings(fields):
    category = fields.get("category", "")
    return {
        "portions": number(fields.get("portions"), 1, 99) or 2,
        "category": category if category in CATEGORIES else "",
        "query": fields.get("query", "").strip()[:80],
        "ready": "1" if fields.get("ready") == "1" else "",
    }


def hidden_fields(options):
    return "".join(
        f'<input type="hidden" name="{name}" value="{escape(str(value))}">'
        for name, value in options.items()
    )


def recipe_card(dish, required, missing):
    category, minutes, _, method = RECIPES[dish]
    status = "Нужно докупить" if missing else "Можно приготовить"
    status_style = "missing" if missing else "ready"
    ingredients = "".join(
        f'<li><span>{escape(product)}</span><span>{grams} г</span></li>'
        for product, grams in required.items()
    )
    shortage = " · ".join(f"{escape(product)} {grams} г" for product, grams in missing.items())
    shortage_line = f'<p class="shortage">{shortage}</p>' if missing else ""
    plan_link = "/week?" + urlencode({"recipe": dish})
    return f"""
        <article class="recipe">
            <div class="recipe-top">
                <span class="recipe-icon" aria-hidden="true">{CATEGORY_ICONS[category]}</span>
                <span class="status {status_style}">{status}</span>
            </div>
            <p class="recipe-meta">{category} <span>·</span> {minutes} мин</p>
            <h3>{escape(dish)}</h3>
            {shortage_line}
            <details>
                <summary>Ингредиенты и способ приготовления</summary>
                <ul class="ingredients">{ingredients}</ul>
                <p class="method">{escape(method)}</p>
            </details>
            <a class="plan-link" href="{escape(plan_link)}">Добавить в меню</a>
        </article>
    """


def render_page(stock, options, notice=""):
    results = calculate_recipes(stock, options["portions"])
    query = options["query"].casefold()
    shown = [
        (dish, required, missing)
        for dish, required, missing in results
        if (not options["category"] or RECIPES[dish][0] == options["category"])
        and (not options["ready"] or not missing)
        and (not query or query in dish.casefold() or any(query in product for product in required))
    ]
    hidden = hidden_fields(options)
    stock_rows = "".join(
        f"""
        <li class="stock-row">
            <span>{escape(name)}</span><strong>{grams} г</strong>
            <form method="post" action="/stock">
                {hidden}
                <input type="hidden" name="product" value="{escape(name)}">
                <button class="remove" type="submit" name="action" value="remove"
                        aria-label="Удалить {escape(name)}">×</button>
            </form>
        </li>
        """
        for name, grams in sorted(stock.items())
    )
    categories = "".join(
        f'<option value="{category}" {"selected" if options["category"] == category else ""}>{category}</option>'
        for category in CATEGORIES
    )
    return PAGE.substitute(
        total=len(RECIPES),
        available=sum(not missing for _, _, missing in results),
        stock_count=len(stock),
        portions=options["portions"],
        query=escape(options["query"]),
        categories=categories,
        checked="checked" if options["ready"] else "",
        notice=escape(notice),
        hidden_fields=hidden,
        product_options="".join(f'<option value="{escape(product)}"></option>' for product in PRODUCTS),
        stock_rows=stock_rows or '<li class="empty-stock">Здесь появятся добавленные продукты.</li>',
        shown_count=len(shown),
        recipe_cards="".join(recipe_card(*result) for result in shown)
        or '<p class="empty-results">По этим фильтрам рецептов нет. Попробуй изменить поиск или число порций.</p>',
    )


def select_options(choices, selected):
    return "".join(
        f'<option value="{escape(str(value))}" {"selected" if value == selected else ""}>'
        f'{escape(label)}</option>'
        for value, label in choices
    )


def week_grid(plan):
    days = []
    for day, name in enumerate(DAYS):
        meals = []
        for meal, label in enumerate(MEALS):
            if (day, meal) not in plan:
                meals.append(f'<li class="meal empty-meal"><span>{label}</span><p>Свободно</p></li>')
                continue
            dish, portions = plan[day, meal]
            availability = f"Порций: {portions}" if dish in RECIPES else "Рецепт убран из каталога"
            meals.append(f"""
                <li class="meal">
                    <span>{label}</span>
                    <p><strong>{escape(dish)}</strong><small>{availability}</small></p>
                    <form method="post" action="/week">
                        <input type="hidden" name="day" value="{day}">
                        <input type="hidden" name="meal" value="{meal}">
                        <button class="remove" name="action" value="delete"
                                aria-label="Убрать из меню: {name}, {label}">×</button>
                    </form>
                </li>
            """)
        days.append(f'<section class="day-card"><h3>{name}</h3><ul>{"".join(meals)}</ul></section>')
    return "".join(days)


def render_week(plan, stock, fields, notice):
    required, missing = calculate_week(plan, stock)
    products = sorted(required, key=lambda product: (product not in missing, product))
    rows = "".join(
        f'<tr><th scope="row">{escape(product)}</th><td>{required[product]} г</td>'
        f'<td>{stock.get(product, 0)} г</td>'
        + (f'<td class="buy">{missing[product]} г</td>' if product in missing else '<td>Хватает</td>')
        + '</tr>'
        for product in products
    )
    return WEEK_PAGE.substitute(
        days=select_options(enumerate(DAYS), number(fields.get("day"), 0, 6)),
        meals=select_options(enumerate(MEALS), number(fields.get("meal"), 0, 2)),
        recipes=select_options(((name, name) for name in sorted(RECIPES)), fields.get("recipe")),
        portions=number(fields.get("portions"), 1, 99) or 2,
        notice=escape(notice),
        calendar=week_grid(plan),
        dish_count=len(plan),
        portion_count=sum(portions for _, portions in plan.values()),
        missing_count=len(missing),
        shopping_rows=rows or '<tr><td colspan="4">Добавь блюда в меню, чтобы посчитать продукты.</td></tr>',
        download_link='<a class="button outline" href="/shopping-list.txt" download>Скачать список</a>' if missing else "",
    )


def update_menu(fields):
    action = fields.get("action")
    if action == "demo":
        fill_demo_menu()
        return "Пример добавлен в свободные ячейки."

    day = number(fields.get("day"), 0, 6)
    meal = number(fields.get("meal"), 0, 2)
    if day is None or meal is None:
        return "Выбери день недели и приём пищи."

    if action == "delete":
        delete_meal(day, meal)
        return "Блюдо убрано из меню."

    recipe = fields.get("recipe")
    portions = number(fields.get("portions"), 1, 99)
    if action == "save" and recipe in RECIPES and portions is not None:
        save_meal(day, meal, recipe, portions)
        return "Блюдо сохранено в меню."
    return "Выбери рецепт и укажи от 1 до 99 порций."


class CalculatorHandler(BaseHTTPRequestHandler):
    def send_body(self, body, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        address = urlsplit(self.path)
        if address.path in ASSETS:
            name, content_type = ASSETS[address.path]
            try:
                body = (WEB / name).read_bytes()
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_body(body, content_type)
            return

        if address.path not in {"/", "/week", "/shopping-list.txt"}:
            self.send_error(404)
            return

        try:
            fields = {
                name: values[-1]
                for name, values in parse_qs(address.query, keep_blank_values=True, max_num_fields=12).items()
            }
        except ValueError:
            self.send_error(400)
            return
        try:
            stock = load_stock()
        except (OSError, ValueError):
            stock = {}
            notice = "Запасы не удалось прочитать. Проверь файл stock.json."
            if address.path == "/shopping-list.txt":
                self.send_body(notice.encode("utf-8"), "text/plain; charset=utf-8", 500)
                return
        else:
            notice = fields.get("notice", "")

        if address.path == "/":
            page = render_page(stock, settings(fields), notice)
        else:
            try:
                plan = load_plan()
            except DatabaseError:
                message = "Не удалось прочитать меню. Проверь доступ к файлу menu.sqlite3."
                self.send_body(message.encode("utf-8"), "text/plain; charset=utf-8", 500)
                return
            if address.path == "/shopping-list.txt":
                _, missing = calculate_week(plan, stock)
                lines = [f"{product} — {grams} г" for product, grams in sorted(missing.items())]
                content = "\n".join(["Список покупок на неделю", "", *(lines or ["Покупки не нужны."])])
                self.send_body(content.encode("utf-8"), "text/plain; charset=utf-8")
                return
            page = render_week(plan, stock, fields, notice)
        self.send_body(page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path not in {"/stock", "/week"}:
            self.send_error(404)
            return
        if self.headers.get("Origin") != self.server.url:
            self.send_error(403)
            return
        size = number(self.headers.get("Content-Length"), 1, 4096)
        if not size or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.send_error(400)
            return

        try:
            fields = {
                name: values[-1]
                for name, values in parse_qs(
                    self.rfile.read(size).decode("utf-8"), max_num_fields=12
                ).items()
            }
        except ValueError:
            self.send_error(400)
            return

        if self.path == "/week":
            try:
                notice = update_menu(fields)
            except DatabaseError:
                notice = "Не удалось сохранить меню. Проверь доступ к базе данных."
            query = urlencode({"notice": notice})
            self.redirect(f"/week?{query}#week")
            return

        self.change_stock(fields)

    def change_stock(self, fields):
        action = fields.get("action")
        product = " ".join(fields.get("product", "").casefold().split())
        grams = number(fields.get("grams"), 1, 999999)
        try:
            stock = load_stock()
            changed = True
            if action == "demo":
                stock = {**DEMO_PRODUCTS, **stock}
                notice = "Пример добавлен. Попробуй изменить число порций."
            elif action == "remove":
                stock.pop(product, None)
                notice = "Продукт удалён."
            elif action == "add" and 1 <= len(product) <= 60 and grams is not None:
                stock[product] = stock.get(product, 0) + grams
                notice = f"Добавлено: {product}, {grams} г."
            else:
                changed = False
                notice = "Укажи название и вес от 1 до 999 999 г."
            if changed:
                save_stock(stock)
        except (OSError, ValueError):
            notice = "Запасы не удалось сохранить. Проверь файл stock.json."

        query = urlencode({**settings(fields), "notice": notice})
        self.redirect(f"/?{query}#stock")

    def redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()


def run():
    parser = argparse.ArgumentParser(description="Локальный калькулятор продуктов")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    try:
        with HTTPServer(("127.0.0.1", args.port), CalculatorHandler) as server:
            server.url = f"http://127.0.0.1:{server.server_port}"
            print(f"Калькулятор открыт по адресу {server.url}", flush=True)
            if not args.no_browser:
                webbrowser.open(server.url)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as error:
        parser.exit(1, f"Не удалось запустить сервер: {error}\n")


if __name__ == "__main__":
    run()
