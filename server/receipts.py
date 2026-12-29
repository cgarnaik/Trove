"""Reads the text of store purchase emails and order history pages."""
import datetime
import re
from html.parser import HTMLParser

from . import play
from .parse import ParseError, _parse_date, _rows, parse_price

# Each email starts at one of these, so several can be pasted together.
START = re.compile(r"(?=Thank you for your purchase!|Thank you for your recent transaction on Steam|"
                   r"Yay![^\n]*|Thank You For Your Order!)", re.I)
CODE = r"(?-i:(?!UPI)[A-Z]{3})\b"
MONEY = rf"(?:[₹€£$¥] *\d[\d.,]*(?: *{CODE})?|\d[\d.,]* *(?:€|{CODE})|{CODE} *\d[\d.,]*)"
DAY = r"(?:[A-Z][a-z]{2,8} \d{1,2}, \d{4}|\d{1,2} [A-Z][a-z]{2,8},? \d{4})"
EMAIL = r"[^\s<>():,;]+@[^\s<>():,;]+\.\w+"


def _find(pattern, text):
    m = re.search(pattern, text, re.I)
    return m[1].strip() if m else ""


def _between(text, start, end):
    m = re.search(rf"(?:{start})(.*?)(?:{end})", text, re.I | re.S)
    return m[1] if m else ""


def _cells(text):
    return [c.strip() for c in re.split(r"[\n\t]", text) if c.strip()]


def _epic(text):
    items, cells = [], []
    for cell in _cells(_between(text, r"Price:", r"Discounts:|TOTAL:")):
        price = re.fullmatch(rf"(.*?)\s*({MONEY}|Free)", cell)
        if not price:
            cells.append(cell)
            continue
        cells += [price[1]] if price[1] else []
        if cells:
            items.append((cells[0], price[2], ""))
        cells = []
    return {"store": "Epic Games", "account": _find(rf"({EMAIL})", text), "order": _find(r"\b([A-Z]\d{12,})\b", text),
            "date": _find(r"\b([A-Z][a-z]+ \d{1,2}, \d{4})\b", text), "total": _find(rf"TOTAL:\s*({MONEY})", text), "items": items}


def _steam(text):
    items, title = [], ""
    label = r"(?:Sub-?total|GST|VAT|Tax|Total|Discount)\b[^:\n]*:"
    lines = _cells(re.sub(rf"({label})\s*\n\s*", r"\1 ", text.partition("Account name:")[0]))
    for line in lines:
        price = re.fullmatch(rf"(?:{label})?\s*({MONEY}|Free)", line, re.I)
        if not price:
            title = line
        elif title:
            items.append((title, price[1], ""))
            title = ""
        elif items and re.match(r"Total\b", line, re.I):  # the item's price with tax
            items[-1] = (items[-1][0], price[1], "")
    return {"store": "Steam", "account": _find(r"Account name:\s*(\S+)", text), "order": "",
            "date": _find(r"Date issued:\s*([^@\n]+)", text),
            "total": (re.findall(rf"^\s*Total:\s*({MONEY})", text, re.I | re.M) or [""])[-1], "items": items}


def _gog(text):
    items, title = [], ""
    for cell in _cells(text.partition("Order total")[0]):
        if re.fullmatch(rf"{MONEY}|Free", cell, re.I):
            if title:
                items.append((title, cell, ""))
            title = ""
        else:
            title = cell
    return {"store": "GOG", "account": _find(r"Yay!\s*([^,\n]+),", text), "order": _find(r"Order ID:\s*#?(\w+)", text),
            "date": _find(r"Date of purchase:?\s*([\d-]+)", text), "total": _find(rf"Order total:\s*({MONEY})", text), "items": items}


def _ea(text):
    items, lines = [], _cells(_between(text, r"PAYMENT INFORMATION", r"Subtotal"))
    for i, line in enumerate(lines):
        if not re.match(r"Great Game Guarantee", line, re.I):
            continue
        price = lines[i + 1] if i + 1 < len(lines) else ""
        download = i > 0 and re.fullmatch(r"(\w+) Download", lines[i - 1], re.I)
        title = lines[i - 1 - bool(download)] if i > bool(download) else ""
        if title and price.lower() != "included":
            items.append((title, price, download[1] if download else ""))
    return {"store": "EA App", "account": _find(rf"PAYMENT INFORMATION\s*({EMAIL})", text), "order": _find(r"ORDER NUMBER:?\s*(\S+)", text),
            "date": re.sub(r"^(\d\d?/\d\d?/)(\d\d)$", r"\g<1>20\2", _find(r"ORDER DATE:?\s*([^\n]+)", text)),
            "total": _find(rf"Total Price\s*({MONEY})", text), "items": items}


def _reader(text):
    if re.search(r"transaction on Steam", text, re.I):
        return _steam
    if "Epic Games Store" in text and "TOTAL:" in text:
        return _epic
    if re.search(r"Yay!", text) and re.search(r"Date of purchase", text, re.I):
        return _gog
    if re.search(r"EA app", text) and re.search(r"Order Number", text, re.I):
        return _ea


def refuse_unknown_order(text):
    if re.search(r"\border (id|number|date)\b|\bdate issued\b|\bdate of purchase\b|\border #", text, re.I):
        raise ParseError("this looks like a purchase, but its layout is not known. Emails from Epic Games, Steam, GOG and EA "
                         "and order histories from Epic Games, Steam, GOG, Google Play and Legacy Games can be read. "
                         "For other stores, paste only the game names.")


def from_receipts(text):
    """Rows for the purchase emails in the text, or None when it holds none."""
    parts = START.split(text.replace("\r", "").replace("\u00a0", " "))
    if not any(_reader(p) for p in parts):
        return None
    out = []
    for part in parts:
        read = _reader(part)
        if read:
            order = read(part)
            rows = _to_rows(order)
            if not order["account"]:
                for r in rows:
                    r["note"] = f"{r['note']} No account was found in the email.".strip()
            out += rows
        else:
            refuse_unknown_order(part)
    return out


def _epic_history(text):
    entry = rf"({DAY})\s+Description\s*Purchased\s*([^\n]+?)\s*\n\s*Price\s*-?\s*({MONEY}|Free)(?:\s*Marketplace *(Fab)?)?"
    found = re.findall(entry, text)
    if len(found) != len(re.findall(r"Description\s*Purchased", text)):
        raise ParseError("some purchases in this Epic Games history could not be read. Copy whole entries, from the date to the marketplace.")
    return [{"store": "Epic Games", "date": date, "total": price, "items": [(title, price, "")], "addon": bool(fab)}
            for date, title, price, fab in found]


def _gog_history(text):
    orders, unnamed = [], []
    for part in re.split(r"(?=\border #)", text, flags=re.I):
        number = _find(r"^order #(\w+)", part)
        if not number:
            continue
        amount = rf"({MONEY}|\d[\d,. ]*[.,]\d\d)(?: *\(Free\))?|(Free)"
        date, total, price, items = "", "", "", []
        for line in _cells(part)[1:]:
            m = re.fullmatch(amount, line, re.I)
            if m:
                price = m[1] or m[2]
                total = total or price
            elif not date and (re.fullmatch(DAY, line) or _days_ago(line) is not None):
                ago = _days_ago(line)
                date = line if ago is None else (datetime.date.today() - datetime.timedelta(ago)).isoformat()
            else:
                items.append((line, price, ""))
        if items:
            orders.append({"store": "GOG", "order": number, "date": date, "total": total, "items": items})
        else:
            unnamed.append(number)
    if unnamed:
        note = f"No game name was copied for order {', '.join(unnamed)}. Open it on GOG and copy again."
        if not orders:
            raise ParseError(note)
        orders[0]["note"] = note
    return orders


def _days_ago(text):
    if text.lower() in ("today", "yesterday"):
        return int(text.lower() == "yesterday")
    m = re.fullmatch(r"(\d+|an?) (minute|hour|day)s? ago", text, re.I)
    return None if not m else 0 if m[2].lower() != "day" else int(m[1]) if m[1].isdigit() else 1


def _steam_history(text):
    orders = []
    for part in re.split(rf"^(?=\s*{DAY})", text, flags=re.M):
        date, _, rest = part.strip().partition("\n")
        date, _, same_line = date.partition("\t")
        lines = _cells(same_line + "\n" + rest)
        kind = next((i for i, line in enumerate(lines) if line == "Purchase"), None)
        if not re.fullmatch(DAY, date.strip()) or not kind:
            continue  # refunds, market sales and gifts add no game
        titles = [t for t in lines[:kind] if "Wallet Credit" not in t]
        # Lines such as "₹ 527 UPI" say how it was paid. The others end with total, wallet change and balance.
        amounts = [re.sub(r"\s", "", m) for line in lines[kind + 1:] if re.fullmatch(rf"(?:[-+]?\s*{MONEY}\s*)+", line)
                   for m in re.findall(rf"[-+]?\s*{MONEY}", line)]
        change = next((i for i, m in enumerate(amounts) if m[0] in "-+"), len(amounts))
        total = amounts[change - 1] if change else ""
        if titles:
            orders.append({"store": "Steam", "date": date.strip(), "total": total,
                           "items": [(t, total if len(titles) == 1 else "", "") for t in titles],
                           "note": "" if len(titles) == 1 else f"Steam gives one price for this order of {len(titles)} games: {total}."})
    return orders


def _legacy_history(text):
    orders = []
    for before, date, number in re.findall(rf"^(.*?\S)\s+({DAY})\s+(\d+)\s*$", text, re.M):
        cells = [c.strip() for c in re.split(r"\t| {2,}", before) if c.strip()]
        price = "Free" if "giveaway" in cells[0].lower() and len(cells) > 1 else ""
        orders.append({"store": "Legacy Games", "order": number, "date": date, "total": price, "items": [(cells[-1], price, "")]})
    if orders and len(orders) != len(re.findall(DAY, text)):
        raise ParseError("some rows of this Legacy Games history could not be read. Copy whole rows, from the name to the order ID.")
    return orders


# What the page offers below an order. Only books can be deleted or hidden.
BOOK_BUTTONS = ("delete forever", "show or hide from my library")
BUTTONS = ("order history", "report a problem", *BOOK_BUTTONS)
PLAY_ENTRY = rf"^({DAY})\n({MONEY}|Free)$"


def _play_history(text):
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    orders, block, i = [], [], 0
    while i < len(lines):
        if block and re.fullmatch(DAY, lines[i]) and i + 1 < len(lines) and re.fullmatch(rf"{MONEY}|Free", lines[i + 1]):
            # The title is copied twice, once from its icon. What follows says how the order went.
            said = " ".join(block[1:]).lower()
            orders.append({"store": "Google Play", "date": lines[i], "total": lines[i + 1], "items": [(block[0], lines[i + 1], "")],
                           "kind": "app", "cancelled": bool(re.search(r"\bcancell?ed\b", said.replace(block[0].lower(), ""))),
                           "refunded": bool(re.search(r"\b(refunded|declined)\b", said.replace(block[0].lower(), "")))})
            block, i = [], i + 2
            continue
        if lines[i].lower() in BOOK_BUTTONS and orders and not block:
            orders[-1]["kind"] = "book"
        elif lines[i].lower() not in BUTTONS:
            block.append(lines[i])
        i += 1
    if len(block) > 1 and re.fullmatch(DAY, block[-1]):
        orders.append({"store": "Google Play", "date": block[-1], "total": "", "items": [(block[0], "", "")], "kind": "app",
                       "note": "The copied text ends before the price of this order. Set it with Edit copy.", "extra": {"incomplete": True}})
    if len(orders) != len([line for line in lines if re.fullmatch(DAY, line)]):
        raise ParseError("some orders of this Google Play history could not be read. Copy whole orders, from the name to the price.")
    return orders


PLAY_HTML = re.compile(r"""<[^>]+\bdata-item-type=|<a [^>]*href=["'][^"']*/store/\w+/details""", re.I)


class _PlayPage(HTMLParser):
    """Orders from the HTML of Google Play's order history. Goes by order and content, as Google's class names change."""

    def __init__(self):
        super().__init__()
        self.orders, self.order, self.texts = [], {}, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("data-item-type"):
            self.finish()
            self.order = {"play_type": a["data-item-type"]}
        ref = play.ref(a.get("href") or "") if tag == "a" else None
        if ref:
            self.order |= {"play_id": ref, "page": play.page_of(ref)}
        icon = play.picture(a.get("src") or "") if tag == "img" else ""
        if icon:
            self.order["icon"] = icon

    def handle_data(self, data):
        text = " ".join(data.split())
        if text.lower() in BOOK_BUTTONS and "play_type" in self.order:
            self.order["book"] = True
        if not text or text.lower() in BUTTONS:
            return
        self.texts.append(text)
        # Without the attribute that starts each order, the price after the date is what ends one.
        if "play_type" not in self.order and len(self.texts) > 2 and re.fullmatch(DAY, self.texts[-2]) and re.fullmatch(rf"{MONEY}|Free", text):
            self.finish()

    def finish(self):
        order, texts = self.order, self.texts
        self.order, self.texts = {}, []
        if not texts or not ("play_type" in order or len(texts) > 2):
            return
        title, *rest = texts
        said = " ".join(rest)
        date = next((m[0] for t in rest if (m := re.search(DAY, t))), "")
        price = next((t for t in rest if re.fullmatch(rf"{MONEY}|Free", t)), "") or next((m[0] for t in rest if (m := re.search(MONEY, t))), "")
        missing = " or ".join(name for name, value in (("date", date), ("price", price)) if not value)
        self.orders.append({"store": "Google Play", "date": date, "total": price, "items": [(title, price, "")], "kind": "book" if order.pop("book", False) else "app",
                            "cancelled": bool(re.search(r"\bcancell?ed\b", said, re.I)), "refunded": bool(re.search(r"\b(refunded|declined)\b", said, re.I)),
                            "note": f"No {missing} was found in “{' · '.join(texts)[:200]}”. Set it with Edit copy." if missing else "",
                            "extra": order | {"incomplete": bool(missing)}})


def _play_html(text):
    page = _PlayPage()
    page.feed(text)
    cut = "play_type" in page.order and not page.texts
    page.finish()
    if cut and page.orders:
        note = "The copied HTML ends in the middle of the order after this one. Copy again to get the rest."
        page.orders[-1]["note"] = f"{page.orders[-1]['note']} {note}".strip()
    return page.orders


def from_history(text, account):
    """Rows for a store's order history page, or None when the text is none."""
    text = text.replace("\r", "").replace("\u00a0", " ")
    if PLAY_HTML.search(text):
        orders = _play_html(text)
    elif re.search(r"Description\s*Purchased", text):
        orders = _epic_history(text)
    elif re.search(r"^\s*order #\w+", text, re.I | re.M):
        orders = _gog_history(text)
    elif re.search(PLAY_ENTRY, re.sub(r"\s*\n\s*", "\n", text), re.M) and re.search(r"^\s*order history\s*$|^(.*\S)\s*\n\s*\1\s*$", text, re.I | re.M):
        orders = _play_history(text)
    elif re.search(rf"^\s*{DAY}", text, re.M) and re.search(r"^\s*(Purchase|Refund)\s*$", text, re.M):
        orders = _steam_history(text)
    else:
        orders = _legacy_history(text)
        if not orders:
            return None
    if not orders:
        raise ParseError("no game purchases were found in this order history.")
    rows = []
    for order in orders:
        found = _to_rows({"account": account, "order": "", **order})
        for r in found:
            r["data"]["source"] = f"{order['store']} order {order.get('order') or 'history'}"
            r["data"]["history"] = True
            r["data"] |= order.get("extra", {})
            r["note"] = f"{r['note']} {order.get('note', '')}".strip()
        rows += found
    return rows


def _to_rows(order):
    if not order["items"]:
        raise ParseError(f"no games were found in this {order['store']} email. Copy the whole email, or add the game by name.")
    total, currency, _ = parse_price(order["total"])
    prices = [parse_price(price)[0] for _, price, _ in order["items"]]
    listed = sum(p or 0 for p in prices)
    # The first number is the day everywhere these currencies are used; dollars do not tell.
    day_first = True if currency in ("INR", "EUR", "GBP") else None
    records, shared = [], False
    for (title, _, platform), price in zip(order["items"], prices):
        if total is not None and price is not None and abs(listed - total) > 0.01:
            # Discounts and tax are only given for the whole order.
            price = total if len(prices) == 1 else round(total * price / listed, 2) if listed else price
            shared = len(prices) > 1 and total > 0
        records.append({"title": title, "store": order["store"], "account": order["account"], "platform": platform or {"Epic Games": "", "Google Play": "Mobile"}.get(order["store"], "PC"), "kind": order.get("kind"),
                        "purchase_price": price, "currency": currency, "ownership_type": "" if price is None else "purchased",
                        "purchase_date": _parse_date(order["date"], day_first) or order["date"]})
    rows = _rows(records)
    for r in rows:
        r["data"]["source"] = f"{order['store']} email {order['order']}".strip()
        r["data"]["receipt"] = True
        r["data"]["addon"] = order.get("addon", False)
        r["data"]["cancelled"], r["data"]["refunded"] = order.get("cancelled", False), order.get("refunded", False)
        if shared:
            r["note"] = f"{r['note']} The price is this game’s share of the order total.".strip()
    return rows
