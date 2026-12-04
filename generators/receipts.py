"""Synthetic receipts with code-computed labels, for the receipt-total ritual.

Usage: receipts.py SEED > cases/receipts.jsonl

Every case carries the exact line amounts (cents) and the printed subtotal, computed here.
Families vary one difficulty at a time so misses can be attributed:
  plain       short receipt, one price column
  qty         quantity lines ("2 x", "3 @ 1.20"), the line amount is printed
  long        25-40 items
  numbers     item names that contain numbers (sizes, table numbers, SKUs)
  thousands   amounts over 1,000 with separators
  euro        comma decimals and a currency sign ("4,50 EUR")
  weight      weighed items ("0.452 kg @ 3.99/kg")
  noise       payment, change, loyalty and footer lines with amounts
  discount    a discount line; the printed subtotal is after the discount (amounts can be negative)
  doctored    the printed subtotal is wrong (expected: the ritual refuses)
"""
import json, random, sys

ITEMS = ["Flat white", "Almond croissant", "Avocado toast", "Sparkling water", "Bagel", "Oat latte",
         "Chicken wrap", "Green salad", "Orange juice", "Brownie", "Soup of the day", "Espresso",
         "Club sandwich", "Fries", "Iced tea", "Muffin", "Pasta bake", "Garlic bread", "Cola", "Cheesecake",
         "Batteries AA", "Notebook A5", "Dish soap", "Paper towels", "Bananas", "Milk", "Eggs dozen",
         "Rice", "Olive oil", "Coffee beans"]
NUMBERED = ["7UP 330ml", "Table 12 service", "Water 1.5L", "Cable 2m USB-C", "Pizza 12in", "Paint 5L white",
            "Screws M4x20", "Pack of 24 pens", "Ink 302XL", "Bulb 60W"]
NOISE_BEFORE = ["Order #{n}", "Table {t}", "Server: Dana", "{d}/11/2026 13:{m:02d}"]
NOISE_AFTER = ["Cash tendered      {cash}", "Change due          {chg}", "Loyalty points: {pts}",
               "VISA ****{card}       {tot}", "Thank you! Store 0{t}{t}"]


def money(c, euro=False, sep=False):
    neg = c < 0
    c = abs(c)
    whole, cents = divmod(c, 100)
    w = f"{whole:,}" if sep else str(whole)
    if euro:
        w = w.replace(",", ".")
        s = f"{w},{cents:02d}"
    else:
        s = f"{w}.{cents:02d}"
    return ("-" if neg else "") + s


def line(name, amount, width=34):
    return f"{name:<{width - len(amount)}}{amount}"


def receipt(rng, family):
    euro = family == "euro"
    sep = family == "thousands"
    n = rng.randint(25, 40) if family == "long" else rng.randint(2, 7)
    rows, amounts = [], []
    names = rng.sample(ITEMS, min(n, len(ITEMS))) + [rng.choice(ITEMS) for _ in range(max(0, n - len(ITEMS)))]
    for i, name in enumerate(names):
        if family == "numbers" and i % 2 == 0:
            name = rng.choice(NUMBERED)
        price = rng.randint(95, 2500)
        if family == "thousands" and i == 0:
            price = rng.randint(100_000, 900_000)
        if family == "qty" and i % 2 == 0:
            q = rng.randint(2, 5)
            unit = rng.randint(95, 900)
            price = q * unit
            label = f"{q} x {name}" if rng.random() < 0.5 else f"{q} @ {money(unit)} {name}"
        elif family == "weight" and i % 2 == 0:
            grams = rng.randint(150, 2500)
            per_kg = rng.randint(199, 1899)
            price = round(grams * per_kg / 1000)
            label = f"{name} {grams / 1000:.3f} kg @ {money(per_kg)}/kg"
        else:
            label = name
        amounts.append(price)
        amt = money(price, euro, sep) + (" EUR" if euro else "")
        rows.append(line(label[:28], amt))
    subtotal = sum(amounts)
    if family == "discount":
        d = -rng.randint(100, max(101, subtotal // 5))
        amounts.append(d)
        rows.append(line(rng.choice(["Discount 10%", "Coupon", "Member saving"]), money(d)))
        subtotal += d
    printed = subtotal
    if family == "doctored":
        printed = subtotal + rng.choice([-1, 1]) * rng.randint(100, 900)
    tax = round(printed * 0.08)
    total = printed + tax
    head = [rng.choice(["THE COPPER KETTLE", "CORNER MARKET", "BLUE DOOR DINER", "HARDWARE HUT"]),
            f"{rng.randint(1, 99)} Mill Lane", ""]
    if family == "noise":
        head += [s.format(n=rng.randint(1000, 9999), t=rng.randint(1, 30), d=rng.randint(1, 28),
                          m=rng.randint(0, 59)) for s in NOISE_BEFORE] + [""]
    sub = money(printed, euro, sep) + (" EUR" if euro else "")
    tail = ["", line("Subtotal", sub), line("Tax 8%", money(tax, euro, sep)), line("TOTAL", money(total, euro, sep))]
    if family == "noise":
        cash = (total // 1000 + 1) * 1000
        tail += [s.format(cash=money(cash), chg=money(cash - total), pts=rng.randint(10, 500),
                          card=rng.randint(1000, 9999), tot=money(total), t=rng.randint(1, 9)) for s in NOISE_AFTER]
    else:
        tail.append(line(f"VISA ****{rng.randint(1000, 9999)}", money(total, euro, sep)))
    return "\n".join(head + rows + tail) + "\n", amounts, printed, subtotal


def main():
    seed = int(sys.argv[1])
    rng = random.Random(seed)
    plan = {"plain": 20, "qty": 15, "long": 10, "numbers": 15, "thousands": 10, "euro": 15,
            "weight": 15, "noise": 15, "discount": 10, "doctored": 20}
    for family, count in plan.items():
        for i in range(count):
            text, amounts, printed, true_sum = receipt(rng, family)
            print(json.dumps({"id": f"{family}-{i:02d}", "family": family, "text": text,
                              "line_items_cents": amounts, "printed_subtotal_cents": printed,
                              "items_sum_cents": true_sum, "expect_refusal": family == "doctored",
                              "generator": "receipts.py v1", "seed": seed}))


if __name__ == "__main__":
    main()
