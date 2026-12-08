import argparse
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlencode, urlsplit

from calculator import calculate_recipes, load_stock, save_stock
from recipes import DEMO_PRODUCTS, RECIPES


WEB = Path(__file__).with_name("web")
CATEGORIES = list(dict.fromkeys(recipe[0] for recipe in RECIPES.values()))
CATEGORY_ICONS = {"Завтраки": "🍳", "Салаты": "🥗", "Супы": "🥣", "Горячее": "🍝", "Гарниры": "🍚"}
PRODUCTS = sorted({product for _, _, ingredients, _ in RECIPES.values() for product in ingredients})
ASSETS = {"/styles.css": ("styles.css", "text/css"), "/hero.png": ("hero.png", "image/png")}
PAGE = Template((WEB / "index.html").read_text(encoding="utf-8"))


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

        if address.path != "/":
            self.send_error(404)
            return

        try:
            fields = parse_qs(address.query, keep_blank_values=True, max_num_fields=12)
        except ValueError:
            self.send_error(400)
            return
        options = settings({name: values[-1] for name, values in fields.items()})
        try:
            stock = load_stock()
        except (OSError, ValueError):
            stock = {}
            notice = "Запасы не удалось прочитать. Проверь файл stock.json."
        else:
            notice = fields.get("notice", [""])[-1]
        self.send_body(render_page(stock, options, notice).encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path != "/stock":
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
        self.send_response(303)
        self.send_header("Location", f"/?{query}#stock")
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
