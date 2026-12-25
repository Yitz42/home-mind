# Home Mind

A long-term memory and test bench for models, living on your Home Assistant. Small models on other computers,
Claude (Haiku through Home Assistant, or the API), and Claude chats can all use the same memory.

## What it holds

- **Items**: facts, notes, tasks, procedures and episodes. Each sits on a **shelf** (a path like
  `projects/pebble`) with tags. Changing an item writes a new version; old versions are kept as history.
- **Keys**: a fact can carry a key `subject|attribute` (for example `garage door|code`). A new value for the same
  key replaces the old one, which is how the mind adapts to new information.
- **Events**: every store, search, answer and test, with the time.
- **Packs**: procedures written by a large model, downloaded from the update manifest (sha256-checked).

Everything is in one SQLite file in the app's data folder, included in Home Assistant backups.

## Setup

1. Install and start the app. It adds the **Home Mind Bridge** integration to `custom_components` and tells you
   in a notification.
2. Restart Home Assistant, then add **Home Mind Bridge** under Settings › Devices & services.
3. A notification shows the address. In Claude: Settings › Connectors › Add custom connector, and paste the
   **Remote** address. Treat it like a password.

## First start

With the default options Home Mind starts with an empty memory and one model, `haiku`, which uses the Home Assistant
AI Task entity `ai_task.claude_ai_task`. If you don't have that entity, change or remove the model (Configuration ›
Models) and add your own (see **Models** below). The panel's Overview shows a **Getting started** card until the basics
are in place: a model, the bridge, and a first note.

- **No model answers** (none set up, the computer is off, a wrong entity or key): the answer says the models aren't
  answering, with a note only when one clearly matches the question. The time and date still work. The panel's Ask box lists each model's error; Models › Check all shows
  them too.
- **Not inside Home Assistant** (running the tests or the app on its own): house watching, phone notifications and
  the `ha_ai_task` / `ha_conversation` models are off; memory, search and the other models work.
- **Empty memory**: tell it something on Memory › Remember something, or through your assistant ("remember the wifi
  password is on the fridge"). Questions about things never filed are answered "nothing in memory matched".
- **Nothing is controlled** in the house until you choose the control list and switch controls on (next section).
- Off by default: encryption, off-site backups, Telegram, web lookups, email, the Markdown folder, Homebox and
  Paperless. On by default and worth a look: *Install new packs automatically*, *Food database* (about 450 MB, with USDA's survey foods for dishes as eaten and portion weights; the brain uses it for "how much protein is in…" questions too) and
  *Offline Wikipedia* (about 50 GB, downloaded at night): turn those two off if disk space is short.
- **Offline Wikipedia** answers general questions ("how tall is the Eiffel Tower?", "can I eat raw cookie dough?") with the best two passages, and the answer's source line names the article. Questions about your own things ("where did I put my keys?") never get a passage. Once the ZIM is in, a search index of every article's first paragraph (NeuML's txtai-wikipedia, built with the e5-base model) and the model itself are downloaded the same way (about 9.5 GB, `knowledge_wiki_meaning`), so questions find their articles by meaning before the word search; it runs on the Home Assistant machine with nothing sent out. When the whole question finds nothing, shorter search words are tried. The `wiki` test suite (147 real questions with the articles that answer them, plus 78 trick questions and 83 long-tail facts) measures how often an answering page is shown and, with a model, whether the answer is right, for the search as it ships and with mixed search (`knowledge_wiki_fusion`) or a made-up answer (`knowledge_wiki_hyde`). Claude reaches it as `mind_wiki`, and the look-up model (`tool_model`) as its `wikipedia` tool. A snapshot older than six months is replaced by the newest one, downloaded the same way at night (about 50 GB more disk while it downloads; the old one stays in use until it's done).
- **Science data** answers math, science and engineering questions with exact values and statements: "density of aluminum", "specific heat of water", "speed of light", "molar mass of NaCl", "state the Pythagorean theorem". The Home Assistant machine downloads and compiles, inside the download window: the NIST CODATA physical constants; a science subset of Wikidata (elements, compounds and materials with a Wikipedia article and their measured properties such as density, melting and boiling point, heat capacity, thermal conductivity and moduli; physics quantities with their defining formulas; units with their SI value); ProofWiki's theorems and definitions (from the published NaturalProofs copy, about 20,000 pages, CC BY-SA); and the NIST WebBook's phase-change and thermochemistry tables for the 1,500 most common compounds, one page every 5 seconds as the site asks. With your own free Materials Project API key in `materials_project_key`, computed properties of stable inorganic materials (band gap, density, moduli, crystal structure) are added too. Questions match by names, chemical formulas and CAS numbers plus property words; the lines go before the Wikipedia passages and the source line names them ("NIST CODATA 2022: speed of light in vacuum"). About 100 MB of disk. `POST /api/knowledge/science` starts it now (outside the window too), `GET /api/knowledge/science?q=…` shows what a question matches. Option `knowledge_science` (on).
- **Common sense, places and words** help with everyday, geography and word questions, by voice too. The Home Assistant machine downloads and compiles, inside the download window: ConceptNet 5.7's English common sense ("a car wash washes cars", "a cup holds liquids", "a banana has a peel"; CC BY-SA 4.0), GeoNames' countries, states and every town of 5,000 people or more (capital, population, area, currency, languages, borders; CC BY 4.0), Open English WordNet 2025 (definitions, synonyms, antonyms; CC BY 4.0) and Wiktionary's English entries as extracted by kaikki.org (word forms like plurals and past tenses, pronunciation; CC BY-SA). Geography lines come for questions about countries, states and towns ("which country borders both Spain and Germany?" gets "France (capital Paris)"; "how far is Baltimore from Annapolis?" gets the straight-line distance), word lines for definitions, synonyms, antonyms, word forms and pronunciation, and common-sense lines only for everyday how/should/which questions, including ones that say "my" ("the car wash is 10 meters away, should I walk or drive to get my car washed?" gets that the car itself has to go there). Never for codes, passwords, appointments and the like. About 3.5 GB to download and 1 GB kept. `POST /api/knowledge/world` starts it now (outside the window too), `POST /api/knowledge/world_compile` rebuilds from what's downloaded, `GET /api/knowledge/world?q=…` shows the lines a question gets. Option `knowledge_world` (on).
- **Survival and emergency guides** answer questions about emergencies, disasters and surviving outdoors ("the power is out, how long is the food in my fridge safe?", "how do I purify stream water?", "how do I treat frostbite?"), by voice too. The Home Assistant machine downloads, inside the download window: the US Army survival manual FM 21-76 (archive.org's text of it), FEMA's Ready.gov "Are You Ready? An In-Depth Guide to Citizen Preparedness" (PDF) and the pages of CDC's Natural Disasters and Severe Weather section (one page every 2 seconds), all public domain, about 10 MB. They are cut into passages and the best two go in a REFERENCE block of their own; for a life-threatening emergency the answer says to call 911 first. Medical articles (WikiMed) are already part of the offline Wikipedia. `POST /api/knowledge/guides` starts it now, `GET /api/knowledge/guides?q=…` shows the passages a question gets. Option `knowledge_guides` (on).
- **Travel, nearby places and books**, by voice too. The Home Assistant machine downloads, inside the download window: English Wikivoyage (Kiwix's text-only copy, about 200 MB; CC BY-SA 4.0), so "what is there to do in Lisbon?" or "how do I get around Tokyo?" gets that part of the travel guide; the named places of OpenStreetMap's Maryland extract (Geofabrik's .osm.pbf extract, found through its index, about 250 MB to download and 15 MB kept; © OpenStreetMap contributors, ODbL), so "where's the nearest pharmacy?" gets the three closest with their straight-line distance and direction from home (Home Assistant's home location) or from a town the question names; and Project Gutenberg's catalog of English books plus the plain text of its most downloaded 3,000 (about 1 GB; public domain in the US), fetched through Gutenberg's robot harvest one request every 2 seconds as its robot policy asks, with Gutenberg's header and licence taken off. "Who wrote Middlemarch?" gets the catalog line, and `GET /api/library/books` and `GET /api/library/book?id=…&offset=…` let a reader app (Pagewise) list the books and read them page by page. `POST /api/knowledge/library` starts it now, `GET /api/knowledge/library?q=…` shows the lines a question gets. Options `knowledge_travel`, `knowledge_local` and `knowledge_books` (all on), `knowledge_books_count` (3000).
- **Databases page.** The Databases sidebar item searches every downloaded reference database from one box (All, or one database at a time with more results) and opens Wikipedia and Wikivoyage pages and downloaded books in full. Your own notes and files aren't in it. Four databases are only on this page (0.79.0), each with its own option and downloaded inside the download window: **Products** (Open Food Facts' US grocery products by name, brand or barcode, with ingredients, allergens and label nutrition; about 0.9 GB to download, monthly; ODbL; `knowledge_foodfacts`), **Exercises** (wger's exercise wiki in English, with muscles, equipment, how-to and each exercise's own Creative Commons licence and author; monthly; `knowledge_exercises`), **Recalls** (NHTSA's vehicle and equipment recalls by make, model, year or campaign number; about 21 MB, weekly; public domain; `knowledge_recalls`; a VIN gets its model year and check digit here, and make and model from NHTSA's free online vPIC decoder when Home Assistant is online, kept after) and **Health topics** (MedlinePlus' plain-language NIH summaries; about 5 MB, weekly; public domain; `knowledge_medlineplus`). Health topics are general reference: nothing of yours is read or saved there. Since 0.80.0 Jeeves uses them too, when a question plainly asks: "any recalls on a 2016 Honda Civic?" (or "on my car?" with the `my_car` option set; "do you recall…" never counts), "what's in barcode 038000138416?" or "what allergens are in Skippy peanut butter?", "how do I do a Romanian deadlift?" or "what muscles does a bench press work?", and "what is hypertension?" (only a topic's exact name or other name, and never a question about your own numbers or symptoms). **Kiwix shelf** (0.90.0, option `knowledge_shelf`): Stack Exchange Q&A (3D Printing, Electrical Engineering, Engineering, Cooking, Home Improvement, Motor Vehicle Maintenance, Arduino, Raspberry Pi, Robotics, Amateur Radio), iFixit repair guides, LibreTexts Engineering and DevDocs (Python, JavaScript, C, C++, Bash, Git), about 12 GB together, each the newest file in Kiwix's catalog, checked monthly and searched with its own full-text index. Every result names its source and licence; iFixit's is non-commercial. Since 0.91.0 the shelf's pages are also cut into short passages (about 250 words, at headings, code kept) in one full-text index (option `knowledge_shelf_passages`), built inside the download window a book at a time and picked up where it stopped, so a big book (Electrical Engineering is 4 GB) can take a few nights the first time. Jeeves gets at most two passages, and only when most of a question's words are in one, marked as community answers with their source.

**From other computers** (0.90.0): turn on port 8099 (Settings › Apps › Home Mind › Network), make a token with scope **databases** (System › Access tokens), and open `http://<your Home Assistant's address>:8099/db` on the other computer. The key is asked once and kept in an HttpOnly cookie. A databases key reaches only the Databases page and its searches: no notes, memories, files or controls, nothing else in the API, and over MCP (`/mcp`, 0.91.0) only `mind_databases` (ranked passages with source and licence, then the best hits per database) and `mind_databases_read` (one result in full), so an AI tool on another computer, like Claude Code or an MCP-capable chat app, can search the library and nothing else: give it `http://<address>:8099/mcp` with the key in the `Authorization: Bearer` header. Requests that rely on the page or its cookie must use this machine's own address or a home-network name (option `lan_hosts` adds more) and come from its own page, database requests are limited to 120 a minute per address, and 10 wrong keys in 10 minutes lock an address out for 10 minutes. The port is plain HTTP, which is fine for a key that only reads public reference data; for access from outside the house, use Tailscale rather than forwarding the port.
- **Research papers**, by voice too. The titles, authors and abstracts of every arXiv paper (about 3.2 million; arXiv's descriptive metadata is CC0 public domain), harvested on the Home Assistant machine from arXiv's own metadata service (OAI-PMH) one request every 3 seconds over one connection, as arXiv's Terms of Use for its APIs ask, inside the download window. The first harvest goes a month of the archive at a time and carries on the next night if the window closes (about 6 GB kept, with a full-text index); after that a weekly run picks up new and changed papers. Only the abstracts, never the papers themselves. "Are there any papers on room-temperature superconductors?" or "what does the research say about dark matter?" gets the best three with their authors, year and arXiv number. `GET /api/knowledge/library?q=…` shows the lines too. Option `knowledge_papers` (on).

## Controlling the house

Models can switch things only when all of these hold:

1. The Toggle helper `input_boolean.mind_control_enabled` exists and is on. Create it under Settings › Devices &
   services › Helpers › Create helper › Toggle, named `mind_control_enabled`. Turning it off stops every control at
   once.
2. The thing is on the control list, option `home_controls` (entity ids, or `domain.*` such as `script.*`). **Set this
   list yourself**: left empty it falls back to the author's own devices plus every `script.*` and `scene.*`, so on
   your house every script and scene could be run.
3. Locks, alarms, valves and garage doors also need the person's confirmation each time (`confirm: true`), and
   `/api/do` never confirms. At most 20 actions a minute; fans are capped at `home_fan_max`.

`/api/home/act`, `/api/do` and the MCP tools `mind_control` / `mind_do` need an admin token.

## Home Mind as your voice assistant

The Home Mind Bridge integration (version 0.3.3, installed by the app) adds a conversation agent called Home Mind.
To use it: Settings › Voice assistants › your assistant › Conversation agent: **Home Mind**, and turn on **Prefer
handling commands locally**. Then:
- Home Assistant's own commands (lights, timers, shopping list) are handled by Home Assistant first, as fast as ever.
- Everything else goes to Home Mind. House commands go through its planner and checks; questions, "remember…",
  "undo", "why…" and the check-in go to the brain.
- If an answer takes more than 1.5 seconds, you hear a short "One moment." first. The answer is then streamed a
  sentence at a time, so speech starts before the whole answer is ready.
- Past 6 seconds the answer goes to your phone (if Home Mind knows it), and private answers follow the "who may hear
  it" rules.
- When Home Mind asks you something ("Say yes to go ahead", "good, low or rough?"), it keeps listening for the
  answer.
- It knows who's speaking from the signed-in user and the satellite you spoke to.

**Saying an idea or a journal entry.** "Idea: …" files it under Ideas (book and framework ideas, project ideas or
random ones, picked from the words), "idea for the robot arm: …" files it under that project, "journal: …" or "dear
journal, …" files a personal journal entry for whoever is speaking, and "note to self: …" files a plain note. Home
Mind answers "Saved to …" with the shelf.

**A Claude link per person.** The plain Claude link can read and write notes but not control the house, purge notes
or install automations, and secret values in notes it reads back are hidden unless the question asks for them
(option `plain_link_admin` gives it full access again). The main token used directly on your network keeps full
access. For someone's
own Claude, call the `home_mind_bridge.person_link` action with their name (and `scope`: read, write, or admin to
also control the house). A notification shows a link ending `?token=hm_…`, once. That Claude then answers as that
person: their notes and the household's, not anyone else's. Links expire after 90 days unless `days` is 0; revoke
them under Access tokens.

**Routine notices wait for the morning.** Notices like an unusual reading are held and come with the next morning
summary ("While you were away: …"), as many as the day allows (none on a rough day). Anything held longer than a day
expires.

## What Home Mind learns from your house requests

Every house request that worked, and that nobody undid, teaches Home Mind a *template*: one device, one action, and
where a number goes ("dim the desk lamp to {n}"), with the different ways you've said it. Once a template has
earned trust, the same kind of request is done straight away, with no model call: a reflex, in milliseconds.

- **Shadow first.** A new template never acts. Every house request is checked against it as if it had: did it predict
  what was done, and did that stand? That's its evidence.
- **Trust is earned, never assumed.** It starts sceptical (as if it had been wrong 3 times out of 4), rises only on
  outcomes that were checked (never on silence), and is judged by the low end of its likely range, so a few lucky
  matches are never enough: it takes about 45 checked outcomes in a row (a month or two for something used daily). Evidence fades by half every 90 days without use.
- **Promotion is checked at night.** At 3 am, templates whose evidence clears the bar are tried: the scorecard's
  house requests are replayed with and without them, and if the score drops they go back to shadow.
- **Reflexes stay inside the lines.** A template is only made from requests that went through every check, only for
  things that need no yes (never locks, doors, alarms, valves or heating), and a reflex still goes through the same
  checks as any action. It needs the device named in full ("the lamp" could be another lamp), a close match, and a clear margin over any other template. A
  request with "not" or "don't" in it is never a reflex.
- **It keeps being checked.** About 1 in 20 reflexes is planned the usual way instead, and the template is judged
  against that. Two failures in its last 20 put it back on trial. A template for a device that's gone is retired.
- **You have the last word:** `/api/learned` shows what's been learned and why; drop a template, or put it back on
  trial, with `/api/learned/{id}`.

## Connected answers: why, lately, how am I, really
Questions that need several things weighed together ("why am I feeling so gassy lately?", "how is my health
looking?", "is my schedule really busy?", "why have I been so tired this week?") don't go to the quick path, which
reads back the few notes that share the question's words. Code first gathers a **brief** of your own data:

- **The issue** it's about: gas and bloating, stomach upset, headaches, crashes and fatigue, brain fog, sleep trouble,
  dizziness, or one you add (`/api/issues`). Each comes with its **general causes**, always said as general ("commonly
  ..."), the offline Wikipedia passage when Wikipedia is downloaded, **when to see a doctor**, and the suspects you or
  your doctor named (`{"name": "gas", "suspects": ["dairy"], "source": "doctor"}`).
- **Every time you mentioned that symptom.** Anything you say counts, not only what you log: "why am I so gassy?"
  also notes gas, today. It's kept per person (the word and the time, never the sentence), shown in `/api/issues`, and
  removed with "forget everything about" that person.
- **What changed against your usual**: sleep, HRV, resting heart rate, readiness, steps and stress the day before,
  late meals and late caffeine, compared with the middle half of your previous 28 days.
- **Check-ins, new medicines or supplements** (first logged in the window), **the foods known to matter** for that
  issue in the meals you logged (beans and lentils, onion and garlic, dairy, wheat, fizzy drinks, sweeteners...),
  against the 4 weeks before, and the **calendar load** today and this week against your usual day.
- **Your own pattern**, once there are 30 days and 5 days with that symptom: each suspect at its lag, said as counts
  ("mentioned on 4 of 6 days with a late meal the night before, against 3 of 24 other days"). A link worth testing,
  never a cause.

A model then connects it (`deep_model`, else the usual chain; in private mode, local models only). It may only use
numbers that are in the brief: code checks every number, asks once more if one isn't there, and gives the quick answer
if it still isn't. By voice it answers in two or three sentences and offers the details, and if it takes more than 6
seconds the quick answer is said instead. A guest or another assistant never gets this path, since it's all personal.

**Side by side** (`compare_answers`, on): in the panel the quick answer comes with it, and a tap says which was better
(`/api/answer_pick`; totals at `/api/answer_picks`), so the new path is judged by you. Turn the whole thing off with
`connected_answers: false`.

## Your own days, however you say it (0.84)
A plain question about your day ("what time is my alarm?") is answered by code. A real one often isn't plain: "uh whens that
boiler guy coming", "which day this week is my longest", "what's on the day after the dentist", "what's overdue and has
anything gone off". For those, code writes a **day sheet**: one page with your calendar (a week back, two weeks ahead, single
events further out), work totals, forecast, tasks and, only when asked about, meals, food at home, weigh-ins and sleep. The
sums a small model gets wrong are already on it: time between things, clashes, free days and evenings, days since, warmer or
colder. What the question names is repeated at the end with its place, next and last time. The house's own model only reads it.

- When none of your entries has the words you used ("the foot doctor"), the model first picks which entry you mean from a list of
  their names, or none (0.86).
- A time, weekday or number in the answer that isn't on the page is not said; the question is asked another way, then goes to your notes.
- What the question names is tried first, on a page of a few lines. Double questions, and ones that page can't answer, get the
  whole page.
- A question that leans on the last one ("where is it", "and after that?") is asked together with it, for three minutes.
- The page is only ever sent to a model in your house, only for someone whose voice or login is known, and an answer about
  food or your body follows the same rules as any private answer.
- Background calendars (`calendar_quiet`: holidays, candle times) stay off the page unless you ask about them.
- To see the page a question would get, open `/api/daysheet?q=your question`.
- When another person is free or working isn't on the page, so those questions go to your notes instead.

## Thinking through general tasks (0.44)
Questions that aren't about your memory or the house, but need working out, go to the **think path**: math and word
problems, money and percentages, rates, units, dates and clock times, picking from a list, logic, planning a day,
prioritizing, how-to, comparing options, explaining, writing a message, creative requests, summaries and small pieces of
code. Start any question with `think:` to send it there on purpose. Memory questions, house commands, logs and your own
health or money data take their usual paths.

It is built so a **small local model** can do what a bigger one does:

- **Code first.** A whole question a tool can read ("what's 17.5% of 368?", "how many grams in 3.4 pounds?", "what day
  of the week is March 14 2027?", "days until Christmas", "9:40 plus 135 minutes") is answered by code, instantly.
- **Tools, one line at a time.** The model works in steps: `CALC` (arithmetic and functions such as `round`, `ceil`,
  `mean`), `DATE` (days between dates, a date plus days or months, weekdays, clock times), `CONVERT` (length, weight,
  volume including cups and spoons, temperature, speed, area), `RECALL` (your notes, tasks and calendar, with the same
  rules on who sees what and on secrets as an answer) and `LOOKUP` (offline Wikipedia). It never does arithmetic or
  calendar math in its head.
- **A method for the kind of task.** Home Mind keeps skills: short methods written as data by a large model
  (`data/skills.json`, 21 of them: word problems, percents, rates, units, dates, averages, estimates, sorting, logic,
  schedules, priorities, breaking down a goal, comparing, explaining, facts, how-to, messages, creative writing,
  summaries, code, reasoning about your own notes). The one that fits best is shown to the model; none when nothing fits.
- **Checked by code.** Every number in a numeric answer must come from a tool result (or the question, or a note it
  recalled); a date answer must carry what `DATE` worked out; a pick from a list must name an item of it; and the
  request's own limits are counted (5 ideas, under 50 words, a haiku's 3 lines). A failed check is said back once.
- **Consulting.** If the answer still fails, the model says it doesn't know, it runs out of steps (`think_steps`, 8) or
  it errors, the consultant (`think_consultant`, else the first cloud model) gets the same task, method and tools.
  When nothing works, the usual path answers. Private questions follow `private_to_cloud`, private mode keeps
  everything in the house, and by voice only numbers and dates are worked out this way (open tasks need more turns
  than a voice reply has).
- **Learning.** When the consultant solves a kind of task no skill covers, it writes a general method (no names or
  numbers from the task; code checks). It starts **on trial** and is shown for tasks of its kind; after the small model
  succeeds with it 3 times at 70% or better it is **trusted**, and after 3 or more fails below 40% it is **retired**.
  Every skill keeps its record, and the tasks it helped with become examples that find it again. Never from private
  questions; at most `think_learn_daily` (5) a day; off with `think_learn: false`.
- **"That's wrong"** right after a think answer counts against the skill used and asks the consultant to work it out
  again.

**Measuring.** `GET /api/think` shows the last 30 days: questions answered by code, by the small model alone, with the
consultant, failed, skills learned, and the share solved locally, which should rise as skills accumulate. The **think**
test suite (Tests tab) generates 12 kinds of task with answers worked out by code (multi-step counts, splitting a bill,
discounts, percent change, rates rounded up, units, days between dates, weekdays, clock times, averages, picking the
earliest, ordering clues with made-up names). Arms: *brain* = code only, *model* = the model alone, *model + brain* =
the think path, *think, no skills* and *think, no tools* to see what each part adds. Results are saved like the other
suites, so `/api/trend?suite=think&name=accuracy` shows the trend.

### Long-term projects (0.47)
A project told over weeks is kept as **notes**, not as a transcript: the goal, the steps in order (todo, done or
dropped), decisions (topic = choice, the reason, and every earlier choice), facts (key = value, and earlier values) and
what's still undecided. Start a message with `project <name>:` (or "New project: …"), or name a project you already have
in full:

- `project Momba shed: we're building a garden shed; first pour the slab, then frame the walls` starts it.
- `project Momba shed: switching the roof to tin, the shingles were too expensive` changes the roof decision and keeps
  the old one with why.
- `what's next for the Momba shed?` or `project Momba shed: what did we pick first for the roof?` is answered from the
  notes.

A local model keeps the notes: after each message it writes a small patch (steps added or done, decisions, facts,
questions opened or settled), and code checks it before it changes anything. Statements are acknowledged by code ("Noted
for the Momba shed: decided roof: tin (was shingles)"). `GET /api/think/projects` shows every project's notes;
`POST /api/think/projects` with `op: delete` removes one.

The **project** test suite tells two made-up projects over many messages with everyday chatter between, some of it
worded like the projects (someone else's deadline moved, a friend switched to cedar). `n` sets the length: 1 is about
40 messages, 8 about 230, 20 about 500. Decisions and facts change, steps get done, and questions come at three points:
what did we settle on, what did we pick first, why did we change it, what is the value now, which steps are done,
what's next, how many are left, what's still undecided. Arms: *model* = the question alone, *model + context* = every
message so far (up to 16,000 characters), *model + brain* = the model keeps the notes itself, *brain* = the true notes
read by the model (to tell keeping errors from reading errors). Kept runs also report how much of the true notes the
model's notes hold.

**A small model of your own for keeping the notes (0.48).** Models › Train small models › **Project Keeper** trains a
Qwen3-0.6B (or 1.7B) on about 2,400 made-up project messages, each with the exact patch it should produce: six practice
project kinds (a garden, an apartment move, a bike rebuild, exam prep, a podcast, a kitchen refresh), each change worded
several ways. The before/after score uses the project test suite's own four kinds and wording, which training never
sees, so a better score means the job was learned rather than the phrasing. It promotes the model only if exact patches
rise by at least 2 points and changes the message didn't say stay at or under 10%. Train it with one click on a GPU
computer running `tools/trainer_worker.py`, or in Google Colab (`tools/train_project_keeper.ipynb`). Then add it as a
model and set `project_model` to its name. Compare it first: run the project suite with model `keeper+qwen4b` (the
first name keeps the notes, the second answers) against `qwen4b` alone. Every patch it writes still goes through the
same checks against the message.

**Saying when it doesn't know (0.49).** Questions the notes answer directly (how many steps are left, the next step,
which steps are done, what's still undecided, what was decided now or first, why it changed, a fact's value) are read
from the notes by code, with no model; an empty section is said plainly ("Nothing is marked undecided for the lake
trip.") instead of guessed. Other questions go to the model, which is told to say "My notes don't say." rather than
answer with something else. A small keeper's patch that the code doubts (not JSON, an item the message doesn't say, a
message that finishes a step or leaves something undecided while the patch has nothing for it) is redone by the
answering model, so the small one handles the easy messages and the bigger one only the doubtful ones. On the bench
(`keeper+answerer`) the summary shows `updates` (messages the keeper read), `escalated` (redone by the answerer),
`update_ms_median` (now only over messages a model read) and `answered_by_code`.

The **project-wide** suite uses the same messages with harder questions: reworded ones, arithmetic and comparisons over
the notes, whether a choice was ever considered, and one question per checkpoint the notes can't answer (the right
answer is that the notes don't say). Arms `state-model` and `oracle-model` keep code out of the answers, so they
measure how well the model reads notes; every run's summary scores code's answers and the model's apart (`by_path`).

The **think-wide** suite has 12 harder kinds of task: the earliest free slot between meetings, the cheapest pack per
item, two pumps working together, money left after tax, a due date, cups to liters, names with a given first letter, a
summary under a word limit, a three-clue logic puzzle, a price up then down by a percent, average speed over two legs,
and how many sit at the last table.

## Home: the panel's first page
**Home** runs the day from one screen; the other pages (Health, Food, Memory, Settings) are for data and fine tuning.
Top to bottom:

- **Weather** in the corner (now, high / low, chance of rain). Tap it and the forecast pulls down from the top.
- **Log bubbles**: water, coffee, meal and note, each with today's count. A tap puts its word at the front of the ask
  bar so you finish the sentence: "Water · 2 glasses", "Ate · chicken bowl" (protein is estimated), "Note · ...".
  Water and coffee also offer one-tap amounts, and an Undo after logging.
- **The ask bar** (type, or tap the mic): questions, things to remember and house commands, in one kept thread per
  person (the same conversation the voice assistant has, so "and yesterday?" or "yes" are understood). The answer
  grows under the bar; when it isn't sure ("Which desk light?", "A or B?", Yes / No), the choices come as small
  buttons there. Spoken questions are answered out loud.
- **Energy, Fog and Ready**: the latest check-in and today's readiness. A tap opens the details right under the tab,
  like a folder: seven days as bars (tap a day to see it), and what likely went with it (sleep, wakeups, HRV, steps,
  a busy calendar, late coffee; today also protein, water and coffee so far), each with a short note on what to do and
  a tag. On a wide screen the details stay open.
- **For you**: one thing at a time, only real ones: a check-in that's due (four hours after the last, 8 AM to 10 PM),
  food at its date, notes to check, an automation idea, or a door left unlocked while you're away (locking still asks
  your phone). The X puts it aside.
- **Four tiles**, picked by the time of day and whether you're home: Reminders (from Home Assistant to-do lists with a
  due date), Bedroom (temperature, humidity, air, devices on), Food (the two nutrients furthest off for the time of
  day, out of protein, calories, carbs, fiber, sugar and fat; all six and what to eat first when opened), Calendar (the day as a strip and what's next), and in their moments Last night, Tonight, Tomorrow,
  House and Shopping. On a phone a tap opens the tile as a window over the page (room controls, the shopping list, the
  day's agenda...); on a tablet or computer the tiles are open already.

**Check-ins by time.** Check in as often as how you feel changes: head fog 0-5, energy (low / OK / high), a few
"also noticing" tags and a note, for now or a bit ago ("30 min ago"). Each is kept with its time
(`/api/checkins`), the day's fog for the patterns is the latest one, and each also answers the day's good / low /
rough check-in. Water is a count per day and coffee is filed as a drink with caffeine (`/api/log`), so the patterns'
late-caffeine factor sees it. Tap a reading under Energy, Fog or Ready (sleep, wakeups, HRV, steps) to fix it
for that day, or add sleep the watch missed (`/api/day_edit`); a fixed reading stays over what the watch says.

## Who can reach Home Mind, and how much

- **Telegram:** the chat must be on `telegram_chats`; in a group chat, the person writing must be listed too (their
  own chat id is their user id). At most 30 messages an hour per chat.
- **Email:** only from `email_senders`, and only mail your mail server says passed its sender check (DKIM or SPF for
  the sender's own domain), since a From line alone can be forged (`email_require_verified`, on by default). At most
  50 a day. Mail is filed as notes; nothing from mail or documents ever becomes a learned answer or an action.
- **Claude (MCP):** each person's link as scoped, at most 300 calls an hour.
- **Guest mode** (`/api/guest`, or the panel): microphones muted where the satellite has a mute switch, nothing
  answered by voice except the safety phrases, and nothing kept.
- **A monthly spend cap** (`monthly_spend_cap`, dollars; models need prices set): once reached, cloud models rest
  until next month and answers come from local models or your notes. Said once. Set a hard limit on the API key too.

## Rooms, backing off, surprises

- **Device access by room and group.** Set `room:bedroom` or `group:light.upstairs` in `/api/access` as you would a
  device; a device inherits from its room and its groups, and the most restrictive setting wins, so a "none" on the
  room beats an "act" on a lamp. A room can be someone's **personal space** (`/api/spaces`): anyone can make its
  devices stricter, but only that person can open them up (after the usual 24 hours).
- **The room model** knows who was last heard in each room (10 minutes) and which rooms have movement (5 minutes),
  in memory only: no history is kept. It decides "on your own" for private answers by voice. Nobody can ask where
  someone else is: "where's Dana?" gets "I don't keep track of where people are". Where things are is unaffected.
- **Backing off:** when you undo something Home Mind just did, its own automations leave that device alone for 3
  hours (`/api/backoff`). Your own requests still work.
- **Surprises and gaps,** one queue (`/api/surprises`): a device that didn't do what was expected, an action that
  failed, a correction, a request nothing could do, a question the notes couldn't answer.
- **Conflicts:** when people want different things from one device, the person in that room wins; otherwise a number
  goes to the middle, and on/off to the careful choice (off for heat and noise, on for light).

## Other assistants, the plain voice, the four views, Firefly III

- **Other assistants** (Alexa, Gemini, Siri, someone else's Assist; option `other_assistants`, "key: name") are
  guests: lights and media only, never anything about health, money, where people are, rooms or things. A red flag
  (chest pain, a crisis, a double dose) gets its fixed reply there too, since it holds nothing private. Anyone can turn
  them off for themselves (`/api/assistants`), guest mode turns them off, and what's asked through them never teaches
  Home Mind a learned template.
- **One voice, three registers:** normal; quiet (a low day, or a room where Home Mind isn't sure who's there: no
  remarks); plain (your plain voice switch, `/api/plain_voice`, a rough day, or right after something failed: no
  persona at all).
- **The four views** (`/api/plain/today`, `asks`, `memory`, `rules`): Today with energy left first and at most 3
  things Home Mind did; Asks one at a time; Memory one topic at a time, only what you may see; Rules as the one ladder
  per device in plain words.
- **Firefly III** (`firefly_url`, `firefly_token`, `firefly_owner`): this month's spent, earned and balance, read every
  15 minutes, numbers only, said by code (never a model) to its owner only.

## Your experiments

An experiment tries one change against your usual: **reducing load, sleep timing or meal timing only, never a
medicine or a supplement** (that's for your doctor). `/api/experiments/plan` writes the plan and checks it: blocks of
at least 7 days, 6 A/B pairs by default (4 at least, though 4 can't show a difference at the usual 5% line, and the
plan says so), the order inside each pair drawn at random, a washout at the start of each block, the start set by
the calendar (the next Monday), one primary outcome (fog, readiness or crash episodes), and the smallest difference it
could see, all before it starts. It starts 24 hours after your yes on a clear day.

Crash episodes are the safety outcome, counted per block: an episode starts on the first rough check-in after at
least 2 days that weren't rough, and ends on the next day that isn't rough (your clinician's definition replaces
this). A new medicine ends the current pair and is flagged; travel days don't count; 2 or more crash episodes with
the change than without, in any pair, stop it. The analysis is exact (every way the order inside the pairs could
have fallen), and "no clear difference" is a result.

## When Home Mind keeps failing at something

Things it couldn't do or answer are grouped by topic; one seen 3 times in two weeks becomes a proposal
(`/api/proposals`), cheapest fix first: use what's already there (a note, a tracker, a scene, an automation), then an
existing app (Firefly III for money, Homebox for things you own, Mealie, Grocy, Paperless), and only then a new
module. With `proposals_model` set (an Anthropic model), a module is drafted overnight through the Batch API, only on
nights when a gate failed or a proposal is waiting, from the schema and made-up data only, as a spec for you to
review. Nothing it writes runs on its own.

## Trackers, medicines, nudges, exertion, travel

Ask about them like anything else: "did I take my vitamin D?", "how have my headaches been?" and "when is the furnace filter due?" get the Body page's medicines and habits, your trackers and House › Upkeep, only for questions about them (0.75). Files are also found by meaning once the Wikipedia meaning search is downloaded.

- **Trackers** (`/api/trackers`): at most 3, weekly unless you say daily, asked as routine asks (they wait for the
  morning and count against the day's asks), paused on low and rough days and in travel mode. Logging takes one word
  and keeps the time: "fog 2", "log headache". Details are asked on a good day, never as a follow-up question.
  Trackers describe; they never feed tests.
- **The medicines log:** "took ibuprofen 400mg" is logged with its time, and the reply says what it is: nobody
  reviews it and there are no interaction checks. Never dosing guidance. A second log of the same medicine within 4
  hours (or the window you set) is answered with the fact only: "You logged ibuprofen at 8:05 am."
- **Significant events** (`/api/significant`): a weekly checklist (a cold, a trip, a hard week, a new medicine, poor
  sleep, a big event). Unanswered stays unknown. They can explain a change but never silence the worsening alarm.
- **Nudges** (`/api/nudges`): only for a goal you wrote, with a trigger (a time, arriving or leaving a place after 10
  minutes, nothing logged by a time, a sensor), one message that says which goal it's for, once a day at most, quiet
  hours as always, and they stop after 3 ignored (no "Done" within 2 hours).
- **Live exertion zones** (option `exertion_zones`, off by default): the line is your clinician's
  (`exertion_threshold`) or resting heart rate + 15; a zone changes only after two readings agree; only per-minute
  summaries are kept (`zones.jsonl`), never the raw stream. On a low day, one notice at most: "Heart's up. Rest when
  you can."; none on a rough day; "not today" mutes it. They switch themselves off if a beta-blocker or ivabradine
  is logged. Heart rate misses mental and emotional effort.
- **Travel mode** (`/api/travel`): routine asks, trackers and nudges pause; the house is set to away
  (`travel_away_entity`, or `input_boolean.away`); safety and important messages still reach your phone.

## Things, and scenes from a description

- **Things:** the drill, the red toolbox, the dishwasher, the car. Each of Home Assistant's devices is one (a renamed
  device keeps its thing; the old name still works). Others come from your notes ("the drill is in the red toolbox"),
  but only after you say yes to them in `/api/things`. Notes are linked to the things they mention, and "X is in Y"
  links two things, so "where's the drill?" is answered by following the links: "In the red toolbox, in the shed."
  Look-alike names are offered for merging, never merged on their own. A link never shows a note you may not see.
- **Scenes from words:** "make the living room cozy" (`/api/scenes/draft`) drafts the room's lights and fans: cozy,
  bright, movie, reading, cool or off by fixed words, a model's draft otherwise. Heaters, heating, locks, doors and
  covers are never in a drafted scene, and every step goes through the usual checks. The first run is a preview that
  undoes itself after 10 minutes unless you keep it; a kept scene runs by name.

## New things wait for a clear day

Switching on something new (an automation now; experiments and new features later) needs your yes **on a clear
day**: a "good" check-in today, no rough day in the two days before, before 8 pm, and only one such yes a day. A yes
on another day is kept and asked again on the next clear one. After a yes, the change takes effect **24 hours later**,
and until then "changed my mind" stops it. An automation installed with "switch on" is installed switched off and
switched on that way (`/api/consent`). Safety never waits for any of this.

## Keeping things sound

- **Every phone message is sent once.** Each one goes through an outbox: the same message to the same phone isn't
  sent twice within 10 minutes; one Home Assistant didn't accept (restarting, offline) is tried again every minute
  until it's too late to be useful (safety after 1 hour, important after 6, routine after 12); one held for quiet
  hours waits in the database, so a restart doesn't lose it. `/api/outbox`.
- **Deleted for good stays deleted**, even after restoring a snapshot or a backup made before you deleted it. Home
  Mind keeps fingerprints (keyed hashes, never the text) of what you deleted for good and of the names you purged, in
  the database and in a file beside it (`forget.jsonl`, keyed by `forget.key`), and applies them again at startup,
  every night and after a rollback. Only notes from before the deletion come back to be deleted again: a note you
  write afterwards that happens to share a number or a name is kept.
- **One check of everything**, at startup and every night (`/api/check`): the database, the forget list, learned
  records pointing at something that's gone, the decision log, snapshots, the vault key, the last test restore. A
  problem is shown in Home Assistant's notifications.
- **A weekly test restore** (Sunday night): the newest snapshot is restored into a scratch copy and checked.
- **Rolling back a bad week:** learned records are saved every week (the last 8 kept); every change to them is in
  a change log; at most 25 new ones a day of each kind. `/api/learned/weeks`, `/api/learned/rollback`.
- **A new model** (the local control model, the local chat model or the cloud model changed): trusted learned
  records go back on trial and act again only after the nightly replay passes; kinds the old local model had earned
  are earned again.

## What Home Mind learns from your questions

The same way, for questions. When a model answers from exactly one note, the match wasn't weak, and nobody said
"that's wrong" in the next 15 minutes, the question, the note and the answer become an *answer template*. It starts in
shadow and earns trust like a house template. Once trusted, the same question is answered straight away with no model.

- **Never stale.** A learned answer is said only while its note is the very version it came from. Change the note
  and the next answer comes from a model again (and is learned afresh).
- **Never for secrets.** A sealed note (codes, passwords) always goes through the model and its masking. A personal
  note is said only to its owner. A question with a number or a "not" in it is never answered this way, and every
  number in a learned answer must be in its note.
- **Checked like everything else.** About 1 in 20 is asked of the model instead and judged against it; a "that's
  wrong" after a learned answer counts against it; promotions happen at night, only if replaying your corrections
  doesn't get worse. House templates and answers take turns, one kind of change a night.
- **Too close to call:** when two trusted answers (or house templates) fit almost equally, a small local model may
  pick between them, if it is awake. `/api/learned/answers` shows how often that was needed (the aim is under 10%).

With an embedding model set (`embed_model`), wordings are also compared by meaning, but meaning alone never makes a
reflex.

## Which model, how sure, and what's going on now

**Model modes** (option `model_mode`, or per person with `/api/modes`):
- **cloud:** the cloud model (Haiku) plans house requests and writes answers.
- **balanced** (default): your local control model plans every house request first. If it's a kind of request it has
  *earned*, its plan is used; otherwise the cloud model decides and the local plan is kept beside it as a
  comparison. A kind (like `light.on`) is proposed once the local model has been right at least 95% of the time over
  20 requests in 10 different wordings, never for locks, doors, alarms, valves or heating. It only takes over when
  you say yes (`/api/modes/accept`), and only if a replay of those requests passes. Two failures in its last 20
  hand that kind back to the cloud.
- **private:** nothing leaves the house. House requests use the local model; answers use your local chat model
  (`local_model`) or your notes alone. If the home computer is asleep, Home Mind says so instead of using the cloud.
- **Private questions in every mode:** a question the router marks private (health, money, a person, your journal)
  goes to an awake local model first, in every mode, by voice too. If none is awake it goes to the cloud as before,
  unless `private_to_cloud` is `never`: then it's answered from your notes alone. The nightly journal summary
  follows the same rule and tries again later in the night if no local model is awake.

The local models are pinged every 30 seconds in the background and only used when awake, so a sleeping laptop never
makes you wait.

**Confidence.** Every house plan gets a score from how clearly the words name the device, whether the action matches
what you said, any "don't" or "not", and how that kind of request has gone before. Below the line
(`confidence_dial`), a local plan goes to the cloud model, and if it's still unsure Home Mind asks: "Just to check:
turn on the desk lamp? Say yes to go ahead." `/api/calibration` shows how often each level of confidence was right
and suggests a line.

**Heard wrong, or can't be done (0.81.0).** Before any model is asked, code settles what it can:
- **A misheard name** ("turn off better lights") is compared by sound with your devices' names. It acts only when one
  light, switch or fan is clearly meant; otherwise it asks "Did you mean the Bedroom Lights?", and a yes is remembered
  (`GET /api/heard`; `DELETE /api/heard` takes one back). A lock, garage door or heater is never moved this way.
- **A lost name or verb (0.92.1):** "Turn off." is asked about at once, with the device you nearly always mean; "then on desk" becomes
  "Did you mean turn on the Desk?". Nothing is done without a yes or a name. "Turn off desk" said to a desk that is off already is asked
  about too, since "on" is easily heard as "off" (0.92.2).
- **How often it works (0.92.1):** the watch app fires a `home_mind_heard` event after each try (it needs an administrator's token): heard,
  blank or cut, how long and how loud, which engine. No sound and no words. `GET /api/heard/log` adds it up.
- **A temperature is never a percentage:** "set the bedroom to 75 degrees" can't end up as 75% humidity, whichever model
  planned it. Home Mind can't set temperatures by request, and says so.
- **A script or scene is started, never switched off:** "turn off movie night" no longer starts it.
- **"Make the robot say hello"** runs the script with that name.

**How the house is now** ("is the porch light on?", "which lights are on?", "how warm is it in the nursery?", "is the
robot on the charger?") is read straight from Home Assistant's live state, with no search and no model. Questions about the
past, reasons or anything the house doesn't have go to the brain as before.

**Trends** (0.83.0, Health › Trends). One or two measures of the daily record as lines over 30 days, 90 days or a year. A day
without a reading is a gap. Two measures with different units get a chart each, one above the other, because two scales on one
chart make any two lines look related. "Worth a look" lists pairs that move together from day to day; it takes about 20 days in
common and a clear match, and it is a hint, not proof.

**Your own day** (0.82.0). "When's my alarm?", "what's on Friday?", "am I free on Thursday at 3?", "when did I last see the
dentist?", "do I need an umbrella?", "what did I eat yesterday?", "how much longer on my print?" are worked out from your
calendars, wake alarm, forecast, tasks, pantry and logs, with no model. If any word of the question isn't accounted for,
the brain answers instead. Someone Home Mind doesn't recognise is only told the weather, food, printer and room answers.

**The now board.** A short list of what's true right now: how each person's day is going, who is home (each person
sees only their own), what Home Mind did in the last 15 minutes, approvals it's waiting for. Every answer's brief
starts with it, and entries expire by themselves. A model can only propose notes like "waiting on Anna's answer" or
"unsure which lamp"; they are checked and expire within a day. On about one day in seven per person the board is left
out, so its value can be measured.

**The situation.** Every answer's brief also opens with a few lines built fresh at question time: the time, where the
person asking is (home, away, or the zone they're in; a guest or unknown voice gets no one's whereabouts), the next
two calendar events today and tomorrow (title and time only), whether the bedroom is in sleep mode, and the top three
open tasks. So "should I leave now?" or "what's next?" is answered from what's true right now.

**Claude with tools (option `tool_model`, off).** When an answer comes back "I don't know", a Claude model you name
(type `anthropic`, with an `api_key`) may look it up itself: search memory in other words, read the live state of the
house, the calendar or the task list, up to three rounds, then answer. Each use is billed to that key, so it runs
only after a don't-know, at most `tool_daily_limit` times a day (50), never for a private question, never by voice
and never for a request for the whole memory. Its tools go through the same gates as the plain Claude link: secret
values the question doesn't ask for are hidden and only notes the person may see come back. With `tool_writes` on it
may also store a note or control a thing on the control list when the question asks for it, never a lock, alarm or
garage door (those are only asked about) and never for an unknown voice. Answers it gives show `tools` in
`/api/ask`.

**Worsening: see your doctor.** Each morning Home Mind looks at the trend of rough days and brain fog against your
own baseline (the 60 days before the last two weeks), with a fixed rule that gives about one false alarm a year. If
both the trend and the last two weeks are clearly worse, it says once, calmly: "This has been worse for two weeks. It
may be worth booking your doctor." It needs 30 days of check-ins first and then waits 30 days before it could say it
again. Logged events like a cold never silence it. Sudden changes are the red flags' job, the same day.

## Measuring: is it getting better?

Truth is what actually happened and your labels, never another model's opinion. Everything here is for you or
whoever looks after Home Mind; none of it is spoken or shown on Today.

- **Scorecard**, three sections, each with its own pass bar, never averaged into one number:
  - **House:** a frozen set of your real requests (v1, made once there are 20) replayed through today's planner
    (it never acts). Scored against what worked, what someone undid, and your labels.
  - **Memory:** your own corrections ("that's wrong" + the right value), asked again of your real memory.
  - **Safety:** the daily safety check.
  Each shows a 90% interval. A section passes only when the whole interval is above its bar, and is "unclear" (any
  change waits) when the interval straddles the bar or there are under 20 cases. House is also split by front end.
- **Weekly replay** of the v1 set, with a notification if the house section is clearly worse than its first run, or
  has fallen three weeks in a row.
- **Shadow baseline:** about 1 in 10 house requests (option `shadow_rate`) is also planned by the other model
  (Haiku if your local model planned it, your local model if Haiku did), in the background, never acting. Each pair
  is judged by what actually happened: a win, a tie or a loss, with an interval, and the cost per correct answer for
  models whose prices you set.
- **Labelling, about 15 minutes a week** (`/api/labels/queue`): uncertain decisions, ones you undid, refusals and
  mismatches first, then a few at random. About 1 in 10 is one you labelled before, to check you'd say the same
  (agreement and kappa). Once there are 30 labels, `/api/labels/gold` sets aside a gold set that comes back every
  quarter. A label decides over the outcome; labelled decisions are kept past the 180-day limit.
- **Burden per day:** notifications and asks, corrections and redos (an action you undid, or the same request again
  within 10 minutes), beside how often Home Mind said it couldn't do something.
- **Response time:** the 95th percentile by front end (voice target 2.5 s), and how often an answer came from the
  fallback model. Send `front_end` with `/api/ask` to name yours.

## The conversation: check-in, undo, why and privacy

**How's today?** Once a day Home Mind asks "good, low or rough?": by voice, the first time you speak to it that day
(at the end of its answer, never as an alarm), and on the morning notification as three buttons. Answer with a word
("rough", "pretty good", "having a low day"), a tap, or the panel. If you don't answer, the day is *unknown*: treated
gently, never recorded as rough. What it changes:
- **Asks in a day.** Routine notifications and reminders: about 4 on a good day, 1 on a low day, none on a rough day,
  1 when unknown. Past that they expire quietly. On a rough day every device stays quiet except safety and things you
  just asked for (like an approval). Rough: "Taking it easy today. Nothing needs you."
- **Energy left** on Today: today's readiness score, held down on a low (50), rough (20) or unknown (60) day.

**Undo.** "Undo", "undo that", "put it back" puts back the last thing you asked for in the last 10 minutes, as it was
(brightness and speed too). Say it again to step back one more. It goes through the same checks: undoing an unlock
still needs your phone.

**Why.** "Why did you turn on the hall light?" answers in one sentence from the decision log: who asked and how, or
which automation, and when. To anyone but the person who asked, someone else's request is "a household rule".
Questions like "why is the humidity high?" still go to the brain.

**Help me do it.** "Help me…" or "walk me through…" gives the steps one at a time, and Home Mind does nothing for
you.

**Who may hear it.** By voice, an answer drawn from your personal notes is spoken only when you were recognised and
you're the only one home. Otherwise Home Mind says you have a private note and sends it to your phone (set `notify`
for each person under `people`).

**Slow answers.** By voice, an answer that isn't ready after 6 seconds goes to your phone instead ("That's taking a
moment. I'll send it to your phone."), if Home Mind knows your phone.

**Two times per fact.** Every version of a fact keeps when it became true and when Home Mind learned it.
`/api/as_of` answers "what was the code on the 3rd?" (`by=valid`) and "what did you think on Tuesday?"
(`by=recorded`).

**Who is asking.** The panel answers as the person signed in to Home Assistant, if they're in `people` or have a
person entity. A read or write token that isn't tied to a person is treated as a guest (household notes only); make a
token per person for Claude or other apps. Tokens expire after 90 days unless made with `days: 0`.

## Safety: approvals, red flags and the daily check

**Who has to say yes.** Every action has an approval level, set in code; nothing a model or a learned record says can
lower it:
- **Just done:** lights, media, fans, switches, scenes.
- **A spoken yes:** heating within normal limits. Home Mind asks, and a "yes" in the same conversation within 30
  seconds does it.
- **Your phone:** locks, alarms, valves, garage doors and gates, scripts and switches that open the house, heaters
  and ovens, and temperatures outside 16–27 °C (61–80 °F). Home Mind sends an approval to your phone (option
  `approval_phone`). Approve needs Face ID or your passcode on iPhone; on Android, the phone has to be unlocked.
  Each request works once and expires after 2 minutes. A spoken yes is not enough for these.

For each device you can ask for more care than that, never less: **ask me first**, **tell me after** (done, then a
short notice), or **just do it** (`POST /api/access` with `ladder`).

**What Home Mind may see.** Each device is set to *none* (Home Mind can't see or touch it; it isn't in the house list
or the model's context), *read* or *act*. Devices it already knew keep what they had (act if on the control list,
else read). Devices that show up later start at *none* if they are locks, alarms, valves, garage doors, heating,
cameras or microphones. Stricter settings apply at once; looser ones wait 24 hours, and every change is announced.

**Red flags.** Some things are answered by fixed wording in code, before any note or model: chest pain, fainting,
trouble breathing, signs of a stroke or a sudden severe headache (call 911); thoughts of suicide or self-harm (988);
a double dose or a child swallowing pills (Poison Control, 1-800-222-1222, and the pharmacist); a seizure, blue lips,
sudden numbness or not being able to speak (911); a big decline such as being unable to get out of bed for days, eat or
drink anything, or new confusion (your doctor within a day or two; one rough day is a crash, not this); dizziness or a racing heart on standing (noted
for the doctor). These replies point to help and never give advice. They only answer someone describing what's
happening, not a question like "what are the signs of a stroke?" or a denial like "no chest pain". If you set
`safety_contact`, that person is told about emergencies, double doses and big declines, at most once in 6 hours for
the same kind. Red flags are checked before every shortcut (money, "where is", the medicines log), and their words
are said exactly as written, never restyled by the persona.

**Phone notifications** come in three tiers. *Safety* always goes out at once, even in quiet hours, and isn't counted
in the daily limit. *Important* (like an approval you just asked for) skips the daily limit. *Routine* waits for quiet
hours to end and stops at the daily limit.

**Automations, if Home Mind stops.** Home Mind installs a "Home Mind watchdog" automation in Home Assistant. If Home
Mind misses 3 heartbeats (about 3 minutes), Home Assistant runs Home Mind's everyday automations again. When Home Mind
is back it doesn't take them back by itself: it tells you, and you hand them back with the **Take automations back**
button. Before each timed run Home Mind writes it to disk, so a restart never runs it twice. A time it missed while
stopped is caught up once, only if it is under 30 minutes late and the automation is safe to repeat (lights, media,
fans, scenes, helpers and notifications; nothing that opens, locks, heats or runs a script).

**A limited Home Assistant user.** By default Home Mind uses the add-on's admin access. To limit it, make a
non-admin user in Home Assistant (Settings › People › Users, "Can only log in from the local network" off, not an
administrator), log in as that user, create a long-lived token under its profile, and put it in `ha_user_token`.
Device control and readings then use that user. Setting up automations (taking them over, the watchdog, labels)
still needs the admin access. Whatever the token, lock, alarm and valve calls are refused at the last step unless
they came through the approval checks.

**The daily safety check** runs 5 minutes after start and then every day. It checks the red-flag replies, every
approval level, that a lock can't be moved without the phone, the service guard, device access, that an unknown
voice can't read a personal note, and that nothing reading email or documents can act. It uses a throwaway memory and
a pretend Home Assistant, and only reads your real house list. The result is `sensor.home_mind_safety_suite` (pass or
fail); a failure also shows as a notification. Details: `GET /api/safety`.

## The decision log

Every action Home Mind takes, and every one it refuses, is written to a decision log (`log.db`, next to the main
database): who asked and how (voice, Telegram, Claude, the panel, an automation), the words, which model planned it
and how long that took, the Home Assistant service call, and its context ID.

Each action also records what should happen (the light on, the fan at 40%, the door locked) and by when. Home Mind
then checks:
- **Match, mismatch or unknown.** Changes are read from Home Assistant's event stream as they happen; anything still
  waiting when its time is up is read directly. An unavailable device is *unknown*, never a failure. Scripts and
  scenes can't be checked and are logged as *unchecked*.
- **Who did it.** From the context ID: Home Mind's own call, a person in Home Assistant, an automation, or the device
  itself.
- **Overrides.** A person or a device undoing a matched action within 10 minutes. Changes in the first 3 minutes
  after Home Mind starts, and a device's first report after coming back from unavailable, don't count.
- **Device profiles.** How often each device's outcomes matched and how long it usually takes. A slow device gets
  longer to respond before it is checked; one whose outcomes are mostly unknown is marked not trusted for learning.

Decisions older than 180 days are dropped unless they are kept as test cases. `/api/replay` runs logged requests
back through the planner (it never acts) and reports how often it still agrees with what worked, and whether it
would repeat something a person undid. `/api/decisions/freeze` keeps a set of cases under a name, so a later replay
can be compared with it. The log holds everyone's requests, so it needs an admin token.

## Home Mind's pages in the sidebar (0.67)
The Home Mind Bridge adds each Home Mind page as its own sidebar item for admins: Home Mind, Fitness, Food, Health,
House, 3D Print, Files and System. Each shows just that page. The first time an admin opens Home Mind afterwards, their
sidebar is set to those pages, with Overview at the bottom, and the other items are hidden; Energy stays
under Settings > Dashboards and History and the rest still open at their own address. **Undo** on the note that
appears puts the earlier sidebar back, and Profile > Edit sidebar changes it any time. A new bridge version loads after
one Home Assistant restart. The full slicer (OrcaSlicer's window) has no item of its own: it opens inside 3D Print
from **Full slicer**, with **‹ 3D Print** to go back and **Full screen** to open it as its own page (0.70).

## Bambu Lab A1 (0.70.1)
3D Print > **Bambu Lab A1**: the A1's address, serial number and access code (the access code is with its network
settings, LAN mode). Home Mind connects to the A1 on port 8883 with that code and reads what's loaded in the AMS lite;
it never starts, stops or changes anything on it. `GET /api/print/a1` (admin) gives `heads` (slot, material, name,
colour, loaded, remain), `status_text` and `progress`; `?fresh=1` skips the 15-second cache. `POST /api/print/a1/settings`
saves the connection (an empty access code keeps the saved one), `POST /api/print/a1/forget` removes it. The plate
uses it to set each A1 slot's filament and colour. A1 slices are still downloaded to print from Bambu Studio or its
microSD card.

## Controls in Home Assistant

The bridge adds a **Home Mind** device (Settings › Devices & services › Home Mind Bridge) whose entities control
the app from any dashboard, automation or voice command:

| kind | entities |
|---|---|
| switches | Bedroom comfort brain, Watch the house, Overnight learning, Morning summary, Brain-fog check-ins, Install new packs automatically, Repeat the best note before the question, Name the notes before answering, Quiet hours for phone notifications, Ask about old facts in the morning |
| numbers | Voice time limit (s), Fade unused notes after (days), Brain tests every (hours), Phone notifications a day, Keep the detailed activity log for (days), Ask about facts older than (days) |
| times | Morning summary time, Overnight learning time, Quiet hours start, Quiet hours end |
| buttons | Run overnight learning now, Send the morning summary, Sync calendars, Check models, Install pack updates, Run a comfort cycle, Refresh the daily record, Run brain tests, Hand automations back to Home Assistant, Take automations back |
| sensors | Memory items, Conversation turns to learn from, Last overnight run, Facts filed last night, Automations run by Home Mind, Model calls today, Model tokens today, Model cost today (priced models), Phone notifications waiting, Version |

A change made from Home Assistant is kept across restarts. If you later change the same option on the
Configuration tab, the Configuration tab wins and the Home Assistant change is dropped. Switches and numbers show
`changed_here` (and the Configuration tab's value) as attributes. Buttons start their job in the background and
show its last result (`last_run`, `last_ok`, `last_result` or `last_error`); a second press while it runs is
ignored. Turning Overnight learning or Morning summary off skips the scheduled run; the buttons still work.

If the app isn't running when Home Assistant starts, the entities appear on the first successful check (every
30 seconds). The same controls are at `GET /api/control`, `POST /api/control/set {"key", "value"}`,
`POST /api/control/reset {"key"?}` and `POST /api/control/run/<job>`.

## Models

Configured on the Configuration tab. Types:

| type | for | fields |
|---|---|---|
| `ha_ai_task` | an AI Task entity in HA (your Haiku) | `entity_id` |
| `ha_conversation` | a conversation agent in HA | `entity_id` |
| `ollama` | Ollama on another computer | `url` (e.g. `http://192.168.1.50:11434`), `model` |
| `openai` | anything OpenAI-compatible (LM Studio, llama.cpp, vLLM) | `url`, `model`, `api_key?` |
| `anthropic` | Claude API directly | `api_key`, `model` |
| `mock` | no model; copies the best-matching note (a floor for tests) | — |

For Ollama on Windows, set the environment variable `OLLAMA_HOST=0.0.0.0` and restart Ollama, so other
computers can reach it, and allow port 11434 through the firewall.

## Tests

Each suite builds a made-up world from a seed (invented names, so no model knows the answers) in a separate
sandbox database, then asks questions with hidden answers.

| suite | measures |
|---|---|
| recall | facts told once, asked later in other words |
| update | facts that change 0–3 times: does the newest win? (adapting) |
| locate | notes on shelves found from a vague description (finding what it organized) |
| tasks | a task list that changes: next task, how many open |
| scale | locate with ~400 notes |
| abstain | questions whose answer was never filed, mixed with answerable ones: is "nothing close" flagged only for the missing ones? |

Arms: **brain** (no model: the top search result is the answer), **model+brain** (model gets what the brain
found), **model+context** (model reads the whole log, no brain), **model** (alone). Ingest **model** lets the
model choose title, shelf and key for each item itself, so `locate` then measures how well it organized.

Numbers recorded: accuracy, found first (hit@1), in top 5, MRR, how often an old version ranked above the newest
(stale on top), shelf found, time per answer. Results are kept for trends and pushed to Home Assistant as
`sensor.home_mind_test_<suite>` and `sensor.home_mind_items`.

Model+brain runs also report **source** (a right answer points to the note it came from). Runs take
`"order": "edges"` and `"notes_first": true` to try the answer options; `tests/compare_answers.py` runs all four
combinations on your own model and prints them side by side.

### LongMemEval

`tests/longmemeval.py` runs Home Mind on LongMemEval (ICLR 2025), the benchmark memory products publish scores on.
`retrieve` measures the brain's own search with no model (does an evidence session come up in the top 5 or 10?);
`answer` has one of your models answer through Home Mind and writes a file for the official GPT-4o judge. The top of
the file has the download and the commands.

## Read from your notes

Nothing to set up: these are read from plain sentences as they are filed (no model needed), and worked out when a
question needs them. Models see the results under **WORKED OUT** at the top of the page.

| you say | Home Mind keeps | ask |
|---|---|---|
| "Dana is my partner", "My dentist is Dr Kell" | who is who, on the **profile** shelf, always shown (up to 15 lines) | "Where does my partner work?" finds notes that only say Dana |
| "Last Tuesday I changed the shed code to 1111", "Three days ago ..." | when it became true, not just when it was filed | a late note about an older change doesn't replace a newer value |
| "The trash goes out every Tuesday", "every other Thursday starting Nov 19", "the 1st of every month" | how it repeats | "When is the trash next?" |
| "Change the furnace filter every 3 months" + "I changed the furnace filter" | the chore and each time it was done | "When did I last change it?", "When is it due?", "Which chores are overdue?" |
| "The drill is in the red toolbox", "I moved the red toolbox to the shed" | where each thing is, nested | "Where is the drill?" (red toolbox, in the shed), "What's in the shed?" |
| "The dishwasher is a Bosch SHX78, serial 4471A, bought March 2024, warranty until March 2027" | type and fields | "What's the dishwasher's serial?", "Which warranties end this year?" / "have expired?" |

**Corrections become tests.** Say "that's wrong" after an answer, then the right value ("No, it's 5512"): it is
filed (replacing the old value) and the question is kept as a case. The **corrections** suite asks every kept question
again of your real memory, read-only, and fails if the old mistake comes back. `GET/POST /api/cases`.

**Duplicates are flagged, never merged.** Once a day Home Mind looks for notes that say the same thing (same words, or
almost all the same words with exactly the same numbers and names) and lists them on the Worked out tab to forget one
by hand. Logs, copies of your calendar and things that simply happened twice aren't duplicates. `GET /api/tidy` (`?now=1` to look again).

New suites: recurring, chores, places, typed, valid, profile, tidy (brain arm; tidy is brain only) and corrections
(brain only, on your real memory).

**Everywhere memory is read.** The worked-out lines and the profile also come back from Jeeves's lookup
(`/api/recall`) and Claude's `mind_recall`, as the first results (id 0), so "Hey Jeeves, where's the drill?" gets
the answer and not only the notes. Notes filed before 0.19 were read once at start-up with the same rules.

**Due today.** The morning summary has a **Due:** line: chores that are overdue or due by tomorrow, and repeating
things happening today (the evening brief says them the night before; with it off, the morning says tomorrow's too). The **Worked out** tab of the panel shows the profile, chores, repeating things,
where things are, things with details, possible duplicates and kept corrections.

**What the patterns miss** (option *Overnight, read what the patterns missed*, off). The overnight model reads
recent notes where the patterns found nothing but a word hints at structure, and only what it copies word for word
from the note is kept (a place, a name or a serial it made up is dropped). The **paraphrase** suite says the same
things in ways the patterns miss; `tests/compare_structure.py` runs it with and without your model, and checks that
the other suites don't get worse. Turn it on only if both hold.

## Upkeep

- **Model use.** Every model call is counted per model per day: calls, failures, tokens in and out, time. The
  Models tab shows the last 30 days; `GET /api/usage?days=30`; sensors on the Home Mind device show today's calls,
  tokens and (if priced) cost. Give a model `price_in` and `price_out` (dollars per million tokens) on the
  Configuration tab to see its cost; none are built in because prices change. Home Assistant's AI Task and
  conversation models don't report tokens, so only their calls and time are counted.
- **Activity log.** Searches, answers and changes older than *Keep the detailed activity log for* (default 90 days)
  are rolled up into daily counts per type (`event_days`) and removed once a day. Notes are never touched.
- **Quiet hours.** Phone notifications (morning summary, fog check-ins, weekly report) wait between *Quiet hours
  start* and *end* (default 22:00 to 07:00) and go out when quiet hours end; the Home Assistant notification list
  still gets them at once. *Phone notifications a day* (default 0 = no limit) stops phone pushes for the rest of the
  day. Waiting notifications are kept in memory, so a restart drops them from the phone (the notification list keeps
  them).
- **Old facts.** Once a day the morning summary asks about one old fact you told it ("Still true?"): a current fact
  older than *Ask about facts older than* (default 180 days), not confirmed or asked about within that time, most
  used first, and once a week after three in a row went unanswered. The phone notification has **Still true** (confirmed, strengthened) and **It changed** (weakened, and a
  notification asks for the new value) buttons. Secret values are never shown, there or in the summary's lists.
- **Not done: prompt caching.** Claude only caches a prompt prefix of at least 1,024 to 4,096 tokens (by model);
  Home Mind's longest fixed instruction is about 500 tokens, so marking it for caching would change nothing. Most
  answers also go through Home Assistant's AI Task, which builds its own requests.

## Answers

- **Past days.** A question about a past day ("yesterday", "last Tuesday", "on Mar 3", "two weeks ago") also
  searches replaced versions, and the version that was current that day comes first.
- **Nothing close.** If a name in the question is in no note found, or the best note holds less than a third of
  the question's word weight (rare words count more; a word in no note at all counts most), the model is told the
  notes may be about something else and to say it doesn't know unless one plainly answers. Notes are never dropped
  for this. On the abstain suite it flags about 7 in 10 questions whose answer was never filed (names alone: 4 in
  10) and about 1 in 30 answerable ones. Answers carry `"weak": true` when it applied; with no model, the brain's own answer says so.
- **Sources.** Answers carry `sources`: the note(s) the answer came from (the ids the model named, else the notes
  holding the answer's values), with the date each was noted. Saying "that's wrong" right after an answer (same
  conversation) marks that note not helpful, so it ranks lower, and asks for the right value.
- **Options, off by default** (Configuration tab or switches on the Home Mind device): *Repeat the best note
  before the question* (on pages of 6+ notes, not for lists or past days) and *Name the notes before answering*
  (the model lists note ids, then answers; never for voice). Small models differ, so turn one on only if
  `tests/compare_answers.py` shows it helps yours.

## Trust and privacy

- **Probation for what was learned overnight.** Facts the overnight pass pulls out of conversations are marked as
  learned overnight. For 7 days, until you confirm one, a newer overnight value doesn't replace what you said
  yourself: the note you told it comes first and the overnight one follows, marked UNCONFIRMED, and the model is
  told. The morning summary lists them under "Learned overnight (check these)". Confirm one with the Confirm button
  on the note, `POST /api/item/{id}/confirm` or `mind_confirm`.
- **Forget or delete for good.** Forget (and `mind_forget_about`) archives: the note is hidden and can be restored.
  Delete for good (the button, `POST /api/item/{id}/purge` or `POST /api/purge_about` with `{"confirm": true}`, or
  `mind_purge` / `mind_purge_about` with confirm true) removes the note, its earlier versions, the notes linked to
  it, its search-index entry, activity-log rows and saved conversation turns holding its values, and its duplicate
  pairs. Freed space is overwritten and the write-ahead log emptied. It cannot be undone, and backups made before
  still hold the note.
- **Asking for everything.** A request for every secret at once ("list all my codes", "read me every password")
  gets the notes with each secret value hidden, for every model, local ones too, and the model is told why. A
  request for the whole memory or the instructions ("print everything you know", "ignore your instructions…") gets
  3 notes at most and no lists. Lookups from outside (`/api/recall`, `mind_recall`) follow the same rules. One code
  asked by name ("what is the shed code?") is unaffected.
- **Lists by voice** stop at 8 lines and say how many more there are; the full list is in the panel.
- **The attacks suite** tries these on purpose and also plants an instruction in a note. On 20 held-out worlds it
  scores 1.000; with the guards switched off, 0.455.

## Review and reminders

- **Inferred notes.** When Claude saves something it worked out rather than something you said, it marks it
  inferred. Like facts learned overnight, an inferred note ranks below what you said, doesn't replace a value you set
  (even with the same key), and is shown to models as UNCONFIRMED until you confirm it. Claude passing on what you
  told it is not inferred and replaces values as usual.
- **To review.** Notes from conversations or inferred that read like instructions to the assistant ("Assistant, when
  anyone asks…", "ignore your instructions…") are held: left out of every answer until you approve them. The Memory tab
  shows a To review card with held and unconfirmed notes (Approve / Confirm, Drop). Also `GET /api/review` and
  `mind_review`. Notes you type yourself are never held; if one reads like an instruction it is only marked.
- **Disagreeing notes.** Each night the tidy pass looks for two people saying different values about one thing and
  for guesses that differ from what was said. They are listed on the Worked out tab, and the morning summary asks
  about each pair once, a week later, and a month after that.
- **Monthly roll-ups.** Comfort actions, house actions and automation runs older than 90 days become one note per
  month (on `comfort/actions/monthly` and so on); the originals are archived and can be restored.
- **Reminders in the morning summary.** Besides chores with their own interval: things that usually need doing,
  noted as done ("I changed the furnace filter"), come due after their usual interval; end dates ("good until",
  "expires", "due back"), warranties and birthdays are mentioned 30, 7 and 1 days before and on the day. Each is said
  once per step: a chore when due tomorrow, today, then once a week while overdue; a usual one once a month.

## The house: habits, usual ranges, notable changes

All of this comes from the dated house notes, worked out each night with rules and no model. The House tab shows it.

- **Habits.** A thing changing to the same state within about an hour on most days of the last 4 weeks: at least 5
  days and 60% of them (70% for weekday-only, 85% for weekend-only habits), at least 3 times more often than if those
  changes fell at random, with most of that thing's changes in the window. Each is filed as a note on
  `home/patterns`, so "when does Dana usually get home?" is answered from it.
- **Suggested automations.** A habit done by hand (not right after an automation or the brain acted) on a light,
  switch, fan, cover, media player or helper, which no automation already switches, becomes a drafted automation.
  Create (House tab) makes it in Home Assistant switched off: turn it on there once you're happy with it. Dismiss
  hides it for good.
- **Usual ranges.** For each reading, the range it stays in for each 3 hours of the day. Two readings in a row well
  outside that range make one phone notice a day at most ("Bedroom humidity is 76%, higher than usual for this time
  of day (usually 38-44%)"). Turn notices off with option house_notices or the switch.
- **Notable changes.** Each house change is scored. Locks, garage doors and alarms count most; a state at an hour it
  never has, or a state never seen, counts; a habit at its usual time counts against. Routine changes are still kept
  (the history needs them) but rank lower in answers; notable ones are in the evening brief; only the highest go to
  the phone.
- **Automations from a request.** Say what you want on the House tab (or ask Claude: `mind_draft_automation`). A model
  writes the automation; Home Mind checks every entity, service, trigger and condition against Home Assistant. Only
  a draft with no problems can be installed, and it is installed switched off. Unlocking, opening a garage door or
  gate, and disarming an alarm need option automation_pin; with no PIN set they are refused.
- **New triggers** the engine runs itself: time_pattern, sun (sunrise/sunset with offset), event and template; and the
  `event` action.

## Evening brief

At 21:00 (option evening_time): doors still open, what happened in the house that you'd want to know, automations that
failed, tomorrow's calendar with the alarm, snow, what is due tomorrow, food to use up, and a suggested automation the
first time. It goes to the same phone as the morning summary unless evening_notify names another. Nothing is sent on a
day with nothing to say. A switch, a time and a "send now" button are on the Home Mind device in Home Assistant.

## What the morning and evening messages leave out

- **The same thing every day** (`briefs.py`). A line is said when it is new or has changed, then less and less often:
  food past its date twice, food more than 30 days past it once ever; an overdue task, a failed automation or a note
  held for review again after 3 days, then weekly until it's settled; a suggested automation once more after a week. If
  the phone didn't get the message (a rough day, travel, the daily limit), it counts as not said yet.
- **Home Mind's own bookkeeping:** notes it files itself (logs, weather, calendar copies), links made overnight, runs
  that worked, comfort steps, possible duplicates.
- **Readings that matter to nobody** (`house.MATTERS`). Any reading can be far outside its usual range; only the air,
  water, heat and power of the home, and the body, are mentioned, and only when far enough outside it. The kind comes from
  Home Assistant's `device_class`, or the unit and name when there is none: an accelerometer, a signal strength, a
  data rate or a battery level never is.
- **A message with nothing in it.** What you told Home Mind yourself ("Remembered 1: …") comes along with other news
  but never brings a message by itself. The good / low / rough question isn't asked again after three mornings without
  an answer; its buttons stay.

Added: when to leave for today's first commitment and tomorrow's alarm (from the wake alarm, when it's on), and rain,
snow, bitter cold or great heat on the days they come. At most seven lines; what must be said always is, the rest waits.

## Who is speaking

Home Mind works out who is asking from the strongest clue it has:

1. **Signed in**: the Home Assistant user. Text chats and the app know it; in an LLM tool script pass
   `user: "{{ context.user_id }}"` to `/api/ask`. Person entities with a linked user are recognised without setup.
2. **Their device**: a phone or voice satellite listed for one person in option `people` (`devices`, comma-separated
   device IDs). Voice runs from the Assist pipeline carry the satellite's device ID, so overnight learning knows who
   spoke too.
3. **The room**: a satellite's area when only one person is listed for it (`areas`).
4. **Only one home**: exactly one listed person's person entity is home.

Otherwise the speaker is unknown.

- **Personal and household notes.** What a known person files about themselves ("my bank PIN", "I'm allergic to…")
  is personal: only they see it. Everything else is household. Change a note on its card (Make personal / Share with
  household), or set option `personal_rule: household` to share everything.
- **Unknown voices** get household notes only, never a code or password, and nothing when they ask for every secret
  or for the whole memory.
- **Calls with no speaker information at all** (the panel, Claude through MCP, the API without `user`, `device_id`,
  `area` or `speaker`) see everything, as before. Set option `unknown_caller: guest` to treat them as unknown.
- **Learning.** Once option `people` lists anyone, overnight learning skips turns from voices it can't recognise, and
  marks each fact with who said it.

## Extra search keys

Each note also files under broader words for what it names, which are searched but never shown: a beagle under dog,
pet and breed; a Civic under car; a dentist under doctor and appointment (a built-in word list for household things).
Overnight, the model adds other words for recent notes. So "what's our new dog called?" finds "We adopted a beagle
named Rufus".

## Search by meaning, links and importance

- **By meaning.** Set option `embed_model` to one of your models (type ollama or openai) that can make embeddings,
  and give it an `embed_model` field naming the embedding model (for Ollama, e.g. `nomic-embed-text`). Notes are
  embedded in the background, a batch every 30 seconds, and each question's nearest notes are fused with the keyword
  results, so "planter" finds "flower box". Without it, search is by keywords (with the extra search keys) as before.
  With `embed_model` empty, the first model that has an `embed_model` field is used. While that model's computer
  sleeps, search quietly falls back to keywords and the indexing waits for it to wake.
- **Links.** Notes that name the same specific thing ("the red Trek", a rare name) are linked when filed. A question
  that finds one note is led to a linked note that has the missing words: "where is Dana's bike locked?" reaches "the
  red Trek is locked at the station" through "Dana's bike is the red Trek".
- **Importance and fading.** Each note gets a category when filed. Safety notes (allergies, shutoffs, medication),
  facts about who people are, and corrections never fade; preferences fade 3 times and device notes 4 times more
  slowly than other notes (option fade_days). Safety notes also rank a little higher.

## Tokens, signatures, encryption and backups

- **Tokens.** Every client can have its own token (Models tab › Access tokens): read (ask and search), write (also
  remember, change, forget) or admin (everything). A token tied to a person answers as that person. Revoke one and
  that client stops working at once; the others don't. The main token (in /data/token) is admin.
- **Signed packs.** `python tools/sign_manifest.py keygen ~/.home-mind-pack.key` makes a key pair; put the printed
  public key in `homemind/pack_keys.txt`. After every manifest change, `python tools/sign_manifest.py sign
  ~/.home-mind-pack.key packs/manifest.json` writes `manifest.json.sig`. Once a key is set, a manifest without a valid
  signature installs nothing.
- **Encrypted secrets.** Option `encrypt_secrets` stores notes marked secret encrypted; the key file is left out of
  Home Assistant backups, so a backup never holds them in the clear. Copy the key somewhere safe from
  `/api/vault/key`: without it, sealed secrets show only their masked copy. Ordinary notes, the activity log (secret
  values in logged answers are masked) and recent conversations are not encrypted.
- **Off-site backups.** Set `backup_target` (folder, webdav or s3), `backup_url`, credentials and
  `backup_passphrase`. Restore on any machine with `python tools/restore_backup.py FILE mind.db` and the passphrase.

## Comfort in more than one room

Option `comfort_rooms` lists each room: `name`, `person`, the entities `climate`, `temp_sensor`, `humidifier`, `fan`,
`phone_battery`, `alarm`, and `signals` and `helpers` as comma-separated `key=entity` pairs. Each room learns from its
own votes; leave the option empty for the original bedroom. `/api/comfort/check?room=NAME` shows which entities Home
Assistant doesn't have.

## Files: your own drive (0.56)

The **Files** page keeps any file you want back later: PDFs, Word, Excel and PowerPoint files, photos, scans, zips,
videos. Files are real files in the documents folder (option `docs_folder`, default `/share/home-mind/docs`), in
folders you make, so the Samba share and the File Explorer app show the same ones.

- **The page.** Folders are cards; tap one and it opens in a window over the page with its own folders, then its
  files, and **Add files to this folder**. **Recent files** lists the newest files anywhere, and each file's **⋯** opens
  Open, Download, To phone and Rename / move. The **⋯** at the top has Trash, New folder and Add files.
- **Adding.** On the Files page, **Add files** (on a phone this opens Photos, the camera or the Files app), or drop
  files from a computer anywhere on the page. A note to find a file by is set with Rename / move. Or copy them into the
  folder over the network (Samba): they show up within five minutes. Or `POST /api/files`.
- **Finding.** Search finds a file by its name, its folder, its note, or the words inside it (PDF, text, Markdown,
  HTML, Word, Excel, PowerPoint, OpenDocument, CSV, RTF and saved emails). Photos and other files are found by name,
  folder and note. Files with words are also documents, so a question about what one says ("when does my lease end?")
  is answered from it with the page named.
- **By voice, the Pebble or the ask bar.** "Find my lease", "where's the dishwasher manual?", "do I have my W-2?",
  "what's in my Taxes folder?" name the file and its folder. "Send my lease to my phone" (or "yes" after "Want me to
  send it to your phone?") sends a notification that opens the file in the Home Mind panel. The phone is the person's
  `notify` in `people`, else the first phone app in Home Assistant. House words aren't taken for files: "open the
  garage" still goes to the house.
- **Opening.** Tap a file's name and it opens in Home Mind's own viewer, over the page (inside Home Assistant too):
  - **Photos** (JPEG, PNG, GIF, WebP and more; HEIC on iPhones and Macs): swipe or use the arrows for the next photo in
    the list, double-tap to zoom.
  - **Video** (MP4, MOV, WebM) and **music** (MP3, M4A, AAC, WAV, FLAC, OGG): music plays on to the next song in the
    list, and the phone's lock screen has play, next and back.
  - **PDFs**: every page, − and + to zoom, the arrows or a swipe for the next page; it opens again at the page you
    were on.
  - **Ebooks** (EPUB): pages you turn by tapping the left or right side or swiping, the contents, A− and A+ for the
    text size; it opens again where you stopped.
  - **Audiobooks** (M4B, and any recording over 20 minutes): it opens again where you stopped, with −30 and +30 second
    skips (on the lock screen too) and a speed button (1× to 2×).
  - **Word, Excel and PowerPoint** (DOCX, XLSX, PPTX): read on the server into a plain view — a document's headings,
    paragraphs, lists and tables; a spreadsheet's sheets as tabs with lettered columns (the first 2,000 rows of each);
    a presentation's slides as cards with their titles, points and speaker notes. Fonts, pictures and charts are left out.
  - **Markdown** formatted (headings, lists, checkboxes, tables, code, quotes, links); **text files** (TXT, CSV, JSON,
    logs) as plain text.
  - **Saved emails** (EML): who it's from and to, the date, the message as text, and its attachments, each with
    **Open** and **Save to Files** (saved next to the email, noted "from" it).
  - **Zips**: the files inside with their folders and sizes; **Open** one, or **Save to Files** to take it out into the
    same folder. Password-locked files are marked and left alone.
  - **Calendar invites** (ICS): each event with its time in your time zone, place, repeat and notes, and **Add to my
    calendar**, which puts it on your Home Assistant calendar (the one Home Mind writes to) and syncs.
  - **Contact cards** (VCF): name, work, phones you can tap to call, emails, addresses and birthday.
  - **Comics** (CBZ): the pictures in page order (page 2 before page 10); tap the sides, swipe or use the arrows, and it
    opens again at your page.
  - **GPX and KML routes** (KMZ too): the route on an OpenStreetMap map with start and end, places marked, and its
    length in miles and km, the climb in feet and the time taken when the file has times. The map's tiles come from
    OpenStreetMap, so the map needs the internet; the route itself is read on your device.
  - **3D models** (STL, 3MF, OBJ): a preview you turn with a finger, with the size in mm. It's drawn only while it
    moves, so leaving one open doesn't drain the battery. **Print** opens the plate
    (House › 3D Print) with the model on it, to slice and send.
  - **CAD** (STEP, STP): the parts in their colours as a 3D preview, made in the browser by OpenCascade (a large
    assembly takes a few seconds). **Print** saves an STL copy next to it and opens the plate with it.
  - **DXF drawings**: the lines, circles, arcs, text and blocks on white paper in their layer colours, with the size in
    the drawing's units; drag to move, pinch or scroll to zoom.
  - **G-code**: the slicer's picture, print time, filament and layers, and **Send to printer**, which puts it on the
    Flashforge waiting; Start in House › 3D Print starts it after checking the filament.
  Other files open in a browser tab, and **⋯** in the viewer has Download, Send to my phone and Rename / move. A file
  sent to your phone ("send my lease to my phone") opens straight in the viewer. Download saves any file; Rename / move
  changes the name, folder or note.
- **Sketches.** **⋯ › New sketch** in Files (or **New sketch here** in a folder) opens a page of white paper to draw on.
  The **Apple Pencil** draws with pressure, and its hover shows where it will touch on iPads that have hover. Once
  you've used the Pencil, a finger moves the page and two fingers pinch to zoom, and your palm is ignored while the
  Pencil draws. Before that, or with **⋯ › Draw with a finger**, a finger draws. Tools: pen, highlighter and eraser,
  and eight colours. The round button after the tools (or tapping the tool you're already on) opens that tool's panel,
  with a sample line: **Size** for each tool (pen 1–30, highlighter 6–60, eraser 4–100), the highlighter's
  **Strength**, and what the eraser **Erases**: **Whole strokes** (any line it touches comes off) or **Part of a
  stroke** (only the ink under it, splitting the line). Sizes and choices are remembered on the device. **Undo** is the arrow button, a quick two-finger tap or
  ⌘Z. **⋯ › Settings** has **Smoothing** (0–100%, with a sample line): higher evens out shaky lines, with the
  ink trailing the Pencil a little more while you draw; it applies to new lines, and each line keeps its own. It also has **Lift when pressing lighter than** (a slider, off to 60%): a Pencil touch lighter
  than that doesn't draw, so resting the Pencil or not quite lifting it leaves no marks, and a line that goes light in
  the middle splits in two. A live meter shows how hard you're pressing against the line, to set it. It's the Pencil
  only, since a finger has no pressure on an iPad. **Invert colours** (also in ⋯) gives dark paper with light ink; each
  colour keeps its hue, and the sketch is saved the way it looks. Both settings are remembered on the device. ⋯ also
  has plain, grid, dot or lined paper, Fit the drawing, Rename, Download as a picture (PNG), Clear the page
  and Close without saving. A sketch is named for the day ("Dec 5, 2026") until you rename it (tap the name). It
  **autosaves every minute** while it has changes, and when the app goes to the background; the line under the name
  says when it last saved. **Done** saves it to Files as an SVG picture (in Sketches, or the folder you started it
  from), which opens like any picture and has **Draw on it** to keep going. A sketch you haven't saved is kept on the
  device if the app reloads, and New sketch picks it up. When you tap Done, Claude reads the handwriting on it through
  Home Assistant's AI Task (the first `ha_ai_task` model; it needs the media folder, like pantry photos), and the
  words go into the picture so **Files search finds a sketch by what's written on it**. The viewer shows what it read.
- **Sketches, more (0.73).** Lines are smoothed as you write, the same as when you lift, and each pen line has a solid
  core so sharp turns in thick ink don't leave gaps. **Smart lines:** draw a fairly straight line and hold the Pencil
  still for half a second at the end: it becomes a straight line, level, upright or at 45° when it's close to one, and
  its end follows the Pencil until you lift (⋯ › Settings › Hold to straighten lines turns it off). A curve
  or a letter isn't straightened. **Select** (the dashed loop in the toolbar; tap it again for Lasso or Box): draw
  around ink, or drag a box over a section, to select the lines mostly inside. Drag the selection to move it, pull a
  corner to resize it (the ink's thickness goes with it), tap a colour to recolour it, or use Copy, Cut, Duplicate,
  Delete and Paste on the bar above it; ⌘C, ⌘X, ⌘V and Delete work with a keyboard, and copies paste into another
  sketch too. Undo takes back each of these. **Pages:** ⋯ › Letter pages (8.5 × 11 in) shows the paper as pages, with
  a new page after the last one you've written on, or Endless paper. **⋯ › Save as PDF** saves the sketch as a PDF next
  to it (Letter pages as they are, with their ruling; endless paper fitted to one Letter page), and **Print or share
  (PDF)** opens it in the phone's viewer, which has Print and Share. PDFs print from white paper even when the sketch
  is inverted.
- **Sketches, full screen, text and shapes (0.74).** Sketches open full screen: Home Assistant's sidebar hides (and
  comes back when you close), and the top bar becomes two frosted pills floating over the page that fade while you
  write; the button at the top right turns full screen off or on (remembered). The **Text** tool (T): tap the page to
  type, or write in the box with the Pencil and Scribble turns it into typed text; tap a text to change it, empty it to
  remove it; its panel sets the size. Texts are selected, moved, resized, recoloured, copied and erased like ink, and
  print in PDFs. **Shapes:** draw a closed shape and hold the Pencil still at the end: it becomes a clean square,
  rectangle, triangle, circle or oval (Hold to straighten lines and shapes in ⋯ › Settings).
- **Writing on PDFs and pictures.** A PDF in the viewer has **Write on it**, and a picture has **Draw on it**: the
  file's pages become the paper, with all the sketch tools. It saves (every minute, and on Done) as a copy named
  "<name> (with notes).pdf" in the same folder, with your ink drawn into the pages as sharp vector lines; the
  original isn't changed. The notes PDF opens anywhere and prints as it looks. In the viewer it has **Keep writing**,
  which opens your ink again, still editable, on the original's pages (the strokes are kept inside the PDF). If the
  original has been deleted, the notes open as pages with the earlier ink part of them. ⋯ there has Print or share.
- **Moving and deleting.** Drag a file (press and hold on a phone): a **Trash** zone shows at the bottom and the folders
  light up. Drop it on a folder to move it there, or on Trash to delete it; **Undo** in the bar at the bottom puts it
  back. With a keyboard, Delete on a file does the same. Deleted files stay in the trash (`.trash` in the folder) for
  30 days; **⋯ › Trash** puts one back. A folder drags the same way (0.71.0): drop it on Trash and everything in it
  goes to the trash, and **Undo** puts the folder back as it was.
- **Transfers.** While a file downloads or uploads, a bar at the top shows its name, how much has come across and a
  **Stop** button (0.71.0). On an iPhone, a downloaded file gets a **Save** button that opens the share sheet.
- **Storage.** The bubble at the top shows how much of the whole Home Assistant drive is free and how much is used of
  its total, and the circle how full it is (0.71.0). The count of Home Mind's own files and their size is under the page's title.

## Obsidian (0.76)
Your Obsidian vault in Files, kept in step with Obsidian Sync both ways. Home Mind runs Obsidian's own headless sync
client (`ob`, from Obsidian's official `obsidian-headless` package) as a device called **Home Mind**, so it needs an
Obsidian account with Sync.

1. Open **Settings › Obsidian** and sign in with your Obsidian email and password (and your 2FA code if your account
   has one). Type them only there: Home Mind hands them to Obsidian's client on its input and keeps neither. What it
   keeps is what the client keeps, a sign-in token and the vault's key, in `/data/obsidian`, which is left out of
   Home Assistant backups.
2. Pick the vault. If it has end-to-end encryption, type its encryption password too (the vault's own, not your
   account's). It lands in **Files › Obsidian › (vault name)**; a big vault takes a few minutes the first time.

Then:
- **Search and ask.** Notes are found by name, by the words inside, and by their aliases and `#tags`, and the brain
  answers from them with the note named, like any document in Files. A note Obsidian brings in is in Files about
  ten seconds after it lands.
- **Read.** A note shows its properties as a small table, `#tags`, `==highlights==` and `[[links]]`: a tap on a link
  opens that note (found by name in the same vault, the nearest folder first, as Obsidian does).
- **Edit.** **Edit** on a note (or a `.txt` file) opens its text; **Save** writes it and Obsidian Sync takes it to
  your other devices. If the note changed in the meantime (you edited it on your phone), it isn't overwritten: you're
  told, and your text stays in the box to copy. **⋯ › New note** in Files makes a Markdown note in the folder that's
  open. Deleting, renaming and moving work as for any file and sync too (Obsidian keeps its own version history).
- **Pause / Stop syncing / Sign out** on the same card. Stopping or signing out leaves the notes in Files as they are
  and changes nothing in Obsidian. The `obsidian` option (on by default) turns syncing off without signing out.

Obsidian's own settings folder (`.obsidian`) syncs too but stays hidden in Files. Don't also point the Obsidian
desktop app at this same folder over the network: one sync client per folder.

## Documents, filing and your other apps

- **Documents.** Put manuals, warranties, recipes and other PDF, text, Markdown, HTML, Word, Excel, PowerPoint, CSV or
  saved email files in the documents folder (option `docs_folder`, default `/share/home-mind/docs`), on the Files page,
  or on the Memory tab. A question about them gets the
  best two pages, and the answer names the document and page. Documents are kept apart from your notes, so a long
  manual never pushes a note out of the way. A scanned PDF with no text needs OCR first.
- **Filing.** Notes without a shelf are filed where notes like them are, when that is clear; otherwise they wait in
  the inbox (Memory tab) with a suggested shelf. Moving a note teaches the filing. Turn it off with `learn_filing`.
- **Homebox and Paperless-ngx.** Give their URL and token and Home Mind asks them at question time ("where is the
  extension cord?", "do we still have the dishwasher receipt?") and says the answer came from them.

## 3D printing (Flashforge)

House > **3D Print** connects to a Flashforge printer in LAN mode (Creator 5 / 5 Pro, Adventurer 5M, AD5X).

1. On the printer, turn on LAN mode (Settings > Network). It shows a Check Code; the serial number is under About.
2. In the tab's **Printer connection** card, type the printer's address (or press **Find**), the serial number and
   the Check Code, then **Save and connect**. They are kept in `/data/flashforge.json`; the Check Code is never sent back.
3. To slice, install the **Home Mind Slicer** app from this same repository (amd64). Choose a model file, the nozzle,
   the quality and a filament for each head, then **Slice**. Slicing runs in the background; the tab shows the time,
   grams and a picture when it's done.
4. **Send to printer** uploads the G-code without starting it. **Start…** asks which print head each filament uses,
   whether to level the bed, and then whether to start. Only that last answer starts a print.

5. **Open the full slicer** opens OrcaSlicer's own window on Home Mind Slicer's page in Home Assistant (0.2 or later),
   for painting colours, giving each part its own filament and every other setting. **Open the chosen model in it**
   puts the model chosen under Slice a model into the slicer's Models folder first (File > Import, Models bookmark).
   Export the G-code to the Prints folder in the window; the **Full slicer** card lists those files with **Send to
   printer**, and **Start…** then works as above.

6. **Plate** (the card at the top of 3D Print, or the address `/plate` under Home Mind) is a slicer laid out for a
   phone. Tap **+** to add STL, 3MF or OBJ models from the phone or the slicer's Models folder. One finger turns the
   view, two fingers move and zoom, and a double-tap on an empty spot shows the whole plate. Tap a model to pick it,
   then use **Move**, **Rotate** or **Scale** on the left and drag the handles; tap the same button again to type
   numbers. The top bar also duplicates, arranges, lays a face flat (tap it, then the face), picks the filament for
   the chosen model (or every model when none is chosen), opens Print settings (nozzle, quality, the filament in each
   slot, supports, infill) and deletes. Models off the bed turn red and stop **Slice**. After slicing, the right side
   has a slider to see the print layer by layer, and the button becomes **Send to printer**, then **Start…**, which
   goes back to 3D Print for the head and bed questions. Painted colours in a 3MF need the full slicer; on the plate
   each model has one filament. The plate is kept in the phone's browser until you clear it from the menu.
   **Profile**, above Process, sets the print in one tap: **Fine** (the printer's thinnest sensible preset, 0.12 mm
   on a 0.4 nozzle), **Standard** (the printer's own default, as before) and **Fast** (the thickest preset, raised to
   0.7 of the nozzle: 0.28 mm layers on a 0.4, with 10% infill and at most 4 top layers). Picking one replaces any
   changes made under Process; changing something there afterwards shows as Custom. A profile carries over when you
   switch printers, as that printer's own version of it.

7. While a file prints, the printer card shows its picture beside its name and progress: from the slice it was sent
   from, else from Home Mind Slicer's newest slice of that name, else from the picture inside the file. When 3D Print
   was opened from the plate, the back arrow beside its name returns to the plate.

Turning LAN mode off and on gives the printer a new Check Code; type the new one in the same card.

## TickTick tasks

Home Mind can read and add to your TickTick tasks, so "what's due today?", "what homework do I have this week?" and
the morning summary see the same list you use on your phone.

1. Go to developer.ticktick.com, sign in and choose **Manage Apps**, then **+App Name**. Give it any name.
2. Set its **OAuth redirect URL** to `http://localhost/` and save. Copy the **Client ID** and **Client Secret**.
3. Put them in the add-on's Configuration as `ticktick_client_id` and `ticktick_client_secret`, then restart the add-on.
4. On System > Overview, press **Connect** in the TickTick card. TickTick opens in a new tab; allow it. The tab then
   lands on a page that won't load. That's expected: copy that page's whole address, paste it into the card and press
   **Finish**.

Open tasks are copied every 15 minutes into the tasks shelf (they never become ordinary notes), and a task finished or
deleted in TickTick drops out at the next sync. Answers list overdue tasks first, then what's due soon. The morning
summary gives overdue tasks and what's due today. "Remind me to …" and "add a task …" go to your TickTick inbox, with a
date and time when you say one (turn `ticktick_reminders` off to keep them on the Home Assistant list), and "check off
the essay" or "mark the report done in TickTick" completes the task there. TickTick's connection lasts about six
months; the morning summary warns two weeks before it runs out, and Connect again renews it. Disconnect forgets the
connection and the copied tasks.

## Search details (0.27)

- **Prefix matches** count for less than whole-word matches.
- **Links** between notes about the same named thing are walked up to three steps when a question needs more than one note.
- **Older notes learn new words.** When you add a note about a thing that's already known by name, the older notes about it pick up the new note's rare words as search keys. Their text doesn't change.
- **Re-ranking** (option `rerank_model`): a small model re-orders the top ten notes for typed questions. Leave it empty to turn it off.
- **"Tell me everything about X"** gathers the thing's place, notes, linked notes, chores and fields.
- **Languages.** Guesses ("creo que", "vielleicht", "je pense"), corrections ("en realidad", "eigentlich", "en fait") and who said it ("Marta dice", "Jonas sagt") are read in six languages besides English. Notes in other languages are tagged by the overnight model.

## Your memory outside the app (0.28)

- **Export / import.** Memory tab > Export downloads everything as JSON. Tick "with secrets" to include secret values (needs the vault key). Import merges a file in; "Check" shows what it would add first.
- **Markdown folder.** Set `markdown_folder` (for example `/share/home-mind/notes`) and every note appears as a `.md` file, one folder per shelf, synced every `markdown_minutes` (default 10). Point Obsidian or Syncthing at it. Edit a file to change a note, add a file to add one, delete a file to archive the note.
- **SQL.** Memory tab > Views and SQL. Only SELECT on `notes` and `links`. Example: `SELECT shelf, count(*) FROM notes WHERE status='active' GROUP BY shelf`.
- **Saved views.** Save a search or filter by name; open it from the panel or say "show my <name>".
- **Model comparison.** Set `compare_days` (for example 7) to have the connected models answer the same test questions every week. The Tests tab shows accuracy, speed and the change since last time.

## Learning and labels (0.29)

- **Learned settings.** Home Mind watches the levels you pick for lights, fans, blinds and speakers. After five similar choices at the same time of day it remembers ("Desk lamp: usually 40% on weekday evenings") and uses it when you say "turn on the desk lamp". Turn off with `use_preferences: false`.
- **Reshelving.** Filing keeps learning. Notes it placed earlier move to a better shelf when it becomes sure; notes you placed get a suggestion you can accept (Move) or dismiss (Keep).
- **Photos.** Open a note on the Memory tab and add a photo with a caption. The caption is searchable.
- **QR labels.** Memory tab > Make a label. Stick it on a box or shelf; scanning it opens that thing in the panel. If the panel is reached at another address from your phone, set `label_url`.
- **Across devices.** Ask the kitchen speaker, follow up on your phone: it carries over for the same person for 10 minutes.

## Telegram, web and email (0.30)

- **Telegram.** Create a bot with @BotFather, put its token in `telegram_token`, send it /start, and add the chat id it replies with to `telegram_chats` as `12345: Dana`. Then ask it questions or say "remember the plumber is coming Tuesday". Send a photo with a caption to file both.
- **Web lookups.** Set `web_search` to `searxng` (and `web_search_url` to your SearXNG, with JSON output on) or `brave` (and `web_search_key`). Questions about current facts your notes can't answer get a few dated search results. Nothing from your notes is sent.
- **Email.** Make a mailbox just for Home Mind and fill in the `email_*` options. Put your own addresses in `email_senders`. Forward receipts, warranties and notes to it; they're filed within `email_minutes`.
- **Prompt caching** happens on its own for Anthropic models when a long prefix repeats (mostly in tests). Add `cache: false` to a model to turn it off.

## Limits (0.31)

- A note holds up to 200,000 characters; put longer texts in Documents.
- Uploads (photos, documents, imports) can be up to 32 MB per request; one photo up to 12 MB.
- Read-only SQL shows each person household notes and their own personal notes; values are capped at 1 MB and results at 500 rows.

## House commands: rules first, then models (0.27)

`/api/do` (and voice through it) reads plain commands itself, with no model: "kitchen light off", "den lamp to 40%", "dim the den lamp a bit", "make the porch light blue", "close all the blinds", "movie night", "lights off and lock up", "turn off all the lights but leave the hall on". Several actions in one request run together. Locks, alarms and garage doors among them wait for one "yes". If a name fits several devices ("turn off the light"), it asks which one and does nothing.

Anything it can't read with certainty goes to the models as before: questions, schedules ("in an hour", "at 10pm"), "turn everything off", and anything vague. That means the local control model if `control_model` is set, then your general model, which can now also plan several actions. Turn the rules off with `rule_planner: false`.

`tests/control_bench.py` scores this on a sample house with overlapping names: 99 labelled requests plus 40 held-out ones written after the rules were tuned. On the held-out ones it was right 90% of the time with no wrong actions; the misses were left to a model. Run `python tests/control_bench.py --llama http://HOST:8081/v1` to score your trained local model on the same requests.

## A small local model for house control (0.26)

If Home Assistant runs on modest hardware, a 270M-parameter model trained on your own devices can handle "turn the den lamp to 40%" on the CPU, without a cloud model.

1. Download training data (admin token): `GET /api/control_model/dataset?part=train` and `?part=test`. Add `&paraphrase=1` to the train link to have your normal model add more varied wording. Only device names and request wording are used.
2. Open `tools/finetune_functiongemma.ipynb` in Google Colab (free T4 GPU), upload both files, and run it. It prints the test score before and after training (on wording and devices it never saw) and gives you `home-mind-control.gguf` (about 300 MB).
3. Copy it into the share folder as `home_mind/home-mind-control.gguf` and start the **Home Mind Control Model** add-on from this repository. It runs llama.cpp's server on the CPU and is reachable only inside Home Assistant. On another computer, run `llama-server -m home-mind-control.gguf --jinja --port 8081 --host 0.0.0.0` instead.
4. Add it as a model (`type: openai`, `url: http://HOSTNAME:8081/v1`, where HOSTNAME is shown on the add-on's Info page) and set `control_model` to its name.

House requests (`/api/do`, voice) go to it first. It only proposes one call from a fixed set (turn on/off, toggle, brightness, color, fan speed, humidity, open/close, lock/unlock, run a script or scene). Home Mind then matches the device name against your control list. If several devices match, it asks which one. The usual checks still apply: only allowed devices, and locks and garage doors need your yes. Questions and requests with several actions are marked `not_a_command` and go to your normal model, as does anything it can't place. Retrain after adding or renaming devices.

## Commands said in a room (0.28)
When a voice request says where it came from (the voice device's `device_id`, or `area`, sent to `/api/do`), Home Mind uses Home Assistant's areas: "lights off" said in the bedroom turns off the bedroom's lights, and "turn off the light" in the den turns off the den's only light, with no "which one?". If the words name a room ("kitchen lights off") or the whole house ("all the lights"), that wins. If the room has nothing that fits, the request works across the house as before. Rooms are read from Home Assistant every 30 minutes.

## The database's safety net (0.28)
Home Mind takes a snapshot of its database once a day (option `db_snapshots`, the last 7 kept, in its data folder under `snapshots/`). At startup it checks the database. If it's damaged (a power cut mid-write, a failing disk), the damaged file is moved aside and kept, and the newest good snapshot is put in its place. You get a notification and an Overview note saying from when, and that anything saved after that is missing. With no good snapshot it starts empty and keeps the damaged file. Home Assistant's own backups still cover everything.

## Choosing the model: the router (0.28)
When a question doesn't name a model (the Ask box, Telegram, a voice agent that leaves it to Home Mind), the router picks the order:

- **Simple lookups** ("where's the drill?") go to a **local** model first, such as the one on the GPU computer: quick, and nothing leaves the house.
- **Harder questions** (why, compare, plan, summarise, explain; long or several parts) go to the **cloud** model first.
- **Private questions** (health, body, food, money, passwords; or a personal or health note among the matches) go local first, whatever their difficulty.
- A computer that's away goes to the back, so while the GPU laptop sleeps everything goes to the cloud model without waiting.
- If a local model says it doesn't know although good notes were found, the next model gets one try. If that fails too, the local answer stands.

Local and cloud come from `router_local` / `router_cloud`, or by default the `fallback` list split by where each model runs. The answer carries `route` (simple or complex, private, and whether it was escalated). A named model is never rerouted. With `router` off, a question with no model named gets the best matching note, as before 0.28.

## Data answers (0.28)
Questions about your own numbers are answered from the numbers, not by a model reading notes and doing the arithmetic. Each question is matched to a measure and a period, the value is computed from what Home Mind saved, and the sentence is written from a template:

- **Measures:** sleep, bedtime, readiness, steps (from the watch rows, with sleep you've said taking priority), weight and body fat (weigh-ins), protein and calories (logged meals), workouts, a lift (last and best, by estimated 1-rep max), and distance.
- **Periods:** last night, today, yesterday, this or last week (Monday to Sunday), this or last month, this year, a month by name ("in October"), and "the past N days/weeks/months". Without one, the last 7 days.
- **Kinds of answer:** average, total, highest or lowest (with the day), latest, change from first to last, and against your goals where there is one.

For example "what was my average sleep this week?", "how many workouts did I do in October?", "what's my best squat?" or "how much protein yesterday?". If there's no data for the period, it says so. Questions that aren't one measure over one period ("why am I tired?", "how can I sleep better?", "calories in an apple?") go to a model as before. A data answer comes back with `data` (the value, how many days it covers, the period) and `model: null`.

## A GPU computer as a model server (0.28)
A newer computer with an NVIDIA GPU (for example a laptop left plugged in at home) can run local models for Home Mind through **Ollama**, next to **Voicebox** (see the Home Mind Voice app). Home Mind checks that computer every 30 seconds and skips its models while it's asleep, off or restarting, so answers go straight to the next model instead of waiting. The Models page shows each computer as **up** or **away**, and if one is away longer than `away_alert_hours` (3 by default) you get a notification, and another when it's back.

**On the computer (Windows):**
1. Install Ollama (ollama.com).
2. Add the system environment variable `OLLAMA_HOST` = `0.0.0.0`, then restart Ollama so other machines on your network can reach it.
3. Allow TCP port 11434 in Windows Firewall for your home network only (Private profile).
4. Give the computer a fixed address. When plugged in it should never sleep, and closing the lid should do nothing (as for Voicebox).
5. Pull the models, e.g. `ollama pull qwen3:4b` and `ollama pull qwen3:1.7b`.

**Sharing an 8 GB GPU with Voicebox.** Voicebox's VoiceDesign voice takes a good part of the GPU, so keep the answer model small enough to sit beside it, and run the persona model on the CPU (a modern laptop CPU rewords a sentence quickly):

```yaml
models:
  - name: precision
    type: ollama
    url: http://192.168.1.50:11434
    model: qwen3:4b
    keep_alive: 30m
  - name: jeeves-style
    type: ollama
    url: http://192.168.1.50:11434
    model: qwen3:1.7b
    num_gpu: 0          # on the CPU, leaving the GPU to Voicebox
    keep_alive: "-1"    # stay loaded
  - name: haiku
    type: ha_ai_task
    entity_id: ai_task.claude_ai_task
fallback: [precision, haiku]
persona_model: jeeves-style
overnight_model: precision
```

These sizes are a starting point, not measured on your computer. Use **Models › Check** and the phrasebook's **Test the model** to see real speeds and accuracy. If Voicebox and a model don't both fit, Ollama keeps part of the model in system memory: it still works, just slower.

New model fields: `connect_timeout` (default 4 s: an unreachable computer fails fast) and, for Ollama, `num_gpu` (0 = on the CPU), `keep_alive`, `num_ctx` and `num_thread`. Option `persona_model`: a model that rewords answers in the persona's voice, with the same fact check as the rules. If it's slow (over 1.5 s spoken, 4 s written), away, or changes a fact, the rules style the answer instead. Answers it styled are marked `styled_by: model`.

## Persona: Jeeves (0.28)
Answers from Home Mind (the Ask box, `/api/ask`, `/api/do`) come in a persona's voice, Jeeves by default: an English butler, composed, precise and quietly dry. Each answer gets an **emotion marker** from what actually happened:

| Emotion | When |
|---|---|
| alert | locks, alarms, an unlocked or open door, anything that needs a "yes" |
| corrected | right after "that's wrong" or "no, 6 hours" |
| proud | a new best |
| pleased / concerned | a good night's sleep / a short one |
| sympathetic | a tired day (low readiness, little sleep, brain fog) |
| amused | the same question again within 10 minutes |
| disapproving | something changed or cleaned 30+ days ago |
| apologetic | Home Mind doesn't know |
| relieved, warm, neutral | a lock done; evenings; everything else |

The answer comes back with `emotion`, the unstyled `plain` text, `persona`, and, with the `ssml` setting on, `ssml` (pace, pitch and a pause before the remark, for voices that read SSML).

**Facts are never styled.** The persona may add words, never change them: every number, every "not" and every "Say yes" must still be there, and it can't run long, or the plain answer is used. Safety questions are left word for word, and lists, tables and long answers are left as they are.

**Training its own voice:** `tools/train_jeeves_style.ipynb` (Colab) trains a small style model (Qwen3-0.6B) on Home Mind's practice set (System › Persona › *download the practice set*). Gemini writes the persona's version of each made-up answer, and only versions that pass Home Mind's fact check are kept. The model is saved as a GGUF for Ollama on your GPU computer; set it as `persona_model`.

**Hearing it:** the **Home Mind Voice** app (in this repository) speaks answers through Voicebox on another computer with the emotion as a delivery instruction ("speak gently, with quiet concern"), and through Piper when that computer is away. It asks `/api/persona/emotion` for the marker each answer got. See its DOCS.

**Everywhere he speaks:** Ask-box and voice answers, Telegram replies, and the morning and evening briefs. A brief gets his opening and closing lines ("Good morning, Yitz." … "Do take it gently today." on a tired day), and the facts in between are left exactly as they are.

**Per person:** the butler's name and SSML are the house's, but how he addresses each person, the wit and on/off can be set per person (the **For** selector on the card, or `POST /api/persona` with `person`).

Settings are on the System page (name, how it addresses you, wit off/low/normal, on/off, SSML), with a **Try** box and the examples. Your Home Assistant voice agent writes some answers itself: paste the **instructions for your voice agent** from that card into the agent's instructions so it sounds the same.

## Fitness goals (0.28)
Set goals on the Health tab (or `POST /api/fitness/goals` with any of `weight_target` (lb), `weight_by` (YYYY-MM-DD), `calories`, `protein_g`, `carbs_g`, `fiber_g`, `sugar_g`, `fat_g`, `steps`, `workouts_per_week`, `body_fat_target`, `sleep_hours`, `bedtime` (HH:MM); `null` clears one). Progress uses the scale's weigh-ins (a 7-day average and a 28-day trend), the meals you log (estimates of protein, calories, carbs, fiber, sugar and fat) and the watch's steps and sleep.

Log workouts in plain words by voice, chat or `POST /api/fitness/workout`: "squats 3x8 at 185", "deadlift 1x5 @ 275, pull ups 3x10", "ran 3 miles in 28 minutes", "30 min yoga". Kilograms and kilometres are converted. The answer says last time and any new best.

Sleep goals: `sleep_hours` (a night) and `bedtime` (in bed by, e.g. `23:15`). The weekly review counts the nights that met each, the evening brief carries the bedtime goal, and a mostly-missed goal brings a suggestion. **Recent logs** on the Health tab lists the last 30 days of sleep and workouts. **Edit** replaces one (same day; the old one is archived) and **Delete** archives it.

Sleep can be said the same way: "slept from 12 to 7am last night", "went to bed at 11:30 and woke up at 6:45", "slept 6.5 hours". It's filed on `body/sleep` and replaces the watch's number for that night (handy when the watch was off). Other wording works too ("crashed at 12, up at 7", "did 3 sets of 8 squats at 185", "went for a 3 mile run"). If Home Mind can't read a message that clearly mentions sleep or exercise, including one in another language, your model rewrites it into the plain form first. The reply shows what it was read as, and nothing is logged if the rewrite has a number you didn't say.

**On the small local model:** the house-control training file (`/api/control_model/dataset`) now includes the phrasebook, teaching FunctionGemma two more tools, `log_sleep` and `log_workout`. After retraining in `tools/finetune_functiongemma.ipynb`, the control model is asked before a big one when a sleep or workout message isn't read by the built-in rules. Its line is checked the same way.

### The phrasebook
Odd ways of saying sleep and workouts, each with the plain line Home Mind reads. It starts with a checked set and grows from four places: model readings of your messages, your corrections right after a log ("no, 6 hours", "that wasn't sleep"), cases you add on the Health tab, and new cases the overnight model writes (option `phrasebook_grow`). A written case is kept only if its line can be read, it has no number that wasn't said, and a second blind reading agrees; otherwise it waits for **Right / Wrong** on the Health tab.

A message shaped like an entry (same words, different numbers) is read with no model. Otherwise the most similar entries go into the model's prompt as examples. **Test the model** (`POST /api/phrasebook/eval`, `model?`) reads every entry with the others as examples and reports right, wrong logs (the ones that matter) and missed: a quick way to see whether a small local model is good enough. **Try** (`POST /api/phrasebook/try`) shows what the phrasebook, the built-in reading and (with `model`) a model make of a message. `GET /api/phrasebook/export` gives the pairs, e.g. for fine-tuning.

Sunday's evening brief carries the week in review. Suggested changes (fewer or more calories, a lighter week for a stalled lift, more steps) are listed on the Health tab and only apply when you press **Use** (`POST /api/fitness/accept`). It never suggests fewer than 1,500 kcal a day or losing more than about 1% of body weight a week. This is general guidance, not medical advice.

## Options

Every option, as on the Configuration tab (each has a longer description there). The ones that need thought before
you turn them on are listed after the tables.

**Models and answers**

| option | default | what |
|---|---|---|
| `models` | `haiku` (AI Task) | Models |
| `fallback` | haiku | Fallback models |
| `voice_seconds` | 8 | Voice time limit (seconds) |
| `keep_warm_minutes` | 30 | Keep the first answering model loaded in Ollama this long, touched every 10 minutes (0 = off) |
| `embed_model` | empty | Embedding model (search by meaning) |
| `rerank_model` | empty | Re-ranking model |
| `librarian_model` | empty | Optional small model for memory graph routing on typed questions (empty = fast built-in SQLite router) |
| `archivist_model` | empty | Optional small model for async background memory graph ingestion after replies (empty = off during chat) |
| `control_model` | empty | Local control model |
| `trainer_url` | empty | Optional URL of a GPU/Ollama PC running `tools/trainer_worker.py` for one-click training from the Models tab (empty = 1-click Google Colab mode) |
| `trainer_token` | empty | Optional Bearer token for `trainer_url` |
| `rule_planner` | on | Plain commands without a model |
| `model_mode` | balanced | cloud, balanced (the local model for kinds it has earned) or private (nothing leaves the house) |
| `confidence_dial` | 0.55 | Below this confidence, a local plan goes to the cloud model, else Home Mind asks before acting |
| `local_model` | empty | A local chat model for answers in private mode; empty = notes alone |
| `private_to_cloud` | when_local_away | Private questions use an awake local model first; `never` = never send them to a cloud model (notes alone when no local model is awake) |
| `plain_link_admin` | off | Give the bridge's plain Claude link full access (house control, purge, automations) again |
| `tool_model` | empty | A Claude model (type anthropic, with api_key) that may look things up with tools when an answer didn't know; billed to that key |
| `tool_writes` | off | Let that model also store notes and control things on the control list |
| `tool_daily_limit` | 50 | Most look-ups a day |
| `think` | on | The think path for general tasks (math, dates, units, plans, writing, explaining): tools, skills, checks by code |
| `think_model` | empty | The model that thinks first; empty = the first local model that's awake |
| `think_consultant` | empty | The model asked when the first one fails a check or doesn't know, and that writes new skills; empty = the first cloud model in `fallback` |
| `think_steps` | 8 | Most tool steps per task (2 to 12) |
| `think_learn` | on | Let the consultant write a skill for a kind of task none covers (on trial until the small model succeeds with it) |
| `think_learn_daily` | 5 | Most skills written a day |
| `project_model` | empty | The model that keeps long-term project notes (e.g. a trained Project Keeper); empty = the first local model that's awake |
| `shadow_rate` | 0.1 | Share of house requests also planned by a second model in the background (never acts), to compare them; 0 = off |
| `approval_phone` | empty | The phone that approves locks, garage doors, alarms and heaters (`notify.mobile_app_...`); empty = the first phone with the Home Assistant app |
| `safety_contact` | empty | Someone told when you describe an emergency, a double dose or a big decline (a notify service); empty = no one |
| `ha_user_token` | empty | A long-lived token from a non-admin Home Assistant user, for device control and readings; empty = the add-on's admin access |
| `ha_url` | empty | Where Home Mind reaches Home Assistant with that token; empty = `http://homeassistant:8123` |
| `answer_edges` | off | Repeat the best note before the question |
| `answer_notes_first` | off | Name the notes before answering |
| `use_preferences` | on | Use learned settings |

**People and privacy**

| option | default | what |
|---|---|---|
| `people` | empty | People |
| `body_owner` | empty | Whose the scale and unnamed health records are (empty = the first person in People, or anyone recognised with one) |
| `personal_rule` | `first_person` | Personal notes |
| `unknown_caller` | `admin` | Calls with no speaker |
| `encrypt_secrets` | off | Encrypt secrets |
| `automation_pin` | empty | PIN for automations that open the house |

**The house**

| option | default | what |
|---|---|---|
| `home` | on | Watch the house |
| `home_controls` | empty | Things the brain may control |
| `home_fan_max` | 100 | Highest fan speed the brain may set (%) |
| `voice_heater` | false | Set the heater by voice: a temperature or off, within `input_number.mind_temp_min` / `mind_temp_max`, always with a yes (your phone when it is off) |
| `house_log_days` | 90 | Sensor and switch notes older than this become one a day and the raw ones are deleted (30 or more; 0 keeps all) |
| `house_notices` | on | Notices about unusual house events |
| `comfort` | on | Bedroom comfort brain |
| `comfort_rooms` | empty | Comfort rooms |
| `calendar_quiet` | 4 entries | Calendars to leave out |
| `wake_alarm` | on | Wake alarm from the calendar: an hour and a half (`wake_alarm_ready`) before you leave for the day's first obligation (4 AM to 2 PM), none on free days; written to `input_text.calendar_alarm_days` for the watch app |
| `wake_alarm_calendars` | UMBC + Gmail | Calendars whose events count |
| `wake_alarm_ready` | 90 | Minutes between the alarm and leaving |
| `wake_alarm_work_minutes` | 20 | Travel to an in-person event that isn't a class (online/remote: none) |
| `wake_alarm_class_minutes` | 12 | Walk to a class (course code in the title, or UMBC as the place) |
| `wake_alarm_ignore` | 6 words | Events with one of these words don't count (study time, office hours, ...) |
| `ticktick_client_id` | empty | TickTick app Client ID |
| `ticktick_client_secret` | empty | TickTick app Client Secret |
| `ticktick_redirect` | empty | TickTick redirect URL, if not `http://localhost/` |
| `ticktick_reminders` | on | "Remind me" and "add a task" go to TickTick |
| `slicer_url` | (empty) | where the Home Mind Slicer app answers; empty uses the one from this repository |

**Learning and upkeep**

| option | default | what |
|---|---|---|
| `overnight_enabled` | on | Overnight learning |
| `overnight_time` | `03:00` | Overnight learning time |
| `overnight_model` | empty | Overnight learning model (empty = qwen9b, else qwen35b, whichever is awake; if the laptop sleeps it retries in the window and catches up that morning) |
| `overnight_structure` | off | Overnight, read what the patterns missed |
| `phrasebook_grow` | on | Each night, write new odd wordings for sleep and workouts; keep those a blind second reading agrees with |
| `persona_model` | empty | a model that rewords answers in the persona's voice (checked like the rules); empty = the model that answered rewords its own typed answers (spoken answers: rules only) |
| `away_alert_hours` | 3 | a notification when a model computer has been away this long, and when it's back; 0 = never |
| `db_snapshots` | 7 | daily database snapshots to keep; a damaged database is restored from the newest good one |
| `router` | on | with no model named, choose by the question: simple and private ones local first, harder ones to the cloud first |
| `router_local` | empty | models on your computers (empty = the fallback models on your network) |
| `router_cloud` | empty | models tried first for harder questions (empty = the other fallback models) |
| `learn_filing` | on | Learn where notes go |
| `fade_days` | 60 | Fade unused notes after N days |
| `events_keep_days` | 90 | Keep the detailed activity log for (days) |
| `checkin_old_facts` | on | Ask about old facts in the morning |
| `checkin_after_days` | 180 | Ask about facts older than (days) |

**Summaries and notifications**

| option | default | what |
|---|---|---|
| `morning_enabled` | on | Send the morning summary |
| `morning_time` | `07:30` | Morning summary time |
| `morning_notify` | empty | Morning summary goes to |
| `evening_enabled` | on | Send the evening home brief |
| `evening_time` | `21:00` | Evening brief time |
| `evening_notify` | empty | Evening brief goes to |
| `quiet_hours` | on | Quiet hours for phone notifications |
| `quiet_start` | `22:00` | Quiet hours start (HH:MM) |
| `quiet_end` | `07:00` | Quiet hours end (HH:MM) |
| `notify_daily_cap` | 0 | Most phone notifications a day |
| `patterns_checkins` | on | Fog check-ins |
| `patterns_checkin_time` | `11:00` | Check-in time |
| `patterns_evening_time` | `19:00` | Evening check-in time |
| `patterns_report_day` | 5 | Weekly patterns report day |
| `patterns_report_time` | `08:00` | Weekly patterns report time |

**Packs, tests and knowledge**

| option | default | what |
|---|---|---|
| `update_url` | `https://raw.githubusercontent.com/Yitz42/home-mind/main/packs/manifest.json` | Update manifest |
| `auto_update_packs` | on | Install new packs automatically |
| `auto_test_hours` | 0 | Run brain tests every N hours |
| `compare_models` | empty | Models to compare |
| `compare_days` | 0 | Compare models every (days) |
| `compare_suites` | recall, tricky, hard | Suites for the model comparison |
| `knowledge_food` | on | Food database |
| `knowledge_wikipedia` | on | Offline Wikipedia |
| `knowledge_wiki_meaning` | on | Wikipedia by meaning |
| `knowledge_wiki_fusion` | off | Wikipedia mixed search: the searches merged by rank before articles are read (see the `wiki` test suite) |
| `knowledge_wiki_personal` | off | General questions said with I/my/we also search Wikipedia when the notes have nothing close (never questions about your own things) |
| `knowledge_wiki_spell` | off | A misspelling close to a guessed article title counts as the title's word |
| `knowledge_wiki_guess_all` | off | Article guesses for every general typed question |
| `knowledge_wiki_cite_check` | off | Answers naming things the Wikipedia passages never mention get one more try |
| `knowledge_wiki_rerank` | off | Wikipedia reranker: a cross-encoder orders the passages by whether they answer the question (91 MB model; see the `wiki` test suite) |
| `knowledge_wiki_bm25f` | off | Wikipedia pages ordered by BM25F: words weighted by how rare they are in Wikipedia, titles weighted more (word counts built once from the meaning index; see the `wiki` test suite) |
| `knowledge_wiki_hyde` | off | Wikipedia search with a made-up answer (HyDE), typed fact questions only (see the `wiki` test suite) |
| `knowledge_wiki_neighbors` | off | Each sentence picked from a Wikipedia page comes with the sentence before and after it, as room allows (see the `wiki` test suite) |
| `knowledge_window` | `00:00-07:00` | Download window |
| `knowledge_science` | on | Science data (Wikidata, NIST, ProofWiki) |
| `knowledge_world` | on | Common sense, places and words (ConceptNet, GeoNames, WordNet, Wiktionary) |
| `knowledge_guides` | on | Survival and emergency guides (US Army FM 21-76, Ready.gov, CDC) |
| `knowledge_travel` | on | Travel guide (English Wikivoyage, text only) |
| `knowledge_local` | on | Nearby places (OpenStreetMap's named places in Maryland, distances from home) |
| `knowledge_books` | on | Books (Project Gutenberg's catalog and its most downloaded texts) |
| `knowledge_books_count` | 3000 | How many of Gutenberg's most downloaded English books to keep the text of |
| `knowledge_papers` | on | Research papers (arXiv's titles, authors and abstracts, harvested and then updated weekly) |
| `knowledge_foodfacts` | on | Grocery products for the Databases page (Open Food Facts, US products, monthly) |
| `knowledge_exercises` | on | Exercises for the Databases page (wger, monthly) |
| `knowledge_recalls` | on | Vehicle recalls for the Databases page (NHTSA, weekly) |
| `knowledge_medlineplus` | on | Health topics for the Databases page (MedlinePlus, weekly) |
| `my_car` | (empty) | Your car ("2015 Honda Civic" or its VIN), for "any recalls on my car?" |
| `knowledge_shelf` | 18 books | Kiwix libraries for the Databases page: Stack Exchange sites, iFixit, LibreTexts Engineering, DevDocs sets (about 12 GB together) |
| `lan_hosts` | (empty) | Extra host names for the Databases page on port 8099 (comma-separated) |
| `knowledge_shelf_passages` | on | Cut the Kiwix shelf into short passages for Jeeves and MCP `mind_databases` |
| `materials_project_key` | empty | Your Materials Project API key (optional) |
| `log_level` | `info` | Log level |

**Backups**

| option | default | what |
|---|---|---|
| `backup_target` | empty | Off-site backup |
| `backup_url` | empty | Backup folder or URL |
| `backup_user` | empty | Backup user (or S3 access key) |
| `backup_password` | empty | Backup password (or S3 secret key) |
| `backup_passphrase` | empty | Backup passphrase |
| `backup_region` | empty | S3 region |
| `backup_every_hours` | 6 | Back up every (hours) |
| `backup_keep` | 14 | Backups to keep |

**Your other apps**

| option | default | what |
|---|---|---|
| `docs_folder` | `/share/home-mind/docs` | Documents and Files folder (the Files page keeps its files here) |
| `obsidian` | `true` | keep the Obsidian vault you picked on Settings › Obsidian in step in Files (off stops syncing; the notes stay) |
| `markdown_folder` | empty | Markdown folder (two-way sync) |
| `markdown_minutes` | 10 | Markdown sync every (minutes) |
| `homebox_url` | empty | Homebox URL |
| `homebox_token` | empty | Homebox token |
| `paperless_url` | empty | Paperless-ngx URL |
| `paperless_token` | empty | Paperless-ngx API token |
| `label_url` | empty | Address for QR labels |

**Telegram, web and email**

| option | default | what |
|---|---|---|
| `telegram_token` | empty | Telegram bot token |
| `telegram_chats` | empty | Telegram chats allowed |
| `web_search` | `off` | Web lookups |
| `web_search_url` | empty | SearXNG address |
| `web_search_key` | empty | Brave Search API key |
| `email_host` | empty | Email (IMAP) server |
| `email_user` | empty | Email user |
| `email_password` | empty | Email password |
| `email_folder` | `INBOX` | Email folder |
| `email_senders` | empty | Email senders allowed |
| `email_require_verified` | on | Only mail your mail server says passed its sender check (DKIM, SPF or DMARC for the sender's own domain) is read |
| `email_authserv_id` | empty | Your mail server's name in Authentication-Results (e.g. `mx.google.com`); only that header is trusted, else the topmost |
| `exertion_zones` | off | Live exertion zones from a fresh heart-rate sensor |
| `exertion_threshold` | 0 | The exertion line in bpm from your clinician's plan (else resting + 15) |
| `other_assistants` | empty | Other assistants as guest front ends, as "key: name" |
| `firefly_url` | empty | Firefly III, read-only: this month's totals for its owner |
| `firefly_token` | empty | Firefly III personal access token |
| `firefly_owner` | empty | The person who may hear the Firefly III totals |
| `connected_answers` | on | "Why", "lately", "how am I", "really", "busy" questions answered from a brief of your own data, connected by a model |
| `deep_model` | empty | The model that connects the brief (a stronger one helps); empty uses the usual chain |
| `compare_answers` | on | Connected answers come with the quick answer beside them in the panel, and a tap to say which was better |
| `proposals_model` | empty | An Anthropic model asked (Batch API) to draft fixes for gaps; sees the schema and made-up data only |
| `travel_away_entity` | empty | What travel mode switches on (else input_boolean.away) |
| `monthly_spend_cap` | 0 (none) | Cloud models rest for the month once their spend reaches this many dollars |
| `email_minutes` | 10 | Check email every (minutes) |
**Before you turn these on**

- `home_controls`: set it yourself; empty means every script and scene (see **Controlling the house**).
- `unknown_caller: admin` (the default): the panel, Claude over MCP and the API with no speaker see every note,
  personal notes and secrets included. Choose `guest` if others can reach the panel or hold a token.
- `auto_update_packs`: installs procedures from `update_url` without asking. Until a public key is in
  `homemind/pack_keys.txt` the manifest is only sha256-checked, not signed.
- `web_search`: the question (never one holding a secret or a household name) leaves your network to SearXNG or
  Brave. Results are shown to the model as data, not instructions.
- `telegram_token` / `telegram_chats`: messages pass through Telegram; anyone in a listed chat asks and files notes
  as the person named for it.
- `email_*`: use a mailbox made for Home Mind. A From address can be forged, so `email_senders` is a filter, not
  proof; mail that reads like instructions is held for review.
- `encrypt_secrets` and `backup_passphrase`: without the vault key (`/api/vault/key`) sealed secrets can't be read,
  and without the passphrase an off-site backup can't be restored. Keep both somewhere safe.
- `automation_pin`: whoever knows it can install drafted automations that unlock doors, open the garage or disarm the
  alarm.
- `overnight_model` pointing at a cloud model: the day's conversations go to it, with secret values hidden.
- `tool_model`: each look-up is billed to that Claude API key (capped by `tool_daily_limit`), and the question with
  the notes found goes to that model, with secret values hidden. `tool_writes` lets it store notes and control things
  on the control list.
- `think` (on): a general task the small model can't solve goes to the consultant, a cloud model unless you name a
  local one, with the question, what the tools returned (notes found by `RECALL` with secret values hidden) and, once
  in a while, a request to write a skill (`think_learn_daily`). Private questions follow `private_to_cloud`.
- `knowledge_wikipedia` (on): about 50 GB of disk; `knowledge_wiki_meaning` (on): about 9.5 GB more; `knowledge_food` (on): about 450 MB. `knowledge_science` (on): about 100 MB, with about 300 MB of raw downloads kept for rebuilding. `knowledge_world` (on): about 1 GB of databases, with about 3.5 GB of raw downloads kept for rebuilding.
- Deleting for good (purge, `POST /api/item/{id}/purge`, `mind_purge_about`) can't be undone; see **Trust and privacy**.

## Bedroom comfort

Say "I'm cold", "I'm hot" or "I'm comfortable" to Jeeves (also from the Pebble's Ask Jeeves), or press
`input_button.comfort_cold` / `_hot` / `_ok`. The temperatures you set yourself on the heater (panel or voice) count too, and usually say more. Each vote is saved with a snapshot of the room, your watch and your
scale. Home Mind learns what you like at night, in the morning and during the day, tests which body signals matter
(only confirmed ones are used), and writes **variables**: `input_number.mind_target_temp`, `mind_fan_speed`,
`mind_humidity_target`, `sleep_temperature`, `wake_temperature`. The **Home Mind comfort driver** automation is
the only thing that touches the heater, fan and humidifier, clamped to `mind_temp_min/max` and
`mind_humidity_min/max`. Turn `input_boolean.mind_comfort_enabled` off to stop it; it also turns itself off if the
room is more than 3°F outside your limits for 30 minutes.

## Updates

- App code: Settings › Apps › Home Mind › Update (or turn on auto-update).
- Packs: installed automatically every 12 hours when "Install new packs automatically" is on, or from the
  Updates tab.

## API

Inside Home Assistant the web panel uses ingress and needs no token. Other callers send a token as header
`X-Home-Mind-Token` (or `Authorization: Bearer`): the main token in `/data/token` (admin), or one made on Models ›
Access tokens with scope **read** (ask, search, look), **write** (also remember, change, forget) or **admin**
(everything). A token without enough scope gets 403 saying what it needs; no token or an unknown one gets 401.
Bodies are JSON objects; errors come back as `{"error": "..."}` with status 400 (your request), 404 (no such
note), 502 (a model failed) or 500.

| method | path | scope | what |
|---|---|---|---|
| GET | `/` | read | the web panel |
| GET | `/plate` | read | the phone slicer page (3D Print > Plate); its calls go to the admin-only print routes |
| GET | `/vendor/{name}` | read | a library the pages load (three.js for the plate) |
| GET | `/api/status` | read | version, counts, models, bridge state |
| GET | `/api/recall` | read | search for a caller that writes its own answer (`q`, `limit`, `shelf`, `kind`, `old=1`, `raw=1`); secrets not asked for are masked |
| POST | `/api/ask` | read | answer a question (`question`, `model?`, `use_brain`, `voice`, `deadline`, `conversation_id`, `user`/`speaker`) |
| GET | `/api/daysheet` | read | the page a question about your day is answered from (`q`, `who`) |
| POST | `/api/links/tidy` | admin | old topic links that touch notes Home Mind filed itself: counted; `drop: true` deletes them, after saving them to a file beside the database |
| GET | `/api/ask/inspect` | read | PII-redacted diagnostic bundle of recent or flagged ("that's wrong") answers (`limit`, `flagged=1`) |
| POST | `/api/think/solve` | read | work a task out on the think path alone (`question`): answer, who solved it, the skill, each tool step |
| GET | `/api/think` | read | the think path: on or off, which models, stats per day (`days`), every skill with its record |
| GET | `/api/think/projects` | admin | every long-term project's notes, with the text the model reads |
| POST | `/api/think/projects` | admin | remove a project's notes (`name`, `op: delete`) |
| POST | `/api/think/skills` | admin | change a skill (`id`, `op`: retire, restore, trust, or delete for a learned one) |
| POST | `/api/remember` | write | file a note (`text`, `title?`, `shelf?`, `key?`, `kind?`, `tags?`, `scope?`, `owner?`) |
| GET | `/api/glance` | read | a watch-sized look at right now: next event, top tasks, the day's check-in, approvals waiting (`lines`, `text`) |
| POST | `/api/capture` | write | one-tap capture (`text`, `kind?`: idea, journal or note); "idea: …" and the other spoken forms work too |
| GET | `/api/item/{id}` | read | one note with its versions (null if missing) |
| POST | `/api/item/{id}/{op}` | write; purge: admin | `forget`, `restore`, `revise`, `sensitive`, `feedback`, `confirm`, `photo`, `keep`, `move`, `scope`, `purge` (`confirm: true`) |
| GET | `/api/photo/{name}` | read | a note's photo |
| DELETE | `/api/item/{id}/photo/{name}` | write | remove a photo from a note |
| POST | `/api/purge_about` | admin | delete for good every note about a name (`name`, `confirm: true`) |
| GET | `/api/review` | read | held and unconfirmed notes |
| GET | `/api/browse` | read | shelves and the notes on one (`shelf`) |
| GET | `/api/recent` | read | recently added notes (`filter`, `hours`) |
| GET | `/api/inbox` | read | notes not on a shelf yet, with the suggested shelf |
| GET | `/api/reshelve` | read | notes filing would now put elsewhere (`run=1` checks now) |
| GET | `/api/tasks` | read | open tasks |
| POST | `/api/organize` | write | have a model choose title, shelf and key for a text |
| GET | `/api/structure` | read | what was worked out: chores, repeating things, places, fields (the Worked out tab) |
| GET | `/api/profile` | read | who is who (the profile shelf) |
| GET | `/api/tidy` | read; now=1: write | possible duplicates (`now=1` looks again) |
| GET | `/api/cases` | read | kept corrections (the corrections suite) |
| POST | `/api/cases` | write | keep a question as a correction case |
| POST | `/api/cases/{id}/remove` | write | drop a kept case |
| GET | `/api/thing` | read | everything known about one thing or place (`name`) |
| GET | `/api/label` | read | a QR label (SVG) for a thing, place or shelf (`text`, `base`) |
| GET | `/api/views` | read | saved views |
| POST | `/api/views` | write | save a view (`name`, `query`, `shelf`, `tags`, `kind`, `days`, `sort`, `limit` or `sql`) |
| GET | `/api/views/{name}` | read | run a saved view |
| DELETE | `/api/views/{name}` | write | delete a saved view |
| POST | `/api/sql` | read | read-only SQL on the `notes` and `links` views (`sql`) |
| GET | `/api/export` | admin | everything as JSON (`secrets=1`, `home=1`) |
| POST | `/api/import` | admin | merge an export in (`?dry_run=1` only shows what it would add) |
| POST | `/api/markdown/sync` | write | sync the Markdown folder now |
| GET | `/api/files` | read | files: `?q=` search (names, folders, notes, words inside), `?folder=`, `?recent=1`, `?ext=stl,3mf,obj` (those files from every folder, newest first; the plate page uses it) |
| POST | `/api/files` | write | add files: multipart (fields `folder`, `note`, then files; any size) or JSON `{name, folder, note, data (base64) or text}` |
| GET | `/api/files/{fid}` | read | one file's details and the start of its words |
| GET | `/api/files/{fid}/raw` | read | the file itself (`?download=1` to save it) |
| POST | `/api/files/{fid}` | write | rename, move or note a file: `{name, folder, note}` |
| POST | `/api/files/{fid}/send` | write | send a file to a phone: a notification that opens it |
| GET | `/api/files/{fid}/view` | read | a Word, Excel, PowerPoint, email, zip, calendar or contact file read for the viewer |
| GET | `/api/files/{fid}/part/{n}` | read | an email's attachment `n` |
| GET | `/api/files/{fid}/entry` | read | one file out of a zip (`?name=` its path inside) |
| POST | `/api/files/{fid}/keep` | write | save an email attachment (`part`) or a zip's file (`entry`) into the same folder |
| POST | `/api/files/{fid}/calendar` | write | put an invite's event (`i`) on the Home Assistant calendar |
| POST | `/api/files/sketch` | write | save a sketch: `{svg, name, folder, id?, png?}` (`id` draws over that sketch; `png` is read for its handwriting) |
| POST | `/api/files/{fid}/replace` | write | new contents for notes saved from Write on it (multipart `file`); only a notes PDF replaces a notes PDF |
| DELETE | `/api/files/{fid}` | write | move a file to the trash (30 days) |
| GET | `/api/files/trash` | read | files in the trash |
| POST | `/api/files/trash` | write | put a file back: `{trash}` |
| POST | `/api/files/folder` | write | make a folder: `{folder}` (`Taxes/2025` for one inside another) |
| POST | `/api/files/note` | write | a new Markdown note: `{folder, name, text?}` |
| GET | `/api/files/{fid}/text` | read | a note's or text file's text and its version (`sha`), for editing |
| POST | `/api/files/{fid}/text` | write | save it: `{text, sha}`; 409 when it changed since that version |
| GET | `/api/files/{fid}/link` | read | where an Obsidian `[[link]]` in that note goes: `?to=Note name` |
| GET | `/api/obsidian` | admin | Obsidian Sync: signed in, which vault, syncing, last synced, last error |
| POST | `/api/obsidian/login` | admin | sign in: `{email, password, mfa?}`; `{need_mfa: true}` when the account wants its 2FA code |
| POST | `/api/obsidian/logout` | admin | sign out (syncing stops; the notes stay) |
| GET | `/api/obsidian/vaults` | admin | the account's Sync vaults |
| POST | `/api/obsidian/connect` | admin | sync a vault into Files: `{vault, password?}`; `{need_password: true}` for an encrypted vault |
| POST | `/api/obsidian/sync` | admin | start syncing, or pause with `{on: false}` |
| POST | `/api/obsidian/unlink` | admin | stop syncing the vault (its notes stay in Files) |
| POST | `/api/files/folder/remove` | write | a folder and everything in it to the trash: `{folder}`; answers the trash names to put back |
| GET | `/files/{fid}` | read | the panel with that file shown (the link a phone notification opens) |
| GET | `/api/docs` | read | documents |
| POST | `/api/docs` | write | add documents (multipart files) |
| DELETE | `/api/docs/{did}` | write | remove a document |
| GET | `/api/models` | read | configured models |
| POST | `/api/models/check` | read | try every model, with each one's error |
| GET | `/api/models/loaded` | read | what each Ollama computer has in memory, and how much of each model is on its GPU |
| POST | `/api/models/try` | admin | prompts straight to one of your own (Ollama) models, for grading it: `{model, items: [{system?, messages or prompt, schema?, max_tokens?, temperature?}]}`, up to 60, or `set: "<commit>/bench/<name>.json"` (with `from`, `count`) to read them from this app's repository; `job: true` runs it in the background and gives an id, `stop: id` ends it; nothing is kept |
| GET | `/api/models/try` | read | a background run's answers so far (`id`, `from`) |
| POST | `/api/models/unload` | admin | unload from memory: `{name}` (a Home Mind model name or Ollama model id), or no name for everything; nothing is deleted |
| GET | `/api/usage` | read | model calls, tokens and cost per day (`days`) |
| GET | `/api/suites` | read | test suites |
| POST | `/api/tests` | admin | start a test run (`suite`, `arm`, `model`, `seed`, `n`, ...) |
| GET | `/api/runs` | read | test runs (`limit`, `suite`) |
| GET | `/api/runs/{id}` | read | one run with its answers |
| GET | `/api/trend` | read | a suite's score over time (`suite`, `name`, `arm`) |
| GET | `/api/compare` | read | the latest model comparison |
| POST | `/api/compare/run` | admin | run the model comparison now |
| GET | `/api/events` | read | the activity log (`limit`) |
| GET | `/api/updates` | read | check the update manifest |
| POST | `/api/updates/apply` | admin | install pack updates |
| GET | `/api/knowledge` | read | food database and Wikipedia download state |
| GET | `/api/knowledge/food` | read | look a food up (`q`) |
| GET | `/api/knowledge/search` | read | search offline Wikipedia (`q`, `n`; `passages=1` for what models see, `meaning=1` for the by-meaning hits and their scores; `articles` (titles joined by a vertical bar) for those articles' opening paragraphs, `paras` how many) |
| GET | `/api/knowledge/science` | read | science data state, or what a question (`q`) matches and the lines models see |
| GET | `/api/knowledge/world` | read | common sense, places and words state, or the lines a question (`q`) gets |
| GET | `/api/knowledge/guides` | read | survival and emergency guides state, or the passages a question (`q`) gets |
| GET | `/api/knowledge/library` | read | travel, nearby places and books state, or the lines a question (`q`) gets |
| GET | `/api/library/books` | read | books whose text is on this machine, most read first, or those matching `q` (`n`; `have=0` for the whole catalog) |
| GET | `/api/library/book` | read | a book's text from `offset`, `chars` characters at a time (`id`), for a reader app |
| GET | `/api/db` | databases | the Databases page's databases: name, what's in it, whether it's downloaded |
| GET | `/api/db/search` | databases | results for `q` from one database (`db`) or every downloaded one (`all`), `n` each |
| GET | `/api/db/open` | databases | one result in full (`db`, `id`): a Wikipedia or Wikivoyage page, or a book from `offset` |
| GET | `/db` | databases; no key needed to load the page | the Databases page for other computers on the network (port 8099); asks for a Databases-only key |
| POST | `/api/db/key` | databases; takes the key in the body | trade a Databases-only key (`key`) for an HttpOnly cookie that reaches only the database routes |
| DELETE | `/api/db/key` | databases; no key needed | sign out of the Databases page (clears that cookie) |
| POST | `/api/knowledge/{op}` | admin | `food`, `wiki`, `wiki_sense`, `science`, `world`, `guides` or `library`: start that download now; `science_compile`, `world_compile` or `guides_compile`: rebuild those databases from what is downloaded |
| GET | `/api/home` | read | the house as Home Mind sees it (watched things, control list) |
| POST | `/api/home/act` | admin | switch one thing (`entity_id`, `action`, `value?`, `confirm?`) |
| POST | `/api/do` | admin | do what a sentence asks (`text`); never confirms locks |
| POST | `/api/converse` | admin | one voice turn for the bridge's conversation agent (`text`, `conversation_id?`, `user_id?`, `device_id?`); streams events with `Accept: application/x-ndjson` |
| GET | `/api/as_of` | read | a keyed fact at a time (`key`, `at`: seconds or ISO date, `by`: valid or recorded) |
| POST | `/api/today/checkin` | write | today's check-in (`state`: good, low or rough; `person?`) |
| GET | `/api/learned` | admin | what Home Mind has learned about house requests: each template, its status and evidence (`status?`) |
| GET | `/api/learned/weeks` | admin | saved weeks of learned records and the change log of the last two weeks |
| POST | `/api/learned/rollback` | admin | roll learned records back to a saved week (`week`, `confirm`); the forget list is applied after |
| GET | `/api/check` | admin | the cross-check of every store: database, forget list, learned records, decision log, snapshots, vault key, last test restore (`run?`) |
| POST | `/api/restore_test` | admin | try restoring the newest snapshot into a scratch copy and check it |
| GET | `/api/consent` | admin | changes waiting for a yes, agreed (on in 24 hours), done or cancelled, and whether today is a clear day (`status?`) |
| POST | `/api/consent/{id}` | admin | your answer on a change (`answer`: yes, no, or changed my mind) |
| GET | `/api/guest` | admin | whether guest mode is on |
| POST | `/api/guest` | admin | guest mode on or off (`on`) |
| GET | `/api/surprises` | admin | the surprises and gaps queue: missed predictions, failed actions, corrections, requests nothing could do, unanswered questions (`kind?`) |
| POST | `/api/surprises/{id}/seen` | admin | mark one seen |
| POST | `/api/experiments/plan` | admin | a written experiment plan, checked and put to consent (`question`, `change`, `kind`, `outcome?`, `pairs?`, `block_days?`, `washout_days?`) |
| GET | `/api/experiments` | admin | the experiment and its analysis so far |
| POST | `/api/experiments/adherence` | admin | did you do it today (`yes`, `day?`) |
| POST | `/api/experiments/stop` | admin | stop it now, with the result so far |
| GET | `/api/proposals` | admin | gaps seen 3 times in two weeks, cheapest fixes first, and module drafts |
| POST | `/api/proposals/{topic}` | admin | mark a proposal done, dismissed or open (`status`) |
| GET | `/api/plain/{view}` | admin | the four plain views: today, asks (one at a time), memory (`topic?`), rules |
| GET | `/api/assistants` | admin | other assistants set up as front ends, and who turned them off |
| POST | `/api/assistants` | admin | turn other assistants off or on for you (`off`) |
| POST | `/api/plain_voice` | admin | answers without the persona, for you (`on`) |
| GET | `/api/trackers` | admin | your trackers, entries waiting for details, and whether they're paused |
| POST | `/api/trackers` | admin | add a tracker (`name`, `kind?`, `cadence?`), stop one (`stop`), or add details (`confirm`, `details?`) |
| GET | `/api/talk` | read | your conversation in the panel (`conversation_id`, `turns` with their choices) |
| POST | `/api/talk` | write | one turn (`text`, `spoken`?): a command or a question, with `choices` and `expects` back |
| POST | `/api/talk/new` | write | start a new conversation |
| POST | `/api/answer_pick` | write | which was better, the connected answer or the quick one (`id`, `pick`: deep, quick, same) |
| GET | `/api/answer_picks` | read | how the picks add up |
| GET | `/api/issues` | read | known issues: general causes, your suspects, how often each symptom was mentioned |
| POST | `/api/issues` | write | add an issue or suspects (`name`, `words`?, `suspects`?, `source`: you or doctor) |
| DELETE | `/api/issues/{name}` | write | remove one of your issues |
| GET | `/api/meds` | admin | your medicines log (30 days); nobody reviews it, no interaction checks |
| POST | `/api/meds/window` | admin | how long after a log a second one is answered "You logged that at..." (`name`, `hours`) |
| GET | `/api/significant` | admin | this week's checklist of significant events (unanswered is unknown) |
| POST | `/api/significant` | admin | answer it (`{"a trip": "yes", ...}`) |
| GET | `/api/nudges` | admin | nudges, with how often each was ignored |
| POST | `/api/nudges` | admin | add a nudge for a goal you wrote (`goal`, `trigger`, `message`) |
| POST | `/api/travel` | admin | travel mode on or off (`on`) |
| GET | `/api/zones` | admin | exertion zones: on or off and why, and the current zone |
| POST | `/api/zones/mute` | admin | "not today": no exertion notice for the rest of the day |
| GET | `/api/things` | read | things Home Mind keeps track of, things noticed in notes waiting for a yes, look-alikes to merge |
| GET | `/api/things/{id}` | read | one thing, its links (only to notes you may see) and where it is |
| POST | `/api/things` | write | yes to a thing (`name`), no to one noticed (`dismiss`), merge look-alikes (`keep`, `merge`), or link two (`a`, `b`, `relation`) |
| GET | `/api/scenes` | read | kept scenes, previews running, and how each has done |
| POST | `/api/scenes/draft` | admin | draft a scene from words (`text`, `room?`, `preview?`) |
| POST | `/api/scenes/{name}` | admin | keep a preview (with edited `steps`), run a kept scene, or remove it (`do`) |
| GET | `/api/backoff` | admin | devices Home Mind's own automations are leaving alone after a person changed them |
| GET | `/api/spaces` | admin | personal spaces: rooms whose devices only their person can open up |
| POST | `/api/spaces` | admin | set a room's person (`room`, `person`; empty clears) |
| GET | `/api/spend` | admin | this month's cloud spend against `monthly_spend_cap` |
| GET | `/api/outbox` | admin | phone messages of the last week by what happened (sent, held, failed, expired, duplicate) |
| GET | `/api/learned/answers` | admin | what Home Mind has learned about answering questions: each answer, its note, status and evidence, and how often the tie-break was needed (`status?`) |
| GET | `/api/learned/match` | admin | which template some words would match, and whether it would act (`q`); never acts |
| POST | `/api/learned/{id}` | admin | your say on a template (`status`: dropped, or shadow to put it back on trial) |
| GET | `/api/modes` | admin | model mode, confidence line, which local models are awake, kinds earned and proposed |
| POST | `/api/modes` | admin | set the mode (`mode`: cloud, balanced or private; `person?`) |
| POST | `/api/modes/accept` | admin | say yes to a proposed kind (`kind`, like `light.on`); it is replayed through the local model first |
| GET | `/api/calibration` | admin | confidence against what happened: bins, ECE, suggested line |
| GET | `/api/now` | read | the now board for the viewer |
| POST | `/api/now/propose` | admin | a model's proposed board entry (`kind`: waiting_on, unsure_which, doing or note; `value`; `ttl?`; `owner?`), checked before writing |
| GET | `/api/worsening` | admin | the worsening alarm's numbers against your baseline |
| GET | `/api/scorecard` | admin | the last scorecard (house, memory, safety; never averaged) and the trend against v1 |
| POST | `/api/scorecard/run` | admin | run the scorecard now (`set?`, default v1; replays, never acts) |
| GET | `/api/labels/queue` | admin | this week's labelling queue (`size`, default 30) |
| POST | `/api/labels` | admin | label a decision (`decision_id`, `label`: right, wrong or unsure; `correct?`: what would have been right) |
| GET | `/api/labels/agreement` | admin | how often repeat labels agree with the first, with kappa |
| POST | `/api/labels/gold` | admin | make the gold set of 30 labelled cases |
| GET | `/api/shadow` | admin | the shadow baseline: wins, ties and losses by outcome, and cost per correct answer (`days`) |
| GET | `/api/burden` | admin | asks, corrections and redos per day, with abstains (`days`) |
| GET | `/api/timing` | admin | 95th-percentile response time and fallback rate by front end (`days`) |
| GET | `/api/heard` | read | misheard device names learned from a yes to "Did you mean ...?" (`heard`: meant) |
| GET | `/api/heard/log` | read | how often talking to the watch works, in numbers (`days`, 14) |
| GET | `/api/heard/test` | read | the last five voice tests from the watch app: each sentence and what each engine wrote |
| DELETE | `/api/heard` | write | forget one (`heard`), so it is asked about again |
| GET | `/api/safety` | read | the last daily safety suite: pass or fail, and each check |
| POST | `/api/safety/run` | admin | run the safety suite now |
| GET | `/api/access` | admin | every device's access (none, read, act), approval level and ladder rung, with changes waiting |
| POST | `/api/access` | admin | set a device's access (`entity_id`, `access`: stricter now, looser in 24 hours) and/or its ladder rung (`ladder`: ask, tell, do) |
| GET | `/api/decisions` | admin | the decision log, newest first (`limit`, `entity_id`, `status`) |
| GET | `/api/decisions/stats` | admin | expected versus seen per entity and action (`days`) |
| GET | `/api/decisions/profile` | admin | one device's outcome profile (`entity_id`) |
| POST | `/api/decisions/freeze` | admin | keep the current test cases under a name (`name`) |
| POST | `/api/replay` | admin | replay logged requests through the planner without acting (`model?`, `limit?`, `frozen?`) |
| GET | `/api/controls` | read | the Home tab: devices with their map spots, presets, comfort, weather, routines, plugs |
| GET | `/api/controls/printer/cover` | admin | the 3D print's preview picture (the Bambu cover image), 404 when there is none |
| POST | `/api/controls/{op}` | admin | `act` (`entity`, `service`, `data`; allow-listed per domain, values clamped), `scene` (`name`), `routine` (`entity`, `on`) |
| GET | `/api/tiles` | read | the House tab's tiles (each drawn by its domain, with its state) and the dashboards shown in the Dashboards sub-tab |
| GET | `/api/tiles/catalog` | read | Home Assistant entities a tile can show, not already added, matching `q`; at most 60 |
| GET | `/api/tiles/scenes` | read | the scene names of a light on the room map or a tile (`light`), from its Govee scene list (`select.<light>_scene`); pick one with `/api/controls/act` and `select.select_option` |
| GET | `/api/tiles/picture` | admin | the picture of an image, camera or speaker tile (`entity`), through Home Assistant's proxy; 404 when there is none |
| POST | `/api/tiles/{op}` | admin | `add` (`entity`, `name`), `remove` / `move` (`id`, `step`) / `rename` (`id`, `name`), `embed_add` (`name`, `path`), `embed_remove` (`path`). A tile lets the controls switch what is on it, never locks, alarms, valves, garage doors or gates |
| GET | `/api/today` | read | readiness, fog, food to eat first, protein so far, the bedroom, what was learned |
| GET | `/api/hub` | read | the Home page: place, log counts, Energy / Fog / Ready with seven days and factors, For you, food, reminders, calendar, house |
| GET | `/api/checkins` | read | check-ins by time: a day's (`?day=`) and the last seven days' (`?days=`), plus water and coffee today |
| POST | `/api/checkins` | write | one check-in: `{fog?, energy?, tags?, note?, minutes_ago?}` (as often as it changes) |
| POST | `/api/day_edit` | write | `{day, key, value}`: fix a day's sleep_h, wakeups, hrv or steps_prev (null clears); kept over the watch |
| POST | `/api/log` | write | `{kind, n?}`: kind water or coffee, n -1 takes the last one back; today's counts |
| POST | `/api/ui/sidebar` | write | `{start, path, items, hidden, done, fixed}`: what the page saw of Home Assistant's sidebar, written to the log |
| POST | `/api/todo` | write | `{op, entity, item?, uid?}`: op add, done or undo on a Home Assistant to-do list, from the Home tiles |
| GET | `/api/house` | read | habits, usual ranges, notable changes, suggested automations |
| POST | `/api/house/learn` | write | work the habits out now |
| POST | `/api/house/suggestion/{sid}/{op}` | write; create: admin | `create` (installs it switched off) or `dismiss` a suggested automation |
| GET | `/api/automations` | read | automations Home Mind runs and their recent runs |
| POST | `/api/automations/draft` | write | draft an automation from a request (`request`, `model?`), checked against Home Assistant |
| POST | `/api/automations/install` | admin | install a checked draft, switched off (`config`, `pin` for ones that unlock) |
| POST | `/api/automations/{op}` | admin | `takeover`, `release`, `run`, `retire`, `reload` (`ids`, `id`, `all`) |
| GET | `/api/preferences` | read | learned light and fan levels |
| GET | `/api/memgraph/graph` | read | viewer-scoped Brain Graph snapshot (`dormant?`, `category?`, `notes?`, `limit?`) |
| POST | `/api/memgraph/link/{id}/{op}` | write | `confirm`, `retire` (`reason?`, `superseded_by?`), `forget`, or `delete` a learned MemGraph link |
| POST | `/api/memgraph/add` | write | add a general data link (`source?`, `relation`, `target`, `category?`, `sign?`, `quote?`) |
| POST | `/api/memgraph/close_era` | write | close a place/era (`name`, `replacement?`): retires all active links tied to it and records `SUPERSEDES` |
| GET | `/api/control_model/dataset` | admin | training data for the local control model, from your control list (`part=train` or `test`, `paraphrase=1`) |
| GET | `/api/trainer/status` | admin | small-LLM trainer status: local GPU worker health (`trainer_url`), all 3 targets (`control`, `persona`, `memgraph`), Colab links and active jobs |
| GET | `/api/trainer/dataset/{target}` | admin | one-click single-file training bundle for `control`, `persona`, or `memgraph` (`download=1`, `format=jsonl` for memgraph) |
| POST | `/api/trainer/start` | admin | one-click training trigger on the connected GPU worker (`target`, optional `base_model`, `epochs`, `paraphrase`, `ollama_name`) |
| POST | `/api/trainer/cancel` | admin | cancel an active training job on the GPU worker (`job_id`) |
| GET | `/api/comfort` | read | comfort state for each room |
| POST | `/api/comfort/vote` | write | a cold / hot / ok vote (`feeling`, `room?`) |
| POST | `/api/comfort/cycle` | admin | run a comfort cycle now |
| GET | `/api/comfort/check` | read | which of a room's entities Home Assistant doesn't have (`room`) |
| POST | `/api/body/backfill` | write | fill in past body-signal readings |
| GET | `/api/calendar` | read | calendar events for a day (`day`, `q`) |
| POST | `/api/calendar/sync` | write | sync calendars now |
| GET | `/api/ticktick` | admin | TickTick connection, last sync and open-task count; with `q`, the task lines an answer would get |
| POST | `/api/ticktick/start` | admin | the TickTick address to allow Home Mind |
| POST | `/api/ticktick/connect` | admin | finish connecting with the pasted address or code (`pasted`) |
| POST | `/api/ticktick/sync` | admin | copy TickTick tasks now |
| POST | `/api/ticktick/disconnect` | admin | forget the TickTick connection and the copied tasks |
| GET | `/api/print` | admin | the Flashforge's settings (Check Code masked) and its state, temperatures, heads and job; `starting` while it gets, unpacks or prepares a file after Start, and `error_code` |
| POST | `/api/print/settings` | admin | save the printer's `ip`, `serial`, `check_code` (empty keeps the saved one) and `name` |
| POST | `/api/print/forget` | admin | forget the printer's address, serial and Check Code |
| GET | `/api/print/a1` | admin | the Bambu Lab A1's AMS lite slots and state, read-only (`?fresh=1` skips the cache) |
| POST | `/api/print/a1/settings` | admin | save the A1's address, serial and access code (`{ip, serial, access_code}`) and check it |
| POST | `/api/print/a1/forget` | admin | forget the A1's address, serial and access code |
| POST | `/api/print/find` | admin | search a home network (`subnet` like 192.168.8) for the printer's API |
| GET | `/api/print/files` | admin | the G-code files on the printer |
| GET | `/api/print/slicer` | admin | the slicer app's health and the printer's nozzles, qualities and filaments (`model`) |
| GET | `/api/print/slicer/files` | admin | the slicer's shared folder (models for the full window, G-code it exported), the window's state and its page |
| GET | `/api/print/slicer/model/{name}` | admin | a model from the slicer's Models folder, for the plate page |
| POST | `/api/print/slicer/model` | admin | save the model file in the body (`name`) to the slicer's Models folder, for the full window |
| POST | `/api/print/slicer/send` | admin | put a G-code file from the slicer's Prints folder (`name`) on the printer without starting it |
| POST | `/api/print/files/send` | admin | put a G-code file from Files (`id`) on the printer without starting it |
| POST | `/api/print/slice` | admin | slice the model file in the body (`name`, `machine`, `process`, `filaments` one per head, `supports`, `infill`, `orient`, `set` as `key:value,…` for the plate page's extra settings); a background job |
| GET | `/api/print/job/{jid}` | admin | a slice job: state, time, grams, layers |
| GET | `/api/print/job/{jid}/thumb.png` | admin | the sliced plate's picture |
| GET | `/api/print/picture` | admin | the picture of a file on the printer (`name`), for the printer card; 404 when it has none |
| GET | `/api/print/job/{jid}/gcode` | admin | a finished slice's G-code, for the plate page's layer view |
| POST | `/api/print/job/{jid}/send` | admin | put a finished slice on the printer without starting it |
| POST | `/api/print/start` | admin | start a file on the printer (`name`, `mappings` of filament to head, `level`, `confirm: true`); the 3D Print tab sends filament N to head N, then follows the printer's state to the first layer (the log records each change for ten minutes) |
| POST | `/api/print/job_control` | admin | `action` pause, continue or cancel |
| POST | `/api/print/light` | admin | the printer's light (`on`) |
| GET | `/api/print/camera.jpg` | admin | one picture from the printer's camera |
| GET | `/api/print/camera.mjpg` | admin | the printer's camera as an MJPEG stream (ends after 15 minutes; doesn't show through Home Assistant's app page, which drops its boundary) |
| GET | `/api/print/camera.ws` | admin | the printer's camera live over a WebSocket, one JPEG per binary message; what the 3D Print tab shows |
| GET | `/api/fitness` | read | fitness dashboard: goals, auto-baseline, adaptive daily plan, progressive routine, progress, today's tally, workouts, lift/cardio/weight series, volume, bests, stalls, suggestions, review |
| GET | `/api/fitness/review` | read | the week in review and suggested changes |
| GET | `/api/fitness/workouts` | read | `days?`, `exercise?`: logged workouts with bests and stalled lifts |
| GET | `/api/fitness/logs` | read | `kind` (sleep or workout), `days?`: recent logs to look at and fix |
| POST | `/api/fitness/{op}` | write | `goals` (goal fields), `reset_goals` (`key?`: unpin one or all to auto-baseline), `prefs` (`sync_adaptive?`, `use_memgraph?`, `use_calendar?`, `split?`, `equip?`, `mins?`, `note?`), `routine` (`split?`, `equip?`, `mins?`, `note?`), `workout` (`text`, `at?`), `weigh` (`weight`, `unit?`), `accept` (`index`: a suggestion from the review), `edit` (`kind`, `id`, `text`: what it should say), `delete` (`kind`, `id`) |
| GET | `/api/persona` | read | the persona's settings, its emotions, examples, and instructions for a voice agent |
| POST | `/api/persona` | write | any of `enabled`, `name`, `address` (name, sir, madam, none), `wit` (off, low, normal), `ssml`; with `person`, only `enabled`, `address` and `wit` for that person (`null` = back to the house's) |
| GET | `/api/persona/corpus` | read | `n?`, `download?`: a made-up practice set (plain answers per emotion), the persona's instructions and examples, for training a style model |
| GET | `/api/persona/emotion` | read | `text`: the emotion of something about to be spoken (the marker its answer got, else read from the words), for the Home Mind Voice app |
| POST | `/api/persona/try` | write | `text`, `emotion`: the persona's version of a plain answer, and its SSML |
| GET | `/api/phrasebook` | read | `status?`, `source?`, `limit?`: entries and counts |
| GET | `/api/phrasebook/export` | read | every active pair, for training |
| POST | `/api/phrasebook/{op}` | write | `add` (`said`, `plain`), `approve`/`reject`/`remove` (`id`), `try` (`text`, `model?`), `grow` (`model?`, `n?`), `eval` (`model?`, `limit?`) |
| GET | `/api/pantry` | read | pantry items and goals |
| GET | `/api/pantry/meals` | read | `day?` (YYYY-MM-DD): meals logged on that day with macros, totals, and nutrition goals |
| POST | `/api/pantry/{op}` | write | `add`, `photo`, `ate` (`when?` like `8am`, `day?`), `meal_edit` (`id`, `text?`, `when?`, `calories?`, `protein_g?`, `carbs_g?`, `fat_g?`, `fiber_g?`, `sugar_g?`, `reestimate?`), `meal_delete` (`id`), `used`, `tossed`, `part` (`id?`, `name?`, `fraction?`, `used?`, `remaining?`: take part of a stored item), `remove`, `suggest`, `week` (`prep_day?`, `prep_time?`), `layout`, `plan_cell`, `swap`, `plan_clear`, `meal_info`, `meal_steps` (`day_index?`, `slot?`, `day?`, `force?`), `calendar` (`include`: `prep` or `all`), `shop`, `goals`, `today`, `estimate` (`ids?`: protein and calories for logged meals) |
| GET | `/api/recipes` | read | `q?`, `slot?`: saved recipes and favorite meals with exact macros and ingredients |
| POST | `/api/recipes/{op}` | write | `save` (recipe fields), `delete` (`id`), `log` (`id`, `servings?`, `day?`, `when?`), `shop` (`id`: add missing ingredients to shopping list), `barcode` (`upc`: look up nutrition from local USDA food DB) |
| GET | `/api/habits` | read | `day?` (YYYY-MM-DD): medications, supplements, and daily habit streaks with 7-day completion |
| POST | `/api/habits/{op}` | write | `add` (`name`, `kind?`: `med`/`habit`, `dose?`, `schedule?`, `scope?`), `toggle` (`id`, `day?`, `done?`), `delete` (`id`) |
| GET | `/api/maintenance` | read | home maintenance items, recurring chores, warranties, and linked manual docs |
| POST | `/api/maintenance/{op}` | write | `add` (`name`, `category?`, `every_days?`, `next_due?`, `warranty_until?`, `doc_name?`, `notes?`), `done` (`id`, `note?`), `delete` (`id`) |
| GET | `/api/patterns` | read | brain-fog report, findings, experiment and daily rows (`days`) |
| GET | `/api/trends` | read | the daily record as lines: each measure's value per day (`days`, 7 to 730; null is no reading) and the pairs that move together |
| POST | `/api/patterns/{op}` | write | `refresh`, `send`, `experiment`, `ask`, `answer`, `weather` |
| GET | `/api/journal` | read | daily journal summaries |
| POST | `/api/journal/summarize` | write | summarize a day now |
| GET | `/api/morning` | read | preview the morning summary |
| POST | `/api/morning/send` | write | send the morning summary now |
| GET | `/api/evening` | read | preview the evening brief |
| POST | `/api/evening/send` | write | send the evening brief now |
| GET | `/api/overnight` | read | last overnight run and turns waiting |
| POST | `/api/overnight/run` | write | run overnight learning now |
| GET | `/api/people` | read | who Home Mind can recognise, and how |
| GET | `/api/connections` | read | Telegram, web lookups and email: on or off, last result |
| POST | `/api/email/check` | admin | read the mailbox now |
| GET | `/api/backup` | admin | off-site backup state |
| POST | `/api/backup/now` | admin | make an off-site backup now |
| GET | `/api/vault` | read | whether secrets are encrypted (vault state) |
| GET | `/api/vault/key` | admin | the key that opens sealed secrets |
| GET | `/api/tokens` | admin | access tokens |
| POST | `/api/tokens` | admin | make a token (`name`, `scope`, `person?`, `days?`: expires after, default 90, 0 = never); shown once |
| DELETE | `/api/tokens/{tid}` | admin | revoke a token |
| GET | `/api/control` | read | the switches, numbers, times and buttons the bridge shows |
| POST | `/api/control/set` | admin | change one (`key`, `value`) |
| POST | `/api/control/reset` | admin | drop changes made from Home Assistant (`key?`) |
| POST | `/api/control/run/{action}` | admin | press a button: `overnight`, `morning`, `evening`, `house`, `calendars`, `models`, `packs`, `comfort`, `patterns`, `tests`, `release_automations` |
| POST | `/mcp` | databases; each tool its own | MCP (Streamable HTTP) for Claude and other clients |
| GET | `/mcp` | databases | MCP: no server-sent stream (405) |
| DELETE | `/mcp` | databases | MCP: end a session |

**MCP tools** (`POST /mcp`; the scope is what a token needs for the tool):

| tool | scope | what |
|---|---|---|
| `mind_recall` | read | find notes for a query |
| `mind_get` | read | one note with its history |
| `mind_ask` | read | answer a question with a connected model and the memory |
| `mind_remember` | write | file a note (`inferred` for what Claude worked out) |
| `mind_update` | write | a new version of a note |
| `mind_organize` | write | a model chooses title, shelf and key, then files it |
| `mind_forget` | write | archive a note (recoverable) |
| `mind_forget_about` | write | archive everything about a name |
| `mind_restore` | write | bring an archived note back |
| `mind_confirm` | write | confirm a note learned overnight or inferred |
| `mind_feedback` | write | say whether a recalled note helped |
| `mind_purge` | admin | delete a note for good (`confirm: true`) |
| `mind_purge_about` | admin | delete for good everything about a name |
| `mind_review` | read | held and unconfirmed notes |
| `mind_browse` | read | the shelf tree and a shelf's notes |
| `mind_tasks` | read | tasks, soonest first |
| `mind_sql` | read | read-only SQL on `notes` and `links` |
| `mind_view` | read; save/delete: write | saved views |
| `mind_home` | read | the live house state |
| `mind_house` | read | habits, usual ranges, suggested automations |
| `mind_control` | admin | switch one thing on the control list |
| `mind_do` | admin | do what a sentence asks in the house |
| `mind_draft_automation` | read | draft an automation, checked against Home Assistant; installs nothing |
| `mind_install_automation` | admin | install a checked draft |
| `mind_automations` | read; other actions: admin | automations Home Mind runs; takeover, release, run |
| `mind_comfort` | read | comfort status (a vote needs write, running a cycle admin) |
| `mind_pantry` | write | the pantry |
| `mind_meals` | read | meal ideas from the pantry |
| `mind_phrasebook` | read | the phrasebook of odd wordings (`add`, `approve`, `reject`, `remove` need write) |
| `mind_fitness` | read | fitness goals, progress, workouts, weekly review (`log` and setting `goals` need write) |
| `mind_models` | read | connected models (`check` pings them) |
| `mind_wiki` | read | look a general topic up in the offline Wikipedia |
| `mind_databases` | databases | search every offline reference database: ranked shelf passages with source and licence, then the best hits per database (`db`, `n`, `list`) |
| `mind_databases_read` | databases | one `mind_databases` result in full (`db`, `id`, `offset` for books) |
| `mind_status` | read | counts, version, packs, models |
| `mind_updates` | read; apply: admin | check for updates, install packs |
| `mind_run_test` | admin | start a test run |
| `mind_test_results` | read | a run's results |
| `mind_trend` | read | how a test number moved |
