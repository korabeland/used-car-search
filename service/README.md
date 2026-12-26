# Local used-car research service

An optional local database, API and page for the search. It keeps one record per VIN, an append-only log of changes and your decisions, and computes honest partial scores. Agents import findings into it; you read them and answer on the page.

Run `python3 service/server.py` from the repo root, then open http://127.0.0.1:4173. Options: `--port`, `--db`, `--static-dir`, `--config`, `--demo`. Defaults: port 4173, `service/search.sqlite`, `<repo>/dashboard`, `service/config.json`. Python 3.9+ standard library only. The database is created on first run and starts empty. Back up `search.sqlite` with the server stopped. The server only listens on this computer.

## Demo

`python3 service/server.py --demo` shows an invented search: 7 cars and 6 dealers from `service/demo.json`. It is held in memory, so it never opens, creates or changes a database file, and it is gone when the server stops. `--demo` with `--db` or `--config` is refused. A banner stays on the page, and every demo record carries `demo: true`. The demo VINs have an N in ninth place, which no VIN of a car sold in North America has, and the phone numbers and web addresses are ones set aside for fiction and examples.

`python3 service/server.py --write-demo-view service/demo-view.json` writes the saved `GET /api/view` copy of that demo at a fixed UTC time for the public demo page. A test checks that the saved copy still matches what the service produces.

## The page

The page in `dashboard/` has four tabs:

- **Cars**: the questions waiting for you, and every car by stage. This is where you answer.
- **Compare**: up to three cars in equal columns. Until you choose, it shows the first three that are not set aside. **Print call sheets** prints one page per car shown. Text too long for one page continues on a second.
- **Dealers**: every saved dealer. Matches are counted from the saved cars. A dealer nobody has checked reads "Not checked", not zero.
- **Changes**: one row per change, read from the log. Rechecks that found nothing new stay hidden until you ask for them.

Every table downloads as CSV from the foot of each tab.

The page draws what `GET /api/view` works out. It loads nothing from outside, and shows listing text as plain text. The service sends every page with a policy that blocks inline scripts and outside files, so a page of your own passed with `--static-dir` must keep its scripts and styles in separate files beside it.

Reload reads saved findings again. It never searches for new ones. The page remembers its filters, the cars you compare and your last visit in the browser. Decisions and notes are saved in the database.

Research requests are saved as `queued_manual`, with a copyable task prompt; they do not launch agents. Give that prompt to your coordinating agent to run the approved research and import findings. Keep review decisions in the decisions table, not a regenerated CSV.

## Config

`service/config.json` sets the scoring rubric and the conflict-protected fields.

```json
{"weights": {"history": 18, "service": 22, "price": 15, "mileage": 10, "powertrain": 10, "ownership": 5, "condition": 10, "fit": 7, "dealer": 3},
 "critical_fields": ["drivetrain", "title", "title_status", "structural_damage", "flood", "odometer_conflict"],
 "preferred_powertrain": "Hybrid",
 "must_haves": [{"field": "drivetrain", "label": "All-wheel drive", "pass": ["AWD", "4WD"], "fail": ["FWD", "RWD"]},
                {"field": "heated_seats", "label": "Heated seats"}]}
```

`preferred_powertrain` and `must_haves` are examples here. The file ships without them, because they come from your brief.

- `weights`: non-empty object of positive numbers. Keys are the rubric categories; the total possible score is their sum, so it need not be 100. `fit` is the use-case fit category. Keep these in step with the scoring choices in `my-search/search-brief.md`.
- `critical_fields`: vehicle fields whose value must never be silently overwritten (see conflict handling below).
- `must_haves`: **one entry for each must-have in your brief**, and the same field names when importing. `field` is the vehicle field, `label` is what the screen says. `pass` and `fail` list the values that settle it. Leave both out for a yes-or-no field, where `true` passes and `false` fails. Any other value counts as not confirmed. Each field listed here is protected like a critical field. Until this key exists, no car can be approved. Use an empty list if you truly have no must-haves.
- `preferred_powertrain`: optional. Cars whose `powertrain` matches it come first in each group.
- `weights` and `critical_fields` are required when the file exists. If the default `service/config.json` is missing, the built-in defaults above apply. If a file passed with `--config` is missing, or any config is invalid, the server exits with an error before starting. Restart the server after a change.

## API

- `GET /api/state`: arrays `vehicles`, `dealers`, `evidence`, `observations`, `decisions`, `changes`, `research_requests`, `notes`; plus `updated_at` and `rubric` (the active weights).
- `GET /api/view`: everything the page draws, worked out from the saved records on each read: questions waiting for you, cars by group, ages, must-have results, price changes and what is overdue. Each car's `facts` are its Compare rows and `open_facts` are its call sheet's checklist. `dealer_rows` is the Dealers tab, `log` is the Changes tab, and `tables` lists what can be exported. `since` (a time) sets the start of "since your last visit"; without it, the last 7 days.
- `GET /api/report?evidence=ID`: the saved report named in that evidence record's `file`. It opens only PDF, PNG and JPEG files inside `my-search/`.
- `POST /api/import`: object with any of `vehicles`, `dealers`, `evidence`, `observations` arrays. JSON content type required. The entire batch is validated before anything is written. Records merge only the fields supplied. Reimporting identical evidence is a no-op. `scores` merge by rubric key. Vehicles require a valid 17-character `vin`; dealers and evidence require `id`; observations may supply `id` or receive a stable hash. VIN references, when present, must be valid. Use stable evidence IDs when updating the same finding. Other fields are flexible so linked source evidence fits.
- `POST /api/decision`: `{ "entity_id": "dealer-id-or-VIN", "decision": "approve", "gate": "deeper-checks", "origin": "chat, their words: go ahead", "note": "optional" }`. Appends a durable timestamped decision that survives research refreshes. See "Decisions about a car" below. A decision about anything else, such as a dealer list, takes any wording.
- `POST /api/settle`: `{ "entity_id": "VIN", "field": "drivetrain", "value": "AWD", "origin": "chat" }`. Closes a disagreement between sources with the value the person picked. The log keeps every value, its source, the pick and the time.
- `POST /api/note`: `{ "entity_id": "VIN", "note": "text", "origin": "optional" }`. Appends a note to a car.
- `POST /api/research-request`: `{ "scope": "Approved dealerships with changed inventory" }`. Returns the saved request with a human-readable `prompt`.
- `GET /api/export?table=vehicles`: one table as a CSV download. `table` is `vehicles`, `dealers`, `evidence`, `observations`, `decisions`, `changes`, `research_requests` or `notes`. Nested values are JSON strings. Text a spreadsheet would run as a formula gets a leading apostrophe. The file starts with a byte order mark, so Excel reads accents correctly. In the demo, file names start with `demo-` and every row has `demo` set to `True`.

All mutations require a matching Origin when supplied and reject cross-site browser requests. Command-line imports may omit Origin but must use a loopback Host. No wildcard CORS. Maximum body size is 5 MiB.

## Scoring and uncertainty

Input `scores` holds earned points per rubric key, each between 0 and that key's weight. Omitted or null values are unknown. No score is inferred from listing attributes. Output `score_summary` contains `earned`, `checkable` (total weight of the categories scored so far), `coverage` (whole-number percentage of total weight that has been scored) and `maximum` (earned plus every unscored point). `score` is a compatibility alias with `max` instead of `maximum`. Show known versus possible, not a bare total, until coverage is complete.

If you change the weights after cars have been scored, any car whose stored scores no longer fit the rubric gets `score: null`, `score_summary: null` and a `score_problem` message naming the mismatch. Its stored scores are kept untouched. Re-score those cars rather than editing the numbers by hand.

## Decisions about a car

These are the person's answers. Agents save one only when the person gave it, and say where in `origin`.

`decision` is `approve`, `hold`, `reject` or `more_evidence`. `gate` is the step being answered. The car's `stage`, which the agent sets as work is finished, decides which step comes next:

| `stage` | Means | Next step (`gate`) |
|---|---|---|
| `discovery`, or not set | Found, not checked in depth | `deeper-checks` |
| `verified` | Its history check is done | `documents` |
| `contact-ready` | The documents are in | `visit` |
| `inspected` | An independent inspection is done | `offer` |
| `rejected` | Ruled out, with the reason in `rejected_reason` | none, it is set aside |

An approval is refused, on the page and by direct request, when any of these is true:

- The car fails a must-have, or a must-have is not confirmed.
- Sources still disagree about a protected field.
- It is rejected, its listing is gone, or `gate` is not its next step.
- `origin` is empty.
- For `documents` and later, a must-have or a check below is not confirmed, or has no linked source. A source is linked by an evidence record's `supports` list or, for a protected field, by `fact_source`.

The checks made on every car are a clean title (`title_status`), `structural_damage`, `flood`, `odometer_conflict`, `theft_record`, `vin_matches`, `history_reviewed` and, before a visit, `inspection_allowed`. All but the title are `true` or `false`. A confirmed failure blocks approval at every step.

`more_evidence` also saves a research request. It does not start an agent. The question comes back when a new finding for that car is saved.

## Conflicts and availability

For a conflicting value in a protected field, the service keeps the existing value and appends `{field, previous, incoming}` to `conflicts`, and sets `review_status` to `Needs conflict review`. An empty value never erases a saved one in these fields. The change log records which fields were affected. Earlier decisions stay in history; conflict review takes precedence until the person settles it. Inspect both sources before advancing.

Send `fact_source` with a vehicle, such as `{"name": "Window sticker", "url": "https://…"}`, so a disagreement can say which source gave which value. It covers every protected field in that record, so import each source's facts separately. The same source repeating a value the person already weighed does not reopen the question. A new source does.

The Changes tab names `fact_source` as the source of what that record changed, so send it with every vehicle update. Without it, the tab names evidence saved within an hour of the change whose `supports` lists the changed field. With neither, the tab says the source was not recorded.

A listing that disappears should be imported with `status: "unavailable (status unconfirmed)"`; the service never infers that a car sold.

## Ages and rechecks

A car is due a recheck when `last_confirmed_active_at` is more than 24 hours old for cars approved for deeper checks or further along, and 48 hours for the rest. A dealer is due 72 hours after `inventory_last_checked_at`. A car with no recorded time is due too. A car that is due is not offered for approval in the queue until it has been rechecked.

Listing age is exact when there is a dealer's own date (`listing_date`, or `dealer_listed_date` on an observation). Otherwise it counts from the earliest sighting and says "at least".

Write every time with its zone, such as `2026-09-18T09:30-04:00`. A time without one is read as this computer's local time.

## Suggested fields

Vehicles: `vin`, `stock_number`, `year`, `make`, `model`, `trim`, `powertrain`, `drivetrain`, `stage`, `rejected_reason`, `status`, `asking_price`, `asking_price_at`, `estimated_otd`, `estimated_otd_at`, `estimated_otd_basis` (what the estimate assumes), `written_otd`, `written_otd_at`, `mileage`, `owners`, `interior_color`, one field per must-have in your brief, the checks made on every car, `fact_source`, `dealer_id`, `dealer_name`, `listing_url`, `carfax_url`, `questions` (three strings), `negotiation_evidence` (objects with summary, url, strength, limitations), `scores`, `score_reasons` (one short reason per rubric key, no closing period), `confidence` (A to D), `summary`, `key_concern`, `last_confirmed_active_at`, `listing_first_seen_at`, `listing_first_seen_source`, `listing_age_confidence`, `listing_date`. Prices are plain numbers.

Dealers: `id`, `name`, `dealer_type`, `phone`, `phone_source_url`, `official_site_url`, `used_inventory_url`, `distance_miles`, `drive_time_minutes`, `inventory_last_checked_at`, `coverage_status`.

Observations: `vin`, `dealer_id`, `observed_at`, `dealer_listed_date`, and the other columns of [listing-observations.csv](../templates/listing-observations.csv).

Evidence: `id`, `vin` when applicable, and:

- `source`: a short name, such as "History report".
- `claim`: what it shows.
- `source_url` and `retrieved_at`.
- `status`: Verified, Dealer claimed, Inferred, Conflicting or Missing.
- `supports`: a list of the rubric keys and vehicle fields it backs, such as `["history", "ownership", "title_status"]`. The screen links each score and must-have to its source through this list, and says "No source linked" when there is none.
- `file`: optional, a saved report such as `my-search/reports/history.pdf`.
