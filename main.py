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

from calculator import (
    UNITS, calculate_recipes, calculate_week, cook_recipe, default_unit,
    editable_amount, format_amount, load_stock, parse_amount, save_stock,
)
from planner import (
    DAYS, DEFAULT_PACKAGE_NAME, MEALS, clear_menu, delete_meal, delete_price,
    fill_demo_menu, fill_demo_prices, load_plan, load_prices, save_meal,
    save_price, save_prices,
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


def recipe_card(dish, required, missing, hidden):
    category, minutes, _, method = RECIPES[dish]
    status = "Нужно докупить" if missing else "Можно приготовить"
    status_style = "missing" if missing else "ready"
    ingredients = "".join(
        f'<li><span>{escape(product)}</span><span>{escape(format_amount(product, grams))}</span></li>'
        for product, grams in required.items()
    )
    if missing:
        shortage = " · ".join(
            f"{escape(product)} {escape(format_amount(product, grams))}"
            for product, grams in missing.items()
        )
        status_note = f'<p class="shortage">Не хватает: {shortage}</p>'
    else:
        status_note = '<p class="ready-note">Все продукты есть в наличии</p>'
    plan_link = "/week?" + urlencode({"recipe": dish})
    cook_form = ""
    if not missing:
        cook_form = f"""
            <form method="post" action="/stock">
                {hidden}
                <input type="hidden" name="recipe" value="{escape(dish)}">
                <button class="button primary small-button" type="submit" name="action" value="cook">Приготовлено</button>
            </form>
        """
    return f"""
        <article class="recipe">
            <div class="recipe-top">
                <span class="recipe-icon" aria-hidden="true">{CATEGORY_ICONS[category]}</span>
                <span class="status {status_style}">{status}</span>
            </div>
            <p class="recipe-meta">{category} <span>·</span> {minutes} мин</p>
            <h3>{escape(dish)}</h3>
            {status_note}
            <div class="recipe-foot">
                <details>
                    <summary>Ингредиенты и способ приготовления</summary>
                    <ul class="ingredients">{ingredients}</ul>
                    <p class="method">{escape(method)}</p>
                </details>
                <div class="recipe-actions">
                    <a class="plan-link" href="{escape(plan_link)}">Добавить в меню</a>
                    {cook_form}
                </div>
            </div>
        </article>
    """


def unit_options(selected):
    return select_options(((unit, unit) for unit in UNITS), selected)


def render_page(stock, options, fields, notice=""):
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
    edit_product = " ".join(fields.get("edit", "").casefold().split())
    if edit_product in stock:
        stock_product = edit_product
        stock_amount, selected_unit = editable_amount(edit_product, stock[edit_product])
        cancel_url = "/?" + urlencode(options) + "#stock"
        stock_actions = (
            '<div class="stock-actions">'
            '<button class="button primary" name="action" value="set">Сохранить</button>'
            f'<a class="button outline" href="{escape(cancel_url)}">Отмена</a>'
            '</div>'
        )
    else:
        stock_product = fields.get("stock_product", "")[:60]
        stock_amount = fields.get("stock_amount", "")[:9]
        selected_unit = fields.get("unit") if fields.get("unit") in UNITS else "г"
        stock_actions = (
            '<div class="stock-actions">'
            '<button class="button primary" name="action" value="add">Добавить</button>'
            '<button class="button outline" name="action" value="set">Задать</button>'
            '</div>'
        )

    stock_rows = "".join(
        f"""
        <li class="stock-row">
            <span>{escape(name)}</span><strong>{escape(format_amount(name, grams))}</strong>
            <a class="price-link" href="{escape('/?' + urlencode({**options, 'edit': name}) + '#stock')}">Изм.</a>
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
        recipe_notice=escape(fields.get("recipe_notice", "")),
        hidden_fields=hidden,
        stock_product=escape(stock_product),
        stock_amount=escape(stock_amount),
        unit_options=unit_options(selected_unit),
        stock_actions=stock_actions,
        clear_stock_button='<button class="button danger-outline" name="action" value="clear">Очистить запасы</button>' if stock else "",
        product_options="".join(f'<option value="{escape(product)}"></option>' for product in PRODUCTS),
        stock_rows=stock_rows or '<li class="empty-stock">Здесь появятся добавленные продукты.</li>',
        shown_count=len(shown),
        recipe_cards="".join(recipe_card(*result, hidden) for result in shown)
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
            cook_button = (
                '<button class="cook-pill" type="submit" name="action" value="cook">Приготовлено</button>'
                if dish in RECIPES else ""
            )
            meals.append(f"""
                <li class="meal">
                    <span>{label}</span>
                    <p><strong>{escape(dish)}</strong><small>{availability}</small></p>
                    <form class="meal-actions" method="post" action="/week">
                        <input type="hidden" name="day" value="{day}">
                        <input type="hidden" name="meal" value="{meal}">
                        {cook_button}
                        <button class="remove" name="action" value="delete"
                                aria-label="Убрать из меню: {name}, {label}">×</button>
                    </form>
                </li>
            """)
        days.append(f'<section class="day-card"><h3>{name}</h3><ul>{"".join(meals)}</ul></section>')
    return "".join(days)


def package_label(product, quantities):
    return " + ".join(
        f"{count} × {format_amount(product, weight)} «{name}»"
        for (weight, name), count in quantities.items()
    )


def package_reason(product, grams, quantities, cost, options):
    bought = sum(weight * count for (weight, _), count in quantities.items())
    reason = (
        f"К покупке {format_amount(product, bought)} "
        f"при потребности {format_amount(product, grams)}. Проверено предложений: {len(options)}."
    )
    single_size = best_single_size_cost(grams, options)
    if cost < single_size:
        reason += f" Экономия против лучшего варианта с одной фасовкой: {format_price(single_size - cost)}."
    return reason


def shopping_table(required, missing, stock, costs, prices):
    rows = []
    for product in sorted(required, key=lambda name: (name not in missing, name)):
        name = escape(product)
        in_stock = format_amount(product, stock[product]) if stock.get(product, 0) else "0"
        values = (
            f'<tr><th scope="row">{name}</th>'
            f'<td>{escape(format_amount(product, required[product]))}</td>'
            f'<td>{escape(in_stock)}</td>'
        )
        if product not in missing:
            rows.append(values + '<td>Хватает</td><td>—</td><td>—</td></tr>')
            continue
        link = "/week?" + urlencode({"product": product}) + "#prices"
        values += f'<td class="buy">{escape(format_amount(product, missing[product]))}</td>'
        if product in costs:
            quantities, cost = costs[product]
            detail = f'<a class="price-link" href="{escape(link)}">{format_price(cost)}</a>'
            reason = package_reason(product, missing[product], quantities, cost, prices[product])
            rows.append(values + f"""
                <td class="package-choice">
                    {escape(package_label(product, quantities))}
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
        summary = f"{product} — {format_amount(product, grams)}"
        if product in costs:
            quantities, cost = costs[product]
            summary += f" · {package_label(product, quantities)} · {format_price(cost)}"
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
                    <span>{escape(format_amount(product, grams))}</span><strong>{format_price(price)}</strong>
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
    if selected_weight and selected_product in PRODUCTS:
        package_amount, selected_unit = editable_amount(selected_product, selected_weight)
    else:
        package_amount = str(selected_weight or "")
        selected_unit = default_unit(selected_product) if selected_product in PRODUCTS else "г"
    rows = shopping_table(required, missing, stock, costs, prices)
    return WEEK_PAGE.substitute(
        days=select_options(enumerate(DAYS), number(fields.get("day"), 0, 6)),
        meals=select_options(enumerate(MEALS), number(fields.get("meal"), 0, 2)),
        recipes=select_options(((name, name) for name in sorted(RECIPES)), fields.get("recipe")),
        portions=number(fields.get("portions"), 1, 99) or 2,
        notice=escape(notice),
        clear_menu_button='<button class="button outline" name="action" value="clear">Очистить меню</button>' if plan else "",
        calendar=week_grid(plan),
        dish_count=len(plan),
        portion_count=sum(portions for _, portions in plan.values()),
        missing_count=len(missing),
        shopping_rows=rows or '<tr><td colspan="6">Добавь блюда в меню, чтобы посчитать продукты.</td></tr>',
        download_link='<a class="button outline" href="/shopping-list.txt" download>Скачать список</a>' if missing else "",
        product_choices=select_options(((name, name) for name in PRODUCTS), selected_product),
        package_amount=escape(package_amount),
        package_unit_options=unit_options(selected_unit),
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
    if action == "clear":
        clear_menu()
        return "Меню очищено."

    day = number(fields.get("day"), 0, 6)
    meal = number(fields.get("meal"), 0, 2)
    if day is None or meal is None:
        return "Выбери день недели и приём пищи."

    if action == "delete":
        delete_meal(day, meal)
        return "Блюдо убрано из меню."

    if action == "cook":
        plan = load_plan()
        entry = plan.get((day, meal))
        if entry is None:
            return "В этой ячейке нет блюда."
        dish, portions = entry
        if dish not in RECIPES:
            return "Этот рецепт убран из каталога."
        try:
            stock = load_stock()
            updated, missing = cook_recipe(stock, dish, portions)
            if missing:
                shortage = ", ".join(
                    f"{product} {format_amount(product, grams)}"
                    for product, grams in missing.items()
                )
                return f"Не хватает продуктов для «{dish}»: {shortage}."
            save_stock(updated)
        except (OSError, ValueError):
            return "Не удалось обновить запасы. Проверь файл stock.json."
        delete_meal(day, meal)
        return f"Приготовлено «{dish}»: продукты списаны со склада."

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
        return "Учебные цены добавлены для фасовок без сохранённой цены.", None

    product = fields.get("product", "")
    if product not in PRODUCTS:
        return "Выбери продукт из каталога.", None
    name = " ".join(fields.get("package_name", "").split()) or DEFAULT_PACKAGE_NAME
    if len(name) > 60:
        return "Название упаковки должно быть не длиннее 60 символов.", None
    if action == "delete":
        grams = number(fields.get("package_grams"), 1, 999999)
        if grams is None:
            return "Укажи вес упаковки в целых граммах.", None
        delete_price(product, grams, name)
        return "Упаковка удалена.", None

    raw_amount = fields.get("package_amount", fields.get("package_grams", ""))
    unit = fields.get("package_unit", "г")
    grams, error = parse_amount(product, raw_amount, unit)
    if grams is None:
        return error, None

    price = parse_price(fields.get("package_price", ""))
    if action == "save" and price is not None:
        save_price(product, grams, name, price)
        return "Цена упаковки сохранена.", grams
    return "Укажи количество и цену больше нуля, например 120,50.", None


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
            page = render_page(stock, settings(fields), fields, notice)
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
            saved_grams = None
            try:
                notice, saved_grams = update_prices(fields)
            except DatabaseError:
                notice = "Не удалось сохранить цену. Проверь доступ к базе данных."
            query = urlencode({
                "product": fields.get("product", "")[:60],
                "package_grams": str(saved_grams) if saved_grams else "",
                "package_name": " ".join(fields.get("package_name", "").split())[:60] if saved_grams else "",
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
        raw_amount = fields.get("amount", fields.get("grams", ""))
        unit = fields.get("unit", "г")
        extra = {}
        anchor = "stock"
        try:
            stock = load_stock()
            changed = True
            if action == "demo":
                stock = {**DEMO_PRODUCTS, **stock}
                notice = "Пример добавлен. Попробуй изменить число порций."
            elif action == "clear":
                stock = {}
                notice = "Запасы очищены."
            elif action == "remove":
                stock.pop(product, None)
                notice = "Продукт удалён."
            elif action == "cook":
                dish = fields.get("recipe", "")
                portions = settings(fields)["portions"]
                updated, missing = cook_recipe(stock, dish, portions)
                anchor = "recipes"
                changed = False
                if dish not in RECIPES:
                    extra["recipe_notice"] = "Выбери рецепт из каталога."
                elif missing:
                    shortage = ", ".join(
                        f"{name} {format_amount(name, grams)}"
                        for name, grams in missing.items()
                    )
                    extra["recipe_notice"] = f"Не хватает продуктов для «{dish}»: {shortage}."
                else:
                    stock = updated
                    changed = True
                    extra["recipe_notice"] = f"Приготовлено «{dish}» ({portions} порц.): продукты списаны."
            elif action in {"add", "set"}:
                if not 1 <= len(product) <= 60:
                    changed = False
                    notice = "Укажи название продукта длиной до 60 символов."
                else:
                    grams, error = parse_amount(product, raw_amount, unit)
                    if grams is None:
                        changed = False
                        notice = error
                    elif action == "set":
                        stock[product] = grams
                        notice = f"Сохранено: {product}, {format_amount(product, grams)}."
                    elif stock.get(product, 0) + grams > 999999:
                        changed = False
                        notice = "Общий запас продукта не может превышать 999 999."
                    else:
                        stock[product] = stock.get(product, 0) + grams
                        notice = f"Добавлено: {product}, {format_amount(product, grams)}."
                if not changed:
                    extra.update({"stock_product": product, "stock_amount": raw_amount[:9], "unit": unit})
            else:
                changed = False
                notice = "Неизвестное действие."
            if changed:
                save_stock(stock)
        except (OSError, ValueError):
            changed = False
            notice = "Запасы не удалось сохранить. Проверь файл stock.json."
            if anchor == "recipes":
                extra["recipe_notice"] = notice
            else:
                extra.pop("recipe_notice", None)

        params = {**settings(fields), **extra}
        if "recipe_notice" not in extra:
            params["notice"] = notice
        query = urlencode(params)
        self.redirect(f"/?{query}#{anchor}")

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
