# Roadmap board

A read-only page that shows a running roadmap in your browser. Each slice is a card in one of
five pipeline columns (Planning, Planned, Building, PR open, Merged). Gates are dashed cards
placed by their state: a waiting gate sits in Planning and says what it waits for (`waits for
<slice titles>` or `waits for the merge`), a ready gate sits in Building, outlined in orange with
`yours · act now` when it is yours, and a done (ticked) gate sits muted in Merged. The strip
counts your ready gates (`2 yours now`). A status from before gate states places an open gate
in the leftmost column of the unmerged slices it holds, Merged when it holds none, and hides a
ticked one. Each card shows the slice's one-sentence description under its
title; a tune slice carries a `tune` badge. From `merged` on, a dashed Close card ends the Merged
column with what the closing message says, in its words: how many manual tasks come before the
review, or the two choices (`/roadmap:done`, `/roadmap:tune`) and where to type them. It turns
green at `released`, and its drawer then holds the closing message. A `release` check reads
`/roadmap:done asks about it`; a task done after the release reads so, and `in TODOS.md` once the
roadmap is closed. A strip on top shows the wave, live leads, attention counts and
the last log line. Click a card to open a drawer with why it is in that state, the lead's
checklist, its dependencies, worktree and recent log lines. Hover a card to draw its links and
fade the rest: purple lines from its left edge to what it needs, blue lines from its right edge to
what it feeds, each linked card tagged `needs · <status>` or `feeds`; a line is solid once the
other card is merged, dashed until then.

A slice built in another repository carries that repository's name as a badge; its drawer shows that repository's home and trunk.

## Save a copy

The button **Save a copy** at the end of the strip downloads one HTML file,
`roadmap-<slug>-<date>.html`, that opens from disk with the board stopped: every tab, card and
drawer as the page showed them, with no live data. Its footer says when it was saved and that it
holds paths on this computer. The page builds it from the board's own files and the data it
holds; when the board does not answer, it says so and saves nothing.

## Start it

`/roadmap:run` starts it for you, with
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board start`
from home (the checkout that holds the state file). The board runs in the plugin's data folder
(`<data>/board`), never in home, so the close can remove home while it runs. To start it by
hand, with the roadmap plugin's folder in `"${CLAUDE_PLUGIN_ROOT}"` (if `python3` is not found,
usual on Windows, use `python`):

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_board.py" --state docs/roadmap/<slug>.md

Pass `--state` again for a second roadmap; each one gets its own tab. `--port N` binds exactly
that port, otherwise the first free port in 5301..5400 is used. `--no-gh` (or
`ROADMAP_NO_GH=1`) never asks `gh`. The URL appears in the one JSON line the board prints on
startup, for example `{"url": "http://127.0.0.1:5301/", ...}`. Open it in a browser.

## Read-only

The board binds 127.0.0.1 only. It never writes the state file and never runs `git fetch` or
any git command that changes anything. It refreshes every 5 seconds and asks `gh` about pull
requests at most once a minute. The tools ask `/api/alive` whether it answers; that check never
counts as an open tab.

## The frozen view

`/roadmap:done` runs `board freeze` once the roadmap is released, before it removes anything.
The board writes the final view, with the closing message, to `<data>/board/<slug>-frozen.json`
and from then on shows only that file. A frozen view names neither the task file, which the
close deletes, nor a look-at path under home, which the close may remove. After the freeze the
board counts its tabs: it stops 2 minutes after the last one closes, or 30 minutes after the
freeze if none was open.

## Stop it

Press Ctrl+C in the terminal that started it, or run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board stop`
from home, which stops the board recorded in the state file.

## Check it

`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board selftest`
starts a board on a throwaway roadmap in a temporary folder, asks it for its state, opens it in
the browser (not with `ROADMAP_NO_BROWSER` set), then stops it and removes the folder.
`/roadmap:install` runs it as part of its checks.
