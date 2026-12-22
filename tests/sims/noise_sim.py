"""noise_sim: does memory search still find the person's own facts when ~90% of the store is house telemetry?

Builds seeded worlds: ~150 facts a person stated (varied wording; some change over time) and ~10,000 house, calendar and
automation notes written by the REAL code paths, on a simulated clock (42 days, 5-minute ticks, add-on restarts):
  home/readings, home/devices   Home.log_changes()  (a new Home() at every restart, as the add-on does)
  home/daily                    Home.backfill()     (fake recorder statistics)
  home/automations              Engine._record(), Engine._file_description()
  calendar/*                    Calendars.sync()    (fake calendar API)
  summaries/*                   Morning.build() and Evening.build()
  nutrition/evidence            nutrition.file_into()
  home/patterns                 house.learn() + file_habits(), weekly
Hand-copied text formats (their own code needs too much of the app): home/weather, comfort/actions, home/actions,
body/fog, body/weight, procedures.

The same facts at the same times are also stored alone ("clean"): clean minus noisy is what the noise costs.

  python noise_sim.py --seeds 1,2,3 --words A            dev
  python noise_sim.py --seeds 101,102,103 --words B      other seeds and other question wordings
  python noise_sim.py --seeds 201,202,203 --words C      ... and the questions reworded mechanically (reword())
"""
import argparse
import asyncio
import collections
import json
import os
import random
import shutil
import statistics
import sys
import time as _time
import types
from datetime import datetime as _DT, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(__import__("tempfile").gettempdir(), "home-mind-noise-sim")
os.makedirs(CACHE, exist_ok=True)
END = _DT(2026, 12, 21, 21, 7)
DAYS = 42
TELEMETRY = ("home/", "comfort/")

# ---- the person's facts --------------------------------------------------------------------------------------------
NAMES = ("Tamar Oren Priya Marcus Leah Dov Colette Yusuf Ingrid Mateo Shira Callum Bettina Hiro Naomi Desmond Rosalind "
         "Avi Greta Tobias Miriam Quentin Zelda Ezra Fiona Lars Odette Rafael Simone Wendell").split()
OBJECTS = [  # many share words with house telemetry, as real belongings do
    "delta classic battery", "spare phone charger", "humidifier filter", "bedroom heater remote", "watch charger",
    "label printer", "desk lamp bulbs", "soldering iron", "passport", "winter gloves", "fan remote", "bike pump",
    "camping stove", "air mattress", "label maker", "power drill", "spare car key", "extension cord", "tape measure",
    "sewing kit", "light meter", "speaker cable", "ipad stylus", "laptop dock", "weather radio", "space blanket",
    "thermometer", "graphing calculator", "hdmi adapter", "sleeping bag", "tv mount", "outlet tester", "calipers",
    "birth certificate", "hard drive with the photos", "smoke detector batteries", "rice cooker", "yoga mat",
    "blue notebook", "allen keys", "door hinge", "power bank", "air pump", "scale batteries", "old iphone",
    "switch dock", "heating pad", "pressure cooker", "ski jacket", "telescope"]
PLACES = ["in the hall closet", "under the bed", "in the trunk of the car", "on the top shelf in the garage",
          "in the red toolbox", "in the bottom desk drawer", "behind the couch", "in the laundry room cabinet",
          "at my parents' house", "in the grey bin in the basement", "in the bedroom nightstand", "in my work locker",
          "on the shelf above the washer", "in the blue backpack", "in the kitchen junk drawer", "in the attic",
          "next to the printer", "in the office cabinet", "in the storage unit", "by the back door"]
CODED = ["garage keypad", "gym locker", "bike lock", "storage unit gate", "office alarm", "luggage lock",
         "side door", "tool safe", "mailbox room", "lab door"]
JOBS = ["a nurse at Mercy", "a welder", "a patent lawyer", "a pastry chef", "a bus driver", "a structural engineer",
        "a violin teacher", "a paramedic", "a librarian", "an electrician", "a beekeeper", "an air traffic controller"]
CITIES = ["Duluth", "Tucson", "Halifax", "Boise", "Lisbon", "Savannah", "Trenton", "Omaha", "Leeds", "Tacoma"]
FOODS = ["peanuts", "shellfish", "kiwi", "sesame", "strawberries", "eggs", "soy", "penicillin", "cashews", "latex"]
MONTHS = "January February March April May June July August September October November December".split()
COURSES = ["ENME 444", "ENME 471", "ENGL 393", "STAT 355", "PHYS 224", "ENME 412"]


def facts(rng, words):
    """[(statement, question, type, later)] ; later = (statement, None) for a change: the later note is the gold one.
    words: "A" or "B", which of the two sets of question wordings is asked."""
    out = []
    names = rng.sample(NAMES, len(NAMES))
    pick = lambda xs, n: rng.sample(xs, n)
    alt = random.Random(rng.random())       # wording C: either of the two, then reworded by reword()

    def add(kind, says, asks, later=None):
        a = asks[{"A": 0, "B": 1}[words] if words in "AB" else alt.randrange(2)]
        out.append({"say": rng.choice(says), "q": rng.choice(a if isinstance(a, list) else [a]), "type": kind,
                    "later": rng.choice(later) if later else None})

    objs = pick(OBJECTS, 44)
    for i, o in enumerate(objs):
        p, p2 = pick(PLACES, 2)
        be = "are" if o.endswith("s") and o not in ("calipers",) else "is"
        later = [f"Moved the {o}, now {'they are' if be == 'are' else 'it is'} {p2}.", f"The {o} {be} {p2} now.",
                 f"I put the {o} {p2} today."] if i < 12 else None
        add("moved" if later else "where",
            [f"The {o} {be} {p}.", f"I put the {o} {p}.", f"My {o} {be} {p}, so I don't forget.",
             f"fyi I'm keeping the {o} {p}", f"Stashed the {o} {p}."],
            ([f"where is my {o}", f"where did I put the {o}?"],
             [f"I can't find the {o}, any idea where it went?", f"what did I do with my {o}", f"wheres the {o}"]), later)
    for i, c in enumerate(pick(CODED, 9)):
        a, b = rng.randint(1000, 9999), rng.randint(1000, 9999)
        add("code", [f"The {c} code is {a}.", f"{c} combination: {a}", f"New code for the {c}: {a}."],
            (f"what's the code for the {c}?", [f"{c} code", f"how do I open the {c}"]),
            [f"Changed the {c} code to {b}.", f"The {c} code is {b} now."] if i < 3 else None)
    it = iter(names)
    for j in pick(JOBS, 7):
        n = next(it)
        add("person", [f"{n} is {j}.", f"{n} works as {j}.", f"My friend {n} is {j}"],
            (f"what does {n} do for work?", [f"what is {n}'s job", f"remind me what {n} does"]))
    for f in pick(FOODS, 6):
        n = next(it)
        add("person", [f"{n} is allergic to {f}.", f"Careful, {n} can't have {f}, allergy."],
            (f"what is {n} allergic to?", [f"does {n} have any allergies", f"anything {n} can't have?"]))
    for _ in range(6):
        n, d = next(it), f"{rng.choice(MONTHS)} {rng.randint(1, 28)}"
        add("person", [f"{n}'s birthday is {d}.", f"{n} was born on {d}."],
            (f"when is {n}'s birthday?", f"what day was {n} born"))
    for c in pick(CITIES, 5):
        n = next(it)
        add("person", [f"{n} lives in {c}.", f"{n} moved to {c} last year."],
            (f"where does {n} live?", f"which city is {n} in"))
    room, t = rng.choice(["bedroom", "office"]), rng.randint(63, 71)
    wt = rng.randint(6, 9)
    prefs = [
        ([f"I sleep best with the {room} at {t} degrees.", f"I like the {room} around {t} when I sleep."],
         ("what temperature do I like to sleep at?", f"how warm do I like the {room} for sleeping")),
        (["I can't stand cilantro.", "I really hate cilantro."], ("do I like cilantro?", "how do I feel about cilantro")),
        (["I like the lights warm and dim after dinner.", "I prefer warm dim lights once dinner is over."],
         ("how do I like the lights after dinner?", "what lighting do I prefer in the evening after dinner")),
        (["I take my coffee black with one sugar.", "My coffee order is black, one sugar."],
         ("how do I take my coffee?", "what's my coffee order")),
        (["My favorite band is Khruangbin.", "Khruangbin is my favorite band."],
         ("what's my favorite band?", "which band do I like most")),
        (["White noise helps me sleep better than music.", "I sleep better with white noise than music."],
         ("what helps me sleep better, music or white noise?", "what noise do I sleep best with")),
        (["I hate it when the speaker reads notifications at night.", "No speaker announcements at night, I hate them."],
         ("how do I feel about speaker announcements at night?", "should the speaker read things out at night")),
        (["I want the humidifier kept quiet, only on the low setting.", "I prefer the humidifier on its low setting, it's quieter."],
         ("which humidifier setting do I prefer?", "what setting do I like for the humidifier")),
        (["I'd rather have texts than phone calls.", "I prefer texting over phone calls."],
         ("do I prefer phone calls or texts?", "how do I like people to contact me, calls or texts")),
        (["My favorite pizza topping is mushrooms.", "Mushrooms are my favorite on pizza."],
         ("what's my favorite pizza topping?", "what do I like on pizza")),
        (["I like to wake up slowly, no bright lights right away.", "Bright lights right when I wake up make me miserable."],
         ("do I like bright lights when I wake up?", "how do I feel about bright lights on waking")),
        (["I prefer the window seat on planes.", "On planes I always want the window seat."],
         ("which seat do I like on planes?", "window or aisle seat for me"))]
    for says, asks in prefs:
        add("preference", says, asks)
    d1, d2, d3, d4, d5 = (rng.randint(2, 28) for _ in range(5))
    n1, n2, n3 = pick(names, 3)
    plans = [
        ([f"Driving to Pittsburgh on January {d1} to see {n1}.", f"I'm going to Pittsburgh January {d1}, staying with {n1}."],
         ("when am I going to Pittsburgh?", "what's the date of my Pittsburgh trip")),
        (["I want to replace the bedroom fan with a quieter one in spring.", "Plan: swap the bedroom fan for a quieter one this spring."],
         ("what am I planning to do about the bedroom fan?", "when did I want to swap the bedroom fan")),
        ([f"Car inspection is booked for January {d2}.", f"The car goes in for inspection January {d2}."],
         ("when is my car inspection?", "what day does the car get inspected")),
        (["I'm going to put a second humidity sensor in the closet.", "Idea: add a humidity sensor in the closet."],
         ("where did I want to add a humidity sensor?", "what was my idea about the closet sensor")),
        ([f"Dinner with {n2} at the Ethiopian place on January {d3}.", f"{n2} and I are doing Ethiopian food January {d3}."],
         (f"when is dinner with {n2}?", f"where am I eating with {n2}")),
        (["I want to paint the office dark green over break.", "Painting the office dark green during winter break."],
         ("what color am I painting the office?", "what's my plan for the office walls color, painting")),
        ([f"The apartment lease ends June {d4}.", f"Lease is up June {d4}."],
         ("when does my lease end?", "when is the lease up")),
        (["Buying a used telescope mount from the guy in Towson.", "I'm buying a used mount from someone in Towson."],
         ("who am I buying the used mount from?", "what am I buying in Towson")),
        ([f"Therapy moves to Thursdays at 4 starting January {d5}.", f"Starting January {d5} therapy is Thursdays at 4."],
         ("what day is therapy?", "what time is my therapy in January")),
        (["Next summer I want to hike the Laurel Highlands trail.", "Goal for summer: hike the Laurel Highlands trail."],
         ("which trail do I want to hike?", "what's my hiking goal for summer"))]
    for says, asks in plans:
        add("plan", says, asks)
    bp = f"{rng.randint(108, 128)} over {rng.randint(68, 84)}"
    mg = rng.choice([150, 200, 250, 300])
    health = [
        ([f"Doctor said to keep caffeine under {mg} mg a day.", f"My doctor wants my caffeine below {mg} mg daily."],
         ("how much caffeine did the doctor say I can have?", "what's my caffeine limit")),
        ([f"My blood pressure at the checkup was {bp}.", f"Checkup: blood pressure {bp}."],
         ("what was my blood pressure at the checkup?", "last blood pressure reading from the doctor")),
        (["The sleep study showed mild apnea.", "Sleep study came back: mild apnea."],
         ("what did my sleep study show?", "what were the results of the sleep study")),
        (["Dr. Halloran is my dentist, on Falls Road.", "My dentist is Dr. Halloran on Falls Road."],
         ("who is my dentist?", "where's my dentist's office")),
        (["My left knee hurts after more than two miles of running.", "Running over two miles makes my left knee hurt."],
         ("which knee hurts when I run?", "how far can I run before my knee hurts")),
        (["Ibuprofen upsets my stomach, use Tylenol.", "I take Tylenol because ibuprofen upsets my stomach."],
         ("why don't I take ibuprofen?", "which painkiller should I use for me, ibuprofen or tylenol")),
        (["My glasses prescription is minus 2.25 in both eyes.", "Glasses prescription: -2.25 both eyes."],
         ("what's my glasses prescription?", "how strong are my glasses")),
        (["I get headaches when the air is dry.", "Dry air gives me headaches."],
         ("what gives me headaches?", "does dry air bother me")),
        (["My resting heart rate goes up when I'm stressed about exams.", "Exams stress makes my resting heart rate go up."],
         ("what makes my resting heart rate go up?", "why does my resting heart rate climb")),
        (["Vitamin D level was low, I take 2000 IU every morning.", "I take 2000 IU of vitamin D in the morning since my level was low."],
         ("how much vitamin D do I take?", "what's my vitamin D dose"))]
    for says, asks in health:
        add("health", says, asks)
    cs = pick(COURSES, 5)
    profs = pick(names, 5)
    rooms = [f"{rng.choice(['ITE', 'ENG', 'SOND', 'PUP'])} {rng.randint(100, 399)}" for _ in cs]
    for c, p, r in zip(cs, profs, rooms):
        add("school", [f"{c} is taught by Professor {p}.", f"My {c} professor is {p}."],
            (f"who teaches {c}?", f"who's my {c} professor"))
        add("school", [f"Office hours for {c} are in {r}.", f"{c} office hours: {r}."],
            (f"where are the {c} office hours?", f"which room are {c} office hours in"))
    fl = rng.randint(2, 9)
    more = [
        ("work", ["My manager wants the conveyor drawings by Friday the 9th.", "The conveyor drawings are due to my manager Friday the 9th."],
         ("when are the conveyor drawings due?", "what does my manager want by the 9th")),
        ("work", ["At work the plotter only prints from the old laptop.", "The work plotter only works with the old laptop."],
         ("which laptop does the plotter work with?", "how do I print to the plotter at work")),
        ("work", [f"My desk at work moved to the {fl}th floor by the window.", f"New desk at work: {fl}th floor, by the window."],
         ("where is my desk at work?", "which floor is my work desk on")),
        ("work", ["Expense reports go to Bernadette in accounting.", "Send expense reports to Bernadette, accounting."],
         ("who do I send expense reports to?", "where do expense reports go")),
        ("work", ["I'm using a 3 percent draft angle on the elevator buckets.", "Elevator bucket draft angle: 3 percent."],
         ("what draft angle did I pick for the elevator buckets?", "bucket draft angle")),
        ("school", ["The capstone team meets Mondays at 6 in the library.", "Capstone group meeting is Mondays 6pm, library."],
         ("when does my capstone team meet?", "where's the capstone meeting")),
        ("school", ["My thesis topic is vibration damping in printed parts.", "I picked vibration damping in printed parts for my thesis."],
         ("what's my thesis topic?", "what did I pick for the thesis")),
        ("detail", ["The Dyson fan takes the HP04 style filter.", "Filter for the Dyson fan: HP04 style."],
         ("which filter does the Dyson fan take?", "what filter do I buy for the Dyson")),
        ("detail", ["Only use distilled water in the humidifier.", "The humidifier needs distilled water, tap leaves dust."],
         ("what water goes in the humidifier?", "can I use tap water in the humidifier")),
        ("detail", ["The space heater trips the breaker if the microwave is on.", "Heater plus microwave trips the breaker."],
         ("what trips the breaker?", "why shouldn't I run the heater with the microwave")),
        ("detail", ["The bedroom window sticks, lift it from the left.", "To open the bedroom window lift the left side, it sticks."],
         ("how do I open the bedroom window?", "what's the trick with the bedroom window")),
        ("detail", ["My phone case is a size 15 Pro, not Max.", "Phone cases: buy 15 Pro size, not the Max."],
         ("what size phone case do I need?", "which phone case fits my phone")),
        ("detail", ["The scale reads two pounds heavy on carpet.", "Bathroom scale is two pounds high when it's on carpet."],
         ("how far off is the scale on carpet?", "why is my scale wrong on carpet")),
        ("detail", ["The wake-up light was a gift from my sister.", "My sister gave me the wake-up light."],
         ("who gave me the wake-up light?", "where did the wake-up light come from")),
        ("detail", ["The desk lamp needs an E12 bulb.", "Desk lamp bulb size: E12."],
         ("what bulb does the desk lamp need?", "desk lamp bulb size")),
        ("detail", ["The Roku remote uses two AAA batteries.", "Roku remote batteries: two AAA."],
         ("what batteries does the Roku remote use?", "Roku remote battery type")),
        ("detail", ["The car takes 0W-20 oil.", "Oil for the car is 0W-20."],
         ("what oil does my car take?", "which oil do I buy for the car")),
        ("detail", ["The iPad is on loan from the library until March.", "I borrowed the iPad from the library until March."],
         ("who does the iPad belong to?", "when do I give the iPad back")),
    ]
    for kind, says, asks in more:
        add(kind, says, asks)
    ch = [
        ("gym", "The gym opens at 6 on weekdays.", "The gym now opens at 5:30 on weekdays.", "what time does the gym open?", "gym opening time on weekdays"),
        ("wifi", "The wifi password is maple-otter-22.", "Changed the wifi password to cedar-finch-71.", "what's the wifi password?", "password for the wifi"),
        ("shift", "My shift starts at 8:30.", "My shift starts at 7:45 now.", "when does my shift start?", "what time do I start my shift"),
        ("rent", "Rent is 1340 a month.", "Rent went up to 1415 a month.", "how much is my rent?", "what do I pay in rent"),
        ("bus", "I take the 77 bus to campus.", "I take the 31 bus to campus now.", "which bus do I take to campus?", "what's my bus to campus"),
        ("trash", "Trash day is Tuesday.", "Trash day moved to Thursday.", "when is trash day?", "what day does the trash go out"),
        ("phoneplan", "My phone plan is with Mint.", "I switched my phone plan to Visible.", "who is my phone plan with?", "what phone plan am I on"),
        ("therm", "I keep the thermostat at 68 when I'm away.", "I keep the thermostat at 62 when I'm away now.", "what do I set the thermostat to when I'm away?", "away temperature for the thermostat"),
    ]
    for _, a, b, qa, qb in ch:
        add("changed", [a], (qa, qb), [b])
    rng.shuffle(out)
    return out, [o for o in OBJECTS if o not in objs]


# ---- the house -----------------------------------------------------------------------------------------------------
class Clock:
    t = 0.0


def fake_modules(mods):
    class FDT(_DT):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(Clock.t, tz)

        @classmethod
        def utcnow(cls):
            return cls.fromtimestamp(Clock.t, __import__("datetime").timezone.utc).replace(tzinfo=None)
    ft = types.SimpleNamespace(**{k: getattr(_time, k) for k in dir(_time) if not k.startswith("__")})
    ft.time = lambda: Clock.t
    for m in mods:
        if hasattr(m, "datetime"):
            m.datetime = FDT
        if hasattr(m, "time"):
            m.time = ft


R = lambda eid, name, unit, base, swing, noise, dc=None: dict(eid=eid, name=name, unit=unit, base=base, swing=swing,
                                                              noise=noise, dc=dc)
READINGS = [
    R("sensor.bedroom_humidity", "Bedroom Humidity", "%", 42, 5, 2.4, "humidity"),
    R("sensor.bedroom_temperature", "Bedroom Temperature", "°F", 68, 2.5, .5, "temperature"),
    R("sensor.living_temperature", "Living Room Temperature", "°F", 69, 2, .5, "temperature"),
    R("sensor.living_humidity", "Living Room Humidity", "%", 40, 5, 2, "humidity"),
    R("sensor.dyson_c2a_us_mdb9996a_temperature", "Dyson C2A-US-MDB9996A Temperature", "°F", 70, 2, .5, "temperature"),
    R("sensor.dyson_c2a_us_mdb9996a_humidity", "Dyson C2A-US-MDB9996A Humidity", "%", 41, 4, 2, "humidity"),
    R("sensor.dyson_c2a_us_mdb9996a_air_quality_index", "Dyson C2A-US-MDB9996A Air quality index", "AQI", 22, 9, 5),
    R("sensor.dyson_c2a_us_mdb9996a_voc", "Dyson C2A-US-MDB9996A Volatile organic compounds", "", 2, 1, 1),
    R("sensor.dyson_c2a_us_mdb9996a_hepa_filter_life", "Dyson C2A-US-MDB9996A HEPA filter life", "%", 71, 0, .02),
    R("sensor.sams_iphone_battery_level", "Sam's iPhone Battery Level", "%", 60, 30, 7, "battery"),
    R("sensor.sams_ipad_battery_level", "Sam's iPad Battery Level", "%", 55, 20, 4, "battery"),
    R("sensor.sams_watch_battery_level", "Sam's Watch Battery Level", "%", 62, 25, 4, "battery"),
    R("sensor.laptop_battery", "Laptop Battery", "%", 70, 20, 7, "battery"),
    R("sensor.delta_2_battery_level", "Power Station Battery Level", "%", 88, 6, 4, "battery"),
    R("sensor.sams_iphone_steps", "Sam's iPhone Steps", "steps", 3000, 2500, 300),
    R("sensor.watch_heart_rate", "Watch Heart Rate", "bpm", 72, 9, 6),
    R("sensor.watch_resting_heart_rate", "Watch Resting Heart Rate", "bpm", 61, 0, .7),
    R("sensor.watch_hrv", "Watch Heart Rate Variability", "ms", 44, 8, 6),
    R("sensor.watch_sleep", "Watch Sleep Duration", "h", 6.6, 0, .02),
    R("sensor.sam_weight", "Sam (Wyze scale) Weight", "lb", 171, 0, .02),
    R("sensor.sam_body_fat", "Sam (Wyze scale) Body Fat", "%", 19, 0, .02),
    R("sensor.outdoor_aqi", "Outdoor Air Quality Index", "AQI", 38, 8, 3),
    R("sensor.power_strip_energy", "Desk Power Strip Current Consumption", "W", 85, 60, 20),
    R("sensor.space_heater_power", "Space Heater Power", "W", 300, 400, 120),
    R("sensor.office_illuminance", "Office Light Level", "lx", 140, 140, 30),
]
CATS = [("sensor.sams_iphone_battery_state", "Sam's iPhone Battery State", ["Charging", "Not Charging", "Full"], .012),
        ("sensor.sams_iphone_activity", "Sam's iPhone Activity", ["Stationary", "Walking", "Automotive"], .02),
        ("sensor.outdoor_air_quality_category", "Outdoor Air Quality Category", ["good", "moderate"], .004),
        ("person.sam", "Sam", ["home", "not_home"], .008)]
D = lambda eid, name, p, on="on", off="off", **attrs: dict(eid=eid, name=name, p=p, on=on, off=off, attrs=attrs)
DEVICES = [
    D("light.bedroom_lights", "Bedroom Lights", 5, brightness=180), D("light.desk_lamp", "Desk Lamp", 4, brightness=255),
    D("light.rgbic_tv_light_bars", "RGBIC TV Light Bars", 4, brightness=120),
    D("light.rgbic_neon_rope_lights", "RGBIC Neon Rope Lights", 3, brightness=90),
    D("light.kitchen_light", "Kitchen Light", 6), D("light.wake_up_light", "Wake-up Light", 2, brightness=60),
    D("fan.dyson_c2a_us_mdb9996a", "Dyson C2A-US-MDB9996A", 3, percentage=40),
    D("humidifier.humidifier_bedroom", "Humidifier Bedroom", 4, humidity=45),
    D("climate.space_heater", "Space Heater", 5, on="heat", temperature=68, current_temperature=67),
    D("switch.tp_link_power_strip_a849_speaker", "Power Strip Speaker", 2),
    D("switch.tp_link_power_strip_a849_printer", "Power Strip Printer", 1), D("switch.tv_outlet", "TV Outlet", 2),
    D("media_player.bedroom_speaker", "Bedroom Speaker", 4, on="playing", off="idle"),
    D("media_player.living_room_tv", "Living Room TV", 3, on="playing", off="off"),
    D("cover.garage_door", "Garage Door", 2, on="open", off="closed"),
    D("lock.front_door", "Front Door Lock", 3, on="unlocked", off="locked"),
    D("input_boolean.sleep_mode", "Sleep Mode", 2), D("input_boolean.away_mode", "Away Mode", 1),
    D("input_boolean.wake_alarm", "Wake Alarm", 1), D("input_boolean.guest_mode", "Guest Mode", .1),
    D("vacuum.robot_vacuum", "Robot Vacuum", 1, on="cleaning", off="docked"),
    D("switch.christmas_lights", "Christmas Lights", 2),
]
AUTOS = [("Wake-up lights", "Fades the bedroom lights up before the alarm on workdays.", 7, 0, "wake", ["light.turn_on {\"entity_id\": \"light.wake_up_light\", \"brightness_pct\": 60}", "waited 300s"]),
         ("Bedtime scene", "Turns the lights off and starts the fan and humidifier when sleep mode turns on.", 23, 10, "sleep_on", ["light.turn_off {\"entity_id\": [\"light.bedroom_lights\"]}", "fan.set_percentage {\"entity_id\": \"fan.dyson_c2a_us_mdb9996a\", \"percentage\": 40}"]),
         ("Heater safety cutoff", "Turns the space heater off after two hours or when nobody is home.", 14, 30, "timeout", ["climate.turn_off {\"entity_id\": \"climate.space_heater\"}"]),
         ("Humidifier control", "Keeps the bedroom humidity between the two limits.", 1, 15, "low", ["humidifier.turn_on {\"entity_id\": \"humidifier.humidifier_bedroom\"}"]),
         ("Phone battery reminder", "Reminds me to charge my phone when its battery is low in the evening.", 21, 40, "low_battery", ["notify.mobile_app_sams_iphone {\"message\": \"Phone battery is low\"}"]),
         ("Garage left open", "Tells me if the garage door is open for more than 20 minutes.", 18, 20, "open20", ["notify.mobile_app_sams_iphone {\"message\": \"Garage door is still open\"}"]),
         ("Morning briefing speaker", "Reads the briefing on the bedroom speaker.", 7, 25, "alarm_off", ["tts.speak {\"entity_id\": \"media_player.bedroom_speaker\"}"]),
         ("Desk power by presence", "Turns the desk outlets on when I sit down and off when I leave.", 9, 5, "arrived", ["switch.turn_on {\"entity_id\": \"switch.tp_link_power_strip_a849_speaker\"}"]),
         ("Printer off at night", "Cuts power to the printer at midnight if nothing is printing.", 0, 5, "midnight", ["switch.turn_off {\"entity_id\": \"switch.tp_link_power_strip_a849_printer\"}"]),
         ("Trash reminder", "Reminds me the night before trash day.", 20, 0, "evening", []),
         ("Weather outfit note", "Tells me if I need a coat.", 7, 40, "morning", ["notify.mobile_app_sams_iphone {\"message\": \"Cold today\"}"]),
         ("Vacuum when away", "Runs the robot vacuum after everyone leaves.", 10, 30, "left", ["vacuum.start {\"entity_id\": \"vacuum.robot_vacuum\"}"]),
         ("Weigh-in reminder", "Asks me to step on the scale.", 8, 10, "morning", ["notify.mobile_app_sams_iphone {\"message\": \"Weigh in\"}"])]


class FakeHA:
    def __init__(self, rng):
        self.rng = rng
        self.val = {r["eid"]: r["base"] for r in READINGS}
        self.dev = {d["eid"]: d["off"] for d in DEVICES}
        self.cat = {c[0]: c[2][0] for c in CATS}
        self.cals, self.drift = {}, collections.defaultdict(float)

    def step(self, dt):
        """One 5-minute tick."""
        import math
        h = _DT.fromtimestamp(Clock.t).hour + _DT.fromtimestamp(Clock.t).minute / 60
        for r in READINGS:
            # how often it reports a new value: battery and room sensors every few minutes, watch and power sensors
            # now and then (tuned so home/readings ends near the live store's ~6,000)
            if self.rng.random() > (.5 if r["dc"] in ("temperature", "humidity", "battery") else .03):
                continue
            d = self.drift[r["eid"]] = self.drift[r["eid"]] * .97 + self.rng.gauss(0, r["noise"] * .2)
            self.val[r["eid"]] = max(0, r["base"] + .55 * r["swing"] * math.sin((h - 9) / 24 * 2 * math.pi) + d)
        active = 0.15 if h < 6.5 else 1.35
        for d in DEVICES:
            if self.rng.random() < .75 * d["p"] / 288 * active:
                self.dev[d["eid"]] = d["on"] if self.dev[d["eid"]] == d["off"] else d["off"]
        for eid, _, vals, p in CATS:
            if self.rng.random() < p * active:
                self.cat[eid] = self.rng.choice([v for v in vals if v != self.cat[eid]])

    async def states(self):
        out = [{"entity_id": r["eid"], "state": f"{self.val[r['eid']]:.1f}",
                "attributes": {"friendly_name": r["name"], "unit_of_measurement": r["unit"] or "level",
                               **({"device_class": r["dc"]} if r["dc"] else {})}} for r in READINGS]
        out += [{"entity_id": d["eid"], "state": self.dev[d["eid"]], "attributes": dict(d["attrs"], friendly_name=d["name"])}
                for d in DEVICES]
        out += [{"entity_id": e, "state": self.cat[e], "attributes": {"friendly_name": n}} for e, n, _, _ in CATS]
        out.append({"entity_id": "weather.forecast_home", "state": "cloudy", "attributes": {
            "friendly_name": "Forecast Home", "temperature": round(38 + 9 * self.rng.random()), "humidity": 60,
            "wind_speed": round(8 * self.rng.random(), 1)}})
        out += [{"entity_id": e, "state": "off", "attributes": {"friendly_name": n}} for e, n in (
            ("calendar.college", "College"), ("calendar.hebcal", "Hebcal"), ("calendar.home_gmail_com", "someone@gmail.com"),
            ("calendar.capstone", "Capstone Team"))]
        return out

    async def history(self, chunk, start):
        return []

    async def get_json(self, path, params=None):
        return self.cals.get(path.split("/")[-1], [])


def make_calendars(rng, names, start):
    ev = lambda s, a, mins=None, loc=None, desc=None: dict(
        {"summary": s, "start": {"date": a.date().isoformat()} if mins is None else {"dateTime": a.isoformat()},
         "end": {"date": (a.date() + timedelta(days=1)).isoformat()} if mins is None else
         {"dateTime": (a + timedelta(minutes=mins)).isoformat()}}, **({"location": loc} if loc else {}),
        **({"description": desc} if desc else {}))
    college, heb, per, cap, golds = [], [], [], [], []
    d0 = start.replace(hour=0, minute=0, second=0, microsecond=0)
    span = DAYS + 60
    for c in COURSES:
        wd = rng.sample(range(5), 2)
        hr = rng.randint(9, 17)
        for k in range(span):
            d = d0 + timedelta(days=k)
            if d.weekday() in wd and len(college) < 175 and d < _DT(2026, 12, 12):
                college.append(ev(f"{c} Lecture", d.replace(hour=hr), 75, f"ENG {rng.randint(100, 330)}"))
        for h in range(1, 13):
            college.append(ev(f"{c} Office Hours", d0 + timedelta(days=h * 4, hours=14), 60, "Zoom"))
            college.append(ev(f"{c} Homework {h} due", d0 + timedelta(days=h * 5 + rng.randint(0, 3), hours=23), 30))
    for i in range(159):
        d = d0 + timedelta(days=int(i * span / 159))
        heb.append(ev(rng.choice(["Candle lighting: 4:27pm", "Havdalah: 5:31pm", "Parashat Vayeshev", "Rosh Chodesh Tevet",
                                  "Chanukah: 3 Candles", "Daf Yomi: Chullin 88", "Yom Kippur Katan", "Asara B'Tevet"]) + (
            f" ({i})" if rng.random() < .5 else ""), d))
    # events a person asks about by name (gold: the calendar note)
    for s, q1, q2, loc in [("Eye exam", "when is my eye exam?", "what day is the eye exam", "Harbor Vision"),
                           ("Haircut", "when is my haircut?", "what time is the haircut", None),
                           ("Oil change", "when is the oil change?", "what day is my oil change booked", "Jiffy on York Rd"),
                           ("Flu shot", "when do I get my flu shot?", "what day is the flu shot", "CVS"),
                           ("Cousin's wedding", "when is my cousin's wedding?", "where is the wedding", "Pier 5"),
                           ("Career fair", "when is the career fair?", "where's the career fair", "UC Ballroom"),
                           ("Piano recital", "when is the piano recital?", "where is the recital", "Linehan Hall"),
                           ("Vet for the cat", "when is the vet appointment for the cat?", "what day does the cat see the vet", "Falls Road")]:
        e = ev(s, d0 + timedelta(days=rng.randint(20, span - 3), hours=rng.randint(9, 17)), 60, loc)
        per.append(e)
        golds.append({"say": s, "q": (q1, q2)})
    while len(per) < 57:
        per.append(ev(rng.choice(["Work", "Gym", "Call with ", "Lunch with ", "Game night", "Laundry", "Groceries"]) +
                      rng.choice(["", " " + rng.choice(names)]), d0 + timedelta(days=rng.randint(0, span - 1), hours=rng.randint(8, 20)), 60))
    for i in range(36):
        cap.append(ev(rng.choice(["Capstone standup", "Design review", "Print the bracket", "Team dinner", "Sponsor call"]),
                      d0 + timedelta(days=int(i * span / 36), hours=18), 60, "Library"))
    return {"calendar.college": college, "calendar.hebcal": heb, "calendar.home_gmail_com": per, "calendar.capstone": cap}, golds


def build(app, seed, words, noise=True, only=None, path=None):
    """One world. noise False: the same facts at the same times and nothing else. only: shelf prefixes of noise kept."""
    from homemind import automations, calendars, evening, home, house, morning, nutrition, store as S, patterns  # noqa: F401
    fake_modules([automations, calendars, evening, home, house, morning, nutrition])
    rng = random.Random(seed)
    fs, absent = facts(rng, words)
    frng, hrng = random.Random(seed * 7 + 1), random.Random(seed * 7 + 2)
    start = (END - timedelta(days=DAYS)).replace(hour=8, minute=0)
    Clock.t = start.timestamp()
    st = S.Store(path or ":memory:", clock=lambda: Clock.t)
    span = END.timestamp() - Clock.t
    todo = []
    for i, f in enumerate(fs):
        if f["later"]:
            a = frng.uniform(0, .5)
            todo += [(start.timestamp() + a * span, i, f["say"], False),
                     (start.timestamp() + frng.uniform(a + .1, .97) * span, i, f["later"], True)]
        else:
            todo.append((start.timestamp() + frng.uniform(0, .97) * span, i, f["say"], True))
    todo.sort()
    gold, q = {}, []
    loop = asyncio.new_event_loop()
    run = loop.run_until_complete

    def tell(upto):
        while todo and todo[0][0] <= upto:
            t, i, text, is_gold = todo.pop(0)
            keep, Clock.t = Clock.t, t
            r = st.remember(text=text, kind=("fact", "note")[i % 2], source=("chat", "assist", "mcp")[i % 3])
            Clock.t = keep
            if is_gold:
                gold[i] = r["id"]
            else:
                fs[i]["old_id"] = r["id"]
    cal_gold, sched = [], {}
    if noise:
        ha = FakeHA(hrng)
        ha.cals, cal_gold = make_calendars(hrng, NAMES, start)
        nutrition.file_into(st)
        for t, b in PROCEDURES:
            st.remember(text=b, title=t, kind="procedure", shelf="procedures", source="pack:core")
        cal = calendars.Calendars(st, ha)
        H = home.Home(st, ha)
        run(H.refresh())
        run(H.backfill(ws_call=_stats(ha, hrng), days=10))
        eng = types.SimpleNamespace(store=st, log=[], autos={f"automation.{n.lower().replace(' ', '_').replace('-', '_')}":
                                                             {"name": n, "config": {"description": d}} for n, d, *_ in AUTOS})
        for eid in eng.autos:
            automations.Engine._file_description(eng, eid)
        for k in range(DAYS + 1):
            day = start.replace(hour=0) + timedelta(days=k)
            for (n, _, hh, mm, trig, steps), eid in zip(AUTOS, list(eng.autos)):
                if hrng.random() < 1.0:
                    sched.setdefault((day + timedelta(hours=hh, minutes=mm + hrng.randint(0, 14))).timestamp() // 300, []).append(
                        ("auto", eid, trig, steps))
        restarts = {int((start.timestamp() + hrng.random() * span) // 300) for _ in range(75)}   # ~1.8 a day (0.1 -> 0.80)
        first, H, last_sync, comfort_n = True, home.Home(st, ha), 0, 0
        while Clock.t < END.timestamp() - 300:
            Clock.t += 300
            tick = int(Clock.t // 300)
            tell(Clock.t)
            now = _DT.fromtimestamp(Clock.t)
            ha.step(300)
            if tick in restarts:
                H, first = home.Home(st, ha), True
            run(H.refresh())
            H.log_changes(first=first)
            first = False
            for ev in sched.get(tick, ()):
                automations.Engine._record(eng, ev[1], {"id": ev[2]}, now, "done", ev[3])
            if Clock.t - last_sync > 86400:
                last_sync = Clock.t
                run(cal.sync())
            if now.minute < 5:
                if now.hour == 7:
                    mo = morning.Morning(st, None, cal)
                    if hrng.random() < .8:
                        st.remember(text=mo.build(), title=f"Morning summary {now:%a %b %d %Y}", kind="note",
                                    shelf="summaries/morning", tags=["summary"], source="morning")
                    dy = now - timedelta(days=1)
                    st.remember(text=f"Weather {dy:%a %b} {dy.day} {dy.year}: {hrng.randint(22, 38)}-{hrng.randint(39, 58)}°F, "
                                     f"{hrng.choice(['cloudy', 'rainy', 'sunny', 'snowy'])}, humidity {hrng.randint(40, 90)}%, "
                                     f"pressure {29.5 + hrng.random():.2f} inHg.",
                                title=f"Weather {dy:%a %b} {dy.day} {dy.year}", kind="fact", shelf="home/weather",
                                key=f"weather|{dy.date()}", source="weather", tags=["weather"],
                                meta={"day": dy.date().isoformat(), "series": "weather:daily"})
                    if hrng.random() < .25:
                        lb = 171 + hrng.random() * 3
                        st.remember(text=f"{now:%a %b %d}: my weight was {lb:.1f} lb.", title=f"{now:%a %b %d}: {lb:.1f} lb",
                                    kind="fact", shelf="body/weight", source="scale", meta={"series": "weight", "weight": lb})
                if now.hour == 21:
                    text = evening.Evening(st, None).build(Clock.t)
                    if text and hrng.random() < .9:
                        st.remember(text=text, title=f"Evening brief {now:%a %b %d %Y}", kind="note",
                                    shelf="summaries/evening", tags=["summary"], source="evening")
                if now.hour == 15 and hrng.random() < .55:
                    v = hrng.randint(0, 4)
                    st.remember(text=f"Brain fog {v}/5 on {now:%a %b %d} (check-in).", title=f"Brain fog {v}/5",
                                shelf="body/fog", source="check-in", meta={"fog": v})
                if now.hour in (10, 22) and hrng.random() < .85:
                    p, tg = 66 + hrng.random() * 4, 66 + hrng.randint(0, 4)
                    st.remember(text=f"{'night' if now.hour == 22 else 'day'}: preferred {p:.1f}°F from 12 votes; felt "
                                     f"{hrng.choice(['cold', 'hot'])} {hrng.randint(5, 90)} min ago -> target {tg}, "
                                     f"humidity 45", title="Comfort action (cycle)", kind="episode",
                                shelf="comfort/actions", tags=["comfort", "action"], source="comfort")
                if now.hour in (12, 19) and hrng.random() < .55:
                    d = hrng.choice(DEVICES[:9])
                    a = hrng.choice(["on", "off"])
                    st.remember(text=f"{now:%a %b %d %Y %I:%M %p}: the brain set {d['name']} to {a} (asked by assist).",
                                title=f"Action: {d['name']} {a}", kind="note", shelf="home/actions",
                                tags=["home", "action", d["eid"].split(".")[0]], source="home", meta={"entity_id": d["eid"]})
                if now.hour == 3 and now.weekday() == 0:
                    H.model = house.learn(st, Clock.t)
                    st.kv_set("house_model", H.model)
                    house.file_habits(st, H.model)
    tell(9e18)
    Clock.t = END.timestamp()
    if noise and only is not None:
        ids = [r[0] for r in st.db.execute("SELECT id, shelf FROM items") if not r[1].startswith(tuple(only)) and
               r[0] not in set(gold.values()) and not any(f.get("old_id") == r[0] for f in fs)]
        st.db.executemany("DELETE FROM items WHERE id=?", [(i,) for i in ids])
        st.db.commit()
    for i, f in enumerate(fs):
        q.append({"q": f["q"], "gold": {gold[i]}, "type": f["type"], "group": "personal"})
    hq = []
    if noise:
        qi = 0 if words == "A" else 1
        for g in cal_gold:
            ids = {r[0] for r in st.db.execute("SELECT id FROM items WHERE source='calendar' AND status='active' AND "
                                               "title LIKE ?", (g["say"] + " (%",))}
            if ids:
                hq.append({"q": g["q"][qi], "gold": ids, "type": "event", "group": "calendar"})
        hq += house_questions(st, qi, words)
    ab = random.Random(seed + 5).sample(absent, min(5, len(absent)))
    for o in ab + ["garage door opener", "phone tripod", "heater manual", "battery tester", "light therapy lamp"]:
        hq.append({"q": (f"where is my {o}", f"what did I do with the {o}")[words == "B"], "gold": set(), "type": "absent",
                   "group": "absent"})
    if words == "C":
        r = random.Random(seed + 9)
        for x in q + hq:
            x["q"] = reword(r, x["q"])
    return st, q + hq


KEEP = {"where", "when", "who", "what", "how", "why", "which", "last", "on", "off", "not", "in"}


def reword(r, q):
    """Wording C: how questions come in by voice or in a hurry, made mechanically (so nobody chose words that suit the
    search): wrapped in small talk, cut down to keywords, or without capitals and punctuation."""
    k = r.random()
    bare = q.rstrip("?")
    if k < .4:
        return r.choice(["hey, ", "ok so ", "quick question, ", "sorry, one more thing: ", "um, "]) + q
    if k < .55:
        return bare.lower() + r.choice([" again", " do you remember", " thanks", ""])
    if k < .85:
        w = [x for x in bare.replace(",", "").split() if x.lower() not in
             ("the", "a", "is", "are", "do", "does", "did", "i", "my", "me", "to", "for", "was", "were", "am", "of", "it")]
        return " ".join(w)
    return q


PROCEDURES = [("Restart the add-on", "Open Settings, Add-ons, Home Mind, Restart."),
              ("Add a device to the control list", "House page, choose the device, set its access to act."),
              ("Ask before unlocking", "Doors and locks are only moved after the person confirms."),
              ("File a weigh-in", "A weight said aloud goes to body/weight with the date."),
              ("Forget a note", "Search for it, show it, and archive it when confirmed."),
              ("Answer with a date", "Say when a note was filed if it is old."),
              ("Plan a print", "Check the filament, the plate and the time."),
              ("Weekly review", "List open projects and what is due.")]


def _stats(ha, rng):
    async def ws(msg):
        end = _DT.fromtimestamp(Clock.t) - timedelta(days=10)
        out = {}
        for r in READINGS:
            if r["eid"] in msg["statistic_ids"]:
                rows = []
                for k in range(34):
                    d = (end - timedelta(days=k + 1)).replace(hour=0, minute=0, second=0, microsecond=0)
                    m = r["base"] + rng.gauss(0, r["noise"] + .1)
                    rows.append({"start": d.timestamp() * 1000, "mean": m, "min": m - r["swing"], "max": m + r["swing"]})
                out[r["eid"]] = rows
        return out
    return ws


def house_questions(st, qi, words="A"):
    """Questions telemetry should answer. gold: the exact note(s); near: any note of that thing (the right log)."""
    rows = [dict(r, m=json.loads(r["meta"])) for r in map(dict, st.db.execute(
        "SELECT id, title, shelf, created, meta FROM items WHERE status='active' AND (shelf LIKE 'home/%' OR "
        "shelf LIKE 'comfort/%') ORDER BY created, id"))]
    by = collections.defaultdict(list)
    for r in rows:
        if r["m"].get("entity_id"):
            by[r["m"]["entity_id"]].append(r)
    out, alt = [], random.Random(len(rows))

    def add(kind, qs, gold, near):
        if gold:
            out.append({"q": qs[alt.randrange(2) if words == "C" else qi], "gold": set(gold), "near": set(near), "type": kind, "group": "house"})
    ids = lambda rs: [r["id"] for r in rs]
    log = lambda e: [r for r in by[e] if r["shelf"] in ("home/readings", "home/devices")]
    end = _DT.fromtimestamp(Clock.t)
    n0 = (end - timedelta(days=1)).replace(hour=18, minute=0).timestamp()
    n1 = end.replace(hour=9, minute=0).timestamp()
    for e, qs in {"sensor.bedroom_humidity": ("what was the humidity in the bedroom last night?", "how humid was the bedroom last night"),
                  "sensor.bedroom_temperature": ("what was the bedroom temperature last night?", "bedroom temperature overnight last night")}.items():
        add("last night", qs, ids(r for r in log(e) if n0 <= r["created"] <= n1), ids(by[e]))
    for e, qs in {"sensor.sams_iphone_battery_level": ("what is my iphone battery level?", "how charged is my iphone right now"),
                  "sensor.laptop_battery": ("what's the laptop battery at?", "is the laptop battery low"),
                  "sensor.living_temperature": ("what's the living room temperature?", "how warm is the living room right now"),
                  "sensor.dyson_c2a_us_mdb9996a_hepa_filter_life": ("what is the HEPA filter life?", "how much HEPA filter life is left"),
                  "cover.garage_door": ("is the garage door open?", "is the garage door closed right now"),
                  "lock.front_door": ("is the front door lock locked?", "is the front door locked"),
                  "light.desk_lamp": ("is the desk lamp on?", "is my desk lamp still on"),
                  "humidifier.humidifier_bedroom": ("is the bedroom humidifier on?", "is the humidifier running right now"),
                  "climate.space_heater": ("is the space heater on?", "what is the space heater set to right now")}.items():
        add("now", qs, ids(log(e)[-1:]), ids(by[e]))
    for e, state, qs in [("light.kitchen_light", "on", ("when did the kitchen light last turn on?", "last time the kitchen light was on")),
                         ("cover.garage_door", "open", ("when was the garage door last opened?", "last time the garage door was open")),
                         ("vacuum.robot_vacuum", "cleaning", ("when did the robot vacuum last run?", "last time the robot vacuum was cleaning")),
                         ("media_player.living_room_tv", "playing", ("when was the living room TV last playing?", "last time the living room TV was playing")),
                         ("switch.christmas_lights", "on", ("when did the christmas lights last turn on?", "last time the christmas lights were on"))]:
        add("last time", qs, ids([r for r in log(e) if r["m"].get("state") == state][-1:]), ids(by[e]))
    for name, eid, qs in [("Wake-up lights", "automation.wake_up_lights", ("when did the wake-up lights automation last run?", "last run of the wake-up lights automation")),
                          ("Bedtime scene", "automation.bedtime_scene", ("when did the bedtime scene last run?", "did the bedtime scene automation run")),
                          ("Garage left open", "automation.garage_left_open", ("when did the garage left open automation last run?", "last time the garage left open automation ran")),
                          ("Vacuum when away", "automation.vacuum_when_away", ("when did the vacuum when away automation run last?", "did vacuum when away run"))]:
        rs = [r for r in by[eid] if r["title"] == f"Ran {name}"]
        add("automation run", qs, ids(rs[-1:]), ids(by[eid]))
    for name, qs in [("Heater safety cutoff", ("what does the heater safety cutoff automation do?", "explain the heater safety cutoff automation")),
                     ("Phone battery reminder", ("what does the phone battery reminder automation do?", "explain my phone battery reminder automation"))]:
        rs = [r for r in rows if r["title"] == f"Automation: {name}"]
        add("automation what", qs, ids(rs), ids(rs))
    d = end - timedelta(days=9)
    wx = [r for r in rows if r["title"] == f"Weather {d:%a %b} {d.day} {d.year}"]
    add("weather day", (f"what was the weather on {d:%B} {d.day}?", f"weather on {d:%b} {d.day}"), ids(wx),
        ids(r for r in rows if r["shelf"] == "home/weather"))
    dd = [r for r in by["sensor.bedroom_temperature"] if r["m"].get("daily")]
    if dd:
        g = dd[len(dd) // 2]
        dt = _DT.fromtimestamp(g["created"])
        add("daily", (f"what was the average bedroom temperature on {dt:%B} {dt.day}?",
                      f"bedroom temperature average {dt:%b} {dt.day}"), [g["id"]], ids(by["sensor.bedroom_temperature"]))
    cm = [r for r in rows if r["shelf"] == "comfort/actions"]
    add("comfort", ("what was the last comfort action?", "latest comfort action target"), ids(cm[-1:]), ids(cm))
    pat = [r for r in rows if r["shelf"] == "home/actions" and "Humidifier" in r["title"]]
    add("action", ("what did the brain set the humidifier bedroom to?", "last action on the humidifier bedroom by the brain"),
        ids(pat[-3:]), ids(pat))
    return out


# ---- measuring -----------------------------------------------------------------------------------------------------
def ask(st, qs, k=8):
    from homemind import mind
    for x in qs:
        t = _time.perf_counter()
        hits = [h for h in mind.lookup(st, x["q"], k, extras=False, touch=False) if h.get("id")]
        x["ms"] = 1000 * (_time.perf_counter() - t)
        hits = [h for h in hits]
        x["rank"] = next((i + 1 for i, h in enumerate(hits) if h["id"] in x["gold"]), 0)
        x["near_rank"] = next((i + 1 for i, h in enumerate(hits) if h["id"] in x.get("near", x["gold"])), 0)
        tele = lambda h: (h.get("shelf") or "").startswith(TELEMETRY)
        x["n"], x["tele"] = len(hits[:k]), sum(map(tele, hits[:k]))
        # what the brain's own chat sees: the same, after mind.house_log_trim
        bh = mind.house_log_trim(x["q"], hits)
        x["brain_rank"] = next((i + 1 for i, h in enumerate(bh) if h["id"] in x["gold"]), 0)
        x["brain_tele"], x["brain_n"] = sum(map(tele, bh[:k])), len(bh[:k])
        x["top"] = [(h["id"], h["shelf"], h["title"][:60]) for h in hits[:k]]
    return qs


def score(xs):
    n = max(1, len(xs))
    r = {"n": len(xs), "hit1": sum(x["rank"] == 1 for x in xs) / n, "hit5": sum(0 < x["rank"] <= 5 for x in xs) / n,
         "hit8": sum(0 < x["rank"] <= 8 for x in xs) / n, "mrr": sum(1 / x["rank"] for x in xs if x["rank"]) / n,
         "near1": sum(x["near_rank"] == 1 for x in xs) / n,
         "tele8": sum(x["tele"] for x in xs) / max(1, sum(x["n"] for x in xs)), "tele_n": sum(x["tele"] for x in xs) / n,
         "btele": sum(x["brain_tele"] for x in xs) / max(1, sum(x["brain_n"] for x in xs)),
         "returned": sum(x["n"] for x in xs) / n, "ms": statistics.median(x["ms"] for x in xs) if xs else 0,
         "p95": sorted(x["ms"] for x in xs)[int(.95 * (len(xs) - 1))] if xs else 0}
    return r


def show(label, xs):
    s = score(xs)
    print(f"  {label:<26} n={s['n']:<4} hit@1 {100 * s['hit1']:5.1f}  hit@5 {100 * s['hit5']:5.1f}  hit@8 {100 * s['hit8']:5.1f}  "
          f"MRR {s['mrr']:.3f}  right log 1st {100 * s['near1']:5.1f}  telemetry in top 8 {100 * s['tele8']:4.1f}% "
          f"({s['tele_n']:.1f} of {s['returned']:.1f}; chat {100 * s['btele']:.1f}%)  {s['ms']:.0f} ms (p95 {s['p95']:.0f})")


def world(app, seed, words, noise, only=None, fresh=False, builder="repo"):
    """A built world, cached on disk (building one takes a minute or two); the copy that is searched is a throwaway."""
    import pickle
    tag = f"{builder}-{seed}-{words}-{'noisy' if noise else 'clean'}"
    db, pk = os.path.join(CACHE, tag + ".db"), os.path.join(CACHE, tag + ".pkl")
    if fresh or not os.path.exists(pk):
        for x in ("", "-wal", "-shm"):
            if os.path.exists(db + x):
                os.remove(db + x)
        st, qs = build(app, seed, words, noise, path=db)
        st.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        st.close()
        pickle.dump(qs, open(pk, "wb"))
    from homemind.store import Store
    Clock.t = END.timestamp()
    tmp = os.path.join(CACHE, f"run-{os.getpid()}.db")
    for x in ("", "-wal", "-shm"):
        if os.path.exists(tmp + x):
            os.remove(tmp + x)
    shutil.copy(db, tmp)
    return Store(tmp, clock=lambda: Clock.t), pickle.load(open(pk, "rb"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default=os.path.join(HERE, "..", ".."))
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--words", default="A")
    ap.add_argument("--build-with", default="this", help="which cached worlds: the code that filed the notes")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--show", default="", help="print misses of this group")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    sys.path.insert(0, os.path.join(HERE, a.app, "home_mind", "rootfs", "app"))
    allx = {"clean": [], "noisy": []}
    for s in [int(x) for x in a.seeds.split(",")]:
        for mode in ("clean", "noisy"):
            st, qs = world(a.app, s, a.words, mode == "noisy", fresh=a.fresh, builder=a.build_with)
            if mode == "noisy":
                c = dict(st.db.execute("SELECT shelf, COUNT(*) FROM items WHERE status='active' GROUP BY shelf ORDER BY 2 DESC").fetchall())
                print(f"seed {s}: {sum(c.values())} active notes; " + ", ".join(f"{k} {v}" for k, v in list(c.items())[:16]))
            ask(st, qs[:3])           # warm the word list, as a running add-on has it
            allx[mode] += ask(st, qs)
            st.close()
    print(f"app={a.app} seeds={a.seeds} question wording={a.words}")
    P = lambda m, g: [x for x in allx[m] if x["group"] == g]
    show("personal, facts alone", P("clean", "personal"))
    show("personal, with the noise", P("noisy", "personal"))
    for t in sorted({x["type"] for x in P("noisy", "personal")}):
        show("   " + t, [x for x in P("noisy", "personal") if x["type"] == t])
    show("calendar events", P("noisy", "calendar"))
    show("house questions", P("noisy", "house"))
    for t in sorted({x["type"] for x in P("noisy", "house")}):
        show("   " + t, [x for x in P("noisy", "house") if x["type"] == t])
    show("never told (absent)", P("noisy", "absent"))
    if a.show:
        for x in P("noisy", a.show):
            if x["rank"] != 1:
                print(f"\n[{x['type']}] {x['q']}  gold {sorted(x['gold'])[-3:]} rank {x['rank']}")
                for h in x["top"][:5]:
                    print("    ", *h)
    if a.json:
        json.dump({m: {g: score(P(m, g)) for g in ("personal", "calendar", "house", "absent") if P(m, g)} for m in allx},
                  open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
