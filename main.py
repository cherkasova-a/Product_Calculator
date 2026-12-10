import argparse
import webbrowser
from email import policy
from email.parser import BytesParser
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from sqlite3 import Error as DatabaseError
from string import Template
from urllib.parse import parse_qs, urlencode, urlsplit

from calculator import calculate_recipes, calculate_week, load_stock, save_stock
from planner import (
    DAYS, DEFAULT_PACKAGE_NAME, MEALS, delete_meal, delete_price, fill_demo_menu, fill_demo_prices,
    load_plan, load_prices, save_meal, save_price, save_prices,
)
from price_import import MAX_FILE_SIZE, read_price_table
from pricing import best_single_size_cost, calculate_cost, format_price, parse_price
from recipes import DEMO_PRODUCTS, RECIPES


WEB = Path(__file__).with_name("web")
CATEGORIES = list(dict.fromkeys(recipe[0] for recipe in RECIPES.values()))
CATEGORY_ICONS = {
    "Завтраки": "🍳", "Салаты": "🥗", "Супы": "🥣",
    "Горячее": "🍝", "Гарниры": "🍚", "Десерты": "🍎",
}
PRODUCTS = sorted({product for _, _, ingredients, _ in RECIPES.values() for product in ingredients})
ASSETS = {
    "/styles.css": ("styles.css", "text/css"),
    "/hero.png": ("hero.png", "image/png"),
    "/prices-template.xlsx": (
        "prices-template.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
}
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


def package_label(quantities):
    return " + ".join(f"{count} × {weight} г «{name}»" for (weight, name), count in quantities.items())


def package_reason(grams, quantities, cost, options):
    bought = sum(weight * count for (weight, _), count in quantities.items())
    reason = f"К покупке {bought} г при потребности {grams} г. Проверено предложений: {len(options)}."
    single_size = best_single_size_cost(grams, options)
    if cost < single_size:
        reason += f" Экономия против лучшего варианта с одной фасовкой: {format_price(single_size - cost)}."
    return reason


def shopping_table(required, missing, stock, costs, prices):
    rows = []
    for product in sorted(required, key=lambda name: (name not in missing, name)):
        name = escape(product)
        values = f'<tr><th scope="row">{name}</th><td>{required[product]} г</td><td>{stock.get(product, 0)} г</td>'
        if product not in missing:
            rows.append(values + '<td>Хватает</td><td>—</td><td>—</td></tr>')
            continue
        link = "/week?" + urlencode({"product": product}) + "#prices"
        values += f'<td class="buy">{missing[product]} г</td>'
        if product in costs:
            quantities, cost = costs[product]
            detail = f'<a class="price-link" href="{escape(link)}">{format_price(cost)}</a>'
            reason = package_reason(missing[product], quantities, cost, prices[product])
            rows.append(values + f"""
                <td class="package-choice">
                    {escape(package_label(quantities))}
                    <details><summary>Почему этот вариант</summary><p>{escape(reason)}</p></details>
                </td>
                <td>{detail}</td></tr>
            """)
        else:
            detail = f'<a class="price-link" href="{escape(link)}">Указать цену</a>'
            rows.append(values + f'<td>—</td><td>{detail}</td></tr>')
    return "".join(rows)


def cost_summary(missing, costs, total):
    if not missing:
        return "Покупки не нужны."
    unpriced = len(missing) - len(costs)
    if not costs:
        return f"Укажи цены для расчёта. Позиций без цены: {unpriced}."
    if unpriced:
        return f"Частичная сумма: {format_price(total)}. Позиций без цены: {unpriced}."
    return f"Итого: {format_price(total)}."


def shopping_text(missing, prices):
    if not missing:
        return "Список покупок на неделю\n\nПокупки не нужны."
    costs, total = calculate_cost(missing, prices)
    lines = ["Список покупок на неделю", ""]
    for product, grams in sorted(missing.items()):
        summary = f"{product} — {grams} г"
        if product in costs:
            quantities, cost = costs[product]
            summary += f" · {package_label(quantities)} · {format_price(cost)}"
        else:
            summary += " · цена не задана"
        lines.append(summary)
    return "\n".join([*lines, "", cost_summary(missing, costs, total)])


def package_rows(prices):
    rows = []
    for product, options in prices.items():
        for (grams, name), price in options.items():
            edit_link = "/week?" + urlencode({
                "product": product, "package_grams": grams, "package_name": name,
            }) + "#prices"
            rows.append(f"""
                <li class="package-row">
                    <span>{escape(product)}<small>{escape(name)}</small></span>
                    <span>{grams} г</span><strong>{format_price(price)}</strong>
                    <a class="price-link" href="{escape(edit_link)}">Изменить</a>
                    <form method="post" action="/prices">
                        <input type="hidden" name="product" value="{escape(product)}">
                        <input type="hidden" name="package_grams" value="{grams}">
                        <input type="hidden" name="package_name" value="{escape(name)}">
                        <button class="remove" name="action" value="delete"
                                aria-label="Удалить упаковку: {escape(product)}, {escape(name)}, {grams} г">×</button>
                    </form>
                </li>
            """)
    return "".join(rows) or '<li class="empty-stock">Цены упаковок пока не добавлены.</li>'


def render_week(plan, stock, prices, fields, notice):
    required, missing = calculate_week(plan, stock)
    costs, total = calculate_cost(missing, prices)
    selected_product = fields.get("product", "")
    selected_weight = number(fields.get("package_grams"), 1, 999999)
    selected_name = fields.get("package_name", "")[:60]
    package_price = prices.get(selected_product, {}).get((selected_weight, selected_name or DEFAULT_PACKAGE_NAME))
    rows = shopping_table(required, missing, stock, costs, prices)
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
        shopping_rows=rows or '<tr><td colspan="6">Добавь блюда в меню, чтобы посчитать продукты.</td></tr>',
        download_link='<a class="button outline" href="/shopping-list.txt" download>Скачать список</a>' if missing else "",
        product_choices=select_options(((name, name) for name in PRODUCTS), selected_product),
        package_grams=selected_weight or "",
        package_name=escape(selected_name),
        package_price=format_price(package_price, with_currency=False) if package_price else "",
        price_notice=escape(fields.get("price_notice", "")),
        import_notice=escape(fields.get("import_notice", "")),
        package_count=sum(len(options) for options in prices.values()),
        package_rows=package_rows(prices),
        budget=cost_summary(missing, costs, total) if required else "Смета появится после добавления блюд.",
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


def update_prices(fields):
    action = fields.get("action")
    if action == "demo":
        fill_demo_prices()
        return "Учебные цены добавлены для фасовок без сохранённой цены."

    product = fields.get("product", "")
    if product not in PRODUCTS:
        return "Выбери продукт из каталога."
    grams = number(fields.get("package_grams"), 1, 999999)
    if grams is None:
        return "Укажи вес упаковки в целых граммах."
    name = " ".join(fields.get("package_name", "").split()) or DEFAULT_PACKAGE_NAME
    if len(name) > 60:
        return "Название упаковки должно быть не длиннее 60 символов."
    if action == "delete":
        delete_price(product, grams, name)
        return "Упаковка удалена."

    price = parse_price(fields.get("package_price", ""))
    if action == "save" and price is not None:
        save_price(product, grams, name, price)
        return "Цена упаковки сохранена."
    return "Укажи целый вес в граммах и цену больше нуля, например 120,50."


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
                prices = load_prices()
            except DatabaseError:
                message = "Не удалось прочитать меню или цены. Проверь доступ к файлу menu.sqlite3."
                self.send_body(message.encode("utf-8"), "text/plain; charset=utf-8", 500)
                return
            if address.path == "/shopping-list.txt":
                _, missing = calculate_week(plan, stock)
                self.send_body(shopping_text(missing, prices).encode("utf-8"), "text/plain; charset=utf-8")
                return
            page = render_week(plan, stock, prices, fields, notice)
        self.send_body(page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path not in {"/stock", "/week", "/prices", "/prices/import"}:
            self.send_error(404)
            return
        if self.headers.get("Origin") != self.server.url:
            self.send_error(403)
            return
        if self.path == "/prices/import":
            self.import_prices()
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

        if self.path == "/prices":
            try:
                notice = update_prices(fields)
            except DatabaseError:
                notice = "Не удалось сохранить цену. Проверь доступ к базе данных."
            saved = fields.get("action") == "save"
            query = urlencode({
                "product": fields.get("product", "")[:60],
                "package_grams": fields.get("package_grams", "")[:6] if saved else "",
                "package_name": " ".join(fields.get("package_name", "").split())[:60] if saved else "",
                "price_notice": notice,
            })
            self.redirect(f"/week?{query}#prices")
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

    def import_prices(self):
        try:
            size = number(self.headers.get("Content-Length"), 1, MAX_FILE_SIZE + 4096)
            if size is None:
                raise ValueError("Выбери файл .xlsx размером до 1 МБ.")
            if self.headers.get_content_type() != "multipart/form-data" or not self.headers.get_boundary():
                raise ValueError("Выбери таблицу Excel в форме загрузки.")
            content_type = self.headers["Content-Type"].encode("ascii")
            message = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + content_type + b"\r\n\r\n" + self.rfile.read(size)
            )
            uploads = [
                part for part in message.iter_parts()
                if part.get_param("name", header="content-disposition") == "spreadsheet"
            ]
            if len(uploads) != 1 or not (uploads[0].get_filename() or "").casefold().endswith(".xlsx"):
                raise ValueError("Выбери один файл в формате .xlsx.")
            data = uploads[0].get_payload(decode=True)
            rows = read_price_table(data or b"", PRODUCTS)
            save_prices(rows)
        except ValueError as error:
            notice = str(error)
        except DatabaseError:
            notice = "Не удалось сохранить цены. Проверь доступ к базе данных."
        else:
            notice = f"Загружено предложений: {len(rows)}. Список покупок пересчитан."
        self.redirect("/week?" + urlencode({"import_notice": notice}) + "#price-import")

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
