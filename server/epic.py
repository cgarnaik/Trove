"""Tells Epic's PC copies from its mobile copies. The order history shows only a title, a date and a price."""
import re
from datetime import date, timedelta

STORE_OPENED = "2025-01-23"  # the first mobile giveaways; every earlier claim is for PC
LIST_ENDS = "2026-12-31"
# Mobile giveaways as "name | first day on mobile | first day on PC, if Epic gave that away as well".
# From steamdb.com/en/tools/free-games/epic/2025 and /2026. December 2026 is from other news and may be incomplete.
# shortcut: a list kept by hand. Free claims after LIST_ENDS go to review; add new giveaways here and move the date.
GIVEAWAYS = """
bloons td 6|2025-01-24|2026-01-08
dungeon of the endless apogee|2025-01-24
fall guys|2025-01-24|2022-06-21
star wars knights of the old republic|2025-02-20
star wars knights of the old republic ii the sith lords|2025-02-20
super meat boy forever mobile|2025-03-20
eastern exorcist|2025-03-27|2025-09-25
eastern exorcist|2025-09-25|2025-09-25
evoland 2|2025-03-27
out there omega edition|2025-03-27
doodle kingdom medieval|2025-04-03
bridge constructor the walking dead|2025-04-10
botanicula|2025-04-17|2025-04-17
chuchel|2025-04-24|2025-04-24
loop hero|2025-04-24
super space club|2025-05-01|2025-05-01
mr racer premium|2025-05-08
happy game|2025-05-15|2025-05-15
gigapocalypse|2025-05-22|2025-05-22
limbo|2025-05-29|2025-05-29
ogu and the secret forest|2025-06-05|2025-06-05
shapez|2025-06-12
doodle god infinite alchemy merge|2025-06-19
cultist simulator|2025-06-26
figment|2025-07-03|2025-07-03
figment 2 creed valley|2025-07-10|2025-07-10
there is no game wrong dimension|2025-07-17
doodle mafia epic alchemy|2025-07-24
pilgrims|2025-07-31|2025-07-31
112 operator|2025-08-07|2025-08-07
hidden folks|2025-08-14|2025-08-14
strange horticulture|2025-08-21|2025-08-21
machinarium|2025-08-28|2025-08-28
monument valley|2025-09-04|2025-09-04
monument valley|2025-12-25
monument valley 2|2025-09-11|2025-09-11
monument valley 2|2025-12-25
the battle of polytopia|2025-09-11|2025-09-11
samorost 2|2025-09-18|2025-09-18
road redemption full game|2025-09-18
doodle devil dark side|2025-10-02
double dragon trilogy|2025-10-09
samorost 3|2025-10-16|2025-10-16
doodle farm breeds and beasts|2025-10-23
bendy and the ink machine|2025-10-30|2025-10-30
scourgebringer|2025-11-13|2025-11-13
zoeti|2025-11-20|2025-11-20
universe for sale|2025-11-27|2025-11-27
the darkside detective|2025-12-04|2025-12-04
dead cells|2025-12-11
shotgun king the final checkmate|2025-12-18
skul the hero slayer|2026-01-01
bouncemasters|2026-01-08
dumb ways to die|2026-01-15
the forest quartet|2026-01-22
faily brakes 2|2026-01-29
botany manor|2026-02-05|2026-02-05
the darkside detective a fumble in the dark|2026-02-12|2026-02-12
residual|2026-02-19
boxes lost fragments|2026-02-26|2026-02-26
little nightmares|2026-03-05
wonder boy the dragons trap|2026-03-12
potion permit|2026-03-19
the wreck|2026-03-26
dumb ways to die 2 the games|2026-04-02
dumb ways to draw|2026-04-09
broken sword reforged|2026-04-16
911 operator|2026-04-23
streets of rage 4|2026-04-30
teacup|2026-05-07
arranger a role puzzling adventure|2026-05-14|2026-05-07
monument valley 3|2026-05-21|2026-12-27
northgard|2026-05-28
wytchwood|2026-06-04
guild of dungeoneering ultimate edition|2026-06-11
construction simulator 3|2026-06-18
teenage mutant ninja turtles shredders revenge|2026-06-25
sophia the traveler|2026-07-02
princess farmer|2026-07-09
the ouroboros king|2026-07-16|2026-06-11
foretales|2026-07-23|2026-07-23
mutazione|2026-07-30
a guidebook of babel|2026-08-07
beholder conductor|2026-08-13
caravan sandwitch|2026-08-20|2026-08-13
down in bermuda|2026-08-28|2026-05-21
evans remains|2026-09-03
alone with you|2026-09-10|2026-09-03
mindcop|2026-09-17|2026-09-17
cardpocalypse|2026-09-24|2026-08-20
bridge constructor studio|2026-10-01
the big con|2026-10-09
agent a a puzzle in disguise|2026-10-09|2026-10-15
home a unique horror adventure|2026-10-22|2026-10-22
galaxy kart|2026-10-29
chants of sennaar|2026-11-06
knightica|2026-11-13|2026-11-12
lonesome village|2026-11-20
a tiny sticker tale|2026-11-27
horn|2026-12-10
the dark meadow|2026-12-17
calico|2026-12-24
"""
MOBILE, PC = {}, {}
for _line in GIVEAWAYS.split("\n"):
    _name, *_days = _line.split("|")
    for _starts, _day in zip((MOBILE, PC), _days):
        _starts.setdefault(_name, []).append(_day)


def _given(starts, day):
    """Whether a giveaway ran that day. Early mobile ones ran a month, the others a week; time zones shift the first day."""
    day = date.fromisoformat(day)
    return any(timedelta(-1) <= day - date.fromisoformat(s) <= timedelta(28 if s < "2025-03-20" else 7) for s in starts)


def _options(name, day, price):
    if re.search(r"\b(mobile|sideswipe)\b", name):
        return {"Mobile"}
    if name.endswith("desktop edition") or (day and day < STORE_OPENED):
        return {"PC"}
    name = name.removesuffix(" standard edition")
    if name not in MOBILE:
        return {"PC", "Mobile"} if day and day > LIST_ENDS and price == 0 else {"PC"}
    if not day or price:  # nothing says which version was bought
        return {"PC", "Mobile"}
    return {p for p, starts in (("PC", PC), ("Mobile", MOBILE)) if _given(starts.get(name, []), day)} or {"PC", "Mobile"}


def platforms(claims):
    """"PC", "Mobile", or "" when unclear, for each (account, normalized name, ISO date or None, price or None)."""
    options = [_options(*c[1:]) for c in claims]
    same = {}
    for i, (account, name, day, _) in enumerate(claims):
        if day:
            same.setdefault((account.casefold(), name), []).append(i)
    for pair in same.values():
        # Epic gives each version once per account, so two claims of a game are its two versions.
        if len(pair) == 2 and any(len(options[i]) == 2 for i in pair):
            first, second = sorted(pair, key=lambda i: claims[i][2])
            if options[first] == {"Mobile"} or options[second] == {"PC"}:
                first, second = second, first
            options[first], options[second] = {"PC"}, {"Mobile"}
    return [next(iter(o)) if len(o) == 1 else "" for o in options]
