"""One name for one product, on a shopping list or in a stock record, however it is written ("toilet rolls", "Toilet
paper 6-pack" and "TP" are toilet_paper), and what a list or a record says of each: its open lines, its count. And
whether a storage label names what is in the bin.
"""
import re

from ...kernel import dialogue, reports
from .common import slug

PRODUCTS = {
    "toilet_paper": ("toilet paper", "toilet roll", "toilet tissue", "bath tissue", "bathroom tissue", "loo roll",
                     "loo paper", "tp"),
    "paper_towel": ("paper towel", "kitchen roll", "kitchen paper"),
    "trash_bag": ("trash bag", "garbage bag", "refuse bag", "waste bag", "bin liner", "trash liner", "trash can liner",
                  "can liner", "kitchen bag"),
    "hand_soap": ("hand soap", "hand wash", "handwash", "handsoap"),
    "foam_soap": ("foaming hand soap", "foaming soap", "foaming hand wash", "foam soap", "foam hand soap"),
    "dish_soap": ("dish soap", "dish liquid", "dish detergent", "dishwashing liquid", "dishwashing soap",
                  "dishwashing detergent", "washing up liquid", "dishsoap"),
}
PACKS = frozenset(("pack", "pk", "package", "packet", "multipack", "case", "carton"))
# what a name says of the size, the container or the number, not of the product
SIZES = PACKS | frozenset(("bottle", "box", "jug", "roll", "refill", "spare", "count", "ct", "gal", "gallon", "l", "litre",
                           "liter", "ml", "fl", "fluid", "oz", "quart", "qt", "pint", "pt", "g", "gram", "kg", "lb",
                           "pound", "x", "dozen", "piece", "pc", "ply", "pouch", "large", "small", "big", "mega",
                           "jumbo", "double", "family", "value", "bulk", "size", "new", "more", "extra", "unit",
                           "supply"))
# what a list entry says of the need, not of the product ("out of ...", "running low on ...")
NEEDED = frozenset(("out", "low", "running", "short", "almost", "need", "buy", "get", "restock", "reorder"))
NOT_WANTED = frozenset(("no", "not", "dont", "don't", "never", "without", "except"))
SPLIT_RE = re.compile(r"[(),;:/\[\]]| - | for | from | in | of | on ")
NUMBER_RE = re.compile(r"x?\d+(?:x\d*)?$")
JOINED_RE = re.compile(r"(?<=\d)(?=(?:{})(?:e?s)?\b)".format("|".join(sorted(SIZES))))        # "12pk", "500ml"
INDEX = {}


def _words(text):
    """The words of a name; a number and its unit in one word are two."""
    return dialogue.words_of(JOINED_RE.sub(" ", str(text or "").lower()))


def _index():
    if not INDEX:
        INDEX.update((dialogue.phrase(name), product) for product, names in PRODUCTS.items() for name in names)
    return INDEX


def _named(words):
    """The product that the last words name; sizes and containers behind it are left out. Else the words that are left."""
    words = list(words)
    while words:
        for n in (3, 2, 1):
            if "_".join(words[-n:]) in _index():
                return _index()["_".join(words[-n:])]
        if words[-1] not in SIZES and words[-1] not in NEEDED and not NUMBER_RE.match(words[-1]):
            break
        words.pop()
    return "_".join(words)


def split_name(text):
    """(product, whether the name says more behind it): "toilet paper (garage)" -> ("toilet_paper", True). A product
    that PRODUCTS does not list keeps its own words; "no toilet paper" is not toilet paper."""
    text = str(text or "").lower().replace("_", " ")
    parts = [p for p in SPLIT_RE.split(" " + text + " ") if p.strip()]
    if not NOT_WANTED & set(text.split()):
        for i, part in enumerate(parts):
            product = _named(_words(part))
            if product:                         # "2 packs of ..." and "refill for ..." name none yet
                return product, i + 1 < len(parts)
    return slug(text), False


# what a storage label may say beside the names of the things: nothing about which things they are
PLAIN = SIZES | frozenset(("and", "household", "home", "electrical", "electric", "assorted", "misc", "miscellaneous", "various",
                           "content", "storage"))
SAME = {"lightbulb": ("light", "bulb"), "cable": ("cord",), "lead": ("cord",)}


def _name_words(text):
    words = [n for w in _words(text) for n in SAME.get(w, (w,))]
    return [w for w in words if w not in PLAIN and not NUMBER_RE.match(w)]


def names_contents(texts, things):
    """Whether labels say what is in a bin: every thing in it is named by the last word of one of its names ("bulbs",
    "LED light bulbs" and "Batteries (AA)" do), and no label says a word that no name in it has. things: the names of
    each thing."""
    said = [set(_name_words(text)) for text in texts]
    names = [[_name_words(name) for name in thing if name and dialogue.phrase(name) not in dialogue.GENERIC_NAMES]
             for thing in things]
    known, every = {w for thing in names for name in thing for w in name}, set().union(*said)
    return bool(names and said) and all(s and s <= known for s in said) and \
        all(any(name and name[-1] in every for name in thing) for thing in names)


def _amount(line):
    """How many of it the line asks for; a measure counts as started litres or kilograms ("500 ml" is one)."""
    qty = float(line.get("qty", 1))
    quantity, unit = reports.unit_of(line.get("unit"))
    return max(1.0, reports.convert(qty, unit, quantity)) if quantity in ("volume", "mass") else qty


def open_lines(items):
    """{product: amount} still to be bought: the lines neither crossed off nor removed, added up per product."""
    out = {}
    for _, line in sorted(items.items()):
        if not line.get("done") and not line.get("removed"):
            product = split_name(line.get("name"))[0]
            out[product] = round(out.get(product, 0) + _amount(line), 3)
    return out


def _of(name, unit=None):
    """(product, whether the name says more behind it) of a line or a thing; packs are a product of their own."""
    product, more = split_name(name)
    return product + ("_pack" if PACKS & set(_words(unit) or _words(name)) else ""), more


def _same(product, other):
    return product == other or product.endswith("_" + other) or other.endswith("_" + product)


def stock(record, counts, seen=None):
    """{product: {"count", "counted"}} of an inventory record. Lines with a place (a location, or a name that says more:
    "toilet paper (garage)") are parts and add up, the others are totals; when these disagree the record says no number
    (count None). counted: the robot knows it. It had counted that many (counts: {"scope:what:unit": number}, the facts
    of the action count), or it had looked and seen so many or more, or none where it says none (seen: the names of the
    things where it has looked; None before it has looked anywhere). A line without a number is no count."""
    lines = {}
    for key, line in sorted(record.items()):
        product, more = _of(line.get("name") or key, line.get("unit"))
        numbers = lines.setdefault(product, ([], []))
        if line.get("count") is not None:
            numbers[bool(more or line.get("location"))].append(line["count"])
    counted = {}
    for key, number in sorted(counts.items()):
        what, unit = key.split(":")[-2:]
        counted.setdefault(split_name(what)[0] + ("_pack" if unit == "packages" else ""), []).append(number)
    there = [_of(name)[0] for name in seen or ()]
    out = {}
    for product, (totals, parts) in lines.items():
        said = set(totals) | ({sum(parts)} if parts else set())
        count = said.pop() if len(said) == 1 else None
        found, looked = counted.get(product), sum(_same(product, name) for name in there)
        known = count is not None and found and max(found) <= count <= sum(found)
        saw = count is not None and seen is not None and (count <= looked if count else not looked)
        out[product] = {"count": count, "counted": bool(known or saw)}
    return out
