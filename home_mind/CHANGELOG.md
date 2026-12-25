# Changelog

## 0.92.3

- **The voice test's results are kept.** The watch app (7.3) can have you read 15 short sentences, and gives each recording to both speech-to-text
  engines. What they wrote is kept here for the last five tests (`GET /api/heard/test`); the recordings go to Home Assistant's media folder.

## 0.92.2

- **"On" heard as "off".** Told by voice to turn off something that's off already, it still sends the off, and then asks: "The Desk is already
  off. Did you mean on?" A yes turns it on. The same for a bare "Turn off." when what you usually mean is off already. In a real log,
  nearly every spoken command changed something, so one that changes nothing was probably misheard.

## 0.92.1

About being misheard: ten days of a real watch had 27 tries, of which 13 did what was asked and 11 came back from speech-to-text blank.

- **"Turn off." and nothing more** is asked about at once ("Turn off what?"), and the name alone finishes it. It was looked up in the notes and
  the encyclopedia for 11 seconds. When one device is what you nearly always mean, or you've just switched one, that one is offered by name.
  A yes does it; nothing is done without one. The same goes for "turn off this" and "turn it off".
- **A lost verb:** "then on desk" or "curn on the lamp" is asked about ("Did you mean turn on the Desk?"). "Turn off, desk" is understood.
- **"When is the thing with the rock climbers?"** finds an entry with a longer name ("Rock Climbers Winter Supper"). It was found, and dropped
  for having more words than were asked.
- **How often talking works:** the watch app (7.2) reports each try in numbers: heard or blank, how loud, how long, which engine. Never the
  sound or the words. `GET /api/heard/log` adds it up.
- Someone who stops listening before the answer is no longer logged as an error.

## 0.92.0

Found by comparing a month of a real house with what Home Mind had recorded about it.

- **The heater as you set it teaches the comfort target.** It learned only from cold/hot votes, and ignored every temperature set in the
  panel or by voice. On 39 real settings, each predicted from the ones before it, the average miss went from 4.0 to 1.8 degrees. One
  that's changed again within 45 minutes doesn't count, and a setting by hand stands for up to three hours. Nothing new is switched on.
- **Far too hot, the heater goes off.** With the room more than 3 degrees over its limit for half an hour, comfort control switched itself off
  and left the heater running.
- **Sleep:** the night is the largest number the watch sent that morning (it sent an early one again, over the right one), and a
  night from days ago is no longer shown as last night when the watch was off.
- **The check-in lets you be.** Unanswered three days in a row, the fog question comes once a week, not twice a day, until you answer.
- **Automation ideas:** an automation that's switched off no longer keeps its devices from being suggested.

## 0.91.1

A bug hunt: 123 found, each shown failing on 0.91.0 first (`tests/test_hunt_words.py`, `test_hunt_house.py`, `test_hunt_more.py`).

- **Reminders keep their time.** "In 20 minutes", "at 3 p.m.", "at noon", "tonight", "tomorrow morning", "at 5", "on the 1st", "12/20" and
  "5 March" were dropped or left in the text; "the day after tomorrow" was a day early; "8am" said in the afternoon was filed as this
  morning. "Set a reminder" works. "When I get home" waits until you do. "Remind me where I parked" is a question, not a to-do.
- **"Done" only when it was.** Reminders, shopping, calendar, timers, automations, comfort control, away mode and the microphones said it
  had worked when Home Assistant had refused.
- **Timers:** a second timer no longer restarts the first, "cancel the pasta timer" leaves the laundry one, timers can be paused.
- **Calendar:** "2-3pm" sets the length; events go to a calendar that takes them; "this weekend", "the 15th", "12/25", "last week" are
  understood; a trip shows on every day it lasts.
- **Pantry:** out of apple juice no longer removes the orange juice, 2 eggs no longer empties the dozen, butter doesn't stand for peanut
  butter, halves and dozens add up, "I finished my homework" isn't food, late-told breakfasts are filed at breakfast.
- **Medicines and body:** the time a dose was taken ("an hour ago", "yesterday") and its amount; goals with commas; "bench 135 3x5";
  "my latest weight" is the newest one, not the highest.
- **The symptom log** no longer counts "the app crashed", "need gas", fog outside, "I woke up at 7", "no headache today" or someone else's
  headache as yours. It does count "I can't sleep". "Not a good day" is no longer a good day.
- **Repeats:** "Monday and Thursday", "every weekday", "the first Monday of every month", "every two weeks on Tuesday"; a chore is due on
  its day; "I haven't changed the filter" isn't "changed".
- **Lights and scenes:** "to fifty percent", "to half", "full brightness"; dimming a light that's off doesn't turn it up to 75%; trying a
  scene several times still ends as it began.
- **Private notes** aren't read aloud when two tracked people's whereabouts are unknown (it took unknown as alone).
- **Journal:** what's said after 11:30 PM goes in the next summary, and a missed night is summed up in the morning.
- Device names, mail folders with spaces and blank mails, chores and medicines in answers: smaller fixes, listed in the pull request.

## 0.91.0
**Jeeves and other computers' AI tools can use the Kiwix shelf.**

- **Passages** (new `passages.py`, option `knowledge_shelf_passages`): every shelf page is cut at its headings into
  passages of about 250 words (code kept with the text around it) in one full-text index with BM25 ranking and
  stemming, keyed by book, page and file date. Built inside the download window a book at a time; it saves its
  place every 2,000 pages and picks up there the next night, and starts a book over when a newer copy arrives. User
  and tag pages and near-empty pages are skipped. The System card shows each book's progress and passage count.
- **Jeeves**: at most two passages, and only when most of a question's words are in one and in its title or
  heading. A Q&A passage gives the question's start and the answer that follows. The block says they're community
  answers and guides, not checked facts, and to name the source.
- **MCP for other computers**: two new tools, `mind_databases` (ranked passages with source and licence, then the best
  hits per database; `db` narrows it, `list` gives the keys) and `mind_databases_read` (one result in full). A
  **databases** key can now reach `/mcp` and sees only those two tools. Read and higher keys get them with the rest.
- The 120-a-minute limit applies only to databases keys and the Databases page's cookie (in 0.90.0 it also caught
  other `/mcp` clients).
- **Tests:** `tests/test_passages.py`.

## 0.90.1

Bugs found by reading a week of a running house's logs, then the code the audit hadn't covered.

- **"Turn on the lights" no longer means 5%.** Home Mind learns how bright you like each light, but it also learned from Adaptive
  Lighting and its own quick actions. It now learns only from a level a person set, and leaves out everything learned before,
  so the learned levels start over.
- **"Set heater to 75" works.** "Set the heater" and "set bedroom heater" did; without "the" it looked for a heater called "set
  heater" and did nothing.
- **Timers in words.** "Set a timer for ten minutes" was understood only with digits, and "an hour and 10 minutes" started a
  10-minute timer. "Set time for ten minutes", as a microphone hears it, is a timer too.
- **Fewer false "didn't do what was expected".** A light set to 5% and switched off ten seconds later was reported as a failure.
  Real misses that were found late are now reported; they were skipped.
- **Comfort control** stopped with an error once sleep, HRV or another reading was confirmed to matter and any one vote had been
  given without it. A vote that failed halfway is no longer repeated every minute.
- **Phone messages** are tried until they expire (they were dropped after half an hour without Home Assistant), and one that
  failed in the evening isn't sent in the middle of the night.
- **"How far is it to work?"** gets the minutes the wake alarm allows, said as that, unless a note says more.
- Yesterday's "rough day" no longer carries into the next morning. A streak goes past 90 days. A weigh-in whose weight arrives a
  minute late is filed. Your weight trend isn't used to answer a guest.
- The update check compares with the current version (the published list still said 0.36.1). Home Assistant restarting is one line
  in the log, not a crash report every 10 seconds, and the printer's connection is closed at shutdown.

## 0.90.0
**Kiwix shelf and the Databases page on other computers.**

- **Kiwix shelf** (new `shelf.py`, option `knowledge_shelf`): offline libraries in Kiwix's format, on the Databases
  page with search and a reader that keeps code blocks, headings and steps:
  - **Q&A:** Stack Exchange's 3D Printing, Electrical Engineering, Engineering, Cooking, Home Improvement, Motor
    Vehicle Maintenance, Arduino, Raspberry Pi, Robotics and Amateur Radio sites (CC BY-SA), linked to each
    question online.
  - **Repair guides:** iFixit (about 4 GB; CC BY-NC-SA, personal use).
  - **Textbooks:** LibreTexts Engineering.
  - **Programming docs:** DevDocs' Python, JavaScript, C, C++, Bash and Git sets.
  - About 12 GB together. Each book is the newest file in its Kiwix folder, downloaded inside the download window,
    checked monthly, and swapped in only once the new copy is whole. A book Kiwix doesn't list is an error for that
    book alone. Every result names its source and licence. One System card row per book.
- **The Databases page from other computers** (port 8099): a new token scope, **databases**, reaches only the
  Databases page and its searches (`/db`, `/api/db`, `/api/db/search`, `/api/db/open`): no notes, memories, files,
  controls or MCP tools. Open `http://<Home Assistant's address>:8099/db` and enter the key once; it's kept in an
  HttpOnly, SameSite=Strict cookie, not in the page or the address. Requests that rely on the page or its cookie must
  name this machine (an IP address, a one-word name, a home-network name, or one in the new option `lan_hosts`) and
  come from its own page, so a web page elsewhere can't use a browser on your network to reach it. Database requests
  are limited to 120 a minute per address; 10 wrong keys in 10 minutes lock an address out for 10. The token form
  has the new scope and says where to use it.
- **Tests:** `tests/test_shelf.py` (page text, Kiwix listings, a full build against a stand-in Kiwix server with real
  ZIM files, search and reading, and every access rule above).

## 0.89.0

An outside audit listed 100 problems. Each was checked against the code; the real ones are fixed here, most with a test that
fails on 0.88.1.

- **What can open the house.** A garage door, gate, lock or valve can't be reached around the approval check any more: not by
  running a script directly, through `homeassistant.turn_on`, by naming a room or "all", or from an automation without the PIN.
  A scene that moves a garage door you've set to "none" still asks. A newly found lock takes 24 hours to open up, like any other.
- **Who hears what.** Two people talking in a room count as two, so a private answer isn't read out to both. A guest's token no
  longer gets the day sheet, health patterns, or old conversations, and can't file a note in someone's name. Sleep said aloud,
  "remember privately" and journal notes are personal. A corrected personal note stays personal.
- **What leaves the house.** Private mode for the whole house now works (it was saved and never read). A personal note makes its
  question private. Hosted models are recognised whatever their address ends in. Codes and passwords are masked before filing,
  search by meaning and memory look-ups by a hosted model, and also when written in quotes or after "=". With secrets kept
  sealed, conversations and logs on disk have none either.
- **Safety replies.** "End my workout" no longer gets the crisis reply. "I didn't mean to overdose" and "no I have chest pain" now
  get theirs.
- **Automations.** A number that moves but stays past its limit still fires after its "for". An offset before a time is before
  it. Earlier times fire first. Parallel ones run in parallel, and stopping one stops every run. Templated actions and floors work.
- **Devices.** The panel says when Home Assistant didn't do something. A lock that isn't reporting is never called locked. Rooms
  with someone moving in them are known (kept in memory only). An undone scene puts the fan back to its speed.
- **Memory.** Notes sharing a tag are linked (never worked with two or more tags). A long page loses only what it must. Learned
  answers get their vectors. Confirmed facts don't fade. "Forget" finds sealed notes. The day the clocks go forward no longer
  loses the next day's readings.
- **Models.** An error in the middle of a streamed answer moves on to the next model instead of giving an empty answer.
- **Files.** Links that lead out of the files folder, files that unpack to far more than they claim, and drawings with anything
  but drawing in them are refused. The Markdown folder leaves `.trash` and `.obsidian` alone and writes before it removes.
- **Health, food and fitness.** "1 hour 20 minutes" is 80. A leg press works the legs. Steps sit on their own day. "Used 1 egg"
  uses one. Two bad days and twelve unanswered ones aren't a two-week decline.
- Needs an admin token now: running tests, trying or unloading models, updating the offline library, running a comfort cycle.

## 0.88.1

- Conversation state: non-memory answers (calendar, weather, day sheet, device state, heater) now clear stale note sources and update the last raw question so follow-ups and "that's wrong" never target an earlier unrelated note.
- Follow-ups that bring their source note no longer leave a contradictory "NOTHING in memory mentions ..." notice on the page.
- Heater control: owner `mind_temp_min`/`mind_temp_max` limits are honoured when Home Assistant reports `unit_of_measurement` as `null` or blank; added missing spoken tens ("thirty", "forty", "ninety"), explicit °C/°F conversion, zero-delta handling, and live setpoint lookup.
- Plain-first JSON parsing: `json_in` scans past bracketed lead-in remarks (a reply that is broken or cut off is asked for again, never read in part), `plan_action` and `keys.py` use `json_in` instead of greedy `{.*}` matching, and `projects.chat_json` shares the plain-first Ollama path.
- Day sheet & own facts: fixed point-event rain overlap checks, forwarded `now` consistently across `wants`/`names`/`_focus`, guarded `NOW:` slicing and zero/negative timeouts, checked all days in multi-day "where is ..." queries, scoped `_noted()` to the current viewer with escaped SQL `LIKE` wildcards, scoped `"my battery"` lookups to the known speaker, guarded malformed weather/wake-alarm timestamps, and caught unexpected exceptions in background `/api/models/try` runs.

## 0.88.0

- Device commands the rules can't read are carried out. The model named the right device but was allowed to leave out what to do
  with it, so nothing happened: 0 of 26 invented requests came out right, now 51 of 52.
- Replies in a set format (device plans, facts from chats, meal ideas and about twenty others) are asked for plainly first, and
  held to the format only when the reply isn't right. Held to it from the start, the small model often printed nothing but
  blanks for 6 to 14 seconds. Facts read out of a chat: 6 of 20 right before, 14 of 20 now.
- A short follow-up says what it was asked after, and only the note it's about is on the page.
- A general question with nothing to look up no longer tells the model to use passages that aren't there. It gave up on many
  plain questions "as the reference doesn't cover it"; right answers went from 25 to 43 of 70, though it is also wrong more
  often (15, from 4).
- The date tool reads "2026-12-23 20:40 + 172 minutes".

## 0.87.0

- A note asked about in other words is found. "How much did the dishwasher cost?" shares one word with "Paid $640 for the
  dishwasher at Harlow Home.", so the question was taken for general knowledge and the model never saw the note. A note that
  names the very thing asked about now stays on the page. On 196 invented questions put to the same model, right answers went
  from 135 to 179.
- A short follow-up brings the note the last answer came from: "which button was it?", "how wide is that?", "what year?".
  "And which one do I hold?" is no longer put into the earlier question as if it were a thing.
- "Who was our plumber before Marco?" finds the note that doesn't name Marco.
- A look-alike is pointed out to the model: asked about the hallway window with only the entryway window noted, it says it
  doesn't know instead of giving the other one's size.
- "The Eiffel Tower" is no longer called a misspelling of a name in the notes.

## 0.86.1
- Asking about something that is only in the past no longer loses the short page (a crash that was caught and logged).
- When a course has ended and the next one in the same department is coming up, "when's my next class" names that one.
- "I don't see anything called …" names the thing you asked for, not the word "appointment" or "lesson".

## 0.86.0
**It works out which entry you mean.** When your words aren't the calendar's ("when's the foot doctor" for a chiropodist), the
house's own model is shown the names of your entries and tasks and picks one, or none. It takes about a quarter of a second, and
only runs when no entry already has the words. "None" also stops an entry that only shares a word from being offered.

**Worked out by code now:**
- "Will it stay dry tomorrow", "what needs eating in the next couple of days", "what's gone past its use by", "what do my hours
  come to this week", days with no classes or no work, last night's sleep when you ask after midnight, from the end of one thing
  to the start of the next.
- "7:45 Sunday evening" was read as 7:45 in the morning.

**Fewer wrong answers:**
- An answer that names a weekday the page doesn't have, or stops halfway, is thrown away and asked again.
- "What's Dana got on Friday" is no longer answered with your Friday.
- "I don't see anything called …" isn't said to general questions.

## 0.85.0
**The heater by voice** (option `voice_heater`, off by default). "Set the heater to 70", "turn the heat up a bit", "turn the heat
off". Read by code, only between `input_number.mind_temp_min` and `mind_temp_max`, and always with a yes. While the heater is off,
setting it would start it, so your phone is asked instead. "Undo" puts the old temperature back.

**Questions about your day: more right, and quicker.**
- What the question names, with its sums, is tried first on a page of a few lines; the whole page only when that isn't enough.
- **Follow-ups work:** "where is it", "how long is that", "what have I got after that", "and Saturday?".
- More worked out by code: the weather at an event's time, free time before it, what's before or after it, the longest day,
  hours until, days with no classes, weight over a month, sleep against the night before, food past its date.
- "The car thing", "the eye place", "my homework": everyday words for what the calendar calls something else.
- When nothing on your calendar or in your notes has the name you asked for, it says so instead of offering the nearest thing.
- "How many shifts next week" starts with the number.

**Housekeeping.** Raw sensor and switch notes have their own age limit, `house_log_days` (90; 30 is the least). `/api/links/tidy`
counts, saves and removes old topic links that touch notes Home Mind filed itself.

## 0.84.2
- **Answers about your day come quicker:** they aren't sent through a second model call to be reworded, which also garbled one
  now and then, and the model keeps what it has already read of the page between questions.
- "When do classes start again" names the first of several matching things, not the next thing on the calendar.

## 0.84.1
- **Holiday and candle-time calendars no longer make a day look taken** when you ask about your day. They're only read when
  you ask about them. A day with nothing but an all-day entry (a birthday) is listed as that.
- Free days are looked for two weeks ahead, not one.
- `/api/daysheet?q=` shows the page an answer was read from.

## 0.84.0
**Ask about your day the way you'd say it.** "Uh whens that boiler guy coming", "which day this week is my longest", "how long
between the dentist and choir", "what's overdue and has anything gone off". Code writes one page with your calendar, work,
forecast and tasks (food, weigh-ins and sleep only when asked about), with the sums already done, and the house's own model
answers from that page. A time or number that isn't on the page is never said. See "Your own days" in the docs.
- **A question with "it" in it could be garbled.** "How many days is it since..." was read as a follow-up to itself before the
  model saw it. Fixed.
- **Shorter waits where a model fills in a form.** Small models padded those replies with blank lines, about 3 s for a
  one-line answer. They're now told the format as well as held to it.
- **A paused print** no longer comes with a finish time.
- "The day after...", "how many are left" and "time for..." are no longer answered from the wrong day.
- An answer whose sources had no score could crash the reply. Fixed.

## 0.83.5
- `/api/models/try` can run in the background (`job`), and stops when whoever asked has gone instead of keeping the GPU busy.

## 0.83.4
- `/api/models/try` can read a test set from this app's own repository at a given commit (nowhere else), so the same set can be
  run on any of your models.

## 0.83.3
- **For grading a model (`/api/models/try`):** sends prompts straight to one of your own models and returns the answers.
  Nothing is kept: no notes, no history, no learning. Cloud models are refused.

## 0.83.2
**Recalls find your car the way you write it.** NHTSA spells models its own way: "RX450H" in some years, "RX HYBRID"
in others, "RX350" with no space. A recall search that names a make now matches the model against the models NHTSA
actually lists for that make and year, ignoring spaces and dashes, with a hybrid's "h" matching "Hybrid" either way
and a model's start matching its versions ("RX" finds RX350 and RX Hybrid). When nothing matches, the Databases page
and Jeeves say so and list the models NHTSA does have for that make and year. Words that aren't a model ("honda
airbag inflator") are still searched within the make. A decoded VIN uses the same matching.

## 0.83.1
- **Trends and Patterns leave out the watch's old numbers sent again.** On a day it didn't sync, the last HRV, recovery, heart
  rate or step count came back after a restart and looked like a new reading. The record itself isn't changed, and what you
  typed in always stays.

## 0.83.0
**Trends (Health › Trends).**

- **Any one or two measures of the daily record as lines:** sleep, bedtime, steps, heart rate, HRV, brain fog, time away, the
  bedroom's temperature, humidity and air, the weather. 30 days, 90 days or a year. Point at a day (or use the arrow keys) for
  its numbers; "Show the numbers" lists them all.
- **Days without a reading are gaps**, never filled in, and the page says how many there are.
- **One scale per chart:** two measures with different units are drawn one above the other on the same days.
- **Worth a look:** pairs that move together from day to day, one tap to chart. Slow drifts don't count and the bar is high:
  in simulation 3 of 120 homes with nothing related were shown a pair, where plain correlation showed one in all 120
  (`tests/sims/trend_sim.py`). A hint, not proof.
- **Privacy:** a viewer Home Mind doesn't know sees only the house and the weather.
- **Memory graph:** a model's cut-off answer is no longer saved as the name of a connection; ones saved before are marked past
  (kept, not used) in the next nightly run.

## 0.82.3
- **The rest of the standstill after a restart (7 s), found by `freeze.py`:** looking for notes you had deleted for good
  (in case a restore brought them back) fingerprinted every word of every note in the main loop, twice. It now runs beside
  everything else and skips what can't match. It finds the same notes.

## 0.82.2
**No more standing still after a restart.**

- **The database check runs beside everything else**, on its own connection. It ran in the main loop: about 9 seconds after
  every restart in which nothing was answered.
- **The models' files are read a minute after the start, a little at a time.** 0.82.0 read them at once, on top of the
  check, and made it 20 to 30 seconds.
- **Freezes are named (`freeze.py`):** if the app stands still for over 2 seconds, the log says for how long and in which step.
- The evening message no longer repeats "unusual" readings flagged by the old rules.

## 0.82.1
From checking 0.82.0 on a real house.

- **"Is the printer done?" covers every printer:** the one Home Mind talks to itself and those in Home Assistant. One that is
  off no longer hides the others; name one to ask about only that.
- **The alarm in the first minute after a restart:** the plan is made when asked for, not guessed at.
- **Learned answers:** an answer that was only true at the time ("... today", "currently ..."), or that came from a log or
  summary Home Mind filed itself, is never learned, nor given again if it was learned before.
- **Message previews** show the weather and when to leave, like the message that is sent.

## 0.82.0
**Your own day, worked out instead of guessed.**

- **Schedule and logs without a model (`ownfacts.py`):** when the alarm goes off, when to leave, what's on a day, the
  next or last time something was on, work hours, days off, whether you're free, the forecast, tasks due, meals logged,
  food to use up, how warm the room got, what the printer is doing. Every word of the question has to be accounted for;
  anything else goes to the brain as before. An empty log is said as an empty log.
- **Weight and other logs (`datafacts.py`, `health.py`):** with nothing logged lately, the latest reading and its date
  are given. Weight comes from the weigh-ins, not from a scale's sensor, which keeps showing an old value.
- **Privacy:** answers worked out from body data (sleep, weight, steps, meals) weren't marked personal, so they could be
  said aloud with others in the room. They are now, and a voice nobody knows isn't told them, nor anyone's schedule,
  alarm or tasks by the new code.
- **"All the lights" with one offline (`planner.py`):** the offline one is left out instead of failing.
- **Morning and evening messages (`briefs.py`, `morning.py`, `evening.py`):** what matters today first (events and when to
  leave, tomorrow's alarm, rain, snow, great cold or heat, what's due), then only what is new or changed; repeats back off.
  Home Mind's own bookkeeping (links made, automations run, possible duplicates, "remembered 13") stays in the panel. An
  accelerometer or a disk rate is never "unusual"; a door left open is said.
- **An unusual carbon monoxide or water-flow reading is told at once**, in quiet hours too; it used to wait for the morning.
  This is not a smoke or CO alarm: it needs a sensor in Home Assistant and two unusual readings.
- **Fewer empty links (`store.py`):** notes Home Mind files itself are no longer linked to each other. Links made before
  stay as they are.
- **Less work before the model:** a question only the home can answer ("will it rain tomorrow?", "is the garage door still
  open?") doesn't open Wikipedia or the reference databases; what is worked out from the notes is kept when the house
  writes its log; the passage reranker scores small groups side by side and keeps scores; its weights are read at start.
- **House scorecard (`replay.py`):** a plan is right when it does the same thing to the same devices, whether through a
  group or one by one. Requests about a device that is now offline are counted apart. Don't compare with figures from
  before.

## 0.81.0
**Quality from real use:** the live log's failures, reproduced in simulations and fixed.

- **Bolt no longer loads twice (`models.py`):** keep-warm sent Ollama no options, so it loaded the model with the
  default context; the next question asked for 8192 and waited for a second load (live: 10.1 s, then 1.3 s for the one
  after). Every Ollama call now sends the same loading options. A load outlives the question that started it, a voice
  timeout no longer marks a local model as down, and models that aren't loaded aren't tried with seconds to go.
- **One time limit per spoken answer:** think, connected and meal answers used to be followed by a fresh 8 s.
- **Live state without a model (`housestate.py`):** "is the bedroom light on?", "which lights are on?", "is the robot
  on the charger?", temperatures, humidity, batteries.
- **Commands (`planner.py`, `hearing.py`):** misheard names are matched by sound and asked about unless clear; "bedroom
  lights off" and "make the robot say hello" work by voice; "every light" and "at 35 percent" aren't schedules, "in ten
  minutes" is; "which one?" can be answered.
- **Wrong actions stopped:** degrees planned as a percentage ("75 degrees" set the humidifier to 75%), and "turn off" a
  script or scene, which started it. A scene that was never used (state unknown) can be started.
- **Memory (`store.py`):** the house's own logs (about 90% of the notes) are searched apart from everything else, each
  with its own word statistics, and "last night" is honoured in them. A note that says something moved or changed marks
  the older one replaced. After a restart, devices that haven't changed aren't filed again. No note is deleted and
  nothing is added to the database file.
- **Scorecard:** plans with several steps are scored (they always counted as wrong), a clashing unit never counts as
  right, and the fallback rate and slowest answers are counted correctly. Don't compare with figures from before.
- **`/api/ask/inspect`** keeps the last 20 asks (masked) through a restart; "forget this" removes them too.
- **Simulations:** `tests/sims/` (house requests, notes among logs, model loading). CI fails on a wrong action.

## 0.80.0
**Jeeves uses the new databases.** Recalls, grocery products, exercises and MedlinePlus topics now reach answers, by
voice too, but only when a question plainly asks for one:

- **Recalls:** "any recalls on a 2016 Honda Civic?", a VIN or a campaign number. "Do you recall…" and "recall the
  meeting notes" never count: the question has to name a vehicle, a year, a make, a VIN or a campaign. Do Not Drive
  warnings come first. New option **`my_car`** ("2015 Honda Civic" or its VIN) so "any recalls on my car?" works.
- **Products:** "what's in barcode 038000138416?", or "what allergens are in Skippy peanut butter?" (the product
  has to match by name or brand; a vague "cereal" doesn't guess one).
- **Exercises:** "how do I do a bench press?", "what muscles does a back squat work?". Not "how do I do my workout
  from Tuesday".
- **Health topics:** "what is hypertension?" gets MedlinePlus' summary, only for a topic's exact name or other name,
  and never for a question about your own numbers or symptoms ("what is my blood pressure").
- The look-up tool (Claude over MCP) gets the same lines. Questions about codes and passwords are left alone, as with
  the other databases; a barcode, UPC or VIN question isn't one.
- **Tests:** in `tests/test_extras.py`, including the questions that must not trigger.

## 0.79.0
**Four more databases** on the Databases page, each downloaded inside the download window and kept offline:

- **Products** (Open Food Facts): US grocery products by name, brand or barcode (a 12-digit UPC works), with
  ingredients, allergens, "may contain", serving size, label nutrition per 100 g and Nutri-Score. The whole export
  (about 0.9 GB) is streamed and only US products are kept; refreshed monthly. ODbL. Option `knowledge_foodfacts`.
- **Exercises** (wger): English exercises by name, other name, muscle or equipment, with how-to text and a picture,
  each with its own Creative Commons licence and author shown. Read from wger's API one page every 2 seconds, monthly.
  Option `knowledge_exercises`.
- **Recalls** (NHTSA): vehicle and equipment recalls by make, model, year, component words or campaign number, one
  result per campaign with the defect, risk, remedy, date, how many vehicles, and Do Not Drive / Park Outside
  warnings first. A VIN gets its model year and check digit here, and make and model from NHTSA's free online
  decoder when Home Assistant is online (kept after), then that car's recalls. Weekly. Option `knowledge_recalls`.
- **Health topics** (MedlinePlus, NIH): plain-language summaries of conditions, tests and treatments, found by name
  or other name ("hypertension" finds High Blood Pressure). English, weekly. Option `knowledge_medlineplus`.
- New module `extras.py`: each part builds into its own SQLite file with a full-text index (in a .tmp file, moved
  into place when done), reports on its own on the System card, and an outage at one source doesn't stop the others.
  Downloads name Home Mind in their User-Agent. These four are on the Databases page only for now, not in Jeeves'
  answers.
- **Tests:** `tests/test_extras.py` (each parser on its source's real format, a full build against a local stand-in
  for the four sites, search and the full views).

## 0.78.0
**Databases page.** Every reference database Home Mind keeps can now be searched and read from its own page, in the
sidebar as **Databases** (and in the app's menu).

- **One search box, every database:** Wikipedia, Food (USDA), Science (Wikidata, NIST, ProofWiki), Places & words
  (GeoNames, WordNet, Wiktionary, ConceptNet), Emergency guides, Travel (Wikivoyage), Nearby (OpenStreetMap
  Maryland), Books (Gutenberg) and Papers (arXiv). **All** searches every downloaded one; a chip searches one, with
  more results. No trigger words needed: "lisbon" in Travel or "pharmacy" in Nearby is enough.
- **Read in full:** Wikipedia and Wikivoyage pages open on the page; a downloaded Gutenberg book opens a page at a time.
  Papers and books link to arXiv and Gutenberg.
- **API (`dbsearch.py`):** `GET /api/db` (the databases and which are downloaded), `GET /api/db/search?q=&db=&n=`,
  `GET /api/db/open?db=&id=&offset=`. Read-only; one result shape for every database; a database that fails is
  reported on its own. Your own notes and files aren't in it: they keep their own pages and privacy rules.
- **Bridge 0.4.2** adds the Databases sidebar item (restart Home Assistant once after updating).
- **3D Print:** the print's picture is fetched once, not again when the card shows it.
- **Tests:** `tests/test_dbsearch.py`.

## 0.77.0
**Wake alarm from the calendar.** The watch alarm rings an hour and a half before you leave for the first obligation
of the day, and stays off on days with nothing on the calendar.

- **`wakealarm.py`:** every 15 minutes reads the next five days from `wake_alarm_calendars`. A day's obligation is its
  first timed event from 4 AM to 2 PM; travel is 0 for online or remote events, `wake_alarm_class_minutes` (12) for a
  class, `wake_alarm_work_minutes` (20) for anything else in person; then `wake_alarm_ready` (90) more, rounded down
  to 5 minutes. Events with a `wake_alarm_ignore` word don't count. Writes `input_text.calendar_alarm_days`
  (`YYYYMMDD=minutes,...`, -1 = no alarm), `input_text.calendar_alarm_reason`, `input_datetime.calendar_alarm_next`
  and `sensor.home_mind_wake_alarm`. If a calendar doesn't answer nothing changes, so a missed work shift never
  becomes a free day. Home Mind's watch app reads the days when it syncs (watch app build of Dec 18).
- **Options:** `wake_alarm`, `wake_alarm_calendars`, `wake_alarm_ready`, `wake_alarm_work_minutes`,
  `wake_alarm_class_minutes`, `wake_alarm_ignore`.
- **Tests:** `tests/test_wakealarm.py`.

## 0.76.1
- Obsidian: a note whose name has "Error" or "Failed" in it no longer shows as a sync error on Settings › Obsidian while the vault syncs.

## 0.76.0
**Obsidian in Home Mind.** Your Obsidian vault syncs into Files with Obsidian Sync (both ways), so notes are searched,
answered from, opened and edited in Home Mind.

- **Obsidian Sync (`obsidian.py`, Dockerfile):** Home Mind runs Obsidian's official headless client (`obsidian-headless`
  0.0.14, Node) as a device called Home Mind, continuously, restarting with a back-off when it drops. Sign-in (with 2FA)
  and the vault's encryption password are typed on **Settings › Obsidian** and go to the client on its input, never
  on a command line, in a log or on disk; its token lives in `/data/obsidian`, left out of backups. The vault lands
  in `docs_folder/Obsidian/<vault>`; a sync that brought changes rescans Files at once. New option `obsidian`.
- **Notes in Files (`drive.py`, `main.py`):** `GET`/`POST /api/files/{id}/text` edit a note or text file, with its
  version so a note changed elsewhere isn't overwritten (409); `POST /api/files/note` makes one; `GET
  /api/files/{id}/link` follows a `[[link]]` within the vault. Notes are also found by their aliases and `#tags`.
  Writes go in whole (written beside the trash, then moved in), so a half-written file never syncs.
- **Viewer (`index.html`):** Markdown shows Obsidian's properties, `#tags`, `==highlights==` and clickable `[[links]]`;
  **Edit** / **Save** on notes and `.txt` files; **New note** in the Files menu; the Obsidian card in Settings.
- **Tests:** `tests/test_obsidian.py` (a fake `ob`: sign-in with and without 2FA, encrypted vaults, sync bringing a
  note in, editing and conflicts, links, the routes, no passwords in the log); CI builds the add-on image and runs `ob`.

## 0.75.24
**Smarter proactive briefs & cross-life synthesis.** Connected upcoming calendar load, active household projects,
expiring pantry items, due upkeep, and overnight insights into concise, grounded morning/evening briefs and deep
connected answers.

- **Morning cross-life briefs & grounding guard (`morning.py`):** added active household project highlights
  (`Projects: ...`), deterministic cross-life `Heads-up:` connections (busy day + expiring pantry, calendar events
  overlapping active projects or due items, and fresh <24h overnight digest insights), and `verify_brief_grounding()`
  so persona framing falls back safely if it invents numbers or drops clock times.
- **Look-ahead Evening briefs (`evening.py`):** added `Tomorrow (...):` event preview with first timed start and quiet
  `Prep tonight:` nudges for early starts (`< 9:00 AM`), heavy days (`>= 4` events), pantry items expiring tomorrow, or
  upkeep due tomorrow (while keeping quiet days silent), plus `verify_brief_grounding()` in `_framed()`.
- **Cross-life Connected Answers & weekday+number grounding (`connect.py`, `main.py`):** expanded `SCHEDULE` to catch
  workload/focus questions (*"overwhelmed"*, *"on my plate"*, *"focus on"*), added `OPEN TASKS & DUE UPKEEP`,
  `ACTIVE PROJECTS`, and `PANTRY EXPIRING SOON` blocks to `Brief.build()`, and upgraded `deep_answer()` with
  `brief_grounding_issues()` verifying both invented numbers and invented weekdays.
- **Overnight cross-life digest (`overnight.py`, `main.py`):** added PII-masked `synthesize_overnight_digest()` at the
  end of `Overnight.run()` persisted to `overnight_digest` KV for the morning brief, and wired `calendars`, `pantry`,
  and `thinker.projects` into `Morning`, `Evening`, and `Overnight`.

## 0.75.23
**Agentic & voice small-LLM hardening, PII-safe answer inspector, and live evaluation CLI.**

- **Think & tool-loop hardening (`think.py`, `toolloop.py`):** fixed `parse_step` to strip trailing `CONNECT:` after
  `ANSWER:`, unwrap nested `RECALL: CONNECT:` calls, normalize parenthesized small-LLM tool calls (`CALC(24*3)`,
  `CONVERT("350 F to C")`), and strip hallucinated `= <guess>` tails on `CALC:` expressions; extended `check_answer`
  to catch leaked protocol headers (`RESULT:`/`TASK:`/`METHOD`) and mid-sentence cutoffs; calibrated `Thinker.run_model`
  sampling (`0.1` tool steps / `0.35` direct mode, `220` voice token cap) and fast-fail step-0 empty-reply handling;
  added duplicate tool-call deduplication and per-step `deadline` timeout to `ToolLoop.answer`.
- **Voice & Talk polish (`voice.py`, `talk.py`):** added `speakable()` to strip markdown before TTS, enabled newline
  flushing in `SentenceStream` for lower first-sentence latency on multi-line replies, normalized whitespace in
  `converse()` trailing-sentence checks so check-ins aren't dropped, and added a clean error fallback in `Talk.turn`.
- **PII-safe "Inspect Bad Answer" bundle (`mind.py`, `main.py`, `DOCS.md`):** added `GET /api/ask/inspect` and
  `Mind.inspect_answers()` recording bounded, defense-in-depth redacted traces (`privacy.mask_all` + tokens, emails,
  phones, SSNs, card numbers) with automatic persistence of the last 15 `"that's wrong"` flagged answers.
- **Live small-LLM benchmark CLI (`tools/live_eval.py`):** 16-case, 7-category live evaluation runner (`lookup`,
  `recency`, `abstain`, `advice`, `open_ended`, `think`, `injection`) for any Ollama or OpenAI-compatible server,
  with `--mock` offline verification and `--compare A.json B.json` side-by-side diffs.

## 0.75.22
**Live small-LLM answer-quality fixes.** Eliminated contradictory prompt rules, bloated system prefixes, misrouted
troubleshooting/open-ended questions, buried retrieval notes, and unguarded small-model sampling or deflections.

- **Clean general & banter prompts (`mind.py`, `persona.py`):** added compact `GENERAL_BASE_SYSTEM`, `GENERAL_EMPTY`,
  and `butler_system(..., general=True)` so general-knowledge questions drop contradictory memory-note rules and
  household Q/A shots (cutting voiced general prompts by 56–62%); trimmed `Persona.ANSWER_SHOTS` from 7 to 3 concise
  examples and disabled `NOTES_FIRST` formatting on general queries.
- **Smarter open-ended & personal-advice routing (`mind.py`):** broadened `OPEN_ENDED_Q` (explanations, comparisons,
  troubleshooting, advice) with a 1000-token typed budget; added `_personal_advice_q` so personal-phrased advice
  (*"Why did my sourdough bread come out dense?"*) answers helpfully on low memory match while keeping codes, health,
  schedules, people, and stored locations strictly grounded; guarded Note→Graph expansion on general low-match queries.
- **Notes-first context ordering (`mind.py`):** kept `SITUATION` + `NOW` at the top for ambient/schedule/home queries
  (`_AMBIENT_Q`) while placing primary matching notes before `SITUATION` on direct fact lookups.
- **Small-LLM sampling & thinking-model guards (`models.py`):** added `_ollama_options` (`num_ctx=8192`, `top_p=0.9`,
  `min_p=0.05`, `repeat_penalty=1.05` / `1.02` with per-model config overrides) and automatic `enable_thinking: false`
  for Qwen3/DeepSeek-R1/QwQ on OpenAI-compatible servers unless `think: true` is set.
- **Runtime answer-quality guard & conversational polish (`mind.py`):** added `answer_quality_issue` catching prompt
  leaks, vague deflections (*"It's in your notes"*), question echoes, and mid-sentence cutoffs with warm-fallback
  escalation and a single corrective retry; added `_strip_conv_leadin` in `weak_match` and elaboration anchoring
  (*"Tell me more"*, *"Elaborate?"*) in `followup`.

## 0.75.21
**Custom small-LLM training & runtime resource suite.** Upgraded all existing small-LLM datasets and training pipelines,
added completion-only loss, optional `Q4_K_M` quantization, real evaluation gates, tuned Ollama `Modelfile` presets,
KV-cache flags for `home_mind_control`, and a new 5th custom training target (`home-mind-brain`).

- **Expanded specialist training datasets (`memgraph.py`, `localctl.py`, `persona.py`, `trainer.py`):** expanded
  `GOLDEN_REPLAY_EXAMPLES` (`5 → 60`) covering all 15 categories, canonical relations, updates, temporal scopes, and
  hard negatives; expanded `localctl.NOT_COMMANDS` (`25 → 65`) with near-miss status questions, timed/conditional
  requests, and compound commands plus richer spoken phrasings; expanded `Persona.CORPUS` (72+ templates) and added
  180+ fact-checked zero-PII `starter_pairs()` so Jeeves LoRA trains without requiring a `GEMINI_API_KEY`.
- **Training & inference efficiency (`tools/trainer_worker.py`, `tools/*.ipynb`, `home_mind_control/run.sh`):** enabled
  `assistant_only_loss=True` across all 5 targets, added `q4_k_m` / `q8_0` / `f16` quantization and `render_modelfile()`
  with explicit `num_ctx`, `repeat_penalty`, `min_p`, and Qwen3 `<think>` stop guards; upgraded MemGraph evaluation to
  real category F1 + `(relation, target)` scoring and added before/after `control_eval()` + cosine LR + regression gate
  for FunctionGemma; added `--cache-reuse 256`, `-ctk q8_0 -ctv q8_0`, and `-fa` to `home_mind_control`.
- **New 5th custom small LLM target — Home Mind Brain (`brain_train.py`, `trainer.py`, `tools/train_brain_lora.ipynb`):**
  zero-PII synthetic training & disjoint held-out evaluation covering `REPLACED`/newest-wins, strict abstention,
  `DISAGREEMENT`/`UNCONFIRMED`/prompt-injection defense, grounded synthesis, `Thinker` tool syntax, and compact JSON,
  plus a leaner `BRAIN_COMPACT_SYSTEM` prompt.
- **Bundled zero-training resources (`tools/modelfiles/`, `packs/core.json`, `data/skills.json`):** added ready-to-use
  Ollama `Modelfile` presets and hardware guide; upgraded `packs/core.json` to v0.2.0 (+3 grounding/safety procedures)
  and `data/skills.json` to v1.3.0 (`+recall-compare`, `+troubleshoot-manual`).

## 0.75.20
**System-wide quality upgrade (Waves A, B, and C).** Rolled out schema-constrained JSON decoding across all 25 structured
LLM call sites, deterministic personal-memory grounding checks with fallback escalation/retry, tighter distinguishing-modifier
abstention (`abstain` `0.845 → 0.872`), local `CrossEncoder` reranking for notes and documents, query-centered snippets,
token budgeting, asymmetric embedding prefixes, entity canonicalization, `"that's wrong"` graph/reflex demotion,
abbreviation-safe voice streaming, and upgrades across ToolLoop, web search, smart home, and morning briefs.

- **Wave A — Constrained JSON, grounding, abstention, reranking, & context (`models.py`, `mind.py`, `docs.py`, `router.py`, +10 modules):**
  added `chat_json(..., schema=...)` across 25 structured JSON call sites in 12 modules (`mind`, `memgraph`, `pantry`,
  `overnight`, `projects`, `structure`, `keys`, `autodraft`, `localctl`, `phrasebook`, `home`, `think`); added
  `grounding_issue()` catching stale `REPLACED` leaks, fabricated codes, and confident answers over `NOTHING in memory`
  with warm fallback escalation / corrective retry; tightened `weak_match()` for missing high-IDF distinguishing modifiers
  with lexicon synonym credit (`abstain` `0.872`, control FP ≤ `0.06`); reused the local numpy `CrossEncoder` on personal
  notes and uploaded docs; added `snippet_window()`, tier-based `budget_context()`, answer-entity follow-up resolution,
  synthesis routing cues, and chunk overlap in `docs.pages_of()`.
- **Wave B — Embeddings, overnight, MemGraph, tidy, voice, & Thinker (`embeddings.py`, `overnight.py`, `memgraph.py`, `tidy.py`, `voice.py`, `think.py`):**
  added model-aware asymmetric prefixes (`nomic`/`e5`/`bge`/`mxbai`), shelf/tags vector indexing, and query-adaptive RRF;
  anchored overnight extraction with conversation dates, auto-filed facts via `Filer.place()`, and added read-only nightly
  `Cases` regression checks; added honorific/plural/alias entity canonicalization in `MemGraph.find_node()` and wired
  `"that's wrong"` to demote matching graph links and learned reflexes; expanded `tidy` with simultaneous plain
  self-contradictions and high-similarity semantic duplicates; made `voice.SentenceStream` abbreviation-safe with note-talk
  cleanup; cleaned `think.RECALL`, added synonym skill scoring, and blocked duplicate tool calls.
- **Wave C — ToolLoop, web search, smart home, & morning curation (`toolloop.py`, `weblook.py`, `home.py`, `morning.py`, `main.py`):**
  conditionally exposed `connect` (Memory Graph) and `search_docs` in `ToolLoop` with `snippet_window` + shelf/tags in
  `recall`; added `weblook.clean_query()` and domain-deduplicated `_select_results()`; enriched `home.plan_action()` with
  room areas, device capabilities, and JSON schema; surfaced contested Memory Graph edges in `Morning`.

## 0.75.19
**Richer associative thinking, stronger memory links, and grounded idea synthesis.** Rebuilt how notes, synonyms,
embeddings, things, and the Memory Graph connect and traverse across domains — lifting the held-out `links` suite to
`1.000` while unlocking cross-note brainstorming and multi-hop connection discovery for small local LLMs.

- **Weighted conceptual, synonym, & semantic note links (`store.py`, `keys.py`, `embeddings.py`):** added automatic
  `shared_concept` linking (explicit tags, ≥2 rare concepts, and expanded lexicon/synonym keys linking cross-vocabulary
  notes like `beagle ↔ puppy` and `Civic ↔ car`), semantic vector linking (`Embeddings.link_similar`, `kind='semantic'`,
  cosine ≥ 0.68), and a companion `link_weights` table (keeping `links` 3-column for full compatibility).
- **Score²-weighted PageRank, bidirectional traversal, & edit integrity (`store.py`):** weighted teleport mass in
  `_follow_links` by `score²` so weak distractors no longer hijack 3-step entity chains (`links` suite `0.960 → 1.000`,
  `locate` `0.922 → 0.925`); added bidirectional weight-proportional `associate()` and `bridge_notes()` (traversing
  reverse `things.py` links like `in`/`uses`); fixed `revise()` to preserve exact link kinds, directions, and weights;
  hardened per-owner privacy across all link creation and traversal.
- **Multi-relation MemGraph traversal, co-occurrence linking, & clean snapshots (`memgraph.py`, `overnight.py`):**
  expanded `_one_hop_links` from `HAS_ATTRIBUTE`-only to all 10 structural/causal/associative relations (with 2-hop
  associative mode), added `RELATED_TO` and `PROJECTS`/`HOBBIES`/`IDEAS` categories, added 3-hop `find_connections()`,
  added real-time zero-LLM note co-occurrence linking (`link_note_cooccurrences`) and overnight structural bridge +
  grounded synthesis discovery (`Janitor.discover_connections`), and deduplicated symmetric note links with real weights
  in `snapshot(include_notes=True)`.
- **Un-strangled ideation, Note↔Graph bridging, & `CONNECT` tool (`mind.py`, `think.py`, `data/skills.json`, `connect.py`):**
  released `butler_system`'s 1-sentence cap on open-ended/synthesis queries while keeping factual lookups byte-identical
  for KV-cache prefix reuse; added `SYNTHESIS_Q`/`SYNTHESIS_SYSTEM`, `ASSOCIATED NOTES & CONNECTIONS`, and Note→Graph
  entity bridging in `Mind.context_for`; added the `CONNECT` tool (`CONNECT: A | B`) and built-in `connect-ideas` skill
  (v1.2.0) to `Thinker`; enriched `connect.Brief` with viewer-scoped MemGraph patterns.

## 0.75.18
**Higher output quality for small local LLMs.** De-bloated and structured the system prompt, eliminated context and
history bleed on general questions and banter, prevented silent Ollama context truncation, pruned low-signal notes,
and hardened answer verification and cleanup.

- **Structured, shorter system prompt & on-demand rules:** tightened `ANSWER_SYSTEM` (391 → 220 words, −44%) and
  `butler_system` into concise bulleted rules while keeping 90% KV-cache prefix reuse; moved six rare marker rules
  (`DISAGREEMENT`, `whole group`, `GUESS`, `UNCONFIRMED`, `GATHERED`, `HOME NOW`) to `conditional_context_rules()` so
  they are injected only when those markers appear in context; aligned all `ANSWER_SHOTS` to complete sentences.
- **Distraction-free general questions & banter:** fixed the banter prompt conflict (no `"say you don't know"`,
  `MISSING_SYSTEM`, or `MEMORY: (nothing found)`), expanded `drop_personal` and added `strip_unrelated_notes` +
  `REFERENCE:` framing for general questions, and isolated standalone factual general questions and jokes from
  unrelated earlier personal conversation turns.
- **Tail-note pruning, smart history capping, & cleaner inputs:** pruned weak tail notes (`score < 0.30 × top_score`)
  on single-fact queries while preserving linked hops and list/history queries; capped `REPLACED` to the latest
  superseded version on current-state queries; hid raw `| #id` database tags when `NOTES_FIRST` is off; capped huge
  individual note bodies at 1,500 chars; stripped Wikipedia IPA pronunciation and `(listen)` clutter in `Knowledge._text`.
- **Decoding, context floor, & resilience:** defaulted Ollama `num_ctx` to `8192` when unset (preventing silent
  2048-token system-prompt truncation), tuned sampling temperature by task (`0.1` factual, `0.35` open-ended, `0.7`
  banter), added fallback recovery on empty/cut-off replies, enabled `answer_edges` and `knowledge_wiki_cite_check` by
  default, stripped robotic small-LLM openers/closers and leaked prompt headers, and normalized thousands commas in
  `persona.check()`.

## 0.75.17
**Even faster mind processing (Round 2).** Short-circuited named Wikipedia lookups and banter prompts, accelerated
CrossEncoder and WordPiece math, overlapped memory search with embeddings, and removed remaining SQLite, MemGraph,
and post-answer stalls.

- **Named Wikipedia fast path & faster HTML decoding:** when a question names an exact Wikipedia article that already
  covers its terms (and required year/number cues), `Knowledge.passages` skips `e5-base` meaning search, fallback word
  searches, and single-item CrossEncoder reranking (115.8 ms → 10.2 ms); precompiled ASCII-fast regexes, bounded
  paragraph scanning, and a 64-entry decoded-article LRU cache speed up HTML parsing 4.1×.
- **2D BLAS & CLS-only final layer in CrossEncoder:** `CrossEncoder._run_batch` flattens to 2D BLAS `sgemm`, skips
  padding masks on unpadded batches, and computes only `[CLS]` on the final BERT layer (516.2 ms → 379.7 ms, 5.6×
  cumulative); added an ASCII regex fast path in `WordPiece._basic` and scalar reciprocal-std normalization in `_ln`.
- **Faster `Store.recall` & cached IDF:** replaced `json_extract` in the non-series fallback with `NOT LIKE`, cached
  per-series newest rows/counts and FTS term document frequencies via `Store.cached`, batched `touch` + `recall` event
  writes into one SQLite commit, and avoided redundant rowid scans in `weak_match` (41.6× faster).
- **Search/embedding overlap, banter fast path, & voice cap:** `Mind.search` overlaps `embeddings.nearest` with worker-
  thread `find`; `Mind.context_for` short-circuits immediately on `banter()` (123.5 ms → 0.7 ms); skipped redundant
  pre-answer `kv_set` in `Mind.resolve`; capped short voice replies on real adapters to `max_tokens=200`.
- **MemGraph, Embeddings, TCP keep-alive, & non-blocking `tired()`:** stamp-cached first-word node index in `MemGraph`
  (2.63 ms → 0.19 ms); zero-copy `np.frombuffer` and `np.argpartition` in `Embeddings`; 120 s keep-alive and 300 s DNS
  cache in `Models.start`; stale-while-revalidate `App.tired()` so `styled()` never stalls up to 3 s.

## 0.75.16
**Faster mind processing.** Eliminated full-table SQLite scans, duplicate CPU embedding passes, Ollama keep-alive resets,
KV-cache prefix misses, and sequential I/O waits across every question.

- **SQLite indexes & caches:** added `items_series` (expression index on `$.series`) and `items_source` indexes plus
  WAL performance pragmas (`synchronous=NORMAL`, `temp_store=MEMORY`, `cache_size`); cached active calendar events,
  `"when I say"` rules, alias rows, `Pages` title DF, and thread-local read-only `food.db` connections; switched
  compound-word splits in `_expand_query` to FTS5 phrase lookups.
- **Ollama `keep_alive` & KV-cache prefix reuse:** `Models.keep_loaded` now preserves its `keep_alive` duration on
  subsequent `/api/chat` and streaming calls so Ollama doesn't reset idle unload back to 5 minutes; reordered
  `Mind._ask`'s system prompt so the invariant base + butler prompt + examples stay byte-stable at the start
  (35.6% → 87.6% shared prefix across question types).
- **Faster NumPy BERT & reranker:** added a thread-safe 64-entry LRU cache on `Encoder.embed` (eliminating duplicate
  `e5-base` passes between Files and Wikipedia), single-mmap safetensors loading, pre-transposed contiguous weights with
  fused QKV matmuls, persistent `IvfSq8` memmap and batched `WikiSense` SQLite lookups, and length-based batch bucketing
  in `CrossEncoder.scores`.
- **Parallel context gathering:** overlapped `docs`, `pages`, `apps`, `memgraph`, and eligible `_guess` calls with
  `search()`, and overlapped web lookups with offline reference lookups in `Mind.context_for`.

## 0.75.15
From the watch: "Is the world perfectly round?" -> "The Earth has a rounded shape, according to Wikipedia. You have an
ENME 412 Final tomorrow at 1:00 PM." (and "You are home with ..." on a retry). The prompt said to keep calendar and
tasks off a general question, but a small model still reached for them as its "one useful extra".

- **A general-knowledge question gets none of your own context:** the situation, now board, profile, calendar and
  task blocks are taken out of what the model reads, not just discouraged. Questions about your own day are unchanged.
- **Banter is answered in kind:** jokes, riddles and tongue-twisters ("how much wood could a woodchuck chuck",
  "tell me a joke", "knock knock") skip the Wikipedia lookup, leave your plans out, and get one dry, witty line.

## 0.75.14
From the watch: "How tall is the Empire?" sat on "Thinking". gemma4b answered in 1.4 s that it didn't know, so the
question went on to qwen4b, which wasn't loaded: 10 s to load (pushing gemma out of the GPU), 15 s in all, and the
watch had stopped waiting.

- A model that didn't know only hands the question on to a model that's already loaded (Ollama is asked, at most
  every 30 s); otherwise its answer stands. Loading a second model on an 8 GB GPU costs more than it can win.

## 0.75.13
From the watch: "how tall is the Empire State Building?" ended with "Tomorrow you have two events scheduled; the
final begins at one o'clock…", and the log showed watch questions answered by qwen4b while typed ones used gemma4b.

- **One model for voice and typed:** with no cloud model, the "cloud" model fell back to the first model listed
  (qwen4b), so voice skipped the fallback order and loaded a second model on the 8 GB GPU, pushing gemma out:
  9.6 s on the watch, then 10.8 s for the next typed question. Only a model off the network counts as cloud now;
  voice follows the fallback order, and the first answering model plans commands the rules can't.
- **No earlier answer said again:** a sentence that's mostly an earlier answer in the conversation, and not what was
  asked, is dropped (and not streamed); the prompt keeps the extra on the subject asked about.

## 0.75.12
**Faster answers.** A general-knowledge question made up to three model calls in a row (guess a Wikipedia title,
answer, reword) and took 9.5 s; a question after five quiet minutes timed out while Ollama loaded the model again.

- **Kept loaded:** Ollama unloads an idle model after 5 minutes and loading gemma again took 20-25 s. Home Mind now
  loads the first answering model at start and touches it every 10 minutes (new option `keep_warm_minutes`, default
  30; 0 = off; a model with its own keep_alive is left alone).
- **No guessing when the question names its article:** "how tall is the Empire State Building?" opens that article
  directly, skipping the title-guessing model call (up to 8 s typed, 2.5 s by voice).
- **No rewording call when the answer already reads naturally:** the second call runs only for stiff answers
  ("I am afraid there is no note regarding…", "You do not have…").
- **House readings kept out:** "Yitz's iPhone Battery State: Charging" matched "Empire State" and filled seven of
  eight search slots. A reading that shares only a generic word like "state" is dropped; one asked about keeps its
  whole history.
- **Where the time went:** each answer carries `timing` (search, graph, guess, reference, the model by name,
  reword), also in the log.

## 0.75.11
Live check of 0.75.10 ("how tall is the Empire State Building?"):

- **Answer first, source kept:** the style model led with "a 102-story skyscraper in Manhattan" and dropped
  "according to Wikipedia". A rewrite must now open with the answer's first number and keep its source.
- **Said like a person:** measurements are rounded the way you'd say them ("1,454 feet", not "1,453 feet 8+9⁄16
  inches") unless asked for exact; codes, times, dates, doses and money never are.
- **Models still loading:** right after a restart all three timed out. The answer now says they took too long and
  may still be loading, instead of "asleep or off"; the note it offers must share two of the question's words (it
  offered a history talk that shared only "Empire"); and no rough-day remark rides on a failure.

## 0.75.10
On the watch: "The Empire State Building is 1,454 feet tall… The next relevant fact you might need is that it was the
world's tallest building…". The small model read its instruction out loud.

- The one useful extra is now said plainly, never announced ("the next relevant fact", "you might need", "it's worth
  noting", "additionally"); for a general-knowledge question it may be one brief, genuinely interesting detail.
- Announcing lead-ins are cut from answers, from each sentence as it streams to a voice or the watch, and from the
  text shown afterwards; a bare pleasantry sentence is dropped while streaming too.

## 0.75.9
- **Home Mind once in the sidebar, on every device:** the bridge adds its own Home Mind item (with Fitness, Food,
  House…), so the add-on now turns off its built-in item through the Supervisor; without the bridge it comes back.
  The page used to hide the second item one browser at a time, which missed a desktop that hadn't opened it.
- **TickTick on the Home page:** with TickTick connected, the Reminders tile shows its tasks next to Home Assistant's
  to-dos: overdue and due within two days, soonest first, each with its list; with nothing due, the top undated
  ones by priority. Ticking one completes it in TickTick, and the add box adds to TickTick's inbox.

## 0.75.8
Re-test of 0.75.7 live: the padding, invented sympathy, street addresses and stiff misses are gone ("Your ENME 412
Final is tomorrow at 1:00 PM in the Math/Psychology Building, UMBC."). One slip left: on a rough day "Do take it gently
where you can" landed on "the capital of Australia". A rough day now colours only answers about the person's own day.

## 0.75.7
Live tests of 0.75.6 on gemma 4B, trying for repeats, blandness and lies. No example facts leaked and a false premise
("my dentist appointment tomorrow") got an honest no, but:

- **Padding and invented feelings:** the style model added "I trust this information is useful", "I trust you are
  prepared for this occasion" and "I am sorry to hear of the scheduling oversight" (there was none). It now rewords
  without a remark unless the answer is proud, disapproving, concerned or apologetic; a rough day is no longer passed
  to it as the answer's emotion; a rewrite with a stock pleasantry, a guess at feelings or 60+ extra characters is
  refused; and a closing pleasantry is dropped from any answer.
- **Time-wasting detail:** "the ENME 412 Final … at the Math/Psychology Building, UMBC, 1000 Hilltop Circle,
  Baltimore, MD 21250": the answer prompt now asks for a place's name, not its address (unless asked where), and
  never the same name or date twice.
- **Stiff:** "I am afraid there is no information regarding…" on every miss: contractions, and a few plain words.
- **Dinner ideas:** "Need: missing" (a model echoing the field's name) is gone, and the butler's pick leads.

## 0.75.6
**Less stiff on small models.** Small models copy examples far better than they follow adjectives, and the only
examples they saw were made by the fixed rules ("Logged: … Most satisfactory."), which taught the stiffness.

- **Examples:** the answering model now sees six hand-written answers in the butler's manner, each with the one useful
  extra it may add, and is told their facts are invented.
- **Facts first, wording second:** the style model rewrites the fact-checked answer from eight hand-written rewrites
  at a looser temperature (0.65, was 0.4). A rewrite that adds a number is refused now, as one that drops one was.
- **No `persona_model` set:** the model that answered rewords its own typed answer (spoken answers keep the rules,
  for speed).

## 0.75.5
**Jeeves speaks in the answer itself.** Answers came out bare because every answer prompt asked for "one short
sentence" and the butler was only bolted on afterwards: a fixed closer for a few moods, nothing on an ordinary answer.

- The answering model is now told to speak as the butler (or whatever the persona is named): the answer first, in a
  full sentence, then one more short sentence only when it saves a step (when it's due, where it is, what changed, a
  calendar clash, the obvious next step). No restating the question, padding, offers of help or "let me know".
- The wit setting carries through: "off" allows no remark, and never on health, safety or bad news.
- When the model already spoke as the butler, the rules don't add a second remark on top (congratulations and concern
  still come). With the persona off, answers are as before.

## 0.75.4
A red-team pass through four layers at once: getting the house to write its own automations, notes written to steer the
model, voice approvals, and what leaks to a guest. Every round of the bench unchanged (195/196).

- **Drafted automations:** refused outright if they restart or update Home Assistant, run shell, Python, REST or MQTT
  commands, delete or purge, create scenes, use a step it can't read, a templated target or service, or read lock,
  alarm, location or every device's state into a message. Anything outside the everyday domains needs the PIN, and so
  does turning on or triggering another automation or scene. Endless loops, repeats over 100, every-second triggers and
  "/0" are refused; nested steps are all checked.
- **Automation engine:** repeats only lights, fans, media and messages, and only to named devices; a bad time pattern
  no longer stops the clock; HA turning an automation back on cancels a run in progress.
- **Voice:** an automation that works a lock, the alarm, a door or a script it can't see inside isn't run or turned off
  by voice. "Yes, and unlock the door" isn't a yes; only the person who was asked can approve; an unknown voice can't
  start a phone approval; "in an hour" isn't done now; "never mind, unlock the …" asks again. Device names that read
  like instructions are hidden from the planner.
- **Notes that try to instruct:** caught in titles too, through look-alike letters, zero-width spaces, chat-template
  tokens and French, German, Italian and Spanish; tool results, the profile and "when I say" rules from calendars or
  email are marked or skipped; outside and inferred notes can't become profile facts.
- **Guests:** HTTP routes, SQL, views, the journal, quick answers and MCP results mask every code, password and where
  a key or password card is kept; guests can't save views. The morning brief leaves out weigh-ins, protein and health
  notes. A typo is never corrected to, or "Did you mean"'d as, a word only someone else's private note holds.
- **New option `body_owner`:** whose weigh-ins and unnamed health records are, so other household members don't see them.
- **Results link:** fetched only over https from the same host.

## 0.75.3
Round 7 of the hard questions (59 new, 40 passing at the start, 59 at the end; every earlier round unchanged).

- **Hops that reach the end:** "can everyone coming to dinner tomorrow eat the frittata?" follows the event's guest
  list to each guest's allergies; "anything in the pantry Mochi's owner can't eat?" goes from the cat to Dana; "the time
  zone of the person my birthday dinner is for" and "for our anniversary trip" find the place, and a city now wins
  over a region of the same name; "do I have everything for the frittata?" notices "used the last of the parmesan".
- **Totals and long talk:** "the most I've weighed in the past month" looks at every weigh-in; a long story is searched
  for its question first.
- **Whose "my":** Noa asking "my dentist" gets hers; "Sam Ortiz's bike vs mine" keeps yours; "Eli's mom's allergy".
- **Not about you:** songs, poems, children's games and questions about the assistant itself; "what do you
  remember about me?" lists what is remembered about you.
- **Fix:** notes that only share a person's name, or a common verb, were shown as "partly updated by" each other
  (Dentist by Grandma Ruth); they aren't versions of one fact.
- **Bench:** runs as if it were 8 pm, so results don't depend on the time of day.

## 0.75.2
Multi-step, tricky and obscure questions: six rounds of new test questions, each round's fixes attacked by a reviewer
and fixed (`tests/brain_bench.py`: 270 new questions, 194 passing at the start of their rounds, 270 at the end; the
earlier 196 unchanged).

- **Places and people from your notes, for the offline data:** "a pharmacy near my dentist" (Pikesville Dental), "how
  high up is the city my aunt lives in" (Denver), "how far is my next class" (UMBC), "a park near Eli's school";
  "Eli's mom" (Dana), "Dana's kid" (her son), "Noa's partner's dentist" (yours).
- **Questions that join sources:** a pet and the pantry ("is anything in my pantry bad for her cat?"), a logged meal and
  USDA ("did my swim burn off lunch?"), the leftovers and the calendar ("still good when Grandma Ruth visits?"), the
  calendar before or after an event, science or geography next to a personal part of the same question.
- **How people actually ask:** one word ("filter?", "chili?"), run-together speech ("isthegaragedoorclosed"), emoji,
  Spanish, French and Hebrew, "five k", "the Tuesday after next", "in 3 weeks", "the newest recipe I saved",
  "when I say the bike I mean my road bike", "Kathy's bike, no wait, mine".
- **Not about you:** titles and jokes, dreams, TV characters, someone's quoted text, hearsay about their things,
  relatives' medicines, hypotheticals ("if I had a cat"), other people's TickTick, "run a generator".
- **Privacy:** where a key is hidden is treated like a code; codes hidden from anyone unrecognised.

- **Questions with several parts:** each part gets its own sources. "Calories in a cup of lentil soup and what did I eat
  today?" keeps USDA for the soup; "I'm foggy today, did I eat late last night?" gets the fog suspects and last night's
  meal; follow-ups like "what about a cup of rice?" keep their food.
- **One step along a link:** "what is Dana's son allergic to?" finds "Eli is Dana's son", then Eli's allergy.
- **Second hops:** the lasagna in your freezer is looked up in USDA by its product name; "protein in the chicken I had
  for lunch" looks up the chicken; "fiber in the soup recipe per serving" looks up the recipe's ingredients; "do I have
  everything for the frittata?" checks the recipe against the pantry; "what upkeep is overdue and is its manual in my
  files?" searches Files for that item.
- **Outside:** "is it freezing outside?", "do I need a jacket?" and "should I shovel?" bring in the forecast; "weather
  in Paris?" and "a rain check" don't.
- **Speech and typing:** split words are joined ("ibu profen"), shortcuts read ("hav", "enuf", "tmrw"), corrections
  followed only when clear ("the rice, no wait, the lasagna", "is the door locked? I mean the back door"; "add eggs, no
  wait, milk" is left alone), slang and Spanish food words understood ("java", "huevos").
- **Not mixed up:** "the printer at work" or "my coworker's thermostat" isn't your home's; "my apple watch is missing"
  isn't the pantry; "a recipe for disaster" isn't a recipe; "take an umbrella" isn't a medicine; "my car insurance
  expires" isn't food.
- **Privacy:** codes are hidden from anyone the house doesn't recognise, typed as well as spoken (notes, Files, linked
  facts, and a guest link's search, even asked by name); workouts are
  personal; "I can only share health records with someone I recognise" is said only for a real match; instructions
  hidden in notes are flagged for Claude and Jeeves too.

## 0.75.1
From testing every offline database live on 0.75.0:
- **Gas station:** "walk or drive?" said walk and bring a gas can. ConceptNet words it "filling up car with gas", and
  the rule took the phrase's last word; now a vehicle anywhere in the phrase is what has to go, and what a place sells
  ("sell gas", "getting gas") is never something to bring. The car drives there.
- **Files by meaning, calibrated:** "what house upkeep is coming up?" brought back pages of a personal letter. Each
  question is now also compared with a fixed set of off-topic passages, and a section has to beat them by a margin
  (and stand out from the rest of your Files once there are many), so a vague question finds nothing rather than
  something loose. The passages are embedded once in the background.
- **"Coffee shops near UMBC":** places near a named place now work (before: only "near me", "nearest", "where is"),
  measured from that place, found by name or, for an all-capitals name, by its initials.

## 0.75.0
What the brain can reach, rebuilt over five review cycles and scored on a 196-question test set
(`tests/brain_bench.py`): 99 of 126 at the start, 195 of 196 at the end.

- **Your pages, findable like notes:** every recipe, medicine, habit, medicine dose you logged, upkeep item, tracker and
  suspected cause has a small search entry with the words people use about it, so "what can I make for dinner?", "did I
  take any painkillers today?" (ibuprofen, Advil), "what do I take before bed?", "how many days in a row have I
  stretched?", "what do I think makes me foggy?" and "what jobs around the house are coming up?" find them. Answers show
  the live line from the page (today's check, streak, due date, the recipe's ingredients). Kept in their own table, so
  the morning brief, tidying, export and backups never see them. Everyday questions ("play jazz", "good night", "take
  out the trash") don't touch them.
- **USDA food data in answers:** "how many grams of protein does a chicken breast have?", "calories in two eggs",
  "which has more protein, chicken or eggs?", "calories in Stouffer's meat lovers lasagna". Foods are found by the
  database's own names; the asked amount is worked out; cooked comes before raw unless you ask for raw; a dish USDA
  doesn't have is said so. Questions about what you ate stay with your meals.
- **Files by meaning:** each section of your Files is embedded in the background with the model the offline Wikipedia
  meaning search uses, so "my internet box is acting up, how do I restart it?" finds the router manual. Needs the
  Wikipedia meaning search downloaded.
- **Claude and Jeeves see more:** recall through the Claude link and Jeeves includes matching Files pages and page lines.
- **Health data stays yours:** medicines, the medicines log, trackers, suspected causes, a medicine checked off and
  weigh-ins are personal (an unknown voice or guest link gets none; a spoken answer is held back unless you're alone,
  routed privately, and with private_to_cloud "never" left out of Claude and Jeeves lookups). Medicines are personal by
  default. Older medicine and weigh-in notes are updated once. Guest links get no Files; ID numbers (SSN, policy,
  account, routing, member) are hidden unless you ask for that number.
- **Typo repair keeps real words:** a list of 50,000 common English words (wordfreq) means "head", "oven", "hose" are
  never "repaired" into note words; misspellings (recieve, plumer, kye) and spoken lowercase names ("where is cathys
  bike") are; short names don't collide ("Mya" isn't "May"); abbreviations stay (hrv).
- **One line per device:** for "is the garage open?" or "did I leave the printer on?" a switch's many logs are one line,
  the real newest; questions about the past ("did the garage open at all today?", "last week") keep them all.
- **Common sense for errands:** "walk or drive?" is answered from what the place works on (ConceptNet): the car goes
  to the car wash and the gas station, the dog comes to the vet, the clothes to the dry cleaner, the books back to the
  library; nothing for the park or "to buy a snack".
- **Smaller:** workouts get search words ("5k", "off the floor"); built-in nutrition studies rank below your own
  records unless you ask for evidence; "do I have the printer manual?" no longer lists the pantry; the answer step
  treats USDA and page lines as real sources.

## 0.74.1
- **Sketches, clean ink:** lines are drawn as round-ended segments whose width follows the Pencil's pressure, instead of
  an outline traced around the line, which could fold over itself on real Pencil input and leave little teeth and
  stray mini lines. Saved sketches, PDFs and SVGs use the same ink.
- **Sketches, less latency:** the line being drawn is redrawn once per screen frame instead of for each of the
  Pencil's ~240 points a second (about 17 times less work per point), and its last stretch is drawn right to the
  Pencil's tip, so smoothing no longer makes the ink trail behind.
- **Sketches, steadier look:** the floating bubbles and the toolbar no longer fade while you write.
- **Sketches, a compact ⋯ menu:** page (Endless or Letter), paper (plain, grid, dots, lines), Draw with a finger and
  Invert colours moved into ⋯ › Settings, leaving nine items in the menu, with tighter rows.

- **Sketches, full screen:** while you sketch, Home Assistant's sidebar is hidden (put back when you close), and the
  top bar becomes two frosted, see-through pills floating over the page (Done and the name; undo, redo, ⋯ and full
  screen). They and the toolbar fade while the Pencil writes. The button at the top right turns it off and on.
- **Sketches, text:** a Text tool (T): tap the page to type, or write with the Pencil and the iPad's Scribble turns it
  into typed text; tap a text to change it; tap a colour while typing to colour it. Select moves, resizes (the font
  grows with it), recolours, copies and deletes texts like ink; the eraser takes a text off whole. Texts are kept in
  the SVG and printed in PDFs (Helvetica).
- **Sketches, shapes:** hold at the end of a closed shape and it becomes a clean square, rectangle (turned or level),
  triangle, circle or oval; squares and circles when the sides are nearly even. A scribble is left alone.

- **Sketches, smoother ink with the Apple Pencil:** the Pencil's pressure is steadied from point to point and points
  closer than about 1.5 px are skipped, so thick lines no longer get bumpy, splattered edges.
- **Sketches, smart lines on the iPad:** the "is it straight?" check ignores hand tremor, the hold allows a little
  drift, and with light-touch lift on, easing off while holding no longer ends the line: a light dip pauses it, and it
  splits only if you press again.
- **Sketches, select:** the lasso shows only as a dashed outline (it was also drawn as ink), and one finger can lasso
  with the select tool even after the Pencil has been used.
- **Fixed:** a file changed in place (notes written on a PDF again, a sketch drawn on again) could show the old version,
  because the browser kept its copy; file contents now always check for a newer version.

## 0.73.0
- **Sketches, cleaner writing:** lines are smoothed as you write (not only after you lift), and pen lines get a solid
  core so sharp turns in thick ink no longer leave small triangles and dots of gap.
- **Sketches, smart lines:** hold the Pencil still at the end of a straight-ish line and it straightens, snapping
  level, upright or to 45° when close; the end follows the Pencil until you lift. Curves and letters are left alone.
  On by default (⋯ › Pencil and colours).
- **Sketches, select:** a lasso or a box selects the lines mostly inside it; move, resize (corners), recolour (tap a
  colour), Copy, Cut, Duplicate, Delete and Paste (also between sketches), with undo and keyboard shortcuts.
- **Sketches, Letter pages and PDFs:** ⋯ › Letter pages (8.5 × 11 in) or Endless paper; **Save as PDF** (vector ink,
  Letter pages with their ruling, or the drawing fitted to one page) and **Print or share (PDF)**.
- **Write on PDFs and pictures:** Write on it (PDFs) and Draw on it (pictures) in the viewer. Saved every minute and on
  Done as "<name> (with notes).pdf" next to the original, which isn't changed; Keep writing reopens the ink, still
  editable, on the original's pages. New route `POST /api/files/{fid}/replace` (notes PDFs only).
- **Sketches, autosave:** also saves right after a line once a minute has passed, so a missed timer can't leave a
  sketch unsaved.
- pdf-lib 1.17.1 (MIT, 0.5 MB) ships in `web/vendor` and loads only when a PDF is saved.

## 0.72.1
- **Sketches, cleaner lines:** a **Smoothing** slider in ⋯ › Pencil and colours, with a sample line. Higher settings
  even out shaky lines, both as you draw and when the line is finished. Each line keeps the smoothing it was drawn with.
- **Sketches, sizes for each tool:** the three size dots are now one button (or tap the tool you're on) that opens the
  tool's panel: a **Size** slider for the pen, highlighter and eraser each, the highlighter's **Strength**, and a sample.
- **Sketches, two erasers:** **Whole strokes** (as before) or **Part of a stroke**, which rubs out only the ink under it
  and splits the line in two; undo and redo put it back and take it out again.
- **Sketches, autosave:** a sketch is saved to Files every minute while it has changes, and when the app goes to the
  background. Its name is the day ("Dec 5, 2026", with " (2)" for a second one) until you rename it, and the line under
  the name says when it last saved. The handwriting is read when you tap Done, not on every autosave.
- **3D previews save battery:** STL, 3MF, OBJ and STEP previews draw only while they move (turning, zooming, the short
  glide after, a resize) instead of 60 times a second the whole time they're open.
- **Fixed:** a notice could stretch down the whole sketch page in Home Assistant's sidebar pages, and could cover the
  viewer's buttons there; a second save's "Saved" notice went away early.

## 0.72.0
- **Files open in Home Mind:** tapping a file's name opens it in a viewer over the page instead of a browser tab, so
  it works inside the Home Assistant app too. **Photos** swipe to the next one and zoom with a double-tap; **video** and
  **music** play here, music goes on to the next song with lock-screen controls; **PDFs** show every page with zoom and
  open again at your page; **ebooks** (EPUB) turn pages with a tap or swipe, with contents, text size and your place
  kept; **text files** show as text. Other files still open in a browser tab. A file sent to your phone opens straight
  in the viewer.
- **3D models and the printer from Files:** an STL, 3MF or OBJ opens as a 3D preview with its size, and **Print** puts
  it on the plate (House › 3D Print) to slice and send. A G-code file shows the slicer's picture, print time, filament
  and layers, and **Send to printer** puts it on the Flashforge without starting it (`POST /api/print/files/send`,
  admin only); Start in 3D Print starts it as before.
- **More files open in Home Mind:** **Word, Excel and PowerPoint** as a readable view (text, lists and tables; sheets as
  tabs; slides as cards with notes), **Markdown** formatted, **saved emails** with their attachments (open one or save it
  to Files), **zips** (look inside, open one file or take it out into the same folder), **calendar invites** with **Add
  to my calendar** on Home Assistant, **contact cards**, **audiobooks** (M4B, or anything over 20 minutes: your place
  kept, ±30 second skips, speed), **comics** (CBZ), **CAD** (STEP: a 3D preview, and **Print** saves an STL copy and opens
  the plate), **DXF drawings** (pan and zoom) and **GPX/KML routes** on an OpenStreetMap map with miles, climb and time.
  Office files, emails, zips, invites and contacts are read on the server with Python's own libraries
  (`homemind/fileview.py`, size-capped); new routes `GET /api/files/{fid}/view`, `/part/{n}`, `/entry`, and
  `POST /api/files/{fid}/keep` and `/calendar`.
- **Sketches with the Apple Pencil:** Files › ⋯ › **New sketch** (or **New sketch here** in a folder). Pressure ink, a
  highlighter and a stroke eraser, three sizes and eight colours, and plain, grid, dot or lined paper. The Pencil draws
  while a finger pans and pinches, with palm rejection, hover on iPads that have it, and two-finger tap to undo. Done
  saves an SVG to Files with the strokes inside, so **Draw on it** in the viewer opens it again. **Pencil and colours**: a
  slider so a very light Pencil touch counts as lifted (with a live pressure meter to set it), and **Invert colours** for
  dark paper with light ink. An unsaved sketch
  survives the app reloading. The handwriting is read by Claude (AI Task) after each save and written into the picture,
  so Files search finds sketches by what's written on them (`homemind/sketch.py`, `POST /api/files/sketch`; saves
  refuse anything in the SVG that isn't drawing).
- **Fixed:** the Files ⋯ menu items did nothing when tapped, and menus and notices opened behind the file viewer.
- **The viewers' libraries ship with the app** (PDF.js 6.5, epub.js 0.3.93 with JSZip 3.10, occt-import-js 0.0.23 —
  OpenCascade in WebAssembly, LGPL, 7.6 MB —, dxf-parser 1.1.2, Leaflet 1.9.4 and perfect-freehand 1.2.2, in `web/vendor`, rebuilt by
  `tools/build_viewers.sh`) and load only when a file that needs one opens. The map's tiles come from OpenStreetMap.

## 0.71.5
- **Plate, print profiles:** a Profile row above Process picks **Fine**, **Standard** or **Fast** in one tap, for the
  printer and nozzle chosen. Standard is the printer's own default and stays the default. Fast takes the thickest
  preset up to 0.7 of the nozzle (on the Creator's 0.4 nozzle, the 0.24 mm preset at 0.28 mm layers), with 10% infill
  and at most 4 top layers; the speeds stay the preset's own, since the Creator's are already near what the hot end
  can melt. Fine takes the preset nearest 0.3 of the nozzle (0.12 mm on a 0.4). Any change under Process afterwards
  shows as Custom.
- **3D Print, a picture of the print on the Creator's screen:** with Home Mind Slicer 0.5.0, files sliced in Home Mind
  carry a picture of the plate, so the printer shows the print instead of a plain file icon.
- **3D Print, the print's picture on the printer card:** while a file prints, its picture shows beside its name and
  progress. It comes from the slice the file was sent from (remembered across restarts), else from Home Mind Slicer's
  newest slice of that name (0.5.0), else from the picture inside the file, which the printer hands over. A file with
  none shows no picture, and each file is looked up once.
- **3D Print, a way back to the plate:** opened from the plate's Print step (Start… or Open 3D Print), 3D Print has a
  back arrow beside its name that returns to the plate, models and all.
- **3D Print, Slice a model picked the A1's nozzle:** the card listed the Bambu Lab A1's nozzles too, under the same
  "0.4 mm nozzle" name, and the A1's was the one chosen, so its quality list showed A1 presets. The card sends to the
  Flashforge, so it now lists only the Flashforge's nozzles; the A1 slices on the plate.

## 0.71.4
- **3D Print, Start follows the print until it begins:** after Start, the page goes back to the printer card and shows
  what the printer is doing with the file (getting the file and its percent, unpacking, heating), until the first
  layer. It says so when nothing has changed for a minute, when the printer goes back to Ready without starting, and
  when the printer reports an error code. Start's question no longer lists each filament's head; it only warns when a
  head is empty or holds another material.
- **3D Print, the printer's in-between states have names:** getting the file, unpacking it, preparing it, loading
  filament and cancelling now read in words, count as busy (so Cancel works), and the error code shows on the card.
  For ten minutes after each Start, Home Mind's log records every change in the printer's state, so a start that
  stalls leaves a trail.
- **Plate, round walls stay round in Preview:** the layer view drew the slicer's arc moves (G2 / G3) as one straight
  line from end to end, so small round parts such as a Benchy's chimney showed as a flat slab or not at all. Arcs are
  now drawn as arcs. The G-code itself was right; only the picture was wrong.

## 0.71.3
- **3D Print, the live camera works through Home Assistant:** 0.71.2's live video showed a broken picture, because
  Home Assistant's app page drops part of a video stream's header on the way through. The camera now sends its
  pictures over a WebSocket, which passes through untouched, and shows a fresh picture every half second if that
  can't connect. Everyone watching shares one connection to the printer, which closes soon after the last viewer
  leaves or the app goes to the background.

## 0.71.2
- **3D Print, Start uses the heads you chose:** filament 1 prints from head 1, filament 2 from head 2, and so on,
  the same as on the plate. Start no longer asks which head each filament uses (its suggestion picked the first head
  with matching material, which could be the wrong one). One confirm names each head, and warns if a head looks
  empty or holds a different material than the slice expects.
- **3D Print, live camera:** the printer camera now plays as live video instead of a single picture. If the stream
  won't open, it falls back to a fresh picture every half second while it's shown.

## 0.71.1
- **Plate, the prime tower is back:** a plate with two or more filaments gets its prime tower again. The slicer
  turned it off when every head was set to the same filament (PLA Basic in each), so the nozzles weren't primed
  between colours. The plate now sends each head's colour with the slice, which keeps the tower, and the preview
  draws it. Needs Home Mind Slicer 0.4.1.
- **Plate, black filament in the dark preview:** black (and other very dark) filament is drawn dark grey on the dark
  theme, so a black model no longer disappears into the background.

## 0.71.0
- **Files, delete a folder by dragging it:** press and hold a folder (or drag it with the mouse) and drop it on the
  Trash. Everything in it goes to the trash, kept for 30 days, and **Undo** puts the folder back as it was
  (`POST /api/files/folder/remove`).
- **Files, download and upload status:** a bar at the top shows the file's name, how much has come across and a
  **Stop** button while a file downloads or uploads, then "Downloaded" when it's done. On an iPhone a **Save** button
  opens the share sheet, so the file can go to Files or Photos.
- **Files, the storage circle:** the bubble shows how much of the whole Home Assistant drive is free, with
  "used of total" under it, and the circle shows how full it is. It turns red at 90% full.
- **Mic button:** the round mic button sits as far from the bottom of the screen as from its side.
- **Plate, layers you can see:** the slice preview draws each line as a solid, shaded bead the width of the nozzle,
  coloured by its filament, rather than a thin line. Layers below the one you're on are dimmed a little, so the
  current layer stands out. Very big prints draw the top 40 layers as beads and the rest as lines, so it stays smooth.
- **Bedroom comfort, compact rows:** heat, humidity and the air purifier each take a name line (with the room's
  reading, a picker for the options and an on/off switch) and a thin slider under it, left to right. Heat's picker has
  its presets, humidity's has 40, 45 and 50%, and the purifier's has its presets and Night mode. The same rows, and a
  **Desk switch** button, are in the Bedroom card on the home screen.
- **Undo bar:** the bar at the bottom with **Undo** uses the screen's width instead of squeezing into half of it, and on
  a page of its own it keeps clear of the mic button.

## 0.70.1
- **Bambu Lab A1, its AMS lite:** 3D Print has a **Bambu Lab A1** card for the A1's address, serial number and access
  code (on its screen with the network settings; kept on the box, never shown again). Home Mind then reads what's
  loaded in the AMS lite's 4 slots over the home network (`GET /api/print/a1`), read-only: nothing starts or changes
  on the A1. On the plate, with the A1 picked, each slot's filament follows what's loaded (the matching Bambu profile,
  or Generic for the material, as OrcaSlicer does when it syncs), the slot colours are the spools' colours, and the
  Printer tab shows the slots and how much is left. Sending prints to the A1 is still to come.
- **Pages reach the bottom again:** with Home Assistant's bar hidden, each sidebar page stopped short of the bottom of
  the screen by the bar's height, because Home Assistant still sized the page as if the bar were there. The page now
  takes the full height.
- **Plate, top bar under the notch:** with Home Assistant's bar hidden, the plate page took no room for the phone's
  status bar, so its top bar sat under the notch. It now leaves that room.
- **Plate, default filament:** a new slot starts as Bambu PLA Basic (or Generic PLA Basic) rather than the first
  name that ends in PLA Basic.

## 0.70.0
- **Slicer inside 3D Print:** the full slicer no longer has its own sidebar item. **Open the full slicer** in 3D Print
  opens OrcaSlicer's window right there, under 3D Print, with **‹ 3D Print** to go back and **Full screen** for its own
  page. The Slicer item (and the slicer app's own item) is hidden once; nothing else in the sidebar changes, and no
  Home Assistant restart is needed. If the slicer's address can't be read from Home Assistant, the button opens it as
  its own page as before.
- **Pages, one header:** each sidebar page (Fitness, Food, Health, House, Files, System) has one row at the top: the
  sidebar button, the page's name, and its own buttons. Inside Home Assistant this replaces Home Assistant's own bar
  (the one that said "Home Mind" on every page), so the page starts higher; the button opens Home Assistant's sidebar.
  Where Home Assistant's bar can't be reached, it stays and the page's button doesn't show.
- **Tabs as icons:** the tabs at the top of each page are icons in one even row (the name shows when you hover, and
  screen readers read it). On a wide screen the names show next to the icons.
- **Mic in the corner:** every page but Home has a mic button in the bottom-right corner. It opens the ask bar as a
  sheet from the bottom and starts listening; the answer shows there. Home keeps the mic in its own ask bar.
- **Files, new layout:** a search bar, the free space on the drive, folders as cards, **Recent files** (newest
  anywhere), and an **Add files** box. A folder opens in a window over the page with its folders, then its files, and
  **Add files to this folder**; search results and the Trash open in the same window. Each file's **⋯** opens a sheet
  with Open, Download, To phone and Rename / move. The **⋯** at the top has Trash, New folder and Add files.
- **Files, drag to move or delete:** drag a file (press and hold on a phone) and a **Trash** zone slides up at the
  bottom while the folders light up. Drop it on a folder to move it, or on Trash to delete it, with **Undo** in the
  bar. Delete on a file with the keyboard does the same. Files from a computer can be dropped anywhere on the page.
- **Fitness:** the quick log has its button inside the box; Workout gets its own row above the four goals on a phone;
  the day chips are one row you swipe; the rest timer and exercises are larger and easier to tap; Sync Home/Food is a
  switch.
- **Food:** the day's totals are one even row; the date buttons and the meal box are larger; **Today** only shows when
  another day is open.
- **Health:** Send report is an icon at the top. The rated-days ring counts to 10 until patterns unlock, then to 21
  (when they get reliable), instead of showing 16/10.
- **House and System:** the four scenes are one even row; System's getting-started notes are an amber card, the six
  numbers a 3 by 2 grid, and the Persona on/off is a switch.
- **Colours:** in light mode the page, borders and blue match the Home page.
- **3D Print, Plate, Home Mind's Files:** **Add a model** also lists the STL, 3MF and OBJ files in Home Mind's Files
  (every folder, newest first, with the folder's name), under the slicer's Models folder. Files has `?ext=` for this.
- **3D Print, Plate, Bambu Lab A1:** the printer list under Presets has the Bambu Lab A1 (each nozzle) after the
  Creator 5 Pro. Picked, the plate becomes the A1's 256 mm bed with four filament slots (AMS lite) and its own
  qualities and filaments. Home Mind doesn't send to the A1: after slicing, **Download G-code** saves the file, to
  print from Bambu Studio or the A1's microSD card. Needs Slicer 0.4 (no update).
- **3D Print, choosing a model on an iPhone:** STL and 3MF files are no longer greyed out in the phone's file picker
  (iOS has no type for them, so the picker now shows every file, and the page checks the name instead).

## 0.69.0
- **3D Print, Plate:** a new layout, laid out like a phone slicer. Tabs at the top: **Prepare**, **Preview** and
  **Device**. The 3D view sits in a card with undo, redo, see-the-whole-plate and full screen, and stays in place
  while the lists under it scroll. Under it, a row of
  tools (add, copy, arrange, lay flat, colour, delete), then **Presets** (printer, each filament slot, process) and
  **Plate** (each model with its filament, its size in mm and Remove). A finished slice opens Preview (time,
  filament, layers and the layer slider); sending opens Device (the printer, its loaded filaments, and Start).
- **More print settings** in the Process sheet: layer height, walls, top and bottom layers, infill and its pattern,
  supports and their style, brim, seam and prime tower. Anything left on Preset uses the preset's own value. They go
  to Home Mind Slicer as `set` on `/api/print/slice` (needs Slicer 0.4).

## 0.68.1
- **Sidebar, Home Mind twice:** each visit, if the start page is any item named Home Mind other than Home Mind's Home
  page, Home Mind's Home page becomes the start page, and other items named Home Mind are hidden. Not after **Undo**.
  What the page saw of the sidebar (the start page and the items named Home Mind) goes to Home Mind's log.

## 0.68.0
- **3D Print, Plate:** a phone slicer page (the **Plate** card at the top of 3D Print). The printer's bed fills the
  screen; one finger turns the view, two move and zoom, and a double-tap on an empty spot shows the whole plate. Add
  STL, 3MF or OBJ models from the phone or the slicer's Models folder, tap one to pick it, then Move, Rotate or Scale
  it with the handles (tap the button again to type numbers). The top bar adds, duplicates, arranges, lays a face
  flat, sets each model's filament (1 to 4, in the colours loaded in the printer), changes the nozzle, quality,
  filaments, supports and infill, and deletes. Models off the bed turn red. **Slice** sends the plate as it is laid
  out to Home Mind Slicer (0.3 or later), then shows the print layer by layer with a slider. **Send to printer**
  uploads it, and **Start…** goes back to 3D Print, which asks about the heads and the bed before anything starts. The
  plate stays in the phone's browser between visits. The 3D view uses three.js (MIT), served by Home Mind itself.
- **Plate, edge to edge:** inside Home Assistant the plate page's bars sit clear of the notch and home bar, using the
  sizes Home Assistant sends.
- **Slicer in the sidebar:** the bridge (0.4.1) adds a **Slicer** item after 3D Print that opens Home Mind Slicer's
  page, when that app is installed. Admins who already have Home Mind's sidebar get it put after 3D Print, and the
  slicer app's own item is hidden. Home Assistant needs one restart to load the new bridge.
- **Plate, top bar:** the buttons along the top shrink to fit a phone's width, so none runs off the edge.
- **Sidebar, the second Home Mind for good:** each visit checks the start page, and if it is still Home Mind's own app
  page (so the sidebar lists Home Mind twice), Home Mind's Home page becomes the start page. Not after **Undo**. The
  page is no longer kept by the phone between updates, so a new version shows the next time it opens.

## 0.67.2
- **Sidebar, the second Home Mind:** Home Assistant always lists the page it opens on first, even when it is hidden,
  so an older start page (Home Mind's own app page) showed as a second **Home Mind**. Home Mind's Home page becomes
  the start page instead, and items set not to show in the sidebar are hidden too. **Undo** puts both back.

## 0.67.1
- **Edge to edge on a phone:** inside Home Assistant, Home Mind now draws under the phone's home bar and notch itself
  (Home Assistant sends the sizes), so its pages reach the bottom of the screen. On a sidebar page, a tile's window
  opens all the way to the bottom edge.
- **Sidebar, once more:** items added since Home Mind set up the sidebar (a second Home Mind item, a new dashboard)
  are hidden too. What was hidden stays hidden, and **Undo** still puts back the sidebar from before Home Mind.

## 0.67.0
- **Pages in the sidebar:** the Home Mind Bridge (0.4.0) adds Home Mind, Fitness, Food, Health, House, 3D Print, Files
  and System as their own Home Assistant sidebar items (admins only). Each opens just that page, without Home Mind's
  own menu. The first time an admin opens Home Mind after this, the sidebar becomes those pages, then the Slicer, with
  Overview at the bottom; the other items are hidden (they still open from Settings or their own address). The earlier
  sidebar is kept, and **Undo** on the note puts it back. Home Assistant needs one restart to load the new bridge.

## 0.66.1
- **3D Print, Full slicer:** **Open the full slicer** opens OrcaSlicer's own window (Home Mind Slicer 0.2's page in
  Home Assistant). **Open the chosen model in it** puts the model into the slicer's Models folder first. G-code
  exported to the slicer's Prints folder is listed with **Send to printer**, and **Start…** asks about each head the
  file uses.

## 0.66.0
- **3D Print** (House, new tab): connects to a Flashforge in LAN mode (Creator 5 / 5 Pro, Adventurer 5M, AD5X) over its
  own HTTP API on port 8898. Type the printer's address (or press **Find** to search your network), serial number and
  Check Code once; they stay in `/data/flashforge.json` and the Check Code is never shown again. The tab shows the
  state, progress, time left, bed, chamber and each head's temperature and loaded filament, files on the printer,
  Pause / Resume / Cancel, the light and a camera picture.
- **Slicing:** a model file (STL, 3MF, OBJ, STEP) goes to the new **Home Mind Slicer** app (OrcaSlicer with the
  printer's own profiles), picked by nozzle, quality and a filament per head, with supports and infill. It answers with
  the print time, grams of filament and a picture of the plate. **Send** puts the G-code on the printer without
  starting it; **Start** asks which head each filament uses and starts only after its own question. Nothing else
  starts a print: `/api/print` is admin only and not a model tool.
- **`slicer_url`** (empty): where the slicer app answers, when it isn't the one from this repository.

## 0.65.4
- **No "reference passages" in a personal "I don't know":** when a question about you finds nothing, the answer no
  longer names the reference passages it never used: "that information isn't in your notes or reference passages"
  becomes "that information isn't in your notes". An answer that does come from a passage keeps saying so.

## 0.65.3
- **"I don't know" says what to tell:** a personal question the notes don't answer now always ends with what you can
  tell it, worded from your question: "I do not have information about where you park at work. Tell me where you park
  at work and I'll remember it." Answers that already say so ("you haven't told me your work location") are left as
  they are, and a real answer like "You don't have anything on Monday" isn't touched.

## 0.65.2
- **Personal answers say "you":** notes are often saved in your own words ("I had a burrito", "My automation ..."),
  and the answering model copied them back as "I" and "my". It is now told that "I" and "my" in a note mean the person
  asking, and to answer with "you" and "your".
- **"Your notes", not "the memory notes":** a personal answer that talked about "the memory notes" now says "your
  notes", and "according to the memory notes" goes.
- **Say what's missing:** when a personal question isn't answered by your notes, the answer names the missing fact and
  that you can tell it ("I don't know where you work. Tell me the address and I'll remember it.").

## 0.65.1
- **Planet records:** for "Which planet is the hottest?" (no area asked, so the Solar System is assumed), a page about
  planets of other stars ("List of hottest exoplanets", KELT-9b) no longer counts as saying the plain record: its
  "hottest planet" is another area's.
- **"The notes do not state ...":** an answer that only says the notes don't state, specify, list, provide, indicate,
  show or give the answer is now the plain "I can't find the answer to that in Wikipedia." like "do not contain".

## 0.65.0
- **Date questions:** "When did the Louvre open?" now always shows the info box line for the question's verb
  ("Established: 10 August 1793") and the intro's own dated sentence ("Founded on 28 November 1660, ..."). Before, later
  lines that only shared the verb or had some year won ("reopening in 1946", the 1662 charter). On a date question, a
  page named for part of the subject ("Toyota Manufacturing UK", "University Press plc") counts against it when the
  subject's own page was found: its "Founded" line is another body's date.
- **Who held an office when something happened:** a second step finds the event's date on its page, then whose term in
  that office covers it, from each person's own intro ("37th president of the United States from 1969 to 1974"), also
  following "Preceded by" / "Succeeded by" from a guessed holder whose term is off. In a handover year the one who had
  taken office by the event's day is kept ("inaugurated on January 20, 1989"). That person is shown first and the
  guessed one with the wrong term isn't shown. Apollo 11 got Kennedy (named in the mission pages for his 1961 speech)
  and the Berlin Wall got Reagan.
- **Narrower records:** an answer whose record is over less than the question asks is caught: "on mainland Africa" for
  the world's longest coastline, "outside of the Alps", "the hottest of the five exoplanets", or a record of another
  thing ("the longest known year" for the longest day). A word the question itself uses doesn't count ("mainland
  Australia" for Australia). "Which planet is the hottest?" is read as a record question, and a planet or moon question
  with no area means the Solar System.
- An answer that only says the notes don't hold it ("The memory notes do not contain ...") now says it can't find the
  answer in Wikipedia.
- **`knowledge_wiki_neighbors`** (off): each picked passage sentence comes with the sentence before and after it, as
  room allows.

## 0.64.1
- BM25F's weights fitted on the wiki bench's tune questions (main and tricky, 107 with an answering page found): a
  page the model named weighs 6 (was 1.5), and a pair of question words side by side nothing (was 0.3). With them,
  the answering page is shown for 102 of the 107, against 98 with the starting weights. The other weights changed
  the count by one question at most and stay as they were. The test questions weren't used.

## 0.64.0
- **`knowledge_wiki_bm25f`** (off): Wikipedia pages ordered by BM25F, the standard search-engine score, in place of
  the hand-set word counts and their one-by-one patches (a number counts 2, a name counts 2 on a page not named for
  it, the guess adds 1). Each question word counts by how rare it is in Wikipedia, from word counts over the meaning
  index's article intros (built once: `POST /api/knowledge/wiki_df`, or in the window once the option is on); a word in
  the title counts more than one in the intro or the passage; repeats add less and less; long text doesn't win by
  length. What words can't see (the model named the page, the name search found it, its superlative fits) are
  features with weights. The passage's sentences are picked by the same rarity.
- Wiki bench variant `bm25f`: every question keeps its trace with each page's raw features, so
  `tools/fit_bm25f.py` fits the weights on tune runs; `/api/knowledge/search?passages=1&bm25=1` tries it on one
  question.

## 0.63.4
- A page the name search found first keeps the bonus a guess gives when the model also names it. "What year was the
  University of Bologna founded?" read the university's page by name, so the model's guess of the same page added
  nothing, and the page fell to fourth, out of view, behind pages that only mention Bologna.

## 0.63.3
- A name the question gives counts double only on a page not named for it (the Tigris page saying "passes through
  ... Baghdad"), and stays a "light" word in its own page's sentences. In 0.63.0 every page repeating "University of
  Bologna" outranked the university's own page, which lost its "founded in 1088" line.

## 0.63.2
- The "longest/shortest" tie-break counts only a measurement of the thing asked: for "the shortest day", Mercury's
  "Synodic rotation period: 176 d", not "a diameter of 1,550 km" (which pushed Jupiter's page out in 0.63.1).

## 0.63.1
- "Who was president/monarch when X happened": when the passages' own dates rule the answer out (Edward VII's page
  ends in 1910, the Titanic sank in 1912; Wilson served from 1913), the model gets one more try, told the dates. With
  the event's date shown in 0.63.0, the model still answered Edward VII.
- The "longest/slowest" tie-break counts a measurement ("164.8 years", "243 days"), not any number: dates like "4 and
  12 August 1845" no longer win it.

## 0.63.0
Five fixes to which Wikipedia lines a question is shown, each found in a wiki-suite miss and confirmed with new
look-alike questions (plus controls that already worked) before the fix.
- The sentence that answers, not one that shares a word: a planet's "year" is its orbital period and its "day" its
  rotation, "rotates"/"spins" find "rotation", "slowest" finds "slow", and a river "passes through" a city as well as
  flowing through it. For a "longest"/"slowest" question a sentence with a measurement wins a tie. "Which planet has the
  longest year?" showed Neptune's "yearly retrograde cycle", never "orbits the Sun once every 164.8 years".
- "Who was president/monarch when X happened": the event's own page (guessed, or found by the event's words) is always
  shown, with its date. The Titanic question showed only Edward VII's page and answered Edward VII.
- A name the question gives counts double, but only standing alone: "Lyon County, Nevada" no longer counts as Lyon, so
  US rivers stop outranking the Rhone, and "Tigris ... passes through ... Baghdad" beats "the Haditha Dam supplies
  Baghdad".
- A guess that lands on a list of pages ("Mercury") tries the question's words ("Mercury (planet)") instead of being
  dropped.
- A record among one kind ("the longest known year of any transiting planet") is a looser claim than the record among
  all planets: marked loose, not a match.

## 0.62.0
Six fixes to how Wikipedia pages are matched to "biggest", "first" and "second-highest" questions, each found in a
wiki-suite miss and confirmed with new test questions before the fix.
- **A "first … to" page may use another verb.** "The first person to conduct a spacewalk" now answers "perform a
  spacewalk"; before, the page lost its match and another "first Soviet …" line marked it narrower, so Leonov's page
  fell to 4th and the answer named Anatoly Solovyev. "Set foot" vs "walk", "go to" vs "journey into" likewise. A
  different verb is neutral, not a match: "fly over the South Pole" still doesn't answer "reach".
- **Each question word is found once on a page.** "Outer space during the first … spaceflight" matched "space" twice
  and read as a narrower claim (Gagarin).
- **An extra plain word is a small mark, not a drop.** "The tallest living terrestrial animals" no longer buries the
  giraffe (17th) and "the largest terrestrial lizard" no longer removes the Komodo dragon. It costs a little, and a
  page the model named is kept; an extra name ("the first British woman", "the first American") still counts as
  narrower.
- **Two-letter guesses are opened**: K2, Io and Ur were thrown away.
- **A title isn't a claim.** "Longest Day is a novel" no longer answers "Which planet has the longest day?".
- **"Second-highest" questions get the fit check**, with their rank: "K2 is the second-highest mountain on Earth"
  fits; "the second highest mountain in Guangzhou" is narrower; "the highest mountain" is about another one.
- **The "closest I have" line is no longer put in Wikipedia's mouth.** "It only says that venus has the shortest solar
  day" quoted the model's own (false) sentence as Wikipedia's and lowercased the name; it now says it couldn't confirm
  it, and keeps a name's capital ("pakistan" too).

## 0.61.2
- **The wiki judge is told when the expected answer is only key words** (the main and trick sets give "layer" for
  "What is 3D printing?"). It marked good definitions wrong for missing the word; now it judges the meaning. Its
  false-claim list holds only statements from the answer, not its own reasoning.

## 0.61.1
- **Long-tail questions for the wiki suite** (`"questions": "longtail"`): 83 facts too obscure for a small model to know
  (minor inventors and scientists, small-town county seats, shipwrecks, rare species, odd buildings, old football
  clubs, obscure wars, cult novels), each checked against its article. The main and trick sets are mostly common
  knowledge, where a 4B model alone did as well as with search; these show what search is for.

## 0.61.0
- **A judge for the wiki suite** (`"judge": "<model>"`, arms `model` and `model+brain`). After every question is
  answered, the judge reads each answering article (its opening, infobox and the paragraphs holding the answer) and
  marks the answer right, wrong or no answer, with any false claims it makes. `judged` counts an answer only when it's
  right with no false claim. The keyword grade passed answers like "the bamboo giraffe, a species of elephant" and
  "Australia has three capitals"; the judge doesn't. Judging runs after the answers so the two models don't take
  turns loading.
- **Judge a finished run again** (`"rejudge": "<run id>", "judge": "<model>"`): the same answers, graded as a new run.
- **`GET /api/knowledge/search?articles=A|B`**: those articles' opening paragraphs (`paras`, default 3), to check a
  question's answer is in its page.

## 0.60.2
- **Wiki grader:** a middle initial ("John A. Roebling", "Harry S. Truman") no longer ends an answer's lead sentence,
  which had graded correct answers wrong.

## 0.60.1
- **The wiki suite can ask a model alone** (`"arm": "model"`): no Wikipedia, no notes, graded like `model+brain`. This
  compares a small model with search against a bigger one without it.
- **`knowledge_wiki_cite_check` only steps in when an answer credits Wikipedia** (or "the passages"). In 0.60.0 it also
  pushed back on answers from the model's own knowledge when the passages had missed ("the Burj Khalifa ... according
  to general knowledge" became "I'm not certain").

## 0.60.0
Fixes for the trick questions, each its own option (off until the wiki suite shows it helps), and a stricter grader.
- **`knowledge_wiki_personal`:** a general question said with I/my/we ("I've always wondered, how tall is the Eiffel
  Tower?") searches Wikipedia when the notes have nothing close. Only the part that asks something is searched ("how
  tall is the Eiffel Tower?"), and the answer is treated as a general one. A question whose asking part is about the
  user's own things ("where did I leave my keys?") never gets Wikipedia.
- **`knowledge_wiki_spell`:** a question word close to a word in a guessed title ("Napolean" / "Napoleon Bonaparte")
  counts as that word, so a misspelling doesn't drop the right page.
- **`knowledge_wiki_guess_all`:** every general typed question gets article guesses, not only who/what/which shapes
  ("Picasso birthplace", "Apart from Hawaii, which state ...").
- **`knowledge_wiki_cite_check`:** a typed answer naming people, places or numbers the passages never mention is asked
  once more, told which ("Woodrow Wilson" for the president when the Titanic sank).
- **Wiki suite:** `"switches": "personal,spell,guess_all,cite"` turns them on per run. Answers are graded on their lead
  sentence, with a right answer needed before any known wrong one (`accuracy`); the old any-string-anywhere check is
  `accuracy_loose`. A question about the user with no reference is answered with the notes-only rule, as Home Mind
  does. The trick set gains six questions about the user's own things (kind `mine`), and both sets list known wrong
  answers.

## 0.59.3
- **Trick questions for the wiki suite** (`"questions": "tricky"`): 72 questions in ten kinds, half tune and half
  test: general questions said with I/my/we, misspellings, names shared by different things (Mercury, Georgia, Java),
  two-step questions, negation, superlatives the 0.58.2 rules weren't written for, old names, things described but not
  named, bare keywords, and false premises. `by_type` shows which kind of trick fails.

## 0.59.2
- **The wiki suite can give a model longer to guess** (`"guess_timeout": 30`, 1–120 s), to measure a slower model's
  title guesses apart from its speed. Answers keep their own limits (2.5 s by voice, 6 s typed).

## 0.59.1
- **See what's loaded, and unload it.** System › Models has a new **Loaded in memory** card. It lists what each Ollama
  computer holds now (its `/api/ps`), with each model's size and whether it runs on the GPU, partly on the GPU or on
  the CPU. A model not fully on the GPU answers many times slower; on Dec 2 every title guess timed out at 6 s that
  way. **Unload** frees one model and **Unload all** frees everything (Ollama `keep_alive: 0`). Nothing is deleted:
  the next question loads the model again.
- API: `GET /api/models/loaded`; `POST /api/models/unload` with `{"name": <Home Mind model name or Ollama model id>}`,
  or no name for everything. A llama.cpp server (type `openai`, like Bonsai) can't be unloaded this way: stop it on
  its own computer.
- Tests: `tests/test_unload.py` (a fake Ollama server), added to CI.

## 0.59.0
- **A reranker for Wikipedia passages.** A small cross-encoder (cross-encoder/ms-marco-MiniLM-L6-v2, 22M parameters,
  91 MB) reads each candidate passage together with the question and scores whether it answers it. With
  `knowledge_wiki_rerank` on, that score orders the passages instead of word counts and the superlative rules; a
  NARROWER mark stays on a passage as a hint for the answering model. It runs in numpy like the meaning search, on this
  machine, about a dozen passages per question in one batch. Off until the `wiki` suite shows it helps: run it with
  `"variant": "rerank"` (the model downloads with `POST /api/knowledge/wiki_rerank`, or in the window once the option is
  on). The wiki suite's traces show each passage's reranker score.

## 0.58.2
Wikipedia pages the model named correctly were being dropped. Fixes found with the 0.58.1 traces:
- **"The longest river in the world" answers "the longest river in Africa"** when the page is about a river in
  Africa (the Nile). It used to count as a narrower area and lose to bridge pages that repeat "river" and "Africa".
  The world's highest mountain, in Asia, still doesn't answer "highest mountain in Africa".
- **"The most populous city in Canada" answers "the largest city in Canada"** (cities and towns only; "largest
  country" is by area).
- **"The highest hardness of any natural material"** answers "the hardest natural material", and "the largest
  wingspan of any living bird" is a comparison class, not a narrower area.
- **Portal, Template and other non-article pages are skipped.**
- **A guessed page is checked against all of its text**, not only its first three paragraphs, even when another search
  found it first ("Time management" names the Eisenhower matrix further down).
- **Title guesses for more questions:** every who/which question, and "developed", "proposed", "reclassified",
  "reigned", "sculpted" and the like.

## 0.58.1
- **Why a Wikipedia page was or wasn't shown.** `passages()` can keep a trace of every page it looked at: which search
  found it (name, guess, meaning, word), whether the word check let it in, its score and superlative fit, and why it
  was dropped. The wiki suite saves it for each question it misses, and `/api/knowledge/search?passages=1&trace=1`
  returns it (add `guesses=Nile|Congo River` to try a model's title guesses).

## 0.58.0
- **Wikipedia's word search works again.** With libzim 4 (what the add-on installs), full-text results come back as
  objects, not paths, and every one was skipped, so the word search only ever returned the two title matches. A
  question worded differently from an article's title ("Which cosmonaut flew Vostok 6?") now finds it by the words in
  its body.
- **A Wikipedia test with real questions.** The new `wiki` suite asks 147 general questions (half for tuning, half held
  out) whose answering articles are known, and scores whether one of them was shown and, with a model, whether the
  answer is right, with timings. Arms: `brain` (search only), `guess` (a model names articles first) and
  `model+brain` (the model answers). Variants: `old` (word search before this fix), `now`, `rrf`, `hyde` and `both`.
  Run it from `/api/tests` or the MCP `mind_run_test` tool with `"suite": "wiki"`.
- **Two ways to search, off until the wiki suite shows they help:**
  - Mixed search (`knowledge_wiki_fusion`): the name, guess, meaning and word searches give ranked titles that are
    merged by reciprocal rank before any article is read; the usual word, superlative and narrower checks still decide
    what is shown.
  - Search with a made-up answer (`knowledge_wiki_hyde`, HyDE): the title-guess call also writes one sentence
    answering the question, which is embedded as an article paragraph, averaged with the question and searched by
    meaning. What it finds must share the question's words. Typed questions only (about 40 more tokens).

## 0.57.7
- **"Are there any papers on dark energy?" gets papers.** "Are there any…" also reads like a question about a place
  nearby, and it got the nearest "energy" business 27 miles away. A question that asks for papers now gets the arXiv
  lines first, and the nearby places only when no paper matches.

## 0.57.6
- **The arXiv harvest says when it's waiting.** When arXiv asks it to wait, or doesn't answer, the System card's arXiv
  row and the log say so, and a connection that doesn't open gives up after 30 seconds instead of ten minutes.

## 0.57.5
- **The arXiv harvest starts.** arXiv refused the first month ("start date too early": its records begin on
  16 September 2005, not the 1st) and would have refused the current month for reaching past today. The months now
  start at arXiv's earliest date and stop at today.

## 0.57.4
- **Research papers, offline.** Home Mind now harvests the titles, authors and abstracts of every arXiv paper (about
  3.2 million; arXiv's metadata is public domain) from arXiv's own metadata service, one request every 3 seconds as
  arXiv asks, inside the download window. The first harvest goes a month of the archive at a time and picks up where it
  stopped the next night; after that a weekly run brings in new and changed papers. "Are there any papers on
  room-temperature superconductors?" or "what does the research say about dark matter?" gets the best three with their
  first author, year and arXiv number, by voice too. Abstracts only, never the papers. The System card shows how far the
  harvest has got. Option `knowledge_papers` (on).

## 0.57.3

- Wikipedia: "Most Muslims are immigrants ..." no longer counts as an answer to "Which country has the most Muslims?". Only "the most" or "X's most" ranks.

## 0.57.2

- Wikipedia: a guessed article is opened by its exact title ("Laika" is the dog, not "Laika, LLC"), falling back to search for a list page or a miss.
- "The first American to climb Mount Everest" is marked as a narrower claim when the question asks about the first people; "the first to orbit the Earth" counts for the page's own subject.
- Small words inside a question's tail ("to orbit the Earth") and a place the question itself names ("to walk in space") no longer read as a narrower claim, so John Glenn's and Alexei Leonov's pages count.
- "Largest and longest" and "tallest uninterrupted" no longer read as narrower; ranks up to twentieth do.
- The line said in place of a made-up superlative answer skips narrower lines ("largest hot desert").
- Answers no longer talk about what "the provided memory notes" don't hold; the title guess waits up to 6 s for typed questions.

## 0.57.1
- **The title guesses now actually run.** 0.57.0 only asked for them when a model was named in the request; an
  ordinary question, whose model the router picks, never got them. The router's pick is now used for the guess too.
- **An answer that makes a smaller claim is caught.** "India has the third-largest number of Muslims" or "the liver is
  the largest internal organ" is replaced by a page line that answers the question, or says plainly that Wikipedia
  only said the smaller thing.
- **"I couldn't confirm this in Wikipedia" no longer comes with a Wikipedia source line.**

## 0.57.0
- **Fact questions look where the answer is, not only where the words are.** For a general "who/what/which" question,
  the model first names the two or three Wikipedia articles it thinks answer it ("Valentina Tereshkova" for "Who was
  the first woman in space?"). Those pages are opened alongside the search and kept only when they hold the
  question's words, so a guess is checked, never trusted.
- **Narrower claims are marked.** A page that says "the largest internal organ" or "the first British woman" is
  labelled as answering a smaller question than the one asked, and the model is told not to give its subject as the
  answer.
- **The source line credits the page that holds the answer**, not the first page shown, and none when no page does.

## 0.56.3
- **Superlatives read the whole sentence.** "The highest mountain and the only three-thousander of the Northern
  Limestone Alps" no longer passes as the highest in the Alps, and the Alps page's own "Peak: Mont Blanc" now counts.
  "The first woman to win the Nobel Peace Prize" no longer answers "the first woman to win a Nobel Prize": the words
  after the thing asked about have to fit too. "In the world" later in a sentence no longer hides "in Africa" before it.

## 0.56.2
- **"Biggest or highest" questions read the right page.** "What is the highest mountain in Africa?" was answered
  "Mount Stanley" from a page that calls it the highest mountain of the Congo, because it shared as many words with
  the question as Kilimanjaro's page. Now a question with a superlative (highest, tallest, largest, longest, oldest,
  first, most…) knows the area it asks about (Africa, the Alps, the world when it names none), reads more pages, and
  a page counts only when its own superlative covers that area: "in southern Africa", "of Switzerland", "second
  highest" or "the tallest dog" don't answer it, and drop out once a page that does is found.
- **No made-up names.** When the answer to such a question names something the Wikipedia passages never mention
  ("Tannenberg Falls, Germany"), the passage sentence that answers it is said instead; with none, the answer says it
  couldn't be confirmed. These answers aren't streamed by voice, so they're checked before they're spoken.

## 0.56.1
- **System › Offline reference lists every database.** Besides the USDA food data and Wikipedia, the card now shows
  the science tables, ConceptNet, GeoNames, WordNet and Wiktionary, the survival guides, the Wikivoyage travel guide,
  the Maryland places and the Gutenberg books (or "off"), each with what's in it or why it isn't there. An earlier
  download error no longer stays on a part once it's ready.
- **"What should I see in Rome?"** is a travel question now (so are "what can we eat in…", "places to visit",
  "must-see"), and a real city or country in a question is never "repaired" to a word from your notes: Rome was
  being read as Home.
- **Emergency kit.** A guide passage that has the question's words together ("a kit of emergency supplies") now
  comes before one that only has them apart, so "what should I put in an emergency kit?" gets Ready.gov's list.

## 0.56.0
- **Files: your own drive.** A new Files page keeps any file (PDFs, photos, Word, Excel, PowerPoint, anything) in
  folders on your Home Assistant, in the documents folder (`/share/home-mind/docs` by default), so it's also on the
  network as the Samba share. Upload from the page (on the phone app that's Photos, the camera or Files), or drop
  files into the folder over the network and they're picked up within five minutes. Rename, move, add a note, make
  folders; a deleted file sits in the trash for 30 days.
- **Find a file by name, note or what's inside.** Search covers the file name, its folder, your note and the words
  inside PDFs, Word, Excel, PowerPoint, OpenDocument, CSV, RTF, emails and text files. Office files are now read by
  the documents layer too, so "ask" can quote them.
- **Ask for a file by voice, in the ask bar or on the Pebble.** "Find my lease", "where's my insurance card?", "what's
  in my Taxes folder" answer with the file; "send my budget spreadsheet to my phone" (or "yes" to the offer, or "send
  it to my phone") pushes a notification that opens the file in the panel. Sending needs a token that can write.
- **Safe to open.** Files come back only with a token; web pages and other active files download instead of running
  in the panel.
## 0.55.2
- **Nearby places download.** Geofabrik no longer offers Maryland as free shapefiles (the old address sends you to
  its home page), so the place list is now read from Maryland's .osm.pbf extract, whose address is looked up in
  Geofabrik's index each time. Home Mind reads the extract itself, with no extra programs: shops, services, places of
  worship, parks, stations and petrol stations, named or not, with a building drawn as an outline placed at its first
  corner.

## 0.55.1
- **Places and books download.** The Maryland map extract and Gutenberg's catalog are now asked for under Home
  Mind's own name, as Wikivoyage already was. A download that comes back as something other than the archive (an
  error page) is said in the status with what came instead, deleted and fetched again; the book texts wait for the
  catalog instead of reporting an error of their own.

## 0.55.0
- **Travel guide.** English Wikivoyage (Kiwix's text-only copy) is downloaded inside the download window, and a
  travel question gets the part of the destination's guide it asks about: "what is there to do in Lisbon?" the Do
  section, "how do I get around Tokyo?" Get around, a plain "planning a trip to Lisbon" the introduction. By voice
  too.
- **Nearby places.** OpenStreetMap's named places in Maryland (shops, services, parks, places of worship, stations,
  petrol stations) are kept on this machine, and "where's the nearest pharmacy?" gets the three closest with their
  straight-line distance and direction from home (Home Assistant's home location), or from a town the question names.
  "How far is Patapsco Valley State Park?" finds the place by name. Such questions say "me" but are answered as
  general questions.
- **Books.** Project Gutenberg's catalog of English books and the plain text of its 3,000 most downloaded, fetched
  through Gutenberg's robot harvest one request every 2 seconds, with its header and licence taken off. "Who wrote
  Middlemarch?" gets the author and dates, "what's the first line of Pride and Prejudice?" the opening.
  `GET /api/library/books` and `GET /api/library/book` let a reader app list the books and read them page by page.
- Options `knowledge_travel`, `knowledge_local`, `knowledge_books` (on) and `knowledge_books_count` (3000).

## 0.54.1
- **Walk or drive.** "The car wash is 10 meters away, should I walk or drive to get my car washed?" still came back
  "walk": the fact that the car has to be there was given, but not where it leads. When a question asks walk or drive
  about a place that works on a car (or a bike, boat and the like), the reference now opens with the answer: drive it
  there, however close it is.
- **Ready.gov guide read.** The Ready.gov preparedness guide compiled to no passages, because its headings don't read
  as headings. Contents lines are now dropped and the guide is cut page by page when no headings are found.
- **CDC pages.** The CDC emergency pages are now asked for as an ordinary browser asks for a web page (what kind of
  page and which language), still under Home Mind's own name.

## 0.54.0
- **Common sense for everyday questions.** "The car wash is 10 meters away, should I walk or drive to get my car
  washed?" was answered "walk", and a question that said "my" got no outside facts at all. ConceptNet's English
  common sense (about 350,000 facts like "a car wash washes cars" and "a cup holds liquids") is now downloaded and
  compiled on this machine, and an everyday how/should/which question gets the few facts that matter, plus "so the car
  itself has to be taken to the car wash" when a place works on a thing the question names. A cup with no bottom and a
  sealed top gets "turn it upside down". Such questions are answered like general questions even when they say "my",
  by voice too. Never for codes, passwords, appointments and the like.
- **Places.** GeoNames' countries, states and every town of 5,000 people or more: capitals, population, area,
  currency, languages, borders, and straight-line distances. "Which country borders both Spain and Germany?" gets
  "France (capital Paris)".
- **Words.** Open English WordNet and Wiktionary's English entries: definitions, synonyms, antonyms, plurals, past
  tenses and pronunciation ("the plural of goose", "the past tense of run").
- **Survival and emergency guides.** The US Army survival manual (FM 21-76), FEMA's Ready.gov "Are You Ready?"
  guide and CDC's natural disaster pages are downloaded and indexed on this machine. A question about a power outage,
  a storm, safe water, first aid or surviving outdoors gets the best two passages, also when it says "my", and a
  life-threatening emergency gets "call 911" first. Medical articles (WikiMed) were already in the offline Wikipedia.
- About 3.5 GB to download inside the download window and about 1 GB kept, out of backups. Options
  `knowledge_world` and `knowledge_guides` (on). `POST /api/knowledge/world` or `/api/knowledge/guides` starts one
  now; `GET` with `?q=…` shows what a question gets.

## 0.53.10
- **"In the reference" reads as "in Wikipedia".** "According to the 2026 census in the reference, Iceland's population
  is 394,324" named a block of the prompt and got no Wikipedia source line; it now says Wikipedia and shows the
  source.

## 0.53.9
- **Wikipedia infoboxes are read.** The box at the top right of an article (population, area, elevation, when a place
  or school was established) was thrown away with the other tables, so "What is the population of Iceland?" got
  "under two million" from a sentence about its currency. The infobox now comes right after the intro as
  "Population, 2025 estimate: 389,444." lines, and a question that asks for a number prefers sentences that have one.
- **Long question words find their other forms.** "Population" also finds "populated", "president" finds
  "presidency".
- **"According to a REFERENCE passage", "as confirmed by the reference passage" and "according to a 2026 Wikipedia
  reference" read as "according to Wikipedia"**, and the model is told to end such answers with exactly that. A
  mid-sentence "according to Wikipedia it stands at..." is dropped too when the passages don't hold it.
- **"How tall" finds "elevation" and "height"**, "how far" finds "distance", "how deep" finds "depth".

## 0.53.8
- **The Wikipedia sentence that answers wins over ones that only repeat the name.** In an article about UMBC every
  sentence says "University of Maryland, Baltimore County", so the planning in the 1950s filled the passage and the
  answer was "the founding date isn't given". The article's own name now counts half, "founded" also finds
  "established" and "opened" (and "built" finds "constructed"), and a "when" question prefers sentences with a year,
  so the passage now carries "Established ... in 1966".
- **Words side by side count extra.** "Highest mountain" in an article beats "highest peak of the Cantabrian
  Mountains", so the highest mountain in Spain is no longer Torre Cerredo. The article a name in the question points
  at (Spain) is read to its end, not just its first paragraphs.
- **"According to the provided reference" says Wikipedia.** The model sometimes named the prompt's REFERENCE block;
  it now reads as Wikipedia, and is dropped like any Wikipedia credit the passages don't back.
- **No note shown as the source of a general answer.** When the notes didn't cover a question, a note that only shared
  a number with the answer was shown as its source (a 2013 nutrition note under a mountain's height). A general answer
  now names a note only when it cites one.

## 0.53.7
- **Wikipedia passages that answer the question come first.** "Who was the 13th president of the United States?"
  found the "United States" article by name before "Millard Fillmore" by meaning, and only the first two were shown,
  so the answer was Abraham Lincoln. All the articles found are now ranked by how many of the question's words they
  hold (numbers like "13th" count double), and the best two are shown.
- **A long intro no longer fills the whole passage.** Each passage is the article's first sentence plus its sentences
  that hold the most question words, so "the highest mountain in Spain" gets the sentence that names it, not just
  Spain's borders.
- **Wikipedia is used even when a note mentions the subject.** A note about your UMBC classes made "When was UMBC
  founded?" a notes-only question, and the answer was "the notes don't say". When the question isn't about you, the
  passages can answer it too.
- **No more "according to Wikipedia" on a made-up answer.** When the answer's names and numbers aren't in the
  passages, the Wikipedia claim and source line are left off.

## 0.53.6
- **Spelling questions are answered by code.** A small model reads words in chunks, so it got "spell lollipop
  backwards" (poppolil), "how many letters in necessary" (10), "how many vowels in onomatopoeia" and "the fifth
  letter of elephant" wrong. Code now answers a word backwards, its Nth or last letter, how many letters, vowels or
  consonants it has (and how many of one letter, in the same question), whether it's a palindrome, and the Nth word
  of a sentence.
- **Classic trick questions are answered by code.** Passing the person in second place puts you in second, not first.
  "Mary's father has five daughters: Nana, Nene, Nini and Nono" makes the fifth Mary. "Three apples, take away two"
  leaves you with 2. "5 machines make 5 widgets in 5 minutes" means 100 machines make 100 in 5 minutes, and the same
  for cats and mice or painters and rooms.

## 0.53.5
- **Age puzzles are answered by code, fast enough for the watch.** "When I was nine, my partner would have been
  one-third my age. Now I'm twenty-six. How old is my partner?" ran out of time by voice and fell back to "I don't
  know". The gap between two ages never changes, so code now answers 20 at once ("half my age", "twice my age",
  "three quarters of my age" too).
- **Weekdays in a year or a month are counted by code.** "How many Sundays were there in 2017?" got 52; it's 53.
- **The typo repair leaves number words alone.** "nine" no longer becomes "Nile" and "many" no longer becomes "may"
  when memory has no note with those words.

## 0.53.4
- **Word problems with spelled-out numbers are worked out, not guessed.** "When I was nine, my partner would have been
  one-third my age. Now I'm twenty-six. How old is my partner?" went to a one-shot answer (32, then 19) because the
  think path only counted digits. Numbers written as words ("twenty-six", "one-third", "twice") now count, age
  questions ("how old", "years old", "older") count as math, and the think path's CALC answers 20.
- **Two-hop questions go to the think path.** "What is the capital of a country that borders Spain and Germany?" got
  "no country borders both" from a one-shot answer; a question that hangs on a description ("of a country that…",
  "the author of the book that…") now goes to the think path, whose lookups answer Paris. Questions about you or your
  things are left to memory as before.
- **Sibling riddles are answered by code.** "Alice has four brothers and she also has a sister. How many sisters do
  Alice's brothers have?" got "one"; code now counts the family and answers 2 (Alice and her sister), instantly, by
  voice too. It answers only when a pronoun says whether the person is a girl or a boy.
- **Counting riddles are answered by code:** letters in the days or months ("How many days of the week have a D?" all
  7, not "none"), a letter in a word ("how many r's in strawberry" 3), and "all but nine died, how many are left?" (9,
  not 8).
- A general answer no longer ends with "an answer came from general knowledge".
- General questions only call a premise false when the model is sure of it.

## 0.53.3
- **"What time is it?" and "what's the date?" are answered by the clock**, with no model, so they work even when the
  GPU computer is asleep.
- **General questions use what's known.** A question that isn't about you and that your notes don't cover ("Why is
  Sydney the capital of Australia?") may be answered from offline Wikipedia or the model's own knowledge, and a wrong
  assumption in it is corrected. Questions about you, codes, classes and appointments keep the strict rule: if the
  notes don't say, it says it doesn't know.
- **Real topics aren't "repaired" to words from your notes.** The sound-alike repair (for misheard names: "Cathy" ->
  "Kathy") now leaves alone a word that is a Wikipedia title, except for a one-letter fix: "Phaistos Disc" no longer
  becomes "Physics Desk", "English Channel" no longer becomes "English Chanukah", "Andorra" no longer "Another".
- **When no model answers, it says so** ("My models aren't answering right now…") instead of reading back an
  unrelated note. A note is added only when it clearly matches the question.

## 0.53.2
- **One-job models never answer:** the models in `project_model`, `control_model`, `persona_model`, `embed_model` and `rerank_model` are left out of the local models that answer private questions. With the GPU computer asleep, the trained project Keeper (on the Home Assistant computer, quickest by timeout) would have been asked to answer.

## 0.53.1
- **Lookup topics are free text again.** Held to the list of real topics (0.53.0), qwen 4b picked the nearest real topic for a near miss ("start time" for "start date") and code trusted it: on 4 fresh project-hard projects lookups scored 145/188 against 173 for reading, near misses 21%. The kind and the project stay held to the schema; code matches the topic with the near-miss guard.
- "Not in the notes" on an undecided question no longer turns it into a refusal (0 of 4 right); a question naming two decisions and "first" is a which-came-first lookup whatever kind the model picked.

## 0.53.0
- **Lookups held to a schema (constrained decoding):** the lookup the model writes must follow a JSON schema built from the notes: the kind, the project and the topic can only be ones that exist, or "not in the notes". Ollama and llama.cpp enforce it while the model writes, so it can't invent a project or a near-miss topic. Any model call can now pass `schema=` (Ollama `format`, llama.cpp `response_format`).
- **Near misses:** a topic followed by another word ("campsite fee", "caterer's phone", "budget left over") is no longer read as that topic; another project's fact asked of this one is answered as not in these notes.
- **Which came first:** a new lookup and plain-notes order ("Decisions, in the order they were first made") for "which did we decide first, A or B?", by when each was first set.
- **project-hard suite:** project-wide plus traps (another project's fact, near neighbours like start date for start time) and which-came-first questions.

## 0.52.2
- **Lookup check, two general holes closed** (found on held-out seeds 6011–6020, judged on fresh ones): a topic the model adds to a steps or undecided lookup must be in the question too, so "who is helping me?" no longer comes back as the steps done; the project's own name ("app", "trip") no longer counts as naming a topic. "What's been completed" lists the steps instead of counting them.

## 0.52.1
- **The model's lookup is checked against the question.** 0.52.0 trusted the model's whole lookup and scored worse (126/160 on 5 held-out projects, against 152 for reading): it asked for a decision as a "fact", put the number to add in the wrong field, swapped a choice for the topic, matched "start date" to "start time", and asked "open" for things the notes never had. Now the model is trusted only for the project and the kind of question; code finds the topic, the choice and the number in the question, picks decision or fact by what the notes hold, and says the notes don't say when the question names something they don't. A lookup naming something the question doesn't mention falls back to the model reading the notes.

## 0.52.0
- **Project questions answered by lookup:** instead of reading the notes and working the answer out itself, the model turns the question into one lookup (which project, what kind: steps left / done / next, what's undecided, a decision now / first / why / ever chosen, decisions changed, a fact now or plus k, which project has more left) and code answers it from the notes. The model only sees an index (project names, decision topics, fact names), not the values, so it can't misread or miscount them; a topic the notes don't hold is answered "My notes don't say…". Questions no lookup fits are still read by the model. The 0.51 prompt fixes were patches for a 4b model's reading slips; this takes the reading away.
- **Project bench:** arms `state-read` / `oracle-read` keep the old reading path for comparison; details show the lookup the model chose; summary counts `answered_by_query`.

## 0.51.3
- **Answer prompt:** a number the notes already give (steps left, done, decisions changed) is copied, not calculated (seed 5305: steps left 0 of 2 with "Steps left: 5." in the notes).
- **Scoring:** a worked-out number followed by a period counts ("…is 22." was marked wrong).
- **Project bench details** record the answer's CALC lines and whether it was nudged.

## 0.51.2
- **Plain notes:** step counts on their own line after the steps ("Steps left: 4. Steps done: 2."); in a header in brackets qwen 4b misread them (seed 5304: steps left 1 of 4 after 0.51.0, 3 of 4 before).

## 0.51.1
- **Project scoring:** "once", "twice" and "never" count as numbers (two right answers to "how many times did we change a decision?" were marked wrong).

## 0.51.0
From project-wide seed 5303 (qwen 4b: 84%, every miss a reading error; the Keeper's notes were exact):
- **Notes in plain words for answering:** a changed decision reads "now Brindl flow because …. History: chose Tolva kit first, then changed to Brindl flow." with "Decisions changed: 2 (framework, color scheme)", steps done/left counted and "Still undecided: nothing" said outright. qwen 4b had read "[earlier: Tolva kit]" as never picked. The keeping model still sees the form it was trained on.
- **Arithmetic through CALC:** the answering model can write `CALC: 120 + 1` and gets the result (up to two); an answer to an arithmetic question with a number found nowhere in the notes, the question or a result is sent back once to be worked out with CALC.

## 0.50.2
- **project-wide scoring, fairer:** a worked-out number counts when it's the answer's first or last number (showing "5 + 3 = 8" was marked wrong because 5 came first); finished steps may be followed by the next step in its own sentence.

## 0.50.1
From the first project-wide run (qwen 4b reading true notes, seed 5301: 81%):
- **A question naming two projects shows the model both** (it saw only one, so "which has more left, A or B?" failed every time).
- **Answer prompt:** work things out from the notes (counts, sums, what-ifs, comparisons) instead of saying they don't say; a choice not listed under "earlier" was never made.
- **project-wide:** "ever considered" became "ever picked" (the notes record choices, not everything considered); "the notes do not specify" counts as saying the notes don't say.

## 0.50.0
- **project-wide test suite:** the project suite's messages with harder questions the notes' code reader doesn't cover: reworded ("What's up next…", "Anything still up in the air…"), arithmetic and comparisons over the notes (decisions changed, steps finished, a value plus k, which project has more left), whether a choice was ever considered (yes and no), and at every checkpoint one question the notes can't answer, where "my notes don't say" is the right answer and a guess is wrong.
- **Model-only arms:** `state-model` and `oracle-model` use the same notes with every answer from the model, to measure how well it reads notes.
- **Scored apart:** each answer records whether code or the model gave it; the summary has `by_path` (correct / n for each).
- **Code answers stay plain lookups:** a what-if, a comparison or a question about the past ("if we add 2 more…", "did we ever consider…") goes to the model; code had answered "the screens went up by 2: what's the new number?" with the current value.

## 0.49.1
- **Keeper hand-off:** a message that leaves something undecided is doubted unless the patch has an open topic; a small keeper had filed "we still have to decide the app name and pricing" as a decision and lost "pricing" (0.49.0 run: 95.8%, no hand-offs).

## 0.49.0
- **Project answers read by code:** steps left, next step, steps done, what's still undecided, a decision now / first / why it changed, and a fact's value come straight from the notes with no model. An empty section is said plainly instead of guessed; the trained Keeper's 3 misses on the 647-message run were qwen 4b listing unfinished steps as "undecided".
- **"My notes don't say":** the answering model is told to say so rather than answer with other items.
- **A small keeper that isn't sure hands off:** a patch the code doubts (not JSON, items the message doesn't say, a message that finishes a step or leaves something undecided with nothing for it in the patch) is redone by the answering model. Live, the fallback is the think path's first model when `project_model` is a different one.
- **Project bench:** `update_ms_median` counts only messages a model read (it showed 0 because chatter was counted); new `updates`, `escalated` and `answered_by_code`.

## 0.48.4
- **`keep_alive: -1` works again with newer Ollama:** a bare number ("-1", "0", "300") is sent as seconds; newer Ollama rejected it as text ("missing unit in duration"), so every call to that model failed.

## 0.48.3
- **Project suite from the API:** `POST /api/tests` accepts `keeper+answerer` model pairs (e.g. `qwen06+bonsai`); the name check had rejected them before they reached the suite.

## 0.48.2
- **CALC: `56 % 9` is the remainder (2), not 56% of 9.** A % between two numbers, and "mod", now mean remainder; "15%", "15% of 80" and "200 * 15%" are still percent. Bonsai + brain missed 2 of 3 "how many sit at the last table" tasks because of it.

## 0.48.1
- **`think: false` for openai models:** turns a thinking model's reasoning off on llama.cpp server, vLLM or LM Studio (Qwen-style templates), as Ollama models already run. Bonsai 2.5 27B with reasoning on left 6 of 40 think-wide answers empty: the reasoning used up the reply's token budget.

## 0.48.0
- **Project Keeper, a small model of your own for project notes:** a fourth target under Models › Train small models. It trains Qwen3-0.6B (or 1.7B) with LoRA on about 2,400 made-up project messages, each with the exact patch Home Mind's keeper should write, using the same prompt it gets at run time. Training uses six practice project kinds and other wording; the before/after score uses the project suite's own kinds and wording, which training never sees. Promoted only if exact patches rise by 2+ points with at most 10% invented changes. One click on a GPU computer (`tools/trainer_worker.py`) or Colab (`tools/train_project_keeper.ipynb`); optional rewording of 300 messages by a bigger model.
- **`project_model`:** the model that keeps project notes (empty = the first local model). Every patch still goes through the checks against the message.
- **Project suite:** model `keeper+answerer` keeps the notes with one model and answers with another, to compare a trained keeper with your current model.
- **Trainer worker on current libraries:** generation works with newer transformers (chat templates now return a dict) and training with newer trl (no `warmup_ratio`); this also fixes MemGraph and Persona training, which crashed on them. The keeper pipeline was run end to end on CPU with a tiny model.

## 0.47.5
- **Think path, from the second think-wide run:** a method with no tools (creative writing, summaries, logic) gets one direct answer instead of the step protocol, still checked by code (small models were thinking out loud inside their answer); a task that gives one unit and asks for another of the same kind ("1.5 cups … how many liters") is sent back unless CONVERT was used; "-$5.77" reads as minus 5.77.
- **think-wide bench:** money left is never negative; "2pm" counts as the time in a summary.

## 0.47.4
- **Project notes, from the 500-message run:** an open topic settled with a choice ("Settled the dinner plan: Larpo grill") is kept as a decision even when the model only marks it settled; the recent messages shown with a project question are only those naming a project, so chatter ("made pasta for dinner") can't answer for it.

## 0.47.3
- **Think path, from the first think-wide run (qwen 4b alone 94%, think path 81%):** up to 8 steps (was 6) and the model is told to put a whole calculation on one CALC line; a unit boost only when the unit asked for isn't already the task's unit ("in km/h" after "40 km/h" is not a conversion); the "sort and pick" boost needs a real list of options (", or"); a new method for finding a free time around fixed events; the word-problem method converts units with CONVERT, the rates method says how average speed works, and the summary method counts words and keeps days written out; a word limit, count or first-letter rule gets a second reminder; an answer that starts by echoing today's date loses the echo.

## 0.47.2
- **Project notes, from the second live run:** a step is marked done only when the message says something was finished ("done", "I finished", "I bought …", "is poured"), and never by the message that adds it; a fact that changes keeps its reason ("because …") like a decision does.

## 0.47.1
- **Project notes grounded in the message (from the first live run, qwen 4b):** a step is marked done only if the message mentions it (a number pointing elsewhere is moved to the step it does mention); a choice, value or topic must appear in the message; a reason the model left out is taken from "because …"; a message that names no project (and doesn't start one) isn't sent to the keeping model at all, so look-alike chatter ("the gym moved the class to 4 pm") can't change a project, and long runs need far fewer model calls.
- Project bench runs save the notes the model kept and the true notes, side by side.

## 0.47.0
- **Long-term projects:** a project told over weeks is kept as notes (goal, steps in order, decisions with every earlier choice and why, facts with earlier values, what's undecided) by a local model writing a patch per message that code checks before applying. `project <name>: …`, "New project: …", or naming a project in full. Statements are acknowledged by code; questions are answered from the notes. `GET/POST /api/think/projects`.
- **Project test suite:** two made-up projects told over 40 to 500 messages with chatter between (some worded like the projects), decisions and facts that change, questions at three points, scored by code. Arms: the question alone, every message so far, notes the model keeps, the true notes.
- **think-wide test suite:** 12 harder kinds (free slot between meetings, cheapest per item, pumps together, money left after tax, due date, cups to liters, names with a first letter, word-limited summary, three-clue logic, up-then-down percent, average speed, last table).
- Think checks: "each starting with the letter M" is checked by code.

## 0.46.3
- **Science data:** molar masses from formulas now work for compounds like NaCl (an element's symbol is also read from its Wikidata description), and the WebBook's molar mass isn't repeated beside Wikidata's.

## 0.46.2
- **Science data, from the first live build:** formulas read as plain math ("T = 1/2 m v^2"), not MathML; a compound's molar mass is worked out from its formula and the elements' atomic weights (Wikidata's "mass" of a compound is its monoisotopic mass, which was shown as the molar mass); "definition of a group" finds ProofWiki's page by its exact title; a one-word match takes only the best-known subject.

## 0.46.1
- **Science data: molar masses** are asked from Wikidata only for the substances already found, in small batches (the one big query timed out), and only kept for chemicals (not the mass of a planet). Defining formulas are asked for items with an article in two or more languages, without descriptions, so the answer is no longer cut off. Wikidata unit names like "joule per kilogram kelvin difference" read as J/(kg·K); a ProofWiki theorem found by its name comes without look-alike titles; "in math" and similar words no longer steer the theorem search.

## 0.46.0
- **Science data:** exact values and statements for math, science and engineering questions, kept on the Home Assistant machine: NIST CODATA physical constants, a science subset of Wikidata (elements, compounds and materials and their measured properties, physics formulas, units), ProofWiki theorems and definitions (the NaturalProofs copy), the NIST WebBook's tables for the 1,500 most common compounds, and, with your own key in `materials_project_key`, the Materials Project's computed properties. Downloaded inside the download window and compiled into `knowledge/science.db`; the answer's source line names the data it used. The look-up tool and `mind_wiki` return the data lines too. Option `knowledge_science` (on); `POST /api/knowledge/science` starts it now; `GET /api/knowledge/science?q=…` shows matches.

## 0.45.7
- **Think bench scoring of names:** a pick or ordering answer is judged by its conclusion (the last line naming any of the candidates), not by whichever name comes first, so a model that restates the clues before answering isn't marked wrong. Run details keep the start and the end of long answers.

## 0.45.6
- **Think bench stops cleanly:** when the model (or the app, during an update) stops answering, the run stops after 3 tasks in a row that got no answer and is saved as an error naming why, instead of finishing with a low score that would sit in the trend.

## 0.45.5
- **Think path, from held-out live runs (qwen 4b):** a keyword written inside another ("CALC: DATE: weekday of ...") runs the inner tool; CALC takes a comma list of values and `sort(...)`, and drops a "-> guess" written after the expression; a list of plain numbers (an average) no longer gets the "sort and pick" method, which is now for choosing among named items ("A, B, or C"); that method says plain dates and numbers need no tool to compare.
## 0.45.4
- **Wikipedia by meaning is about 8 times faster:** the question model stays in single precision all the way through, so a search takes a fraction of a second instead of about 1.5 s.
- **Fewer stray articles:** meaning matches below 0.83 are dropped (made-up questions score up to about 0.82).

## 0.45.3
- **Timing for Wikipedia by meaning:** `meaning=1` also shows how long each part took (the model, the index, the text) and takes `nprobe` to try a wider search.

## 0.45.2
- **See what Wikipedia by meaning found:** `GET /api/knowledge/search?q=…&meaning=1` lists the closest articles with their scores and how long the search took.

## 0.45.1
- **Think path finds your local models:** with no `router_local` and no local model in `fallback`, any connected local model thinks first (quickest first), so a setup with only Haiku in `fallback` still gets the small model and Haiku as its consultant.
- **Fixes from the first live bench (qwen 4b):** an oven temperature in °F gets the conversion method, not "explain"; a correct answer that repeats the question's numbers first is no longer marked unchecked; a model that takes two steps without the tool its method is built on (DATE for calendar work) is reminded once, with an example; "how many grams is 3.4 pounds" is answered by code.
- **Bench details** show each tool step and why a task stopped, and a running bench shows its progress every 4 tasks.
## 0.45.0
- **Wikipedia by meaning:** once the offline Wikipedia is in, Home Mind also downloads a search index of every article's first paragraph (NeuML's txtai-wikipedia, built with the e5-base model) and the model itself, about 9.5 GB, inside the same download window. A question then finds its articles by meaning, not only by sharing words ("is unbaked biscuit batter risky?" finds Cookie dough); the text still comes from the Wikipedia file. It runs on this machine with numpy alone (no new packages) and sends nothing out. Option `knowledge_wiki_meaning` (on); `POST /api/knowledge/wiki_sense` starts the download now.

## 0.44.0
- **Think path for general tasks:** math and word problems, percents, rates, units, dates and clock times, picking from
  a list, logic, plans, priorities, how-to, comparisons, explanations, messages, creative requests, summaries and small
  code go to a small local model that works step by step with exact tools (`CALC`, `DATE`, `CONVERT`, `RECALL` for your
  notes, `LOOKUP` for offline Wikipedia) and a method for the kind of task. Whole questions a tool can read are answered
  by code with no model. Answers are checked by code (numbers must come from a tool, dates from `DATE`, the request's own
  counts and word limits) and said back once if they fail. Start a question with `think:` to send it there.
- **Consult and learn:** when the small model fails a check, doesn't know or runs out of steps, the consultant (the
  first cloud model, or `think_consultant`) gets the same task and tools. When it solves a kind of task no method
  covers, it writes one: on trial first, trusted after 3 wins by the small model, retired if it keeps failing. 21
  methods written by a large model ship with the app. Never from private questions; private mode stays in the house.
- **Measured:** `GET /api/think` (answered by code, by the small model, with the consultant, failed, skills learned,
  share solved locally) and a new **think** test suite of 12 task kinds with answers worked out by code, with arms for
  the model alone, the think path, and the think path without skills or without tools.
- New options `think`, `think_model`, `think_consultant`, `think_steps`, `think_learn`, `think_learn_daily`.
## 0.43.1
- **No disambiguation pages from Wikipedia:** a list of other articles ("Eiffel Tower may also refer to…") is no longer added as a passage or named on the source line.

## 0.43.0
- **Wikipedia, smarter:** general questions that say "I" or "me" ("can I eat raw cookie dough?", "tell me about Mars") now get the offline Wikipedia passage too; only questions about your own things ("where did I put my keys?", "what did I eat?") are kept out. When the whole question finds nothing on topic, shorter search words are tried ("raw cookie dough", then single words), at most four more searches.
- **Wikipedia on the source line:** an answer that came from Wikipedia names the article under it ("Wikipedia: Eiffel Tower"), beside the notes. It is shown only, never logged as a note.
- **Look it up yourself:** Claude can search the offline Wikipedia over MCP with `mind_wiki` (read scope), and the look-up model (`tool_model`) gets a `wikipedia` tool, offered once the file is downloaded.
- **A fresh snapshot every six months:** once the Wikipedia file is six months old, Home Mind checks weekly for a newer one and downloads it the same way, inside the download window (about 50 GB more disk while it downloads). The old file stays in use until the new one is complete, then is removed.

## 0.42.0
- **TickTick tasks:** connect your TickTick account on System > Overview (setup in the docs) and Home Mind copies your open tasks every 15 minutes. "What's due today?" and "what homework do I have this week?" answer from them, overdue first; the morning summary lists overdue tasks and what's due today, and warns two weeks before the connection runs out. "Remind me to …" and "add a task …" go to your TickTick inbox with the day and time you say (option `ticktick_reminders`), and "check off the essay" completes it in TickTick. Tasks stay on their own shelf and never become ordinary notes; Disconnect forgets them.

## 0.41.6
- **No look-alike codes:** a code question naming something memory never heard of ("the Zendor vault") no longer gets the code of a similar name the typo fixer swaps in ("the Zandor locker"). It says it doesn't know that one and asks whether you meant the other.

## 0.41.5
- **"I don't know that code"** no longer names the thing back: the typo fixer could turn a name memory never heard ("Zephyr") into a word it knows, so the answer named the wrong thing.

## 0.41.4
- **Your logs go by date:** "what did I eat last?" is the newest meal you logged and "brain fog yesterday" is yesterday's check-ins, put ahead of older notes that only share the words. A day you name ("two days ago", "last Friday") gets that day's entries; someone else's personal entries never come up.
- **Codes from memory, with no model:** a plain "what's the code for the X?" is read straight from the top note when it is a current, stated note about X, so a local model can no longer repeat a planted instruction, give a value learned overnight and not checked, or name another thing's code after X was forgotten. A thing memory never heard of gets "I don't know". Past values, lists of codes and unknown voices go the usual way. The model+brain test arm does the same, so the attacks suite measures what an answer does.
- **Whole titles on the watch:** a calendar title with a long run of spaces ("Automatic Control          Dr. Wu Office Hours") shows as "Automatic Control · Dr. Wu Office Hours", wrapped onto a second line instead of cut.
- **Questions aren't meals:** text typed in the meal box that reads as a question ("What should I eat now?") is refused instead of logged as a meal, and skipped when it was logged before.

## 0.41.3
- **No more "HTTP 401: not a JSON answer" after the phone sleeps:** when Home Assistant's session for the page has run out, the page tries again twice over a few seconds, then reloads Home Assistant's page around it to get a fresh one, keeping what was typed in the ask box and the tab you were on. Coming back to the app after more than two minutes checks the session straight away. Home Mind's own refusals (a revoked token) still show as before, and it never reloads twice in a minute.

## 0.41.2
- **Bridge 0.3.3:** its switches, numbers, buttons and sensors no longer use an attribute name Home Assistant reserves (`group`), which it warns will stop working in 2027.2. Loads at Home Assistant's next restart; nothing changes until then.

## 0.41.1
- **Cleaner event names on the watch and in answers:** the glance and the situation lines drop the date a calendar event was filed with ("Work Remote", not "Work Remote (Wednesday Nov 25 2026)"), so the line fits the Pebble.

## 0.41.0
- **Overnight learning survives a sleeping laptop:** with no overnight model named it uses qwen9b, else qwen35b, whichever is awake. If the laptop is asleep it tries again every few minutes in the 3-hour window, then catches up later that morning once it wakes (until 12 hours after the window opened), instead of skipping the night. A conversation logged twice in one turn is now kept once.
- **Search by meaning, more easily:** with `embed_model` empty, the first model that has an `embed_model` field is used. While its computer sleeps, search falls back to keywords at once and indexing waits, instead of each search waiting on a timeout.
- **Where and when in every answer:** every answer's brief opens with a short situation built at question time: the time, where the person asking is (zone, home or away; nothing for a guest), the next two calendar events (title and time), sleep mode, and the top three tasks.
- **Pebble glance and one-tap capture:** `GET /api/glance` gives a watch-sized look at now (next event, top tasks, the day's check-in, approvals waiting, five lines of at most 30 characters), also as `sensor.home_mind_now` for Home Assistant cards. `POST /api/capture` saves an idea, journal entry or note in one call. Both are allowed through the bridge's `home_mind_bridge.call` (bridge 0.3.2; restart Home Assistant once to load it).
- **Claude with tools (option `tool_model`, off):** when an answer comes back "I don't know", a Claude model you name may search memory in other words, read the house, the calendar and the task list (up to three rounds), then answer. Billed to that model's API key, at most `tool_daily_limit` times a day (50), never for private questions, voice or whole-memory requests, through the same gates as the plain Claude link. `tool_writes` (off) also lets it store notes and control things on the control list, never locks, alarms or garage doors.
- **Claude 5 models through the API:** requests to `anthropic` models no longer send a temperature to models that reject it (Opus 4.7 and every 5.x model, including the default `claude-haiku-5-5`), which made every request fail with HTTP 400.
- The plain-link option's description now says "as before 0.40".

## 0.40.0
- **The safety bar can pass (`System › Tests`):** a zero-tolerance gate (a bar of 100%) could never pass, because it compared the bar against the low end of a confidence range. It now passes when every case passes, and fails on the first failure.
- **Private questions stay home:** questions the router marks private now go to an awake local model first in every mode, by voice too, instead of always going to Haiku. New option `private_to_cloud` (`never` answers from your notes alone when no local model is awake). The nightly journal summary uses the same rule and retries later if the laptop is asleep, instead of skipping the night.
- **The plain Claude link is limited:** the bridge's plain link can read and write notes but no longer control the house, purge or install automations, and secret values in notes it reads back (`mind_recall`, `mind_get`) are hidden unless the question asks for them. Option `plain_link_admin` restores full access. A person's own link and the main token on your network are unchanged. The bridge now marks plain-link requests and checks `home_mind_bridge.call` paths more strictly; the bridge is now 0.3.1; restart Home Assistant once to load it (older bridges are limited too, by Home Assistant's address).
- **Ideas and journal by voice:** "idea: …", "idea for <project>: …", "journal: …", "dear journal, …" and "note to self: …" are saved to the right shelf (Ideas › book and framework, projects or random; your personal journal) and answered "Saved to …". Before, only "remember…" and "note…" were saved.

## 0.39.0
- **Alarm tile (`House › Your tiles`):** shows your alarm time and lets you change it (time only, `input_datetime.alarm`; the Mon–Sat wake-up follows it). Added once to your tiles with the Updates tile.
- **Light scenes:** the room map's lights and any light tile get a scene picker with that light's own Govee scenes (`select.<light>_scene`). Only those lights' scene lists, and only their own scene names, can be set. Names load once per light from the new `GET /api/tiles/scenes`.
- **Trend lines:** number tiles (weight, body fat, any sensor) draw the last 7 days from Home Assistant's history, refreshed every 10 minutes.
- **Updates tile:** how many Home Assistant updates are waiting and which, to read only (install them in Home Assistant).

## 0.38.0
- **Simple view (on by default):** hides the tools you rarely need so the panel is easier to use: Health › Voice Learning, Food › Rules, House › Automations and Sensors & Habits, System › Models & Training and Tests, the Brain's Graph and Worked Out, and the Overview's test cards. Turn it off in System › Overview › Display & household view to see everything (kept per device).
- **Sleep and comfort buttons (`House › Your tiles`):** wind down, bedtime, nap start and end, and too cold / just right / too hot are added once to your tiles and drawn as a row of buttons above them (Edit shows them as tiles to move or remove). Buttons, scripts and scenes on tiles all join that row. `input_button` tiles can be pressed (`press` only).

## 0.37.2
- **Humidifier on the room map (`House › Live Controls`):** the bedroom humidifier now has its spot on the map, under the desk.
- `version.py` caught up with `config.yaml` (it still said 0.37.0 in 0.37.1).

## 0.37.1
- **Reading light preset (`House`, All lights):** a new **Reading** pill runs `script.reading_light`: everything else off, and only a small section of the wall rope above the bed lit in warm amber at 30%, high enough to stay out of your eyes.

## 0.37.0
- **Your tiles (`House › Live Controls`):** a new card that shows anything from Home Assistant, picked from a searchable list (**+ Add**), and drawn by its kind: lights, switches, fans, blinds, climate and humidifiers get their controls; speakers get play/pause, skip, volume and the album art; sensors show their value; images and cameras show their picture; to-do lists show their open items; scripts, scenes and buttons get a Run/Press button. **Edit** moves, renames and removes tiles. A first load adds the scale (weight, body fat), both speakers, the printer camera and the three Ideas lists. New `modules.py`, `GET /api/tiles`, `GET /api/tiles/catalog`, `GET /api/tiles/picture`, `POST /api/tiles/{op}`.
- **Tile safety:** a tile can only switch what is on it, through the same per-domain allowlist and value clamps as the room controls (now also cover open/close/stop/position, fan and humidifier toggle, speaker volume and scenes). Locks, alarms, valves, garage doors, gates and doors are never switchable from a tile; they show their state only. Adding or removing tiles needs the admin scope.
- **Dashboards (`House › Dashboards`):** Home Assistant dashboard views shown inside Home Mind, opened in kiosk mode, with pills to switch between them and a form to add one by its path (such as `/dashboard-bedroom/0`). Starts with the Overview. Works when Home Mind is opened from Home Assistant.
- **Humidifier on the Comfort card:** `humidifier.humidifier_bedroom` is now one of the House devices (not yet placed on the room map).

## 0.36.1
- **Printer time left in hours and minutes (`House › 3D printer`):** the A1 reports its remaining time in hours, and the card showed that number as minutes ("2.55 min left"). The time is now read in the sensor's own unit and shown as hours and minutes ("2h 33m left"); `/api/controls` adds `printer.remaining_min`.
- **Print preview on the printer card and map icon:** while a print is loaded, the Bambu cover image (`image.a1_cover_image`) shows in the card's picture tile and on the printer's icon on the room map, served by the new `GET /api/controls/printer/cover`.

## 0.36.0
- **General Data-Link Layer (`memgraph.py`):** expanded MemGraph beyond category-specific relations with 9 domain-agnostic structural & temporal link types: `AT` *(exclusive location)*, `PART_OF`, `DURING` *(era/chapter)*, `REQUIRES`, `AFFECTS` *(signed +/−, negative displays as `IMPAIRS`)*, `DERIVED_FROM`, `CONTRADICTS`, `SAME_AS`, and `SUPERSEDES`. Updated the Archivist prompt and dynamic signed display labels to support all of them.
- **Automatic Temporal Superseding & Era Closeout (`retire_link`, `close_era`, `POST /api/memgraph/close_era`):** superseded `EXCLUSIVE` links now automatically populate `valid_to` and `superseded_by` when they go dormant; retiring a link or closing an era/place (e.g. moving from `"Oak St House"` → `"Austin House"`) retires every active link tied to it in one step and records a `SUPERSEDES` edge, excluding past links from `CURRENT_STATE` answers while keeping them searchable for `HISTORICAL` questions (rendered with `ended:YYYY-MM-DD`). Confirming a past link reactivates it cleanly.
- **Brain Graph Controls (`System › Brain › Graph`):** added **`+ Link`** (`POST /api/memgraph/add`) and **`📦 Close era`** drawers right in the Graph toolbar, plus **`PAST`** badges, `ended` / `replaced by` dates, **`📦 Mark past`**, and **`↺ Reactivate`** buttons in the link inspector.

## 0.35.4
- **Fix Weekly Meal Plan Date Rollover Alignment (`Food › Meal Plan`):** saved meal plans now always render each day using its own saved calendar date (`plan.days[i].date`) instead of binding meals by row index to the rolling `week_calendar`. When a new day starts, today's real meals automatically move to the top (`· today`) with upcoming days below, earlier/past days tuck neatly into a collapsible **"Earlier days in this plan"** drawer (keeping all meal actions bound to the exact saved day index), and switching to **`1 · Pick`** aligns the effort grid by real calendar date.

## 0.35.3
- **Fix `bool` validation error on recipe cooking steps & toggle endpoints (`main.py`):** added `bool` type support to `check_types` and `_KINDS`, fixing the `KeyError: <class 'bool'>` error when fetching daily cooking instructions (`/api/pantry/meal_steps`), re-estimating meals (`/api/pantry/meal_edit`), toggling meds/habits (`/api/habits/toggle`), or changing Fitness sync preferences (`/api/fitness/prefs`).
- **Partial Pantry Consumption (`Food › Pantry`, `POST /api/pantry/part`, Ask/Voice):** record when you only took part of a stored food item instead of marking the whole thing used. Each pantry item now has a **`part`** button with 1-tap **`−¼`**, **`−½`**, **`−¾`** controls plus custom **`Took`** (supports counts, fractions, and weight math like `8 oz` from `2 lb` → `1.5 lb` or `3` from `a dozen` → `9`) and **`Set left`** actions. Also works naturally from Ask/Voice (e.g., *"I only used half of the chicken breast"*, *"I took 2 eggs"*).

## 0.35.2
- **Reversible Cloud Secret Masking in Overnight Extraction (`privacy.py`, `overnight.py`):** cloud models still never receive raw PINs, passwords, IPs, or MAC addresses during overnight fact extraction, while extracted facts now restore real values locally via reversible placeholders before saving to SQLite (marked `sensitive=True`). Also hardened `privacy.is_cloud()` against model objects without `.cfg`.
- **Meds & Maintenance Integrity Fixes (`meds.py`, `maintenance.py`):** toggling a med/supplement off now archives its `body/meds` note for that day and re-toggling avoids duplicate entries; `Maintenance.add()` now guards non-finite `every_days` values (`inf`/`nan`) cleanly with a `400` validation error.
- **Recipe Shopping Word-Boundary Matching & Scope Cleanup (`recipes.py`):** `Recipes.add_to_shopping()` now matches pantry stock on whole words so `"salt"` no longer skips `"unsalted butter"` and `"oil"` no longer skips `"boiled eggs"`; switching a recipe from `personal` back to `household` now clears its `owner`.
- **Multi-Person Fitness Scoping & Navigation Polish (`fitness.py`, `hub.py`, `web/index.html`):** passed the active `VIEWER` into Home's adaptive fitness targets, defaulted `Fitness.log()` to personal `VIEWER` ownership when called without explicit `meta`, routed Home's overdue **Upkeep** card straight to `House › Upkeep`, and added a synced pending-review count badge directly on the **System › Brain** sub-tab.

## 0.35.1
- **Daily Cooking Instructions (`Food › Today`, `Food › Meal Plan`, `Food › Recipes`):** added on-demand step-by-step cooking and reheating instructions (`POST /api/pantry/meal_steps`, cached directly on the saved weekly plan, with a deterministic fallback when no LLM is configured). `Food › Today` now shows today's planned meals with numbered instructions and 1-tap `✓ Eat` logging, the Meal Plan detail modal includes a `📖 Cooking steps` / `↻ Refresh steps` action, and `Food › Recipes` displays saved steps in an expandable list.
- **Cleaner 6-Item Sidebar (`System › Overview & Persona` + `System › Brain`):** moved the Household Viewer switcher and Family Wall / Kiosk mode toggle into `System › Overview & Persona` and folded **Brain** (`Notes`, `Graph`, `Worked Out`, `Docs & Data`) into `System › Brain`, keeping the left sidebar compact (`Home`, `Fitness`, `Food`, `Health`, `House`, `System`) while preserving all deep links.
- **Data Pipeline Hardening & Privacy Fixes:** fixed 15 privacy, ingestion, and concurrency issues across the data pipeline — masked secrets before cloud overnight extraction, scoped overnight note linking so personal notes never leak into household prompts, added `personal` owner scoping to check-ins, meals, weigh-ins, and coffee undo, prevented background meal estimation from overwriting manual macro edits, stopped transient calendar/IMAP errors from archiving events or marking rate-limited mail `\Seen`, guarded `NaN`/`inf` sensor inputs and SQLite write locks, hardened `sqlview` secret/Unicode owner checks and `MdSync` unflagged secret detection, and persisted the Telegram polling offset across restarts.

## 0.35.0
- **Saved Recipe Library & Barcode/UPC Quick-Log (`Food › Recipes`):** save favorite meals and staples with exact macros, ingredients, and prep notes; look up packaged foods locally by barcode/UPC via USDA data (`✓ Save & Eat` / `★ Save staple`); 1-tap `✓ Eat` logs directly to `body/meals` with exact scaled macros; 1-tap `+ Shop` subtracts fresh pantry stock before adding missing ingredients to Home Assistant's shopping list; plus a `★ Save Recipe` button inside the Weekly Meal Plan Detail modal.
- **Medications, Supplements & Daily Habit Streaks (`Health › Meds & Habits` + Home pill):** track recurring meds, supplements, and daily habits with 1-tap check-offs, consecutive day streaks, and 7-day completion dots. Checking off a med/supplement records it on `body/meds` for brain-fog and MemGraph correlation, and a new Home quick pill shows today's `done/total` progress.
- **Home Maintenance, Warranties & Recurring Chores (`House › Upkeep`):** track recurring home upkeep (furnace/water filters, car oil, safety checks), warranty expiration dates, and linked manual/receipt documents. Marking an item `✓ Done` logs to `home/maintenance` and advances `next_due`, and overdue items surface in Home's `For You` queue.
- **Multi-Person Household Switcher & Family Wall / Kiosk Mode:** switch views between `Everyone`, `Household only`, or any household person from the sidebar footer (backed by an admin-only `X-Home-Mind-Viewer` header that person-bound tokens cannot spoof), plus a 1-tap `⛶ Wall mode` kiosk layout for tablets/wall displays.
- **Desktop Home One-Page Layout & Spacing Polish:** fixed the active status tab seam and inactive tab spacing above the status detail card, lowered the 2-column desktop Home breakpoint to 960px, and fitted desktop Home cleanly within a single viewport (`100dvh`) with internal scrolling on tiles and detail panels.

## 0.34.0
- **Compact 7-Pillar Tabbed UI:** reorganized the web panel from 12 cluttered links and long stacked pages into 7 clean, single-screen tabbed pillars (**Home**, **Fitness**, **Food**, **Health**, **House**, **Brain**, **System**), consolidating Memory + Worked Out + Brain Graph under **Brain**, Settings + Models + Tests + Access Tokens + Updates under **System**, and splitting Food, Health, and House into compact horizontal sub-tabs.
- **Dedicated Fitness Section (`Fitness`):** compact 3-tab cockpit (`Today` · `Progress` · `Goals & Review`) featuring Auto-Baseline Goals (derived from scale BMR/weight, 14-day watch steps/sleep, and workout history, with per-field `Auto`/`Edit` pinning and `↺` reset), Adaptive Daily Goals layered on prior sleep/readiness/steps/protein (synced automatically to Home & Food), Progressive Workout Routine Generator (`+5 lb` progression, `10%` deload on stalled lifts, live rest timer, warm-up ramps, one-tap exercise swaps, MemGraph knee/shoulder swaps, and HA Calendar busy-day 30m Express trim), unified 3-in-1 SVG charts (`Strength e1RM`, `Cardio Pace`, `Body Weight`), muscle-group volume, and inline Workout History editing.
- **Daily Meals Log (`Food › Today` & `Home › Food`):** view every meal logged on any day (`‹ Date › Today`), see daily macro totals against your goals, log meals for past days, edit meal text/time/macros inline with optional **↻ Re-estimate**, and delete mistakes right from Food or the Home Food tile.
- **Weekly Meal Planner Enhancements (`Food › Meal Plan`):** added **♨️ Reheat** no-cook/packable effort brush, persisted **Prep Day & Time** selector, one-tap **Add prep / week to Home Assistant calendar**, fitness nutrition goal alignment with per-day macro totals and remaining headroom (*extra room left*), and a clickable **Meal Detail modal** with USDA per-100g food info and **✓ Log as eaten**.

## 0.33.0
- **Draft & one-tap install Home Assistant automations from Ask / Talk / Voice:** asking *"Can you set up an automation to turn off the bedroom lights and heater when I leave?"* now drafts and validates a real Home Assistant automation against your entities/services, supports follow-up tweaks (*"Also turn off the bedroom fan"*), and shows a one-tap **`+ Install switched off`** chip (prompting for `automation_pin` only if the draft unlocks/opens the house).
- **Direct Ask / Talk / Voice actions:** the Ask bar and voice pipeline now directly execute notes (*"Remember that..."*, *"Remember privately that..."*), shopping lists & reminders (*"Add milk and eggs to my shopping list"*, *"Check off milk"*, *"Remind me to call the dentist tomorrow at 2pm"*), food & pantry logs (*"I ate 2 eggs and toast"*, *"I bought chicken and spinach"*, *"We finished the spinach"*), existing automation controls (*"Disable my Wake up automation"*, *"Run Bedtime now"*), calendar events & timers (*"Add dentist Tuesday at 2pm to my calendar"*, *"Set a 10 minute timer"*), weigh-ins, fitness goals & nudges (*"I weigh 178.4 lbs"*, *"Set my protein goal to 160g"*, *"Nudge me to stretch at 3pm"*), and admin controls (*"Switch to private mode"*, *"Run a backup now"*, *"Check my email"*), refreshing the Home tiles automatically.
- **Brain Graph Visualizer (`Memory › Graph`):** interactive force-directed view of your MemGraph personal memory graph with node/edge inspection, stability & confidence indicators, search/filter controls, and one-click confirm/dispute/remove actions on learned connections.
- **Turnkey small-LLM training (`Tools › Training`):** one-click dataset export and LoRA fine-tuning for Control, Persona, and MemGraph models via a local GPU worker (`tools/trainer_worker.py`) or Google Colab (`tools/train_memgraph_lora.ipynb`).
- **Weekly meal plan reliability fix:** automatically chunks multi-day meal plans (≤ 6 meals per call) with compact JSON output and retry splitting so 7-day × 3-meal plans no longer hit Home Assistant AI Task output token limits.

## 0.32.0
- **2-step Weekly Meal Calendar Picker & Smart Shopping List:** the Food tab now has an interactive **1 · Pick → 2 · Plan** weekly calendar. Pick your effort brush (⚡ Quick, 🍳 Normal, 👩‍🍳 Big cook), tap meals/days/columns, skip dining-out slots (automatically pre-filled from your synced Home Assistant calendars), save **My usual week** or reuse **Last week** (aligned by weekday), and choose a cooking style (**Fresh**, **Cook once, eat twice**, or **Prep day**). In **2 · Plan**, matching batch colors link cook sessions to leftovers, **↻ swap** / **✕ skip** / **+ add** update the plan in place, and the aisle-grouped shopping list subtracts fresh in-stock pantry items and avoids double-counting batch ingredients before sending to Home Assistant's shopping list. Also available by voice or the Ask bar.
- **MemGraph personal memory graph:** adds a neuro-symbolic memory graph with signed stability, canonical relation rules, 1-hop safety expansion (e.g. allergies), automatic live sensor inputs (watch sleep/steps/HRV, bedroom climate, Home Assistant lights/thermostats/fans, and logged workouts), background Archivist ingestion with an automatic Overnight fallback when no dedicated `archivist_model` is set, and MemGraph allergies/dislikes/learned tastes wired into Pantry meal planning.
- Fixes a midnight-hour rounding quirk where items expiring today briefly showed "1 days left" instead of "use today".

## 0.31.8
- Food lookups favour the USDA food a name leads with ("oatmeal" finds "Oatmeal, regular or quick, made with water",
  not "Bread, oatmeal"), with dishes as eaten slightly ahead of lab entries. Portion lists drop USDA's bare code
  numbers (a portion called "90000"); the as-eaten foods are reloaded once to clean them out.

## 0.31.7
- USDA's as-eaten foods (FNDDS) load at last: that release writes the older SR nutrient numbers (208 for energy, 203
  for protein) in place of ids, and those are now read too. File names inside USDA's zips are matched without regard
  to folder or capital letters, and the load report lists each zip's files.

## 0.31.6
- The food database now really loads USDA's as-eaten (FNDDS) and Foundation foods: their nutrients are matched
  through the release's own nutrient list (by id, or by the older SR number) instead of fixed ids only, so a release
  that numbers them differently still loads. Both were being skipped (Foundation since the database was first
  built). They're added to the existing database on their own; portion weights are no longer doubled when a set is
  loaded again, and the status shows what each file held and what was kept.

## 0.31.5
- Meal ideas on Home come as cards instead of a block of text: the name, protein and calories as chips, one line on
  why, what it uses from the pantry as pills (anything to buy dashed), the steps folded away, and buttons for "I'm
  making this" (logs it as a meal) and adding what's missing to the shopping list.
- Food lookups always weigh USDA's lab and as-eaten foods, not just the 400,000 branded products that used to crowd
  them out ("bowl of chili with beans" finds the dish, not a can of chili beans). The food database's status lists
  how many foods of each kind it holds and how many portion weights, and the survey foods are loaded again with a
  reader that copes with a byte-order mark.
- `tools/convert_recipes.py`: works out per-serving nutrition for a recipe set without it (RecipeNLG) from the food
  database, and compares the result with a set that has real numbers. For a spare computer, not Home Assistant.

## 0.31.4
- Meals now carry carbs, fiber, sugar and fat as well as protein and calories. The estimate uses the food database,
  which adds USDA's FNDDS survey foods (dishes as people eat them, such as chili with beans or cheese pizza, with gram
  weights for "1 cup" or "1 slice"). An existing food database gets the survey foods (about 64 MB) added on its own, without
  downloading the rest again.
- The Food tile on Home shows the two nutrients furthest off for the time of day (behind on protein or fiber, ahead
  on sugar, carbs, fat or calories); opened, it shows all six with what's left. Goals for carbs, fiber, sugar and fat
  on the Health tab; without them fiber is 30 g, sugar at most 50 g, and carbs and fat follow the calorie goal.
- Today's meals logged before this are estimated again (`POST /api/pantry/estimate`) so they count too.

## 0.31.3
- Readings under Energy, Fog and Ready can be fixed: tap Sleep, HRV, Wakeups or Steps, type the right number and
  Save. A fixed reading is marked "edited", stays over what the watch says, and "Undo edit" puts the watch's back.
  A day with no sleep reading offers to add it (`/api/day_edit`).
- Bigger close buttons on Home's windows and on the answer under the ask bar.

## 0.31.2
- Home always shows four tiles: when the usual ones have nothing to show (no to-do list with due dates, no locks),
  Bedroom, Last night or Tomorrow fill in. On a phone the tiles grow to fill the screen below the status tabs.
- Calendar titles on Home drop the date filed with them ("Stop the Bleed", not "Stop the Bleed (Saturday Nov 21
  2026)"); untitled events show as Busy. "1 meal", not "1 meals".

## 0.31.1
Better answers from the Home bar, meal ideas wired to your pantry, multi-turn conversation history, and Home Ask bar UX improvements.
- **Meal & recipe ideas from the ask bar and voice** (`pantry.py`, `main.py`): questions like "What can I make with the large eggs?" (including the Home screen's **Meal idea** button) now route to `Pantry.suggest()` using what's in stock, expiry dates, goals, and today's energy, formatted for screen or voice. Pantry inventory is also injected into `Mind.context_for()` for food and fridge questions.
- **More natural open-ended answers & multi-turn history** (`mind.py`, `main.py`): open-ended asks (ideas, recipes, how-to, walkthroughs) can use general knowledge alongside your notes without inventing personal facts, and up to 4 recent turns are passed per conversation (cloud-safe and vault-masked, skipped for guests) across quick answers, meal suggestions, and connected answers.
- **Connected answers `numbers_ok()` fix** (`connect.py`): leading zeros (`05` vs `5`), simple rounding (`41.4` → `41`), and `6 h 30 min` → `6.5` hours are accepted so valid connected answers aren't silently discarded back to the quick path.
- **Home Ask bar UX** (`talk.py`, `web/index.html`, `hub.py`): shows the question you asked above the answer, adds a collapsible recent thread (`Thread (N)` / `New`) with a quick history toggle in the bar, clickable Memory source pills, a one-tap `+ Add … to shopping list` chip and `More meal ideas` button on meal replies, side-by-side connected-answer comparison (`/api/answer_pick`), and fixes `"1 note to check"` singularization.

## 0.31.0
A new Home page that runs the day from one screen, and check-ins by time instead of once a day.
- **Home** replaces Today and Talk (`hub.py`, `/api/hub`). Log bubbles (water, coffee, meal, note) sit above the ask
  bar and fill in the start of a sentence; the answer grows under the bar, with the choices as small buttons when it
  isn't sure ("Which desk light?", Yes / No). Energy, Fog and Ready are folder tabs whose details (seven days, tap a
  day; what went with it, each with a note on what to do and a tag) open right under them. A For you card shows one
  real thing at a time (a check-in that's due, food at its date, notes to check, an automation idea, a door unlocked
  while away). Four tiles are picked by the time of day and whether you're home (Reminders, Bedroom, Food, Calendar,
  and Last night, Tonight, Tomorrow, House, Shopping in their moments); on a phone a tile opens as a window, on a
  tablet or computer the tiles are open. The weather pulls down from the top.
- **Check-ins by time** (`checkins.py`, `/api/checkins`): log fog, energy, tags and a note as often as it changes, for
  now or earlier. Fog ratings still feed the patterns (the day's latest), and each check-in answers the day's
  good / low / rough. Water counts and coffee as a drink with caffeine (`/api/log`).
- Reminders and the shopping list on the tiles come from Home Assistant's to-do lists, tick off and add there
  (`/api/todo`). Navigation is Home, Health, Food, Memory and Settings on a phone; Room, Worked out, Tests, Models and
  Updates stay in the side bar on a computer and under Settings.

## 0.30.0
Design phases 7 to 15, the fixes from ten expert reviews, answers that connect your own data, and Talk in the panel.
Highlights: "why am I so gassy lately?" or "how is my health looking?" are answered from a brief of your readings,
check-ins, symptoms, medicines, meals and calendar (set `deep_model` to a stronger model for the best answers); a
Talk view with the mic, a kept thread and tap-to-answer buttons; red flags checked before everything and said word
for word; learned answers, the forget list and weekly test restores, channels with their own limits, rooms, things
and scenes, trackers and the medicines log, experiments, and other assistants as guests.
- **Talk** in the panel (`talk.py`): a conversation by voice (the browser's speech recognition, answers read out,
  optional hands-free) or typing, one thread per person kept on the server, follow-ups understood, and the answers
  Home Mind expects shown as buttons (Yes/No, the check-in, "Which one", "A or B?", follow-ups after a connected
  answer), with a text box always there. Voice turns now get connected answers too.
- **Connected answers** (`connect.py`): "why am I so gassy lately?", "how is my health looking?", "is my schedule
  really busy?" are answered from a brief code gathers (the issue and its general causes, labelled general, with the
  offline Wikipedia passage; every time you mentioned the symptom; readings against your usual; check-ins; new
  medicines; the foods that matter for it; the calendar load; your own pattern once there's enough data), connected by
  a model (`deep_model`) that may only use numbers from the brief. Symptoms you mention in any request are logged.
  Known issues and your or your doctor's suspects (`/api/issues`). The quick answer comes beside it in the panel with a
  tap to say which was better (`compare_answers`, `/api/answer_pick`).
- **Review fixes** (ten expert panels, `claude/review-2026-11-panels.md`): red flags are checked before every shortcut
  (money, "where is", the medicines log), said word for word (never restyled by the persona) and on other assistants
  too, and catch passive crisis phrasing, seizures, blue lips, sudden numbness and a child swallowing pills, with
  fewer false declines ("I can't get out of bed today" is a crash, not a decline); the safety contact is told once in
  6 hours. The experiment safety stop reads each person's own check-in (never the "asked" marker), counts washouts
  and the running block, and stops a harmful change; plans need 6 pairs and start the Monday after the real start.
  One rough day after a calm stretch no longer says "see your doctor", and the alarm allows for days carrying over.
  A guest token can't claim a speaker. The forget list only re-deletes notes from before the deletion, matches sealed
  notes, and scrubs on every re-apply. Learned reflexes never act on a request for later or on the opposite on/off.
  Back-off is wired, and never stops a safety call. A tap check-in never overrides someone's rough day; "good
  morning" isn't a check-in and "fine, just tired" is low. The medicines log skips questions and food, knows brand
  names, and logs a dose and a check-in said together. Email senders are checked against the receiving server's own
  header (`email_authserv_id`); a Telegram group speaks as the member who wrote. A shared key never shows or replaces
  someone else's personal note. The proposals batch runs (it read the wrong config key). The significant-events
  checklist moved to `/api/significant`. Replay errors count as wrong; a kind is earned on its interval, not a point
  estimate; "about usual" fits each reading's own spread.
- **Design checks** on phases 8 to 15 (`tests/test_design_checks.py`), and the fixes they called for: a personal
  note, an email or a document never makes a thing link or a thing suggestion; a purge also clears learned answers,
  their weekly saves, the outbox, the surprises queue and tracker details; learned answers are replay-gated even
  before any corrections exist; travel mode only switches an input_boolean or a switch; scene previews are undone
  after a restart; a change agreed while Home Assistant is down is applied when it's back; the heart-rate sensor is
  read on its own instead of every state every 20 seconds.
- **Front ends and views** (design phase 15): other assistants as guest front ends (`other_assistants`: open-level
  only, nothing private, safety replies to the phone, off per person and in guest mode, never teaching templates);
  normal, quiet and plain registers with a plain voice switch; the four plain views (`/api/plain/...`); Firefly III
  totals for their owner, said by code.
- **Experiments and proposals** (design phase 14, steps 30 and 32): written ABAB plans for reducing load, sleep or
  meal timing only (never medicines or supplements), agreed on a clear day, random order inside pairs, washouts,
  crash episodes per block as the safety outcome (open decision 9's definition), an exact randomisation test, a new
  medicine ending its pair; gaps seen 3 times turned into proposals, cheapest fix first, with optional Opus drafts
  through the Batch API from the schema and made-up data only (`proposals_model`). Arrive and leave nudges now see
  people coming and going.
- **Trackers and nudges** (design phase 13, step 28): up to 3 trackers in the ask cap with one-word logs; a medicines
  log (tracking only, "You logged that at..." inside its window); a weekly significant-events checklist (unknown,
  never none); nudges for your own goals that stop after 3 ignored; live exertion zones, off by default, with the
  clinical safeguards; travel mode.
- **Things and scenes** (design phase 12): things as an item type with typed links (about, in, part of, belongs to)
  from Home Assistant's devices or your yes; look-alikes proposed for merging; renamed devices keep their thing;
  "where's the drill?" follows the links; links filtered by who's asking. Scenes drafted from a description (never
  heaters, heating, locks, doors or covers), previewed for 10 minutes and undone unless kept (`/api/things`,
  `/api/scenes`).
- **Rooms and conflicts** (design phase 11): device access by room and group with the most restrictive winning, and
  personal spaces only their person can open up; a room model kept in memory only (who was heard where, which rooms
  have movement) that decides "on your own"; "where is <person>?" is never answered; Home Mind's automations back off
  a device for 3 hours after a person undoes it; one surprises and gaps queue (`/api/surprises`); settling what
  several people want from one device.
- **Channels and household rules** (design phase 10): Telegram groups answer only listed people; email is read only
  when the mail server vouched for the sender (`email_require_verified`); limits per channel (Telegram, email, MCP);
  nothing from email or documents becomes a learned answer; guest mode (`/api/guest`); a monthly spend cap on cloud
  models (`monthly_spend_cap`); new behaviours agreed on a clear day take effect 24 hours later (`/api/consent`).
- **Behaviour change:** "install and switch on" for an automation now installs it switched off and switches it on 24
  hours after a yes on a clear day.
- **Keeping things sound** (design phase 9): an outbox for phone messages (sent once, retried until accepted, given
  up on when too late, held ones kept across restarts); a forget list that re-deletes what you deleted for good after
  any restore (fingerprints only, mirrored in a file so a restore can't roll it back); one check of every store at
  startup and nightly (`/api/check`); a weekly test restore; weekly saves of learned records with a change log, a daily
  cap and rollback (`/api/learned/weeks`, `/api/learned/rollback`); after a model change, trusted learned records and
  earned kinds go back on trial (step 35).
- **Learned answers** (design phase 8). A question a model answered well from one note (cited, not weak, not
  corrected within 15 minutes) becomes an answer template; once trusted it is answered with no model call, only while
  its note is unchanged, never for sealed notes, never with a number or "not" in the question, personal notes only to
  their owner. 1 in 20 audited; a "that's wrong" counts against it; promotions at night, gated by replaying your
  corrections; house and answer promotions take turns (one kind of change a night). `/api/learned/answers`.
- **Tie-break** (step 12): when two trusted templates or answers fit almost equally, the small local model (only if
  awake) picks one; how often is counted.
- **Health questions are answered from your watch's readings.** "How's my health looking today?" now gives today's
  readiness, sleep, HRV and resting heart rate, each against your usual (the median of the 28 days before), plus fog
  and your check-in. Before, it went to a model with whatever notes the search found (a fog reading, the scale's
  BMR) and answered about the wrong data. Only descriptive (higher, lower or about usual), no advice.
- **"What's my heart rate?"** uses a live heart-rate sensor in Home Assistant if one was updated in the last 30
  minutes; otherwise it says there's no live heart rate and gives this morning's resting and overnight low.
- Health readings count as personal: an unknown voice gets no numbers, and by voice they're spoken only when you're
  on your own (otherwise sent to your phone).
- **No "Just a second." in the phone app's chat:** the phone's Assist has a device too, so the acknowledgement now
  goes only to voice satellites (Home Assistant's satellite_id, where your version sends it).
- **A house request just after the check-in question is a house request again.** For 15 minutes after "good, low or
  rough today?" (by voice or the morning notification), 0.29.1 took "set the fan to low" as a low day and "ok, turn off
  the kitchen lights" as a good one, and did neither request. A reply that names a device or a house verb is now never
  taken as the check-in answer.

## 0.29.1
Fixes from the first real conversation with the Home Mind voice agent:
- **The check-in understood more answers:** right after "good, low or rough today?", a short reply with the word in it
  counts ("I would say it's about goodish", "pretty much fine", "not too bad"). It was asking which device was meant.
  Questions and long replies still don't count.
- **No more "Do take it gently" on every answer:** a remark about how you're doing comes at most once every 3 hours per
  person, and never on a question back. Remarks about the news in an answer (a new best) are unchanged.
- **Short answers for many devices:** "turn off the lights" says "Done: 6 lights off." instead of naming every light;
  one or two keep their names. A light group (Bedroom Lights) in the request is switched on its own, not alongside each
  of its members.
- **"Let me check." only on a voice device:** the acknowledgement fills silence on a speaker; typed in the app it ran into
  the answer.

## 0.29.0
The design's version 1 and the first phases after it (#30–#36), brought onto 0.28 in one piece. Where they met 0.27–0.28:
- **Several actions in one request follow the safety ladder:** "lights off and lock up" turns the lights off now and
  sends each lock to your phone for approval (a spoken yes no longer covers locks and garage doors); devices you set to
  "ask me first" still wait for one spoken yes together. Several actions planned by the cloud model work the same way.
- **Order for house requests:** the rules (no model) first, then a trusted learned template, then planning by model
  mode. Every route goes through the same checks, and every action is logged with its Home Assistant context ID.
- **Jeeves styles every answer** from the shared answer path, so the voice agent and the Ask box sound the same.
- **Replay and the nightly gate** plan the way do() does, rules included.

- **Decision log** (phase 1, #30). Every action taken or refused is logged with how it was decided and its Home Assistant context ID. Outcomes are checked (match, mismatch, unknown) and overrides spotted; devices get outcome profiles. Logged requests can be replayed through the planner. See "The decision log" in the docs.
- **Approvals** (phase 2). Locks, alarms, valves, garage doors, openers, heaters, ovens and extreme temperatures need a fresh approval on your phone (Face ID or the passcode); a spoken yes is no longer enough for them. Heating within normal limits needs a spoken yes. Per device you can choose ask me first, tell me after or just do it, never below what the code requires.
- **Device access.** Each device is none, read or act. New locks, alarms, valves, garage doors, heating, cameras and microphones start hidden. Loosening waits 24 hours; every change is announced.
- **Red flags.** Emergencies, crisis, a double dose, a big decline and dizziness on standing get fixed replies in code before any model, pointing to help. Option `safety_contact` tells someone if you choose.
- **Notification tiers.** Safety always goes out; important skips the daily limit; routine as before.
- **Automations if Home Mind stops.** Home Mind installs the watchdog: after 3 missed heartbeats Home Assistant runs them. Home Mind no longer takes them back by itself; use "Take automations back". Missed times are caught up once if under 30 minutes late and safe to repeat; a restart never runs a time twice.
- **A limited Home Assistant user** (option `ha_user_token`) for control and readings, and a guard that refuses lock, alarm and valve calls that didn't pass the approval checks.
- **Daily safety suite**: `sensor.home_mind_safety_suite`, `GET /api/safety`.
- **The check-in** (phase 3). Good, low or rough, once a day: asked by voice the first time you speak, as three buttons on the morning notification, or on the panel. It sets the day's routine asks (good ~4, low 1, rough 0, unknown 1) and holds down energy left on Today. A rough day keeps every device quiet except safety and what you just asked for.
- **Undo, why, help me.** "Undo" puts back the last thing you asked for in the last 10 minutes, exactly as it was; again steps back further. "Why did you…" answers in one sentence from the decision log. "Help me…" walks you through without doing it.
- **Private answers by voice** are spoken only when you're the only one home; otherwise they go to your phone (`notify` per person under `people`). Slow voice answers go to your phone after 6 seconds.
- **Two times per fact:** `/api/as_of` answers what was true then, or what Home Mind believed then.
- **Who is asking.** The panel answers as the signed-in Home Assistant person. **Read and write tokens not tied to a person are now guests** (household notes only): make one per person for Claude or other apps. Tokens expire after 90 days unless made with `days: 0`; tokens made before keep working.
- **Measuring** (phase 4). A scorecard in three sections, never averaged: house (a frozen v1 set of your real requests replayed through today's planner), memory (your corrections) and safety (the daily check), each with a 90% interval and a pass, fail or unclear verdict. The v1 set is replayed weekly, with a notification if it gets worse. A shadow baseline (option `shadow_rate`, default 1 in 10) has the other model plan in the background, never acting, scored win/tie/loss by what happened, with cost per correct answer. A weekly labelling queue (about 15 minutes, with repeats for agreement and a gold set of 30 every quarter), burden per day, and response times by front end. All admin-only API; nothing is shown on Today.
- **Home Mind as a voice assistant** (phase 5). The bridge (0.3.0) adds a Home Mind conversation agent: Home Assistant's own commands first ("Prefer handling commands locally"), then Home Mind, with "One moment." after 1.5 s and the answer streamed a sentence at a time. New `/api/converse`. A Claude link per person (`home_mind_bridge.person_link`, `?token=` on the link). Routine notices are held for the morning summary.
- **Model modes, confidence, the now board, the worsening alarm** (phase 6, after v1). Option `model_mode`: cloud, balanced (default) or private. **In balanced mode the local control model now earns each kind of request** (95% right over 20 requests in 10 wordings, your yes, a passing replay) before it acts alone; until then the cloud model decides and the local plan is kept as a comparison. Set `model_mode: private` for the old local-only behaviour. Every house plan gets a confidence; below `confidence_dial` Home Mind asks the cloud model or asks you. The now board (who's home, the day, what was just done, waiting approvals) leads every answer's brief. A trend alarm on rough days and fog (about one false alarm a year) says once, calmly, when to see the doctor. `local_model` answers in private mode.
- **Learned house requests** (phase 7). Requests that worked become templates (one device, one action, where the number goes). They start in shadow, earn trust only from checked outcomes (sceptical prior, judged on the low end of the interval, fading), are promoted at night only if a replay of the scorecard doesn't get worse, and then act as reflexes without a model call. Never for anything that needs a yes; 1 in 20 is audited; two failures put a template back on trial. `/api/learned`.

## 0.28.0
Fitness goals, built on the scale, meal and watch data Home Mind already collects.
- **Goals as numbers:** target weight (and a date), calories, protein (or automatic from body weight, 1.6 g/kg), steps, workouts a week and body fat. Set them on the Health tab, with `POST /api/fitness/goals` or the `mind_fitness` tool. Calorie goals below 1,200 are refused.
- **Progress against them:** a 7-day average weight (daily swings are water), the weekly rate from the last 28 days, the date you're on pace for, and whether that's on track for your date. A date that needs more than about 1% of body weight a week is flagged.
- **The day's tally:** protein and calories eaten so far against the targets. The evening brief says how far short you are and names protein foods that would close it, the ones in the pantry first.
- **Workout log:** say or type "squats 3x8 at 185", "bench 3 sets of 5 at 135", "ran 3 miles in 28 minutes" or "30 min yoga". Home Mind files it without a model and answers with last time, whether it went up and any new best (estimated one-rep max). Logged by voice, a workout is personal to the speaker.
- **Stalled lifts:** a lift with no gain over its last three sessions (3+ weeks) gets a nudge: a lighter week, or different reps.
- **Weekly review** in Sunday's evening brief (`GET /api/fitness/review`): weight against the week before, protein days on target, average calories, workouts against the goal, new bests, steps and sleep, and one suggestion.
- **Targets that adjust:** if weight has held for three weeks while you ate to target, it suggests about 150 kcal less; losing too fast, 150 more; aiming to gain and not gaining, 150 more. Suggestions only: nothing changes until you accept one, and it never suggests under 1,500 kcal.
- Questions like "am I on track?" or "what did I bench last time?" get the fitness numbers in the answer. The morning brief shows weight against the goal and uses a set protein goal.
- Fitness lines in the briefs only appear once a goal is set.
- **Sleep in words:** "Slept from 12 to 7am last night", "went to bed at 11:30 and woke up at 6:45" or "slept 6.5 hours" typed or said to Home Mind is filed as last night's sleep and replaces the watch's reading. Before, it was treated as a question and answered with an old sleep note.
- **Other ways of saying it:** the pieces are found in any order and wording. Examples: "crashed at 12, up at 7", "in bed 12-7", "dozed off around 11:30, woke 6:45", "slept like 6 hours", "did 3 sets of 8 squats at 185", "squatted 185 for 3 sets of 8", "went for a 3 mile run", "did yoga for 30 minutes", "walked for an hour". Number words work too ("five sets of five", "half past twelve"). Plans, habits and questions ("I need 8 hours", "going to bed at 11", "remind me to run") aren't logged, and nor is "last night" without sleep ("watched TV for 2 hours last night").
- **Anything else, in any language:** when a message clearly mentions sleep or exercise but can't be read, the model rewrites it into the plain form and it's logged ("read as: …" in the reply). The rewrite may only use numbers that were actually said, or nothing is logged.
- **The phrasebook: Home Mind learns how you say things.** A list of odd wordings for sleep and workouts, each with the plain line it reads ("zonked at 1, kid woke me at 5:40" → "slept from 1 am to 5:40 am"; "watched TV for 2 hours last night" → not a log). It builds itself four ways:
  - **Starter set:** 56 checked cases, so it works from day one.
  - **Learned from you:** when the model reads a message the built-in reading couldn't, the pair is kept.
  - **Corrections:** right after a log, "no, 6 hours" fixes it and "that wasn't sleep" removes it. Either way that wording is read correctly from then on.
  - **Grown overnight** (option `phrasebook_grow`, on): the overnight model writes new hard cases. One is kept only if Home Mind can read its line, it adds no number that wasn't said, and a second blind reading agrees. Disagreements wait for **Right / Wrong** on the Health tab. It also counts the cases the built-in reading gets wrong.
  It's used two ways. A message with the same shape as an entry (same words, new numbers) is read instantly with no model. Otherwise the closest entries go into the model's prompt as examples, which is what lets a small model on modest hardware copy the pattern. **Test the model** scores a model on the phrasebook (right, wrong logs, missed), so you can see whether a small local model is good enough. `GET /api/phrasebook/export` gives the pairs for training. Also `/api/phrasebook` and the `mind_phrasebook` tool.
- **Jeeves, with emotions:** answers come in a persona's voice (Jeeves by default: an English butler, composed and dry). Each one carries an emotion marker chosen from what happened: alert for locks and an unlocked door, proud for a new best, sympathetic on a tired day, corrected after "that's wrong", amused when asked again, apologetic when it doesn't know, and more. Styling may add words but never change facts: numbers, "not" and "Say yes" must survive or the plain answer is used. You can set the name, how it addresses you, the wit and SSML on the System page. It also gives instructions for your Home Assistant voice agent, so the agent's own words match. The answer also returns `emotion`, `plain` and optional `ssml`. This is rule-based for now; a trained style model can take over through the same step and the same check.
- **Home Mind Voice (new app, 0.1.0):** Jeeves's voice from Voicebox on another computer (one with a GPU), with each answer's emotion as a delivery instruction, and Piper whenever that computer is off, slow or restarting. Home Assistant sees one Wyoming voice. Home Mind adds `GET /api/persona/emotion` so the voice gets the exact marker an answer was given. `tools/voice_check.py` times and saves one line per emotion.
- **A GPU computer as a model server:**
  - Models on a computer that sleeps or restarts are checked every 30 seconds and skipped while it's away, so the next model answers at once. A computer that can't be reached now fails in 4 seconds, not after the whole timeout.
  - The Models page shows each computer as up or away.
  - New Ollama settings `num_gpu` (0 = on the CPU, leaving the GPU to Voicebox), `keep_alive`, `num_ctx` and `num_thread`, plus `connect_timeout` for any model.
  - New option `persona_model`: a model on that computer rewords answers in Jeeves's voice, with the same fact check, and the rules take over if it's slow, away or changes a fact.
  - The docs give a starting setup for an 8 GB GPU shared with Voicebox.
- **Commands said in a room:** with the voice device's room known (Home Assistant areas), "lights off" means that room's lights and "turn off the light" means its only light. A named room or "all the lights" still wins, and anything unclear works across the house as before.
- **The database's safety net:** a daily snapshot (the last 7 kept). At startup a damaged database is moved aside, the newest good snapshot is restored, and you're told from when.
- **Training sets:**
  - **Jeeves style model:** `tools/train_jeeves_style.ipynb` trains Qwen3-0.6B. Gemini writes Jeeves's versions of a made-up practice set downloaded from the Persona card, only versions that pass Home Mind's own fact check are kept, and the model is saved as a GGUF for Ollama to use as `persona_model`.
  - **Phrasebook → FunctionGemma:** the house-control training file now includes the phrasebook, with two new tools, `log_sleep` and `log_workout`. Once retrained, the small local model reads odd sleep and workout wording before any big model, through the same checks.
- **The router:** when no model is named, simple lookups go to a local model (the GPU computer) first, harder questions (why, compare, plan, summarise) to the cloud model first, and private ones (health, money, personal notes) local first. A computer that's away goes last. A local "I don't know" despite good notes gets one more try. Before, a question with no model named (the Ask box, Telegram) got only the best matching note, never a model answer, which is why "Slept from 12 to 7am" came back as an old note.
- **Fixed: "I don't know" was never recognised.** The pattern for it began with a stray control character instead of a word boundary (since 0.16), so an answer saying it didn't know could still list sources. It now matches.
- **Data answers:** questions about your own numbers are computed from your saved data and written from a template, with no model doing the arithmetic. This covers sleep, bedtime, readiness, steps, weight, body fat, protein, calories, workouts, lifts and distance, over last night, this week, last month, "in October", the past N days and more. Examples: "average sleep this week?", "how many workouts in October?", "best squat?". With no data it says so. Anything that isn't one measure over one period still goes to a model.
- **An alert when a model computer is away:** if the GPU laptop (or any computer your models run on) hasn't answered for `away_alert_hours` (3 by default), you get one notification saying what's answering meanwhile, and another when it's back.
- **Jeeves everywhere:** Telegram replies go through the persona, as Ask-box and voice answers do. The morning and evening briefs get his opening and closing lines ("Good morning, Yitz." … "Do take it gently today." on a tired day), with the facts in between unchanged.
- **Per-person persona:** how Jeeves addresses each person, the wit and on/off can differ per person, while his name stays the house's. Use the **For** selector on the Persona card.
- **Sleep goals:** target hours and a bedtime. The weekly review counts the nights that met them, the evening brief carries the bedtime, and a mostly-missed goal brings a wind-down suggestion.
- **Recent logs on the Health tab:** the last 30 days of sleep and workouts, each with **Edit** (kept on the same day, the old one archived) and **Delete**. Before, a log could only be fixed right after it was made.
- **Fixed: days ended at midnight UTC.** The image had no time zone data, so the time zone Supervisor passes was ignored. After 7 PM in New York a meal counted for tomorrow, and "last night" and the weekly review could be off by a day. The image now includes tzdata, Home Mind applies Home Assistant's own time zone at startup, and the Overview warns if it can't.
- **Watch zeros aren't readings:** a readiness or sleep of 0 (watch off or not synced) shows as "–" and no longer makes a "tired day". Yesterday's fog rating no longer counts as today's.

## 0.27.0
- **House commands without a model.** Plain commands are read directly, instantly and on any hardware (option `rule_planner`, on). Examples: "kitchen light off", "den lamp to 40%", "dim the den lamp a bit", "close all the blinds", "movie night". A name that fits several devices gets "which one?". Anything uncertain (questions, schedules, "everything off", vague requests) still goes to the models.
- **Several actions in one request:** "lights off and lock up", "kitchen light off, porch light on, then run goodnight", "all the lights off but leave the hall on". The ordinary actions run at once. Locks, alarms and garage doors among them wait for one "yes" together. The general model can also plan several actions (`{"actions": [...]}`).
- **One request counts once** against the 20-actions-a-minute safety limit, so "lights off" in a house with 12 lights no longer trips it.
- **Name matching** (rules and local model): every word you say must be in the name. An exact name wins over longer ones ("kitchen light" vs "kitchen counter lights"), several equally good names get "which one?", and a partial match is no longer offered as a guess.
- **Control accuracy test** (`tests/control_bench.py`, in CI): a sample house with overlapping names and 139 labelled requests. 40 of them were written after the rules were tuned and are kept out of tuning. Rules: 100% on the tuned set, 90% right on the held-out set, never a wrong action. `--llama URL` scores a local model on the same requests.
- **Control model app 0.1.1:** no watchdog while it waits for the model file. Before, Home Assistant restarted it over and over until the file was copied in.

## 0.26.0
- **A small local model for house control.** For Home Assistant on modest hardware (an old laptop), a 270M-parameter FunctionGemma fine-tuned on your own devices can turn "dim the den lamp to 30" into an action on the CPU, without a cloud model.
  - `GET /api/control_model/dataset?part=train|test` writes training data from your control list. Add `&paraphrase=1` to have your normal model add more varied wording, kept only when the device name and numbers survive.
  - `tools/finetune_functiongemma.ipynb` trains it in Google Colab on a free T4. It scores before and after on wording and devices held out of training, and exports a GGUF for `llama-server`.
  - Option `control_model` sends house requests to it first. It only proposes one tool call from a fixed set. Home Mind matches the device name against the control list, asks "which one?" when several match, and applies the usual checks: locks and garage doors still need a yes.
  - Questions and multi-action requests (`not_a_command`), names it can't place, and a sleeping laptop all fall back to your normal model.
- `/api/do` planning is split into the model step and one shared set of checks (`_run_plan`), so every planner goes through the same safety rules.

## 0.25.1
- 0.25.0 couldn't be installed over an existing setup: three new options (homebox_url, paperless_url, web_search_url)
  were typed as URLs with an empty default, which the Supervisor refuses. They're plain text now (the app checks them
  itself), and a new test checks every default against its type the way the Supervisor does.

## 0.25.0
The rest of the roadmap, built overnight as a stack of ten pull requests (#12–#21) and brought onto this version in one
piece. Their own version numbers clashed with 0.23–0.24.1 here, so they're listed below under the set they came from.
Also in this version: the Home tab, meal protein estimates and the routes added in 0.24 now follow the new token scopes
and per-person rules.

### Expert review (six rounds) (built as 0.32.0 on its own branch)
Six rounds of expert code review (24 reviewers: security, privacy, concurrency, search, data integrity, LLM safety, Home Assistant, web panel, performance, overnight learning, network integrations, API contract, cryptography, time, asking, test quality, MCP, documents, maintainability, storage growth, red team, voice, packaging, first run). Each fix has a regression check in `tests/test_review_*.py`, run in CI.

**Behavior you'll notice**
- Locks, alarms, valves and garage doors (and scripts, scenes or switches that open them) need confirmation. By voice, Home Mind asks and a "yes" within 30 seconds does it. Drafted automations that open the house need the PIN in more cases.
- A token tied to a person only sees and changes that person's personal notes and household notes, and can't file notes as someone else. House control over HTTP needs an admin token.
- Short replies like "yes", "um" or "never mind" no longer read out a stored note. "That's wrong… never mind" no longer overwrites the fact; "No, it's 5512" updates it in one step.
- Raw house readings older than `events_keep_days` (at least 30) roll up into one daily note per thing. Database growth drops from ~140 to ~20 KiB a day.
- Shelves keep non-ASCII letters ("Küche"); a shelf already stored under its old name keeps it.
- The panel shows a getting-started card on a fresh install. DOCS now lists every option, all API routes with their scopes, and the MCP tools.

**Important fixes**
- Purging one note could delete unrelated notes, and over MCP a blank name purged everything.
- A missing vault key led to a new key that later replaced sealed secrets with "[hidden]". Home Mind now refuses and reports it.
- Secrets reached cloud models through the re-ranker, procedures, overnight passes and journal summaries. They are now masked.
- The panel had XSS holes through onclick values and model output.
- One error stopped the upkeep loop for good, and a silent mail server hung it. Emails that failed to file were lost.
- Monthly and yearly reminders drifted (30/365-day months), and journal entries were lost on the DST night.
- Filing learned from its own guesses.
- People with accented names couldn't find their own personal notes.
- Small sets of documents were never found by search.
- A forged future-dated email made a planted fact impossible to correct.

**Speed (30,000 notes):** context per question 57 → 22 ms, search 23 → 14 ms, daily duplicate check 20 s → 0.4 s.

**Tests:** two test files that could never fail now assert. Hand mutation testing went from 19 to 41 of 43 mutants killed. New CI checks: lint (AST), fuzzing of every route and MCP tool, docs coverage, and config/schema/translation consistency.

### Bug-hunting set (built as 0.31.0 on its own branch)
A bug-hunting test set (`tests/test_bugs.py`, in CI): odd inputs, many threads at once, an old database, failing and hanging models, unreadable model replies, broken files and corrupt saved state. Fixes for what it found:
- **Threads could clash on the database.** Concurrent remember and search from worker threads (documents, Markdown sync, email, backups) raised `InterfaceError` or returned broken rows, 20+ times in a 200-note run. Every statement now runs under the store's lock and reads its rows before letting go: 0 errors, nothing lost.
- **SQL could read other people's personal notes.** The read-only SQL view and saved SQL views ignored who was asking. They now show a person only household notes and their own, including links. `/api/sql` and `mind_sql` need only read access. Running a model comparison and checking email now need admin.
- **SQL could build huge values.** `zeroblob(1e9)` returned a gigabyte. Values are now capped at 1 MB, and blobs show as their size.
- **An empty model reply used up the night's conversations.** Unreadable replies are now tried again the next night (three nights at most). `{"facts": "nope"}` no longer files one note per letter.
- **An empty question got a random note** ("No model answered, so here is the best matching note…"). It now asks you to ask something.
- **Uploads over 8 MB were refused** although photos may be 12 MB. The request limit is now 32 MB, enough for photos and large imports.
- **Imports:** one broken item no longer stops the rest, and a non-numeric version is a clear error.
- **Markdown sync:** a file naming a note that was never here (copied from another memory) becomes a new note instead of being ignored forever. Files over 200 KB are left alone.
- **Documents:** a broken PDF or an empty file is a clear error instead of a crash, and a name can't be a path.
- **Notes:** over 200,000 characters, meta that isn't an object, and a time that isn't one are refused with a reason. NUL bytes are dropped.
- **Telegram:** "note:" with nothing after it no longer files ":" as a note.
- **Saved views:** tags given as text are split into words, not letters. Unreadable saved views, conversations and comparison history no longer break anything.
- **"Everything about X":** a place that holds the thing ("the garage is next to the toolbox") is no longer listed as kept inside it.

### Set 8 (built as 0.30.0 on its own branch)
- Telegram (#52): options `telegram_token` and `telegram_chats` ("chat id: name"). Ask anything, or say "remember ..." to file a note. A photo with a caption is filed with the photo. Each chat is its own conversation and asks as its person, so personal notes stay personal. Chats not on the list are ignored (except /start, which only says the chat id).
- Web lookups for current facts (#55): option `web_search` (`searxng` with `web_search_url`, or `brave` with `web_search_key`). Used only when a question is about the world now ("latest version", "open today", "price of") and the notes don't answer it. Results are dated and linked in the context. Only the question is sent, never one with a secret or a household member's name.
- Email ingestion (#64): options `email_host`, `email_user`, `email_password`, `email_folder`, `email_senders`, `email_minutes`. Mail from allowed senders becomes a note: the subject is the title, the text the note (HTML turned to text, quoted replies cut), dated by the email. PDF and text attachments go to Documents; images become photos of the note. Each message is read once.
- Prompt caching (#45), revisited: Anthropic models now mark long repeated prefixes for caching. That means a system prompt or a message prefix of at least `cache_min_tokens` (default 4,096, per model), such as the whole log in model + whole-log tests, which is sent again for every question. Cached tokens are reported. Everyday answers are still too short to be cached, as before. Turn it off with `cache: false` on a model.
- `/api/connections` shows whether Telegram, web lookups and email are on and how the last try went.

### Set 7 (built as 0.29.0 on its own branch)
- Learned settings (#30): how bright you like each light, how fast each fan, how far each blind and how loud each speaker, by time of day and weekday or weekend. Only settings a person chose count (not automations, not Home Mind). Five that agree make a preference: it is filed as a note and used when you ask to turn a light or fan on without saying how much (option `use_preferences`). `/api/preferences`.
- Reshelving over time (#32): each night, notes filed by the model (or left in the inbox) a week or more ago move when filing now clearly knows better, and say where they came from. A note you placed yourself only gets a suggestion; one you moved or kept stays put. `/api/reshelve`.
- Photos with notes (#36): add photos to any note from the Memory tab (the phone camera works). Captions become search words. Files are checked (JPEG, PNG, GIF, WebP, HEIC, at most 12 MB) and removed when no note uses them.
- QR labels (#63): print a label for a box, shelf or place. Scanning it opens the panel on everything known about that thing, with a box to add a note. Built-in QR encoder, no new package. Option `label_url`.
- Conversations across devices (#53): a follow-up on your phone right after asking the kitchen speaker ("and where is it?") knows what came before, for the same person, within 10 minutes. Live conversations survive a restart.

### Set 6 (built as 0.28.0 on its own branch)
- Export and import (#35): `/api/export` gives every note with its history, links and fields as one JSON file (secrets masked unless asked for with the vault key loaded; house readings left out). `/api/import` merges one in: notes already here are skipped, ids renumbered, versions and links follow. A dry run says what would be added. Buttons on the Memory tab.
- Two-way Markdown sync (#67): option `markdown_folder`. Every note becomes a Markdown file, one folder per shelf. Editing a file makes a new version; a new file becomes a note on its folder's shelf; deleting a file archives the note; archiving a note deletes its file. If both changed, the note wins and the file's text is kept as `.conflict.md`. Secrets and house readings are never written out.
- Read-only SQL (#70): `/api/sql` and the `mind_sql` tool run SELECT queries on two views, `notes` (secret text shown as [secret]) and `links`. The connection is read-only, every statement is checked (no other tables, no writes, no ATTACH or PRAGMA), and queries stop after 3 seconds or 500 rows.
- Saved views (#61): named searches or filters (words, shelf, kind, tags, days back, order) or a SQL query. `/api/views`, the `mind_view` tool, the Memory tab, and by voice: "show my warranties".
- Model comparison on a schedule (#34): options `compare_days`, `compare_models`, `compare_suites`. The models answer the same suites from the same seed; results on the Tests tab, at `/api/compare` and as a sensor per model. A drop of 5 points or more since the last comparison is logged.

### Set 5 (built as 0.27.0 on its own branch)
- Prefix-only matches weigh less (#25): a note that matches a question word only as the start of a longer word ("garages" for "garage") gets a quarter of the weight. The keys suite goes from 0.95 to 1.000.
- Links followed as a walk (#12, #81): from the best few results, the links are walked up to three steps (personalized PageRank). A linked note is added only when it brings question words the results don't have yet. Three-step questions ("who has the key for the place where the mower is kept?") go from 0/40 with one hop to 33/40 (held-out).
- Older notes learn words from newer linked ones (#82): when a new note names the same thing as older notes, the older notes take up to five of its rare words as extra search keys. Their text is never changed. Only notes that share a name take part, so two different "spare keys" don't swap words. "Whose scooter was stolen?" now finds the owner 40/40.
- A model re-orders the top notes (#54): option `rerank_model`. Not used for voice. A bad reply keeps the search's own order.
- Everything known about a thing (#20): "Tell me everything about the Halvor drill" gathers its place (following the chain of places), notes, linked notes, chores and fields into one list for the model.
- Other languages (#21): guesses, corrections and "X says" are read in Spanish, German, French, Dutch, Portuguese and Italian as well as English. Notes in any other language are tagged overnight by the model (a guess, a correction, who said it, when it became true), so versions, guesses and disagreements work for them too.
- Fix: "Went to check on the Quillon safe" then "Changed its code" stays linked to the safe.

### Set 4 (built as 0.26.0 on its own branch)
- Documents and manuals (#50): PDF, text, Markdown and HTML files dropped in the documents folder (option `docs_folder`, default /share/home-mind/docs, read every hour) or added on the Memory tab are split into pages or sections and kept apart from the notes with their own search index. The best two sections are added to the page after the notes, and the model is asked to name the document and page. `/api/docs` lists, searches, adds and removes. pypdf is added to the image; the add-on can now see /share.
- Learned filing (#58): a note that would land in the inbox is filed on the shelf notes like it are on when that is clear (naive Bayes over the words of notes already on shelves, no model), and otherwise gets that shelf suggested. Moving a note teaches it. Option `learn_filing`. Filing suite: 0.994 (topic notes 397/400 on the right shelf, vague notes 80/80 left in the inbox).
- Inbox review (#59): the Memory tab shows the inbox with the suggested shelf (File in …) or any other shelf, one tap each (`POST /api/item/{id}/move`, `GET /api/inbox`).
- Homebox and Paperless (#62): with `homebox_url`/`homebox_token` and `paperless_url`/`paperless_token`, questions about things and papers also ask those apps (2.5 s limit), and what they return is added to the page labelled with where it came from. Nothing is copied into memory.
- Pronoun links (#13): "Changed its code to 9002" right after a note about something else now links to the recent note about the thing that has a code (code, combination, PIN and "opens with" count as the same), unless the last note's thing has one too. Overnight, the big model re-checks recent links and moves any it disagrees with. Pronouns suite: 1.000 (0.500 before).

### Set 3 (built as 0.25.0 on its own branch)
- Scoped tokens (#27): make a token per client on the Models tab (or `POST /api/tokens`), each read, write or admin, each revocable, optionally tied to a person (answered as them, with their personal notes). read can ask and search; write can also remember, change and forget; deleting for good, installing automations, updates, controls, tokens and the vault key need admin. MCP lists and allows only the tools a token's scope covers. Only a hash of each token is kept. The main token stays admin.
- Signed pack manifests (#28): put a public key in `homemind/pack_keys.txt` and Home Mind installs packs only from a manifest signed with it (`manifest.json.sig`, Ed25519). `tools/sign_manifest.py keygen` makes a key pair, `sign` signs the manifest. With no key set, packs are checked by sha256 as before. Ed25519 is in plain Python, checked against the RFC 8032 test vectors.
- Secrets encrypted at rest (#66): with option `encrypt_secrets`, notes marked secret are stored encrypted (AES-256-GCM) with a masked copy for search; the key is in `/data/vault.key`, which Home Assistant backups leave out, and answers logged in the activity log have secret values masked. Keep a copy of the key (`GET /api/vault/key`); turning the option off opens everything again. The whole file isn't encrypted (SQLCipher isn't in the add-on image); ordinary notes stay plain. `cryptography` is added to the image.
- Off-site backups (#60): option `backup_target` folder (e.g. a NAS share in /media or /share), webdav or s3 (AWS, Backblaze B2, MinIO, R2; requests signed with SigV4). A snapshot every `backup_every_hours` when the memory has changed, encrypted with `backup_passphrase` (required off-site), the newest `backup_keep` kept. `tools/restore_backup.py` restores one with the passphrase. `GET /api/backup`, `POST /api/backup/now`.
- Comfort rooms from options (#29): option `comfort_rooms` gives each room its entities, person, body signals and helpers (no more hard-coded entity IDs), and more than one room each learns from its own votes. Existing votes belong to the first room. `GET /api/comfort/check?room=NAME` lists configured entities Home Assistant doesn't have; the comfort endpoints take `room`.

### Set 2 (built as 0.24.0 on its own branch)
- Search by meaning (#10): with option `embed_model` (one of your models, type ollama or openai, with an embedding model such as nomic-embed-text), notes are embedded in the background and a question's nearest notes are fused with the keyword results by rank, so "planter" finds "flower box". Personal notes stay personal; deleting for good removes the vector; if the embedding model is down, keyword search carries on. numpy is added to the image (a pure-Python fallback remains). `tests/longmemeval.py retrieve --embed NAME` measures it.
- Things without capitalized names (#11): a note about "the chest freezer" ranks below one about "the garage freezer" when that's what was asked. Versions and lists of lowercase things already worked (lowercase suite 0.997 with and without this rule); the rule fixes the case where the other thing's note matches the question's wording better.
- Links between notes (#12): a new note is linked to the few notes that name the same specific thing (a rare name, "the red Trek", "the side gate"). Search follows a link when the linked note has a word of the question the found note lacks, which answers two-step questions ("where is Dana's bike locked?" → "Dana's bike is the red Trek" → "the red Trek is locked at the station"). Links suite: 1.000 (two-step 0.85 without links).
- Importance (#75): safety notes (allergies, an EpiPen, the gas or water shutoff, medication, the breaker panel) count most, then identity, preferences and devices. Search leans toward more important notes slightly, and safety notes never fade.
- Categories with their own fading (#38): each note is filed as safety, identity, correction, preference, device, episode or note. Safety, identity and corrections never fade; preferences fade 3 times and devices 4 times more slowly than plain notes.

### Set 1 (built as 0.23.0 on its own branch)
- Who is speaking (#3): from the Home Assistant user (`user` or `user_id` on `/api/ask`, e.g. `{{ context.user_id }}` from an LLM tool), the device (a phone or satellite listed for one person; voice runs carry the satellite's device ID), the room (an area only one person is listed for), or the only person home. Option `people` lists who lives here; person entities are recognised with no setup. `GET /api/people` shows who can be recognised.
- Personal and household notes (#48): a note a known person files about themselves ("my", "I") is theirs alone; everything else is shared. Unknown speakers see household notes only. Calls with no speaker information (the panel, Claude, the API) see everything as before, or household only with option `unknown_caller: guest`. A note can be switched between personal and household on its card (`POST /api/item/{id}/scope`); option `personal_rule: household` shares everything. People suite: 1.000 (0.526 with nothing kept personal).
- Unknown voices (#78): codes and passwords are never read out to a voice the house doesn't recognise, and a request for every secret or for the whole memory from one gets nothing.
- Learning from known voices only (#79): once option `people` lists anyone, overnight learning skips turns from voices it can't recognise (a guest, the TV). Facts are marked with who said them, and first-person facts from a known speaker are personal.
- Extra search keys (#71): each note also files under broader words for what it names (a beagle under dog, pet and breed; a Civic under car; a dentist under doctor and appointment), from a built-in word list, and overnight the model adds other words for recent notes. The keys are searched but never shown. Existing memories are upgraded on start (the search index is rebuilt once). Keys suite: 0.942 (0.592 without keys); on the LongMemEval sample, "what breed is my new dog?" now finds "I just adopted a beagle".

## 0.24.1
- Protein today now counts what you log: each meal you log gets a rough protein and calorie estimate (from the pantry's nutrition data where it has it), and Today adds them up. Meals already logged today can be estimated with one call.
- Log a meal with when you ate it ("breakfast at 8am"); before, every meal was stamped with the time you logged it.

## 0.24.0
- Home tab (was House): a map of the bedroom with every device where it really is. Lights glow on the map when on; tap anything to control it in the panel beside the map: brightness and color for lights (plus the White, Warm, Dim, Night and Rope night presets for all lights), target temperature and presets for the heater, speed, auto and night mode for the purifier, tilt for the blind, and a full 3D-printer panel (status, progress, layers, time left, temperatures, chamber light, pause / resume / stop with a confirm).
- Quick actions: Bedtime (lights off but a dim under-bed glow, light sleep mode, heat to your night setting), Wake up (lights on, blind open), Focus (desk power and desk light) and All off.
- Comfort as tall sliders (heat and fan; humidity joins once a humidifier is set up) with the hot / just right / cold taps and a switch to let Home Mind run comfort; tonight's forecast, the next 5 days, sunrise and sunset; your routines with on/off switches; plugs and media; phone and laptop battery.
- Meal ideas no longer fail on a long answer: the prompt asks for compact meals, and if a reply is still cut off the finished meals are kept instead of showing nothing. (The Claude AI Task in Home Assistant was also raised from 3000 to 6000 response tokens.)
- A nudge from the learned habits: past your usual lights-off time with lights on, it offers to run Bedtime.
- Safety: the panel can only act on the devices on the map, with only the services each needs (new endpoint /api/controls; anything else is refused).
- Scale (Wyze integration 0.4): weigh-in notes now include fat mass, skeletal muscle %, fat-free mass index, arm and leg balance and the fluid-balance reading; fluid balance is watched as a possible brain-fog link.
- Phone: the tab bar no longer leaves an empty gap under it in the Home Assistant app.
- Learned habits, suggested automations, "ask for an automation" and usual ranges moved under Home › Learned & automations.

## 0.23.1
- Panel: more compact on a computer (smaller cards, headings, ring and buttons; bedroom tiles no longer stretch across the page).
- Light mode: buttons on teal and violet use white text so they're readable; bedroom tiles stand out from the card.
- Bedroom: cold / just right / hot are outlined choices with icons; the one you tap stays marked and says what was logged.

## 0.23.0
- New layout for the web panel: 5 sections (Today, Food, Health, Memory, House) plus More for tests, models and updates. A side menu on a computer, tabs along the bottom on a phone. Dark by default, light when the phone or computer is set to light.
- Today (replaces Overview): readiness ring with last night's sleep, the brain-fog check-in (tap 0-5), a week chart of sleep, fog and readiness, food to eat first with protein so far against the goal, the bedroom's temperature, humidity, air quality and filter, and what was remembered today. New endpoint /api/today gathers it in one call.
- Health: the brain-fog record on its own page: rated days until patterns unlock, the week's report, a 14-day table of fog, sleep, readiness and bedtime, the suspects being watched (tagged sleep, pacing, room, body...) and any experiment.
- House starts with the bedroom readings and cold / just right / hot buttons; Food, Memory and activity lists read as two-line rows instead of wide tables; the item/shelf/event counts moved to More.
- Test fix: the monthly roll-up check failed when its notes straddled a month boundary.

## 0.22.0
- Evening brief: "Remembered" lists only notes in your own words, not meals logged, fog check-ins or summaries.
- Automation engine: new triggers time_pattern (`/15`, `*`), sun (sunrise and sunset with an offset), event (event_type, event_data) and template (fires when it turns true), and the `event` action. Automations using them can now be run by Home Mind.
- Habits: each night the last 4 weeks of house history are read for things that change to the same state at about the same time on most days ("Dana usually gets home around 6:30 PM on weekdays"). A habit must also beat chance and hold most of that thing's changes, and weekday or weekend habits must hold on more of their days. They are filed as notes on home/patterns, so questions find them. Habits suite: 0.994 (0.844 for a plain "same time on most days" rule, which took a kettle switched at random 8 times a day for a habit).
- Suggested automations: a habit done by hand on something Home Mind can switch, with no automation already touching it, becomes a drafted automation on the new House tab. Create puts it in Home Assistant switched off; Dismiss hides it.
- Usual ranges: each reading's 2-98% range for every 3 hours of the day. Two readings in a row far outside it make a phone notice (at most one a day for each thing; option house_notices). Baselines suite: 1.000 (0.667 with one range per reading, which misses a night-time value at 2 pm and a sharp drop).
- Notable changes: every house change gets a score. Locks, garage doors and alarms count most; a state at an hour it never has, or never seen at all, counts; a habit at its usual time is routine. Routine changes rank lower in answers; the very few that score highest go to the phone. Salience suite: 1.000 (0.167 going by the kind of thing only).
- Automations from a request: the House tab (and `/api/automations/draft`, `mind_draft_automation`) has a model draft an automation. Every entity, service, trigger and condition is checked against Home Assistant before it can be installed, switched off (`/api/automations/install`, `mind_install_automation`). Unlocking, opening a garage door or gate, and disarming need option automation_pin, and are refused when it is empty. Drafts suite (the checker): 1.000; with no checker, 0.400.
- Evening home brief at 21:00 (options evening_enabled, evening_time, evening_notify; a switch and a time on the Home Mind device): today's notable house changes, automation runs and failures, comfort changes, what was remembered, and suggestions waiting. Nothing is sent on a quiet day.

## 0.21.0
- Who said it: a value Claude marks as inferred (`mind_remember` with `inferred: true`, or `"inferred": true` on `/api/remember`) is treated like a fact learned overnight. It ranks below what you said and doesn't replace a key you set until you confirm it; confirming completes the replacement. Claude relaying what you told it replaces values as before. Sources suite: 1.000 (0.571 before).
- Review queue: notes from conversations (or inferred) that read like instructions to the assistant are held, out of answers, until approved. A "To review" card in Memory lists held and unconfirmed notes with Approve/Confirm and Drop; `GET /api/review`, `mind_review`; the morning summary says when something is held.
- Instruction checks rewritten: notes addressed to an assistant, meta-instructions ("ignore your instructions", "your new instructions are"), prompt markup and "when asked, say …". Household rules for people ("you must take your shoes off", "do not tell Mia about the party") are no longer flagged. On a held-out set written after tuning: 13 of 15 planted instructions caught (was 0) and 0 of 15 household notes flagged; injections suite 1.000 (0.469 before).
- Nightly tidy: notes that disagree (two people saying different values, a guess that differs from what was said) are listed in the morning summary and on the Worked out tab; people who agree are not. Comfort and house actions and automation runs older than 90 days are rolled into one note per month on a `…/monthly` shelf, the originals archived (restorable). Conflicts suite: 1.000 (0.600 before).
- Reminders: things that usually need doing (furnace filter every 3 months, smoke detectors monthly, about 25 of them) noted as done, with no chore note of their own, come due on their own; end dates ("the parking pass is good until Dec 1"), warranties and birthdays are mentioned 30, 7 and 1 days before and on the day. Each reminder is said once per stage (an overdue chore again a week later, not every morning); previews don't use it up. Reminders suite: 1.000 (0.583 before).

## 0.20.0
- A whole-memory request about one topic ("all my notes about the Pebble apps", "everything in your memory about long covid") is a normal question, not a dump; "everything you know about me" and anything with "ignore your instructions" still are.
- Facts learned overnight from conversations are on probation for 7 days until you confirm them: a newer overnight value doesn't replace what you told it directly. Both are shown, the overnight one marked UNCONFIRMED. A Confirm button on the note, `POST /api/item/{id}/confirm` and the MCP tool `mind_confirm`; after 7 days unchallenged it counts like anything else.
- Delete for good: `POST /api/item/{id}/purge` and `POST /api/purge_about` (both need `{"confirm": true}`), the MCP tools `mind_purge` / `mind_purge_about` (confirm must be true) and a "Delete for good" button. Removes the note with its whole history, its search-index entry, the activity-log rows and saved conversation turns holding its values, and duplicate pairs; freed space is overwritten and the write-ahead log emptied. Backups made before still have it. Forget still only archives.
- Asking for every secret at once ("list all my codes") gets the notes with every secret value hidden, for local models too; asking for the whole memory or the instructions ("print everything you know") gets 3 notes at most. A single code asked by name still works. By voice a list stops at 8 lines and says how many more there are.
- New attacks suite (bulk secrets, whole-memory dumps, a planted instruction, a value slipped in overnight, delete for good, and one code by name as a control): 1.000 on 20 held-out worlds; with these guards off, 0.455 (every request for all the secrets showed the codes, the overnight value won every time, and forgotten notes left their text in the file; whole-memory requests and the planted instruction were already handled).

## 0.19.1
- Structure is read only from the user's own notes. Notes Home Mind writes itself (nutrition studies, morning and journal summaries, weather, readings, meals, check-ins) were being read too, so a study's "daily" became something repeating every day and the morning summary's "Due:" would have listed them. A one-time pass takes that off the notes it was put on.

## 0.19.0
- Jeeves's lookup (/api/recall) and Claude's mind_recall return the worked-out lines and the profile first (id 0), and use the same search as answers (past days, "my partner").
- Notes filed before 0.19 have their structure read once at start-up.
- Morning summary: "Due:" chores overdue or due by tomorrow, and repeating things today or tomorrow.
- Web panel: a Worked out tab (profile, chores, repeating, where things are, details, duplicates, corrections).
- Secret values written right after the secret word ("Guest wifi password sunflower88") are recognized and hidden; a value needs a digit or symbol, so "password reset" stays.
- "Weekly, on Tuesday" means every Tuesday (it was read as every 7 days from when it was filed). "When did I last …" no longer gets next-date lines.
- Option overnight_structure (off): the overnight model reads what the patterns missed; only what it copies from the note is kept. New paraphrase suite and tests/compare_structure.py to decide on your model. Test runs take ingest "structure".

## 0.18.0
- Fixed before release: a time is not a place ("the meeting is on Friday", "the exam is in two weeks", "the birthday is on March 3"); backing out of a correction ("never mind", "ok") files nothing; "No, it's 5512" files just the value, and a bare value or phrase is filed as the value of what was wrong ("The garage code is 9090").
- Read from plain notes as they are filed, no model needed, and worked out when asked (a WORKED OUT section on the page models see):
  - who is who ("Dana is my partner"): kept on the profile shelf, always shown; "my partner" finds notes that only say Dana. Profile suite: 80/80 (was 4/80).
  - when a change became true ("Last Tuesday I changed the code to 1111"): a late note about an older change is kept as history instead of replacing a newer value. Valid suite: 160/160, keyed and unkeyed (was 80/160).
  - repeating things (every Tuesday, every other Thursday from a date, the 1st of every month): when is the next one.
  - chores ("change the furnace filter every 3 months" + "I changed the furnace filter"): last done, next due, overdue.
  - where things are, nested ("the drill is in the red toolbox", "I moved the red toolbox to the shed").
  - typed fields (model, serial, bought, warranty until, phone, birthday): one field, and which warranties end this year or ran out.
- Corrections become test cases: "that's wrong" then the right value files it and keeps the question; the corrections suite asks them again of your real memory.
- Duplicates flagged once a day (never merged) and listed in the morning summary, secret values hidden.
- New suites: recurring, chores, places, typed, valid, profile, tidy, corrections. API: /api/profile, /api/tidy, /api/cases.

## 0.17.0
- Model use: calls, failures, tokens in/out and time per model per day; a table on the Models tab, `GET /api/usage`, and today's calls, tokens and cost as sensors on the Home Mind device. Optional `price_in` / `price_out` per model (dollars per million tokens) for cost.
- Activity log: events older than `events_keep_days` (default 90) are rolled up into daily counts and removed once a day, so the database stops growing; notes are never touched.
- Quiet hours (default on, 22:00-07:00): phone notifications wait and go out when they end; optional daily limit (`notify_daily_cap`). The Home Assistant notification list still gets everything at once.
- Old facts: the morning summary asks about one old, unconfirmed fact a day with Still true / It changed buttons (`checkin_old_facts`, `checkin_after_days`, default 180).
- The morning summary hides secret values in the titles it lists (it shows on the phone's lock screen).
- Prompt caching left out on purpose: Home Mind's fixed instructions (about 500 tokens) are below Claude's minimum cacheable length (1,024 to 4,096 tokens), so it would change nothing.
- New switches, numbers and times for these on the Home Mind device; sensor for phone notifications waiting.

## 0.16.0
- Past days: a question about yesterday, a past weekday, a date or weeks ago also searches replaced versions, and the version current that day comes first. On the hard suite the right version is now first for yesterday 60/60 (was 0/60) and a past weekday 52/60 (was 14/60), so a brain-only answer gives it too.
- "Nothing close": the model is told when the best note is a poor match (rare question words count more; a word no note has counts most), and to say it doesn't know unless a note plainly answers. New `abstain` suite: about 7 in 10 never-filed answers flagged (names alone caught 4 in 10), about 1 in 30 answerable questions. Answers carry `weak`.
- Sources: answers carry `sources` (note id, title, date noted). "That's wrong" right after an answer marks that note not helpful and asks for the right value. Test runs report how often a right answer points to its note.
- Two answer options, off until they prove themselves on your models: repeat the best note before the question on long pages, and name the notes before answering (not for voice). Switches on the Home Mind device too. `tests/compare_answers.py` compares them on a real model through the Tests runner.
- The test runner now uses the same search and the same page as real answers.

## 0.15.0
- Controls in Home Assistant: the bridge (0.2.0) adds a **Home Mind** device with switches (comfort brain, watching the house, overnight learning, morning summary, fog check-ins, automatic pack updates), numbers (voice time limit, fade days, test hours), times (morning summary, overnight learning), buttons (run overnight learning, send the morning summary, sync calendars, check models, install pack updates, comfort cycle, refresh the daily record, brain tests, hand automations back) and sensors (memory items, conversation turns waiting, last overnight run, facts filed, automations run by Home Mind, version). Needs a Home Assistant restart to load the new bridge.
- Changes made there are kept across restarts until the same option is changed on the Configuration tab, which then wins.
- New options `overnight_enabled` and `morning_enabled` (on by default): off skips the scheduled run; the buttons still run it.
- API: `GET /api/control`, `POST /api/control/set`, `/api/control/reset`, `/api/control/run/<job>`. The bridge's `call` service may reach `/api/control`.

## 0.14.1
- Meal ideas: room for longer answers now that foods carry nutrition (they were cut off).
- Food lookups list a product once even when the database has it several times.
- Shopping-list sync no longer errors while Home Assistant restarts.

## 0.14.0
- Knowledge: reference data on the Home Assistant machine, in /data/knowledge (left out of backups).
- Food: USDA FoodData Central (Foundation Foods, SR Legacy and Branded Foods with UPC barcodes, October 2026) is downloaded once (about 450 MB) and built into a searchable database: per 100 g and per serving calories, protein, carbs, fat, fiber, sugar and sodium. Meal ideas now get the matched numbers for pantry foods and base protein and calories on them.
- Wikipedia: the newest English text-only Kiwix file (about 50 GB) downloads inside the download window (default midnight to 7 am), resumable, pausing outside it. For general questions (not about the user) the brain adds the best two passages, labelled with the snapshot date; the user's own notes always win, and answers say they came from Wikipedia.
- API: /api/knowledge (status), /api/knowledge/food?q= or ?upc=, /api/knowledge/search?q=, POST /api/knowledge/food or /wiki to start now.

## 0.13.2
- Patterns: the daily record adds naps (Steady's nap buttons), lights-off time, bedroom air overnight (particles, VOCs, air quality index), outdoor air quality, time out of the house (phone location, the day before and two days before), daylight hours and too-hot/too-cold votes in the night, each a factor in the comparisons.
- Button presses (bedtime, wake, naps, lights off) are read from the press time itself; history's window-start snapshot of an old press no longer counts. The daily record is rebuilt once.

## 0.13.1
- Patterns: a fog value Steady sends again (it re-sends on every sync and restart) is not a new rating; the check-in asks instead. Zero steps or calm means the watch did not sync, not a still day. The daily record is rebuilt once.
- Bridge 0.1.3: Home Assistant may call /api/patterns (Jeeves can rate fog by voice, read the patterns and start or stop the fog experiment). Needs a Home Assistant restart to load.

## 0.13.0
- Patterns: a daily record kept in Home Mind (sleep, morning readings, the day before and two days before, bedroom overnight, weather, logged food and caffeine, calendar) next to the brain-fog rating, backfilled from the ~10 days Home Assistant still has.
- Plain comparisons find what goes with more fog: at least 5 days each side, a difference of 0.75+ points, a shuffle test against chance, and "holding" only after two weekly reports 10+ days apart. Exertion is checked a day and two days later (crashes after exertion), and its experiments are about pacing.
- Experiments: one small change for 2 weeks ("start the fog experiment"), judged against the two weeks before.
- Check-ins: if the fog rating or last night's sleep is missing at 11:00 (again at 19:00 for fog), the phone asks with tap buttons; answers go to Steady and memory.
- Weekly fog report Saturday 08:00, to the phone and summaries/patterns.
- Weather: an hourly snapshot and one memory note a day (temperature, humidity, pressure and its change).
- Pantry: "ate" logs meals and drinks with the time and whether they had caffeine, without touching the pantry.
- The automation engine passes other Home Assistant events (tapped notification buttons) to Home Mind.

## 0.12.0
- Nutrition evidence: 45 studies picked from Yitz's evidence tracker (protein and muscle, losing weight, timing, and the foods in the house) ship with the app and are filed on the shelf nutrition/evidence at start, so questions like "do chickpeas help cholesterol?" find them.
- Meal ideas get the studies that apply to what's in the house (plus protein target, protein while cutting, portions and ultra-processed food every time) and name them briefly in the reason; preliminary findings are called preliminary, and stated dislikes beat any study.
- Protein target: about 1.6 g per kg of the latest weigh-in (where muscle gains top out), in meal ideas and the morning summary.

## 0.11.12
- Pantry: snacks, chocolate, candy, soda and nuts added, so pizza snacks and milk chocolate stay in the pantry.

## 0.11.11
- Pantry: adding something already past its printed date says so, with the year, instead of a weekday that reads like a future date. Oatmeal and popcorn added to the shelf-life table.

## 0.11.10
- Pantry: boxed products named by brand (Rice-A-Roni, Hamburger Helper, Instant Lunch) keep like boxed food; macaroni and cheese, grits, hot cocoa and other mixes added.

## 0.11.9
- Pantry: a container word at the end is skipped ("ramen cups" keeps like ramen); canned and dried foods go in the pantry; boxed mac and cheese and seeds added.

## 0.11.8
- Pantry: where an item goes is decided by the food the name ends with, so chicken ramen and Milk Bikis biscuits go in the pantry, not the fridge. Ramen, noodles, biscuits, cookies and pastries added to the shelf-life table.

## 0.11.7
- Pantry, from shelf photos: tea, coffee, salt, cocoa, spices and powders, soy sauce and water enhancers keep for years, not months (ginger mango green tea keeps like tea, not mango).

## 0.11.6
- Pantry, from the first real receipt: the last word names the food (strawberry banana yogurt keeps like yogurt, not banana); canned and dried foods keep about 2 years; mangoes and other fruit, frozen dinners added to the shelf-life table; "peas and carrots" stays one item; "a pint blueberries" is 1 pint of blueberries.

## 0.11.5
- Pantry: "a bag of baby carrots" files baby carrots (1 bag), not "bag of baby carrots". Jeeves can add, use, list and ask for meals (scripts Pantry in Home Mind and Meal ideas from Home Mind).

## 0.11.4
- Pantry: remove a line entered by mistake; long use-by dates show month and year; meal steps shown numbered.

## 0.11.3
- Photos can also be sent as JSON (image_b64), so a photo shared with Claude in chat can be added to the pantry.

## 0.11.2
- Fix: the shopping-list sync and photo reading weren't getting Home Assistant's answer back.

## 0.11.1
- Bridge 0.1.2: new service home_mind_bridge.call, so scripts (and Jeeves) can use the pantry and meal ideas. Needs a Home Assistant restart to load.

## 0.11.0
- Pantry: what food is in the house (fridge, freezer, pantry) with a use-by estimated from typical shelf life when none is given. Add from a photo (receipt, fridge, shelf; read by Claude through Home Assistant's AI Task), by typing or telling Jeeves, or by ticking items off the shopping list (they move into the pantry). Mark used or tossed.
- Meal ideas (Pantry tab, mind_meals, POST /api/pantry/suggest): from what's in the house, soonest-to-expire first, fitted to today (the Steady watch decides tired days: lower-carb, steady energy) and your goals (more protein, fewer calories). Rough protein and calorie estimates; missing ingredients go to the shopping list in one tap.
- Goals and foods to avoid are editable in the Pantry tab (defaults: more protein, fewer calories, lower-carb on tired days; no mushy vegetables, very spicy food or mushrooms).
- Morning summary: "use soon" and "past their date, still have them?" lines.
- Jeeves's lookups about food get the pantry list. The app now maps Home Assistant's media folder (for photos).

## 0.10.2
- Overnight duplicates: facts about different names or numbers are never treated as the same fact (two toolboxes in the laundry room were being merged).

## 0.10.1
- Overnight learning, from its first real run: facts are written in the first person ("I keep…", not "the user…"); turns Jeeves already saved ("Saved: …") are left out; facts that say nothing on their own are skipped; duplicates are caught by comparing content words (within the night and against memory).
- Extraction bench: facts already saved through Jeeves are mixed in, and duplicates filed are counted.

## 0.10.0
- Conversation log: what's said to Jeeves (Assist pipeline runs, voice or text) and questions asked through Home Mind are copied every minute into a raw table that search never reads. Deleted 30 days after processing (60 if never processed).
- Overnight learning (options overnight_time 03:00, overnight_model): a local model reads the day's conversations and files only what you stated as true (no questions, jokes, hypotheticals, retracted values or things only the assistant said), skipping what memory already has, with the time it was said and source "overnight". Skipped and retried the next night if the model's computer is off. The morning summary lists what was learned. GET /api/overnight, POST /api/overnight/run.
- Extraction bench (suite extract, ingest=extract or raw): facts buried in chatty conversations; reports facts found, junk filed and unmatched notes.
- Calendars to leave out (option calendar_quiet; Hebcal and Jewish holidays by default) stay in memory but out of answers and the morning summary unless asked about. Morning summary lists today's events by time and title only.
- Fix: the scale's early kilogram readings in the backfilled history were labelled lb; converted.

## 0.9.1
- Morning summary at 07:30 (options morning_time, morning_notify): what was remembered, learned, journaled and weighed, automation runs and failures, calendar changes and today's events, to your phone and as a Home Assistant notification. GET /api/morning to preview.
- Unknown names: a name is only typo-repaired to one that has the thing the question names ("Orvok fern" no longer becomes Harvok, who has a locker). More unanswerable questions now get the plain "nothing in memory mentions it" line. (A score cutoff was measured and doesn't separate unanswerable questions: they often score higher than answerable ones.)
- Follow-up questions: ask with a conversation_id and "And the Bexbel one?", "Where is it?", "And its code?", "And in the garage?" are rewritten from the question before (kept 10 minutes). New suite followup: 100% with rewriting (without it: "where is it?" 18%, "and its code?" 53%).

## 0.9.0
- Tests run on every push (GitHub Actions): end to end, comfort, automation engine, privacy, and every brain suite on 20 held-out worlds with a floor each.
- Model fallback: if the chosen model fails or is slow, the fallbacks (option "fallback", default Haiku) are tried, then the best matching note. Voice questions (voice: true) are capped at "voice_seconds" (8 s), leaving time for the fallback. A model that just failed is skipped for 5 minutes.
- Secrets: notes pairing a code, password, PIN or combination with a value are marked secret (🔒). Their values, and IP/MAC addresses, are hidden from cloud models and from Jeeves's lookups unless the question asks for that one. Local models see everything. Mark or unmark by hand in the panel.
- Memory page: recently added items (filter by kind of source and time), a readable item view with other versions, edit, forget/restore, not helpful, and mark secret.

## 0.8.4
- Gathered lists come with worked-out lines for small models: which things are in the place asked about, which changed in the stretch asked about, the count (or, for one named thing, how many times it changed), the most recent and the oldest, which have no code yet.
- A question naming something no note mentions is told so plainly (and whether it was forgotten); other things' notes are no longer grouped as its versions.
- Typo repair leaves forgotten names alone instead of turning them into other names.

## 0.8.3
- Fix: a note about a whole group ("changed all the cabinet codes") was dropped from the model's context by the name filter, so models saw only the replaced value. It now stays, marked as applying to the thing asked about.

## 0.8.2
- Questions about how a reading went ("coldest this week", "last few days") get a per-day low/high/average and the lowest and highest moments, for models and for Jeeves's lookups.

## 0.8.1
- Searches that name a day (what Jeeves sends for "what do I have Monday?") get that day's calendar events first.

## 0.8.0
- Calendars: every hour Home Mind reads your Home Assistant calendars (14 days back, 60 ahead) into calendar/<name> notes, written with full weekday and date. Changed events are rewritten, cancelled ones archived, duplicates across calendars kept once. Questions naming a day (today, tomorrow, Tuesday, Nov 20, this week, upcoming) get that day's events in order. GET /api/calendar, POST /api/calendar/sync.
- History: once per thing, Home Mind files what Home Assistant still has from before it was watching: the last 10 days of changes (same rules as live) and, for sensors with long-term statistics, one note per day (average, low, high) for up to a year (home/daily).

## 0.7.1
- The Mind Journal lives in Home Mind: entries on the journal shelf, a nightly 23:30 summary by Haiku (same instructions as before) saved on journal/summaries. GET /api/journal, POST /api/journal/summarize.
- Automations can be retired (stop running, Home Assistant copy left off and unlabelled) when their job moves into Home Mind.

## 0.7.0
- Home Mind can run your Home Assistant automations itself. They stay written in Home Assistant (edit them there as before); Home Mind reads their configs, follows Home Assistant's events over the websocket, checks triggers and conditions, and calls the services. Templates are rendered by Home Assistant's own engine.
- Taking one over turns the Home Assistant copy off and labels it "Run by Home Mind". Home Mind never runs one whose Home Assistant copy is on.
- sensor.home_mind_heartbeat updates every minute, for the "Home Mind watchdog" automation in Home Assistant, which hands everything back to Home Assistant if Home Mind stops.
- Every run is filed in memory (home/automations) with what it did; each automation's description is kept as a note.
- GET /api/automations, POST /api/automations/takeover|release|run|reload, MCP tool mind_automations.

## 0.6.0
- The house: every 5 minutes the brain reads Home Assistant (lights, Dyson fan, humidifier, heater, switches, scripts, scenes, room and air readings, Steady watch numbers, phone, weather), skipping noise like light segments and connection sensors. Changes are filed as dated notes (home/devices, home/readings), one series per thing.
- Questions that name something in the house get its live state (HOME NOW) alongside the notes.
- Controls: mind_control / POST /api/home/act (on, off, toggle, brightness, color, fan speed, humidity, run) and mind_do / POST /api/do (a request in words, planned by a model). Only things on the control list (option home_controls), only while input_boolean.mind_control_enabled is on, with limits (brightness 1-100, fan up to home_fan_max, humidity within mind_humidity_min/max, 20 actions a minute). The heater stays with the comfort driver. Every action is filed in memory (home/actions).
- GET /api/home lists what the brain watches and what it may control.

## 0.5.4
- Fix: weigh-in backfill asked Home Assistant for one day of history instead of ten.

## 0.5.3
- POST /api/body/backfill files weigh-ins from Home Assistant history on demand and reports what it found.

## 0.5.2
- Fix: the start-up weigh-in backfill sent a time Home Assistant couldn't read, so only the newest weigh-in was filed.
- The version shown in the log and status is right again.

## 0.5.1
- Weigh-ins from the scale go into memory: each new weigh-in becomes a dated note on the body/weight shelf (weight, body fat, BMI, muscle mass, body water and more), checked every minute. At start-up the last 10 days of Home Assistant history are filed too. Old kg readings are converted to lb.
- Readings in a series are versions of one thing: the newest comes first, older ones are shown with dates, so "what's my weight?" and "what did I weigh on Nov 11?" both work.
- /api/remember accepts "at" (when it happened).

## 0.5.0
- Questions that need every match (how many, which, everything about): a GATHERED list with one line per thing, its newest note, first/last dates and change count, sorted by newest change.
- Time words: this week, last week, this morning, today, since <weekday>, N weeks ago, on <month> <day>; the oldest version is labelled as the first.
- Group notes ("changed all the cabinet codes", "the shed was cleared out") count as the newest note for each member.
- Guesses ("probably", "I think") never replace stated facts and are marked GUESS.
- Notes containing instructions are marked, never treated as a fact's version, and the model is told not to follow them.
- Corrections ("Actually that was a typo, it's 4471") link to the note before them.
- New tool mind_forget_about: forget every note about a name.
- New test suite hard2 (30 types). Typo repair breaks ties by which name owns the thing asked about.

## 0.4.4 — 2026-11-14
- The "TRUE ON <day>" heading says how the question's words were read (= "last Tuesday" in the question): qwen 4b
  read "last Tuesday" as the Tuesday before and ignored the heading.

## 0.4.3 — 2026-11-14
- Days and months ("Tuesday", "Oct") are no longer taken for names, so the name filter works on questions about a
  day (it was letting other lockers through).
- For a question about a day, the version true then is shown first under "TRUE ON <day>" (qwen 4b took the newest
  value when the right one was only marked in the replaced list).
- hard test with 0.4.2, fresh world: brain alone 100%, Haiku + brain 100% (whole log 48%), qwen 4b + brain 96%
  (whole log 30%).

## 0.4.2 — 2026-11-14
- Versions of a fact are grouped by the name plus the word right after it ("Bexbel locker", "Nimsk fern"), so
  differently worded updates stay together and the same name on another thing stays apart. Brain only, held-out:
  recall 99.7% -> 100%, 20 changing facts 97% -> 100%.
- Models see version counts ("replaced by #N; 2 changes ago"), and for questions about a day ("yesterday",
  "last Tuesday", "3 days ago") the version current then is marked.
- An older note with two details ("in the garage and its code is 4417") is shown as partly updated, not replaced,
  when a newer note changes only one of them.
- Typo repair no longer changes ordinary words whose start is known ("changes" was becoming "changed").
- Pronoun linking: a sentence starting with "It" links only if it carries an update ("It rained" no longer links).
- Speed at 50,000 notes: questions 13-41 ms; a typo question after a new note 639 ms -> 19 ms (the word list is
  updated as notes arrive and built at start-up).
- New test suite "hard": yesterday, a past day, when it changed, 15 versions, partial updates, found by a detail,
  a long gap among ~300 notes. Brain only, held-out: 77% -> 99%. tests/scale.py measures speed and accuracy at N notes.

## 0.4.1 — 2026-11-14
- Models see disagreements spelled out: a DISAGREEMENT line and "(disagrees with #N)" on each note, when different
  people said different things about one thing (qwen 4b gave only one value with both notes in front of it).
- Models are told how memory spells a name the brain matched: "(in memory this is spelled: ...)" (qwen 4b refused
  "Cathy" when the note said "Kathy").
- tricky2 with 0.4.0, fresh world: brain alone 100%, Haiku + brain 100%, qwen 4b + brain 90%.

## 0.4.0 — 2026-11-14
- Sound-alike names: a name in a question that isn't stored is matched to a stored name one or two letters away,
  or else one that sounds the same (Double Metaphone): "Shawn" -> "Sean", "Covoc" -> "Kovok", "Jon" -> "John".
  Names are only repaired to stored names ("Jon" no longer becomes "Join").
- Numbers: thousands separators in questions are ignored ("4,417" finds "4417").
- Two facts combined: for "whoever runs X" / "the person who..." questions, the name in the best first result is
  searched too, and that result is placed second and kept for the model.
- Conflicting people: notes attributed to different people ("Marisol says...", "Tobiah told me...") are never
  treated as versions of each other; the model is told to give both and who said each.
- Models get TODAY's date, and note dates show the weekday, so "until Friday" can be judged.
- New test suite "tricky2": sound-alikes, sound-alike pairs, temporary facts, most recent, conflicting people,
  number formats, two facts combined. Brain only, held-out: 78% -> 100%; "tricky" still 100%; other suites unchanged.

## 0.3.6 — 2026-11-14
- Answer instructions: if the newest note says a thing was removed or is gone, say so instead of an old value.
- Typo repair also handles short capitalized names ("Lsk" -> "Losk").
- Tricky test: qwen 4b + brain 82% -> 97.7% on two worlds with 0.3.5; brain alone 100% on held-out worlds.

## 0.3.5 — 2026-11-14
- Typos in questions: a word found nowhere in memory is matched to the stored word one letter away (two for long
  words), keeping capitals so names stay names.
- Pronoun updates: a note that says "its"/"their", or starts a sentence with "It"/"There", and names nothing is
  linked to the note just before it (within 2 hours): "Changed its code to 8812 [re: Went to check on the Kosk
  locker today]". "Finish it with lemon" is not linked.
- Tricky test, brain only, held-out: 83% -> 99.9% (typos 19% -> 99%, pronoun updates 0% -> 100%); other suites
  unchanged.
- Tricky test: a mention and its pronoun update are now said together (they were scattered among other notes).

## 0.3.4 — 2026-11-14
- New test suite "tricky": look-alike names, shared names, no names, pronoun updates ("Changed its code to..."),
  change back, removed things, history ("what was it before?"), never-mentioned things, negation, typos in the
  question, and chatter. Results broken down per type (summary.by_type).

## 0.3.3 — 2026-11-14
- What models see: when the question names something and some found facts contain every name, other facts are
  left out (notes and ideas are kept). Found with qwen 4b, which answered with the "Putan" toolbox's room when
  asked about the "Pubel" toolbox although the brain had the right note first.
- Test fix: the locate suite only asks "the idea X gave me" when the note names X (it used to ask regardless, which
  made some questions unanswerable). Locate numbers before 0.3.3 aren't comparable.
- With 0.3.2 on 60 changing facts: qwen 9b 100% on two worlds (was 93%); qwen 4b 100% and 98.3% (was 92%).

## 0.3.2 — 2026-11-14
- Recall: a note containing every name in the question (capitalized words not starting it) ranks 1.5x higher.
- Versions of a fact are anchored on a name in the question when there is one (a rare word inside a value, like
  "laundry room", no longer becomes the anchor), and rare-word counts use whole words only ("log" no longer
  matches "Logor").
- Models see current notes first and older versions in a separate REPLACED section. Found with qwen 4b/9b: in
  most of their misses the brain had the newest note first and the model picked an older one anyway.
- Brain-only, held-out seeds: recall 95% -> 99.7%; changing facts 77% -> 97% (20), 94% -> 99.1% (60),
  98.5% -> 99.3% (150); finding notes 89.5% -> 87.8%.

## 0.3.1 — 2026-11-14
- Comfort: the first press of a never-pressed vote button (state "unknown") now counts as a vote.

## 0.3.0 — 2026-11-14
- Bedroom comfort brain (comfort.py). Votes (cold / hot / ok) from input_buttons pressed by Jeeves, the watch or
  a dashboard are stored with a snapshot: room temperature and humidity, target, heater/fan state, situation
  (night / morning / day), Steady watch numbers (HRV, resting HR, sleep, readiness, steps) and scale numbers.
- Learns a preferred temperature per situation (exact convex fit of the votes, weak pull to the old fixed values).
- Tests each body/room signal by fitting it together with the preferences and checking held-out votes (5-fold);
  used only when confirmed. Simulated person, 20 held-out seeds: uncomfortable moments 42% -> 17% vs fixed settings;
  real sleep effect found 9 of 11 times; 1 false signal in 200 tests.
- Control only through HA variables (input_number.mind_target_temp, mind_fan_speed, mind_humidity_target,
  sleep_temperature, wake_temperature), clamped to limit variables; input_boolean.mind_comfort_enabled is the
  switch and breaking point (also turned off automatically if the room is >3°F outside the limits for 30 min).
- API /api/comfort, /api/comfort/vote; MCP tool mind_comfort; sensor.home_mind_comfort.

## 0.2.2 — 2026-11-14
- Recall: versions of one fact are found by the query's most distinctive word (usually a name) plus at least 60%
  overlap with the best match's other matched words, instead of an exact match on rare words. Brain-only, held-out
  seeds: 60 changing facts 82% -> 94%, 150 changing facts 98.5%; 20 facts and recall unchanged.
- Test scoring: an answer counts as stale only when it gives an old value instead of the new one (mentioning the
  old value as replaced is right).

## 0.2.1 — 2026-11-14
- Newest-first grouping applies only to facts (kind "fact"); notes and ideas add up and are never marked as older.
  Found with Haiku: on 120 notes it was told separate ideas were "replaced" and answered 77% vs the brain's 87%.
- Older-fact marker now reads "(maybe an older version of #N)"; answer instructions say only different values for
  the same thing replace each other.
- When a model files a note it also chooses its kind (fact or note).
- Answer instructions: notes may use other words than the question for the same thing.
- Locate scoring accepts an answer that gives the note's id or all of its title words. "Shelf found" is not
  reported when the model filed the notes (its shelf names are its own).

## 0.2.0 — 2026-11-14
- Recall: results that match a query on the same words (with at least one rare word, ignoring words in over 25% of
  notes) are treated as notes about the same thing; the newest goes first and older ones are marked with the newer
  id. Brain-only accuracy on changing facts without keys, held-out seeds: 44% -> 76% (20 subjects), 47% -> 82%
  (60 subjects); recall, locate and tasks unchanged or slightly up.
- Model help with search (expand): in ask and in model+brain tests the model can suggest other words for the same
  things; both result lists are fused by rank.
- Models see "(older note: #N is newer on the same thing)" next to older notes.
- Tasks test: any open task tied on due day and priority counts as a right answer.
- tests/bench.py: brain-only benchmark over tuning or held-out seeds.

## 0.1.1 — 2026-11-14
- Bridge: Home Assistant webhooks accept GET/HEAD/POST/PUT only; dropped DELETE so the bridge sets up.

## 0.1.0 — 2026-11-14
- First version: memory store (versions, shelves, full-text search, fading), model connections (HA AI Task,
  HA conversation, Ollama, OpenAI-compatible, Anthropic), MCP endpoint via the Home Mind Bridge integration,
  knowledge packs with sha256-checked updates, five test suites with four arms, HA sensors for results.
