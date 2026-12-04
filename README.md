# Kitwise

Compare cameras side by side, body and lenses together: scores, kits and prices for Sony, Nikon, Canon, Fujifilm, Panasonic, OM System, Leica, Sigma, Pentax and Ricoh.

**Open it:** https://ksquared43.github.io/kitwise/

It keeps working without a connection once it has loaded, and it can be installed to a phone's home screen from the browser menu.

## What it does

- Ranks every camera for the way you shoot and what you want to spend, by score or by value for money
- Rates autofocus from published reviews and tests, not only from the spec sheet
- Scores each lens mount and prices and weighs the lenses you would need, superzooms included, so a budget can cover the whole kit
- Compares up to five cameras section by section, with the best figure in each row marked
- Six shooting styles to start from, and a slider for each section to set how much it counts
- Shares a comparison as a link

## Files

- `index.html` is the whole app: markup, styles, script and typeface in one file
- `data.json` holds the specs, ratings, lens tables and prices. The app loads a newer copy by itself when one is published
- `sw.js`, `manifest.webmanifest` and `icons/` make it installable and usable offline
- `licenses.txt` is the licence for the Source Serif 4 typeface
- `tools/prices.py` keeps the prices in `data.json` current; `tools/prices-state.json` is its notebook

Prices are US prices. A figure the app marks "est." was never published for that camera and is borrowed from its closest relative. "How it works" at the bottom of the app explains the scores and where the figures come from.
