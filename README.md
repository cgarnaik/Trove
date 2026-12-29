# Trove

One private place for every game, app and subscription you own, whichever store or account it is in.

![The Games page, with a cover for every game](pics/games.png)

## What it is for

Games end up spread over Epic, Steam, GOG, Ubisoft, Google Play and more, often on several accounts. After a while nobody
remembers what they own, where it is, or what it cost. Trove answers:

- Do I already own this game, and on which store and account?
- What did I claim for free, and what did I pay for?
- Which of my games are on PC and which are on mobile?
- Which subscriptions am I paying for, and which did I cancel?

It is a list, not a launcher: it does not install or start games. It never asks for your store passwords. You paste your order
history or purchase emails, and Trove reads them.

## What it does

- **Games, Apps, Movies, Books and Subscriptions**, each in its own section. Move an item to another section with one click.
- **One tile per game.** Copies on other stores and accounts are kept inside it, each with its date and price. The tile names the
  stores, and a filter shows what you own in several.
- **Import** from order histories, purchase emails, plain lists, CSV, Excel, JSON, TXT and screenshots. Duplicates are caught.
- **Pictures and details** such as release date, genre and developer are found for you. You can also upload your own picture.
- **Apps by category**, such as watch faces, icon packs, wallpapers, learning and entertainment.
- **Search and filter** by store, account, device and more, in Grid, List or Details view.
- **Your own notes:** status, rating, hours played, favorites, wishlist and how much you spent.
- **Backup** of everything to one file, and import of it on another computer.
- Works on a computer and on a phone.

## Pictures of the app

| Apps | Filters |
|---|---|
| ![Apps, each with its icon](pics/apps.png) | ![Games with the filters open: account, free or paid, genre, status and picture](pics/filters.png) |

| Import: where you left off | Import: paste a list, and past imports |
|---|---|
| ![The Import page with the newest game of each account](pics/import.png) | ![The import form with the import history below it](pics/import-history.png) |

| Add one item | Settings and backup |
|---|---|
| ![The window for adding a game, app or subscription](pics/add.png) | ![Settings, with backup export and import and removing items](pics/settings.png) |

## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org).

```sh
git clone https://github.com/ChinmayaGit/MyGameLiberary.git
cd MyGameLiberary
(cd web && npm install && npm run build)
uv run uvicorn server.app:app
```

Then open http://localhost:8000. If that port is taken, add `--port 8001` and open that one instead.

## First steps

1. Open your order history on a store's website, select the list and copy it.
2. In Trove, open **Import**, paste it, enter the account it belongs to and press **Find matches**.
3. Look through **Needs review**, then press **Add to library**. Nothing is saved to your library before that.

To add a single item, use the **Add** button at the top. Later, **Add newer games** on the Import page shows where you left off
for each account, so you only copy what is new.

## What you can import

| Source | Stores | Good to know |
|---|---|---|
| Order history, pasted as text | Epic Games, Steam, GOG, Google Play, Legacy Games | Paste one store at a time and enter the account. |
| Order history, pasted as HTML | Google Play | Copy the element that holds the orders from the browser's developer tools. Its links find the exact apps. An app Google has removed keeps the name, picture and link from the page. |
| Purchase email, pasted as text | Epic Games, Steam, GOG, EA | Store, account, price and date are read from it. |
| List of names | Any | A heading can set the store and account, see below. |
| CSV or Excel | Any | Needs a column named Title, Game or Name. |
| Screenshot | Any | Names are read from the picture on your own computer. |
| JSON backup | Any | Made by Trove, under Settings. |

A file can be at most 25 MB. In a list, a heading sets the store and account for the names below it:

```
Epic (first@example.com)
----------
Beacon Pines

GOG
----------
Shadows: Awakening
```

Spreadsheets can also have these columns: store, account, edition, platform, purchase date, price, currency, ownership type,
status, rating, hours played, favorite, notes.

### How items are sorted

- **Matching:** in a plain list, only an exact name is ready at once; the rest waits for your review. Order histories and
  emails are trusted more, because the store wrote the names. Refunds, add-ons and in-app purchases are skipped.
- **Giveaway names:** endings and beginnings such as "- Amazon Prime", "- Amazon Luna" and "Prime Gaming:" are removed. Demos are
  skipped.
- **Google Play:** each order is looked up to tell games, apps, movies and books apart. A name that Google Play
  does not know waits for review, unless it can only be an app, such as a watch face or an icon pack. For an app with a new name,
  press **Search** and paste its Google Play link. A link to an item the store has removed is saved with the name you give. All
  payments for a subscription are kept under one tile.
- **Free or Paid:** **Free** means free for everyone, such as Valorant. A paid game you claimed for 0 is **Paid**, at a price of 0.
- **Epic on PC or mobile:** Epic's history does not say which, so claim dates are compared with a list of mobile giveaways.
  Claims that fit both wait for review.

## Pictures and details

They come from Steam, and from Google Play for apps and subscriptions. What is still missing is looked up on Wikipedia, Wikidata
and Apple's App Store. **Re-sync** tries again for incomplete items and never replaces what is there. If nothing is found, open
the item, press **Edit image**, and choose a file, search for an image or paste an image link. **Update link** connects an item that has
no store page; the **No link** filter lists them. **Picture** does the same for a game you are importing.

## Your data and privacy

- Your library is one file, `data/library.db`. It is not part of this repository.
- Uploaded files are read and discarded; only their names are kept. Pictures you upload are stored in the library.
- To find pictures and details, item names are sent to the public searches above. Your accounts, prices and notes are not.
- **Export JSON backup** under Settings saves everything. It includes your account names, so keep it private. CSV is for
  spreadsheets.

## Put it online with Railway

This lets you open Trove from your phone or any computer. Railway may charge for it; check its current prices.

1. In Railway, create a service from this repository. It uses the `Dockerfile`.
2. In the service's variables, set `APP_PASSWORD` to a password of at least 12 characters.
3. Attach a volume to the service with the mount path `/data`. The library lives there.
4. Under Settings, Networking, choose **Generate Domain**. If it asks for a port, use 8000. Then redeploy.

Open the site and sign in with `APP_PASSWORD`. The browser stays signed in for 400 days, or until you sign out under Settings.
Changing `APP_PASSWORD` signs every browser out. For your own domain, also set
`ALLOWED_HOSTS` to it. Trove refuses to start online without a password or a volume; the deploy log says which.

The online library starts empty. To move yours, export the JSON backup on your computer and import it online. The two do not
sync with each other.

## Known limits

- Steam and Google Play are read from their public pages, without an official agreement. If those pages change, new items wait for
  review until Trove is updated.
- The list of Epic mobile giveaways ends on 2026-12-31. Free claims after that wait for review until it is extended.
- There are no reminders for subscription renewals.

## Develop

Python with FastAPI and SQLite, and React with TypeScript.

```sh
uv run uvicorn server.app:app --reload   # API
cd web && npm run dev                    # interface, on its own port
uv run pytest                            # tests
```

| File | What it does |
|---|---|
| `server/app.py` | The API, signing in and the deployment checks |
| `server/library.py` | Matches names, finds duplicates, adds to the library, re-syncs |
| `server/parse.py`, `server/receipts.py` | Read files and lists; read emails and order histories |
| `server/steam.py`, `server/play.py`, `server/art.py` | Find details and pictures |
| `server/epic.py` | Epic's mobile giveaways |
| `web/src/` | The interface |

To use another source for games, such as IGDB or RAWG, write a module with the same `search` and `details` as `server/steam.py`.
# Trove
