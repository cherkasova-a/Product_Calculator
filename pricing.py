import re
from collections import Counter
from decimal import Decimal
from functools import reduce
from math import gcd


def parse_price(value):
    price = value.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,2})?", price):
        return None
    kopecks = int(Decimal(price) * 100)
    return kopecks if kopecks > 0 else None


def format_price(kopecks, with_currency=True):
    rubles, remainder = divmod(kopecks, 100)
    amount = f"{rubles},{remainder:02d}"
    if with_currency:
        whole = f"{rubles:,}".replace(",", " ")
        amount = f"{whole},{remainder:02d} ₽"
    return amount


def cheapest_packages(grams, options):
    if len(options) == 1:
        weight, price = next(iter(options.items()))
        count = (grams + weight - 1) // weight
        return {weight: count}, count * price

    scale = reduce(gcd, options)
    target = (grams + scale - 1) // scale
    packs = [(weight // scale, weight, price) for weight, price in sorted(options.items())]
    best = [None] * (target + 1)
    previous = [None] * (target + 1)
    best[0] = (0, 0, 0)

    for covered in range(target):
        if best[covered] is None:
            continue
        cost, bought, count = best[covered]
        for units, weight, price in packs:
            next_covered = min(target, covered + units)
            candidate = (cost + price, bought + weight, count + 1)
            if best[next_covered] is None or candidate < best[next_covered]:
                best[next_covered] = candidate
                previous[next_covered] = (covered, weight)

    quantities = Counter()
    covered = target
    while covered:
        covered, weight = previous[covered]
        quantities[weight] += 1
    return dict(sorted(quantities.items())), best[target][0]


def calculate_cost(missing, prices):
    costs = {}
    for product, grams in missing.items():
        options = prices.get(product)
        if not options:
            continue
        best_by_weight = {}
        for (weight, name), price in options.items():
            candidate = (price, name)
            if weight not in best_by_weight or candidate < best_by_weight[weight]:
                best_by_weight[weight] = candidate
        weights, cost = cheapest_packages(grams, {weight: price for weight, (price, _) in best_by_weight.items()})
        quantities = {(weight, best_by_weight[weight][1]): count for weight, count in weights.items()}
        costs[product] = (quantities, cost)
    return costs, sum(cost for _, cost in costs.values())


def best_single_size_cost(grams, options):
    return min(
        ((grams + weight - 1) // weight) * price
        for (weight, _), price in options.items()
    )
