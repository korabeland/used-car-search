# Used-car search

A method for buying a used car with an AI agent doing the research and you making the decisions.

You write down what you want in plain English. Your agent (Claude Code, Codex, or any agent that can read files and browse the web) maps the dealers near you, finds matching cars, checks their histories, and drafts the questions to ask. It stops at each step for your approval, and it never contacts a dealer or makes an offer for you.

## See it with invented cars

[Open the live demo](https://korabeland.github.io/used-car-search/) to click through seven invented cars from six invented dealers in your browser. Every car, dealer, price and link is invented, and your clicks stay only in that browser tab. Copies made with "Use this template" do not publish a public page or run a failing workflow, so a filled-in search brief cannot be published this way.

To run the same dashboard on your own computer, download or clone this repo, open a terminal in its folder, and run:

```
python3 service/server.py --demo
```

It needs Python 3.9 or newer and nothing else. The page opens in your browser, or go to the address it prints. You can approve, reject, settle things and download CSV files freely: the demo lives in memory, never opens a real search, and forgets everything when you stop it with Control and C.

![The Cars screen in demo mode. A banner says every car is invented. Three questions wait for an answer, then a line of changes since the last visit, then the cars grouped by stage, each with its price, points, must-haves and when it was last seen.](docs/images/cars.png)

Click a car to see where every point came from, what is still unchecked, what to ask the dealer, and which source backs each claim.

![One car open in a side panel. All-wheel drive is in dispute between the dealer listing and the window sticker, so the Approve button is off until one is picked. Each score has a reason and a link to its source.](docs/images/car-details.png)

**Compare** puts up to three cars side by side. A fact nobody has checked says so. It is never blank, zero or "No".

![The Compare tab with three invented cars in equal columns. Rows cover the asking price, the estimate with fees, the written price, score, must-haves, mileage, owners and more. Gaps read Not checked or Not quoted yet.](docs/images/compare.png)

**Print call sheets** gives you one page per car to hold during the phone call or the visit: the dealer's number, three questions with room for the answers, the prices kept apart, and what is still open.

![A printed call sheet for one invented car. It carries the phone number, VIN, three price lines, three questions with ruled lines, a checklist of open facts and space for notes. A box at the top says the car is invented and not to call.](docs/images/call-sheet.png)

**Dealers** lists every dealer your agent checked, including the ones with nothing for you, and marks the ones due for a recheck.

![The Dealers tab with six invented dealers. Two have no match and stay on the list. One is marked for a recheck.](docs/images/dealers.png)

**Changes** shows everything the research saved and everything you decided, newest first, with the value before, the value after and the source.

![The Changes tab. Each row gives the time, what changed, the car or dealer, the value before, the value after and the source.](docs/images/changes.png)

At the foot of every tab you can download any table as a CSV file, which any spreadsheet opens.

## Why this exists

Agents are fast at the tedious parts of a car search: checking dozens of dealer sites, reading history reports, tracking price changes. Left to their own habits, they also do three things you don't want:

- **Fill gaps with guesses.** A listing that doesn't mention AWD becomes "probably AWD."
- **Overstate progress.** A car with half its history unchecked shows up as an 82/100.
- **Act too early.** Messages get sent, filters get loosened, a "sold" label gets applied to a listing that just moved.

This repo is a contract that prevents those things. Unknowns stay unknown, scores show how much has actually been checked, and every step that costs money or commits you to anything waits for you.

## How to use it

1. Copy this repo with the green "Use this template" button and choose **Private**. Don't use "Fork" for a real search: a fork of a public repo is always public.
2. Copy [search-brief.md](search-brief.md) to `my-search/search-brief.md` and fill in the copy: where you are, how far you'll drive, your budget, the cars you want, and your must-haves. There's a [filled-in example](examples/easton-md/search-brief.md).
3. Open the folder in your agent and say: *"Read AGENTS.md and start the search."*
4. Approve, adjust or reject at each gate. To answer on the Cars screen instead of in chat, run `python3 service/server.py` and open http://127.0.0.1:4173. It starts empty and fills in as your agent saves findings.

**Your search stays out of git.** Your filled-in brief and your working files (dealer list, candidates, dossiers) go in `my-search/`, and the database is `service/search.sqlite`. Git ignores both, so a push or a new clone does not carry them: back them up yourself. Still choose Private, in case you save something of yours elsewhere in the project.

## The steps

```
Brief ─▶ 1 Dealer map ─▶ 2 Inventory ─▶ 3 History check ─▶ 4 Contact-ready ─▶ 5 Visit + inspection ─▶ 6 Offer
            you approve     you approve     you approve        you send           you go               you decide
```

1. **Dealer map.** Every dealer in range, including the ones with nothing for you, so you can see the search was thorough.
2. **Inventory.** One record per car (by VIN) with direct links and evidence for each must-have. Anything unconfirmed goes on hold, not through.
3. **History check.** For the 5 to 8 cars you pick: history report, recalls, theft and flood checks, service records, and a verdict of Green, Yellow or Red.
4. **Contact-ready.** For your 2 or 3 finalists: the dealer's number, the exact listing, the three questions that matter most for that car, and price evidence. Drafted, never sent.
5. **Visit and inspection.** A pre-trip checklist and an independent mechanic's inspection.
6. **Offer.** A side-by-side comparison and a proposed out-the-door price. You decide.

The full method, including the scoring rubric, is in [docs/workflow.md](docs/workflow.md).

## What's here

| Path | What it is |
|---|---|
| [search-brief.md](search-brief.md) | The blank brief. You fill in a copy at `my-search/search-brief.md` |
| [AGENTS.md](AGENTS.md) | The rules your agent follows (Claude Code reads it through `CLAUDE.md`) |
| [docs/workflow.md](docs/workflow.md) | The method: gates, evidence rules, scoring |
| [templates/](templates/) | Column layouts for dealer, candidate and review tables, and the per-car dossier |
| [service/](service/) | Optional local database and API that keeps one record per car and logs every change and decision (Python, no installs needed) |
| [dashboard/](dashboard/) | The page the service shows in your browser: Cars, Compare with call sheets, Dealers and Changes |
| [docs/dashboard-spec.md](docs/dashboard-spec.md) | The dashboard's design, and which parts of it are built |
| [examples/easton-md/](examples/easton-md/) | The real search this came from, with personal details removed |

To run the service's tests: `python3 -m unittest discover tests`

## Scores you can trust

Every car is scored out of 100 across history, service records, price, mileage, powertrain, ownership, condition, how well it fits your use, and the dealer. Until everything has been checked, a score looks like this:

`Known 54/68 · Maximum 86 · Coverage 68%`

The Cars screen writes the same thing as "54 of 68, 68% checked, could still reach 86". That reads: 54 points earned out of the 68 that could be checked so far; the car could still reach 86; 68% of the evidence is in. A thin listing can't outrank a well-documented car, and no assumed discount ever improves a price score.

## Not advice

This is a research method, not financial, legal or mechanical advice. Listings change by the hour, and agents misread pages. Check anything that matters yourself, and always get an independent pre-purchase inspection.

## License

[MIT](LICENSE)
