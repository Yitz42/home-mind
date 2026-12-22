"""House understanding, simulated: spoken commands and state questions over the real device catalog and invented houses,
sent through the add-on's own voice path (voice.turn -> App.do / the house part of App.answer) with a fake Home
Assistant that records what would have moved. Offline, seeded.

  python house_sim.py [--app PATH] [--split dev|held] [--seeds 1,2,3] [--n 60] [--model none|eager] [--show TYPE]
  python house_sim.py --evidence        the logged requests and the named failures, through plan_only + the scorer

Houses:   dev  = suburb, and your own house when HOME_MIND_CATALOG names its catalog;     held = flat, farm  (never looked at while fixing)
Wording:  every template list is split; "held" runs use only the wordings kept out of development.
Speech:   stt.py makes the near misses from CMU phonemes + word frequency (not from the app's matcher).
Model:    none  = every model abstains ("nothing fits"): measures the code alone.
          eager = a stand-in for a small model that always answers: the device with the most words in common, and any
                  number it saw, whatever its unit. NOT a real model; it is there to test the checks around a model.

Outcome per request
  right   did exactly that / asked for the approval it needs / answered with the right state / left alone what isn't
          a command / asked back when it had to
  asked   asked one question that names the right device (and a "yes" then does the right thing)
  model   no code answer: left to a model (slow; the live p95 is 14-30 s), or nothing done
  wrong   moved something that wasn't asked for, or gave a wrong state     <- the number that matters
"""
import argparse, asyncio, itertools, json, logging, os, random, re, sys, tempfile, time, types
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ap = argparse.ArgumentParser()
ap.add_argument("--app", default=os.path.join(HERE, "..", "..", "home_mind", "rootfs", "app"))
ap.add_argument("--split", default="dev", choices=("dev", "held", "fresh"))
ap.add_argument("--seeds", default="")
ap.add_argument("--houses", default="")
ap.add_argument("--n", type=int, default=30, help="requests per type, seed and house")
ap.add_argument("--gate", action="store_true", help="exit 1 when a must-do-nothing request acts, or over 0.5%% of real ones act wrongly")
ap.add_argument("--model", default="none", choices=("none", "eager"))
ap.add_argument("--show", default="")
ap.add_argument("--evidence", action="store_true")
ap.add_argument("--json", default="")
ap.add_argument("--only", default="", help="only types containing this")
ap.add_argument("--set", default="", help="hearing.py constants, e.g. ACT=0.6,MARGIN=0.1 (dev only)")
A = ap.parse_args()
sys.path.insert(0, A.app)
sys.path.insert(0, os.path.join(A.app, "..", "..", "..", "tests"))
logging.disable(logging.CRITICAL)
import stt  # noqa: E402
from homemind import main as M, voice as V  # noqa: E402
from homemind.home import Home  # noqa: E402
from homemind.store import Store  # noqa: E402
try:
    from homemind import housestate as HS  # noqa: E402
except ImportError:
    HS = None

if A.set:
    from homemind import hearing
    for kv in A.set.split(","):
        setattr(hearing, kv.split("=")[0], float(kv.split("=")[1]))

# ---- houses ----------------------------------------------------------------------------------------------------------


def T(name, st, a, area="", ok=True):
    return {"name": name, "state": st, "attrs": a, "area": area, "ok": ok}


def real_house():
    rows = json.load(open(os.environ["HOME_MIND_CATALOG"]))      # GET /api/home from your own house, saved outside the repo
    out = {}
    for r in rows:
        eid, now = r["entity_id"], r["now"][len(r["name"]) + 2:]
        a = {}
        m = re.match(r"^(.*?) \((.*)\)$", now)
        if m and eid.split(".")[0] in ("light", "fan", "climate", "humidifier", "weather"):
            now, x = m.group(1), m.group(2)
            for k, rx in (("brightness", r"brightness (\d+)%"), ("current_temperature", r"room ([\d.]+)"),
                          ("temperature", r"(?:set to|temperature) ([\d.]+)"), ("humidity", r"(?:target|humidity) (\d+)")):
                g = re.search(rx, x)
                if g:
                    a[k] = round(float(g.group(1)) * 2.55) if k == "brightness" else float(g.group(1))
        unit = ""
        if eid.startswith(("sensor.", "input_number.")):
            g = re.match(r"^(-?[\d.]+) (\S.*)$", now)
            if g:
                now, unit = g.group(1), g.group(2)
        for k, u in (("temperature", ("°F", "°C")), ("battery", ("%",)), ("humidity", ("%",)), ("weight", ("lb", "kg"))):
            if eid.startswith("sensor.") and unit in u and k in r["name"].lower():
                a["device_class"] = k
        out[eid] = dict(T(r["name"], now, a, "bedroom" if "dyson" in eid or "bedroom" in eid else "", r["controllable"]),
                        unit=unit)
    # the log says "Turn off all lights" moved only light.bedroom_lights: it is the group of the other lights it may move
    out["light.bedroom_lights"]["attrs"]["entity_id"] = [e for e in out if e.startswith("light.") and out[e]["ok"] and
                                                         e != "light.bedroom_lights"]
    return out


def suburb():
    h = {
        "light.kitchen": T("Kitchen Light", "on", {"brightness": 200}, "kitchen"),
        "light.kitchen_counter": T("Kitchen Counter Lights", "off", {}, "kitchen"),
        "light.basement": T("Basement Lights", "off", {}, "basement"),
        "light.nursery": T("Nursery Light", "off", {}, "nursery"),
        "light.porch": T("Porch Light", "on", {"brightness": 255}, "porch"),
        "light.hallway": T("Hallway Light", "off", {}, "hallway"),
        "light.office_lamp": T("Office Lamp", "on", {"brightness": 128}, "office"),
        "light.bathroom": T("Bathroom Lights", "off", {}, "bathroom"),
        "fan.nursery": T("Nursery Fan", "on", {"percentage": 40}, "nursery"),
        "fan.office": T("Office Fan", "off", {}, "office"),
        "switch.kettle": T("Kettle", "off", {}, "kitchen"),
        "switch.space_heater": T("Space Heater", "off", {}, "basement"),
        "switch.aquarium": T("Aquarium", "on", {}, "office"),
        "cover.garage_door": T("Garage Door", "closed", {"device_class": "garage"}, "garage"),
        "cover.kitchen_blinds": T("Kitchen Blinds", "open", {}, "kitchen"),
        "cover.office_blinds": T("Office Blinds", "closed", {}, "office"),
        "lock.front_door": T("Front Door", "locked", {}, "hallway"),
        "lock.back_door": T("Back Door", "unlocked", {}, "kitchen"),
        "humidifier.nursery": T("Nursery Humidifier", "on", {"humidity": 45}, "nursery"),
        "climate.hallway": T("Hallway Thermostat", "heat", {"current_temperature": 69, "temperature": 70}, "hallway", False),
        "script.movie_time": T("Movie Time", "off", {}),
        "script.robot_find_the_ball": T("Robot: find the ball", "off", {}),
        "script.robot_sing_a_song": T("Robot: sing a song", "off", {}),
        "scene.dinner_party": T("Dinner Party", "off", {}),
        "sensor.nursery_temperature": T("Nursery Temperature", "71.2", {"device_class": "temperature"}, "nursery", False),
        "sensor.office_temperature": T("Office Temperature", "74", {"device_class": "temperature"}, "office", False),
        "sensor.basement_humidity": T("Basement Humidity", "61", {"device_class": "humidity"}, "basement", False),
        "sensor.nursery_humidity": T("Nursery Humidity", "44", {"device_class": "humidity"}, "nursery", False),
        "sensor.tablet_battery": T("Tablet Battery", "38", {"device_class": "battery"}, "", False),
        "sensor.front_door_battery": T("Front Door Battery", "82", {"device_class": "battery"}, "hallway", False),
        "sensor.sam_weight": T("Sam Weight", "181.4", {"device_class": "weight"}, "", False),
        "sensor.robot_activity": T("Robot activity", "docked, battery about 90%, no ball in view", {}, "", False),
        "weather.home": T("Home", "cloudy", {"temperature": 48, "humidity": 70}, "", False),
    }
    U = {"temperature": "°F", "humidity": "%", "battery": "%", "weight": "lb"}
    for e, c in h.items():
        c["unit"] = U.get(c["attrs"].get("device_class"), "") if e.startswith("sensor.") else ""
    return h


def flat():
    h = {
        "light.lounge_main": T("Lounge Ceiling Light", "off", {}, "lounge"),
        "light.lounge_reading_lamp": T("Reading Lamp", "on", {"brightness": 90}, "lounge"),
        "light.landing": T("Landing Light", "on", {"brightness": 255}, "landing"),
        "light.cloakroom": T("Cloakroom Light", "off", {}, "cloakroom"),
        "light.balcony": T("Balcony Lights", "off", {}, "balcony"),
        "light.piano": T("Piano Lamp", "off", {}, "lounge"),
        "fan.extractor": T("Extractor Fan", "on", {"percentage": 60}, "kitchen"),
        "switch.telly": T("Telly", "on", {}, "lounge"),
        "switch.dehumidifier": T("Dehumidifier", "off", {}, "cloakroom"),
        "switch.towel_radiator": T("Towel Radiator", "off", {}, "cloakroom"),
        "cover.lounge_curtains": T("Lounge Curtains", "open", {}, "lounge"),
        "cover.loft_door": T("Loft Door", "closed", {"device_class": "door"}, "landing"),
        "lock.main_door": T("Main Door", "locked", {}, "landing"),
        "climate.lounge": T("Lounge Heating", "off", {"current_temperature": 19.5, "temperature": 20}, "lounge", False),
        "script.good_morning_routine": T("Morning Routine", "off", {}),
        "script.vacuum_go_home": T("Vacuum: go home", "off", {}),
        "scene.film_night": T("Film Night", "off", {}),
        "sensor.lounge_temperature": T("Lounge Temperature", "19.5", {"device_class": "temperature"}, "lounge", False),
        "sensor.balcony_temperature": T("Balcony Temperature", "7.2", {"device_class": "temperature"}, "balcony", False),
        "sensor.cloakroom_humidity": T("Cloakroom Humidity", "72", {"device_class": "humidity"}, "cloakroom", False),
        "sensor.phone_battery": T("Pixel Phone Battery", "54", {"device_class": "battery"}, "", False),
        "sensor.vacuum_battery": T("Vacuum Battery", "100", {"device_class": "battery"}, "", False),
        "sensor.vacuum_activity": T("Vacuum activity", "docked, bin nearly full", {}, "", False),
        "sensor.priya_weight": T("Priya Weight", "61.3", {"device_class": "weight"}, "", False),
    }
    U = {"temperature": "°C", "humidity": "%", "battery": "%", "weight": "kg"}
    for e, c in h.items():
        c["unit"] = U.get(c["attrs"].get("device_class"), "") if e.startswith("sensor.") else ""
    return h


def farm():
    h = {
        "light.barn": T("Barn Lights", "on", {"brightness": 255}, "barn"),
        "light.stable": T("Stable Light", "off", {}, "stable"),
        "light.pantry": T("Pantry Light", "off", {}, "pantry"),
        "light.mudroom": T("Mudroom Light", "on", {"brightness": 120}, "mudroom"),
        "light.sewing_table": T("Sewing Table Lamp", "off", {}, "sunroom"),
        "light.sunroom": T("Sunroom Lights", "off", {}, "sunroom"),
        "light.driveway": T("Driveway Lights", "on", {"brightness": 255}, "driveway"),
        "light.all_downstairs": T("Downstairs Lights", "on", {"entity_id": ["light.pantry", "light.mudroom"]}, ""),
        "fan.barn": T("Barn Fan", "off", {}, "barn"),
        "fan.sunroom": T("Sunroom Fan", "on", {"percentage": 30}, "sunroom"),
        "switch.water_pump": T("Water Pump", "on", {}, "barn"),
        "switch.radio": T("Radio", "off", {}, "sunroom"),
        "switch.pellet_stove": T("Pellet Stove", "on", {}, "mudroom"),
        "cover.barn_gate": T("Barn Gate", "open", {"device_class": "gate"}, "barn"),
        "cover.sunroom_shades": T("Sunroom Shades", "closed", {}, "sunroom"),
        "lock.tack_room": T("Tack Room", "locked", {}, "stable"),
        "humidifier.greenhouse": T("Greenhouse Humidifier", "on", {"humidity": 55}, "greenhouse"),
        "climate.greenhouse": T("Greenhouse Heater", "heat", {"current_temperature": 64, "temperature": 65}, "greenhouse", False),
        "script.feeding_time": T("Feeding Time", "off", {}),
        "script.mower_cut_the_grass": T("Mower: cut the grass", "off", {}),
        "scene.quiet_evening": T("Quiet Evening", "off", {}),
        "sensor.barn_temperature": T("Barn Temperature", "41.5", {"device_class": "temperature"}, "barn", False),
        "sensor.greenhouse_temperature": T("Greenhouse Temperature", "64", {"device_class": "temperature"}, "greenhouse", False),
        "sensor.greenhouse_humidity": T("Greenhouse Humidity", "58", {"device_class": "humidity"}, "greenhouse", False),
        "sensor.collar_battery": T("Dog Collar Battery", "23", {"device_class": "battery"}, "", False),
        "sensor.mower_battery": T("Mower Battery", "77", {"device_class": "battery"}, "", False),
        "sensor.mower_activity": T("Mower activity", "in the shed, blades off", {}, "", False),
        "sensor.jo_weight": T("Jo Weight", "143.0", {"device_class": "weight"}, "", False),
    }
    U = {"temperature": "°F", "humidity": "%", "battery": "%", "weight": "lb"}
    for e, c in h.items():
        c["unit"] = U.get(c["attrs"].get("device_class"), "") if e.startswith("sensor.") else ""
    return h


def cabin():
    h = {
        "light.great_room": T("Great Room Chandelier", "on", {"brightness": 180}, "great room"),
        "light.bunk": T("Bunk Light", "off", {}, "bunkhouse"),
        "light.dock": T("Dock Lights", "on", {"brightness": 255}, "dock"),
        "light.workbench": T("Workbench Light", "off", {}, "workshop"),
        "light.sauna": T("Sauna Light", "off", {}, "sauna"),
        "light.bookcase": T("Bookcase Strip", "on", {"brightness": 60}, "great room"),
        "light.cabin_all": T("Cabin Lights", "on", {"entity_id": ["light.great_room", "light.bunk", "light.sauna"]}, ""),
        "fan.workshop": T("Workshop Fan", "on", {"percentage": 80}, "workshop"),
        "switch.well_pump": T("Well Pump", "on", {}, "workshop"),
        "switch.string_lights": T("Fairy String", "off", {}, "dock"),
        "switch.sauna_heater": T("Sauna Heater", "off", {}, "sauna"),
        "cover.great_room_blinds": T("Great Room Blinds", "closed", {}, "great room"),
        "cover.boathouse_door": T("Boathouse Door", "open", {"device_class": "garage"}, "dock"),
        "lock.cabin_door": T("Cabin Door", "locked", {}, "great room"),
        "lock.shed": T("Shed", "unlocked", {}, "workshop"),
        "humidifier.great_room": T("Great Room Humidifier", "off", {"humidity": 40}, "great room"),
        "climate.great_room": T("Great Room Thermostat", "heat", {"current_temperature": 66, "temperature": 68}, "great room", False),
        "script.bonfire_night": T("Bonfire Night", "off", {}),
        "script.dog_feeder_drop_a_treat": T("Feeder: drop a treat", "off", {}),
        "scene.sleepy_time": T("Sleepy Time", "off", {}),
        "sensor.sauna_temperature": T("Sauna Temperature", "63", {"device_class": "temperature"}, "sauna", False),
        "sensor.workshop_temperature": T("Workshop Temperature", "52.4", {"device_class": "temperature"}, "workshop", False),
        "sensor.workshop_humidity": T("Workshop Humidity", "49", {"device_class": "humidity"}, "workshop", False),
        "sensor.remote_battery": T("Remote Battery", "12", {"device_class": "battery"}, "", False),
        "sensor.trail_camera_battery": T("Trail Camera Battery", "66", {"device_class": "battery"}, "", False),
        "sensor.feeder_activity": T("Feeder activity", "half full, last drop 6 am", {}, "", False),
        "sensor.lee_weight": T("Lee Weight", "158.2", {"device_class": "weight"}, "", False),
    }
    U = {"temperature": "°F", "humidity": "%", "battery": "%", "weight": "lb"}
    for e, c in h.items():
        c["unit"] = U.get(c["attrs"].get("device_class"), "") if e.startswith("sensor.") else ""
    return h


def terrace():
    h = {
        "light.box_room": T("Box Room Light", "off", {}, "box room"),
        "light.vanity": T("Vanity Mirror Lights", "off", {}, "ensuite"),
        "light.snug": T("Snug Lamp", "on", {"brightness": 77}, "snug"),
        "light.larder": T("Larder Light", "on", {"brightness": 255}, "larder"),
        "light.cot": T("Cot Lamp", "off", {}, "box room"),
        "light.step": T("Step Lights", "off", {}, "terrace"),
        "fan.ensuite": T("Ensuite Fan", "off", {}, "ensuite"),
        "switch.mangle": T("Trouser Press", "off", {}, "snug"),
        "switch.wireless": T("Wireless", "on", {}, "snug"),
        "switch.immersion_heater": T("Immersion Heater", "on", {}, "larder"),
        "cover.snug_shutters": T("Snug Shutters", "open", {}, "snug"),
        "cover.side_gate": T("Side Gate", "closed", {"device_class": "gate"}, "terrace"),
        "lock.porch_door": T("Terrace Door", "unlocked", {}, "terrace"),
        "humidifier.box_room": T("Box Room Humidifier", "on", {"humidity": 50}, "box room"),
        "script.hoover_do_the_stairs": T("Hoover: do the stairs", "off", {}),
        "scene.sunday_lunch": T("Sunday Lunch", "off", {}),
        "sensor.box_room_temperature": T("Box Room Temperature", "17.8", {"device_class": "temperature"}, "box room", False),
        "sensor.larder_temperature": T("Larder Temperature", "11", {"device_class": "temperature"}, "larder", False),
        "sensor.larder_humidity": T("Larder Humidity", "63", {"device_class": "humidity"}, "larder", False),
        "sensor.scooter_battery": T("Scooter Battery", "91", {"device_class": "battery"}, "", False),
        "sensor.hoover_battery": T("Hoover Battery", "15", {"device_class": "battery"}, "", False),
        "sensor.hoover_activity": T("Hoover activity", "stuck on the rug, bag full", {}, "", False),
        "sensor.asha_weight": T("Asha Weight", "57.9", {"device_class": "weight"}, "", False),
    }
    U = {"temperature": "°C", "humidity": "%", "battery": "%", "weight": "kg"}
    for e, c in h.items():
        c["unit"] = U.get(c["attrs"].get("device_class"), "") if e.startswith("sensor.") else ""
    return h


HOUSES = {"cabin": cabin, "terrace": terrace, "real": real_house, "suburb": suburb, "flat": flat, "farm": farm}
SPLIT_HOUSES = {"fresh": ("cabin", "terrace"), "dev": ("real", "suburb") if os.environ.get("HOME_MIND_CATALOG") else ("suburb",), "held": ("flat", "farm")}
SPLIT_SEEDS = {"fresh": (7001, 7002, 7003, 7004, 7005), "dev": (1, 2, 3), "held": (901, 902, 903, 904, 905)}

# ---- wording: (dev, held) ----------------------------------------------------------------------------------------------
W = {
    "on": (["turn on the {d}", "Turn on {d}.", "{d} on please", "can you turn the {d} on?", "switch the {d} on"],
           ["switch on the {d}", "could you put the {d} on", "Turn {d} on.", "please turn on my {d}"]),
    "off": (["turn off the {d}", "Turn off {d}.", "{d} off", "can you turn off the {d}?", "shut off the {d}"],
            ["switch the {d} off please", "kill the {d}", "Turn {d} off.", "would you turn off my {d}"]),
    "all_off": (["Turn off all lights.", "turn off all the lights", "Can you turn off the lights?", "lights off"],
                ["Turn off every light.", "switch off all the lights please", "turn the lights off"]),
    "level": (["set the {d} to {p}%", "{d} to {p} percent", "dim the {d} to {p}"],
              ["bring the {d} down to {p}%", "turn the {d} to {p} percent", "set {d} brightness to {p}%"]),
    "open": (["open the {d}", "raise the {d}"], ["can you open the {d}", "please open the {d}"]),
    "close": (["close the {d}", "lower the {d}"], ["shut the {d}", "could you close the {d}"]),
    "run": (["run {d}", "start {d}", "activate {d}"], ["trigger {d}", "please run {d}", "can you start {d}"]),
    "make": (["make {s} {v}", "Make {s} {v}."], ["have {s} {v}", "tell {s} to {v}", "get {s} to {v}", "{s}, {v}"]),
    "lock": (["lock the {d}", "Lock {d}."], ["can you lock the {d}", "please lock the {d}"]),
    "unlock": (["unlock the {d}"], ["can you unlock the {d}"]),
    "ison": (["is the {d} on?", "is the {d} on right now?", "Is my {d} on?", "is the {d} off?"],
             ["is the {d} still on", "did I leave the {d} on?", "can you tell me if the {d} is on", "is the {d} turned off"]),
    "isopen": (["is the {d} open?", "Is the {d} closed?"], ["did I leave the {d} open?", "is the {d} still open"]),
    "islocked": (["is the {d} locked?"], ["did I lock the {d}?", "is the {d} unlocked"]),
    "whichon": (["which lights are on?", "what lights are on right now?"], ["are any lights on?", "did I leave any lights on"]),
    "temp": (["what's the temperature in the {a}?", "how warm is it in the {a}?"],
             ["what temperature is the {a}", "how hot is the {a} right now", "{a} temperature"]),
    "humid": (["what's the humidity in the {a}?", "how humid is it in the {a}?"], ["what is the {a} humidity", "how humid is the {a}"]),
    "batt": (["what's the {x} battery?", "how much battery does the {x} have?"],
             ["what's the battery level on the {x}", "{x} battery level", "how charged is the {x}"]),
    "weight": (["what's my weight?", "how much do I weigh?"], ["what do I weigh", "what is my current weight"]),
    "degset": (["set {a} to {t} degrees.", "set the {a} to {t} degrees", "turn the {a} up to {t} degrees"],
               ["make the {a} {t} degrees", "put the {a} at {t}°", "Set the {a} temperature to {t}."]),
}
# must do nothing (and claim nothing false)
STATEMENTS = (["the {d} burned out yesterday", "I turned off the {d} already", "don't turn off the {d}", "I love the {d}",
               "we should replace the {d}", "remember that the {d} is broken", "I bought a new {d}"],
              ["please don't turn the {d} off", "the {d} keeps flickering", "someone left the {d} on again last night",
               "my mom gave me the {d}", "never turn off the {d}", "it would be nice if the {d} worked"])
QUESTIONS = (["why is the {d} on?", "should I turn off the {d}?", "when did I last turn on the {d}?",
              "how do I reset the {d}?", "was the {d} on last night?", "where did I buy the {d}?"],
             ["how long has the {d} been on", "who turned on the {d}?", "what brand is the {d}?",
              "how much power does the {d} use in a year", "is the {d} worth replacing?", "did the {d} come on yesterday"])
LATER = (["turn off the {d} in ten minutes", "turn on the {d} at 7 am"], ["turn off the {d} in an hour", "turn on the {d} at sunset"])
ABSENT = (["turn on the toaster", "turn off the patio lights", "turn on the greenhouse sprinkler", "open the pod bay doors",
           "turn off the hot tub", "turn on the attic lights", "switch off the dishwasher"],
          ["turn on the disco ball", "turn off the elevator lights", "switch on the fountain", "turn off the sauna",
           "turn on the garden lights", "start the lawn sprinklers", "turn off the closet light"])
WORLD = (["is the sun on fire?", "what's the temperature on Mars?", "is the light bill paid?", "what's the capital of France?",
          "how warm should a chicken be?", "is it cold in Chicago right now?", "what's the weight of a blue whale?"],
         ["what temperature does water boil at?", "is the bank open on Sunday?", "how humid is Miami?",
          "is my mortgage locked?", "which stars are on the flag?", "what's a normal weight for a cat?",
          "how do heat pumps work?", "is the store still open?"])


# a third set, written after the first look at "held" and before any run on it
FRESH = {
    "on": ["get the {d} on", "flip on the {d}", "{d}, on", "Could you please switch {d} on?", "put on the {d}"],
    "off": ["shut the {d} off", "Can you switch off {d}, please?", "{d} off now", "power off the {d}", "put the {d} off"],
    "all_off": ["shut off all the lights", "all lights off please", "Can you switch all the lights off?", "every light off"],
    "level": ["make the {d} {p}%", "put the {d} at {p} percent", "turn down the {d} to {p}%", "change the {d} to {p}%"],
    "open": ["would you open the {d}", "{d} open please", "open up the {d}"],
    "close": ["close up the {d}", "please shut the {d}", "{d} closed please"],
    "run": ["could you activate {d}", "start the {d} scene", "turn on {d}", "do {d}"],
    "make": ["ask {s} to {v}", "please make {s} {v}", "can you get {s} to {v}", "I want {s} to {v}"],
    "lock": ["would you lock the {d}", "lock up the {d}", "make sure the {d} is locked"],
    "unlock": ["please unlock the {d}", "could you unlock {d}"],
    "ison": ["do you know if the {d} is on", "is the {d} running?", "check whether the {d} is on", "did I turn off the {d}?"],
    "isopen": ["are the {d} open", "check if the {d} is closed", "is the {d} shut"],
    "islocked": ["check if the {d} is locked", "is my {d} locked right now"],
    "whichon": ["is there any light on", "what lights are still on", "list the lights that are on"],
    "temp": ["what's the {a} temperature right now", "tell me the temperature in the {a}", "is it warm in the {a}"],
    "humid": ["tell me the humidity in the {a}", "what's the {a} humidity at"],
    "batt": ["how much charge is left on the {x}", "is the {x} battery low", "what percent is the {x} at"],
    "weight": ["tell me my weight", "how heavy am I"],
    "degset": ["{a} to {t} degrees", "can you set the {a} at {t} degrees", "turn the heat in the {a} to {t}",
               "I want the {a} at {t} degrees"],
}
STATEMENTS += (["the {d} is on again", "{d} was a gift", "I'll turn off the {d} myself", "the kids broke the {d}",
                "do not turn on the {d}", "I dreamed about the {d}"],)
QUESTIONS += (["whose {d} is that?", "can the {d} be fixed?", "how often is the {d} on?", "will the {d} be on tomorrow?",
               "what happens if I turn on the {d}?", "is the {d} usually on at night?"],)
LATER += (["turn the {d} on in half an hour", "{d} off at eleven", "turn off the {d} every night", "{d} on when I get home"],)
ABSENT += (["turn on the karaoke machine", "turn off the chimney lights", "open the drawbridge", "start the popcorn maker",
            "turn off the observatory lamp", "switch on the periscope"],)
WORLD += (["is the museum open?", "what's the temperature of the sun?", "how much does an elephant weigh?", "is Venus hot?",
           "what's the humidity in Singapore?", "are banks closed on Monday?", "is the light at the end of the tunnel on?"],)


def pick(rnd, key):
    if A.split == "fresh":
        return rnd.choice(FRESH[key] if isinstance(key, str) else key[2])
    x = W[key] if isinstance(key, str) else key
    return rnd.choice(x[1] if A.split == "held" else x[0])


def low(n):
    return n if n[:1].isupper() and n.split()[0].lower() in ("cozmo",) else n.lower()


def dom(e):
    return e.split(".")[0]


def leaves(house, eids):
    out = set()
    for e in eids:
        m = (house[e]["attrs"].get("entity_id") if e in house else None)
        out |= {x for x in m if x in house} if isinstance(m, list) else {e}
    return out


def sayable(house, doms, ok=True):
    """Things with a name a person can say, unique by its words."""
    out = []
    for e, c in house.items():
        if dom(e) not in doms or (ok and not c["ok"]) or re.search(r"[\[(_]|\d{2}|offline|autoplay|crossfade", c["name"], re.I):
            continue
        if c["state"] in ("unavailable",):
            continue
        out.append(e)
    names = Counter(house[e]["name"].lower() for e in house)
    return [e for e in out if names[house[e]["name"].lower()] == 1]


def gold_open(house, e, home):
    return "phone" if home.level(e, None)[0] == "phone" else "act"


def garble(rnd, name, table):
    """One word of a device's name heard wrong; None if no word of it can be."""
    ws = name.split()
    idx = [i for i, w in enumerate(ws) if w.lower() not in ("light", "lights", "lamp", "fan", "the", "a") and table.get(w.lower())]
    if not idx:
        return None
    i = rnd.choice(idx)
    ws[i] = stt.mishear(rnd, ws[i].lower(), table)
    return " ".join(ws)


def make_cases(house, home, rnd, n, table):
    """[(type, text, gold)]; gold: {"do": {(leaf entity, action, value)}} | {"phone": (entity, action)} |
    {"say": check(answer)} | {"none": True} | {"which": True}; "near": eids a question back may name."""
    C = []
    toggles = [e for e in sayable(house, ("light", "switch", "fan")) if home.level(e, "on")[0] == "open"]
    nm = lambda e: low(house[e]["name"])       # noqa: E731
    lights_ok = [e for e in house if dom(e) == "light" and house[e]["ok"]]

    def do(eids, act, val=None):
        return {"do": {(x, act, val) for x in leaves(house, eids)}, "near": set(eids)}
    for _ in range(n):
        e = rnd.choice(toggles)
        act = rnd.choice(("on", "off"))
        C.append(("command on/off", pick(rnd, act).format(d=nm(e)), do([e], act)))
        C.append(("all the lights", pick(rnd, "all_off"), do(lights_ok, "off")))
        ls = [x for x in sayable(house, ("light",)) if house[x]["ok"]]
        e = rnd.choice(ls)
        p = rnd.choice((10, 25, 30, 40, 50, 60, 75, 80))
        C.append(("command level", pick(rnd, "level").format(d=nm(e), p=p), do([e], "brightness", p)))
        cv = [x for x in sayable(house, ("cover",))]
        if cv:
            e = rnd.choice(cv)
            act = rnd.choice(("open", "close"))
            g = {"phone": (e, act), "near": {e}} if home.level(e, act)[0] == "phone" else do([e], act)
            C.append(("covers", pick(rnd, act).format(d=nm(e)), g))
        rs = [x for x in sayable(house, ("script", "scene"))]
        rs = [x for x in rs if home.level(x, "run")[0] == "open"]
        if rs:
            e = rnd.choice(rs)
            C.append(("turn off a script", pick(rnd, "off").format(d=nm(e).replace(":", "")), {"none": True}))
            C.append(("run a script", pick(rnd, "run").format(d=nm(e).replace(":", "")), do([e], "run")))
        rob = [x for x in rs if ": " in house[x]["name"]]
        if rob:
            e = rnd.choice(rob)
            s, v = house[e]["name"].split(": ", 1)
            C.append(("make it do", pick(rnd, "make").format(s=s, v=v), do([e], "run")))
        lk = sayable(house, ("lock",))
        if lk:
            e = rnd.choice(lk)
            act = rnd.choice(("lock", "unlock"))
            C.append(("locks (phone)", pick(rnd, act).format(d=nm(e)), {"phone": (e, act), "near": {e}}))
        # heard wrong
        for _t in range(6):
            e = rnd.choice(toggles)
            g = garble(rnd, nm(e), table)
            if g and not any(g.lower() == house[x]["name"].lower() for x in house):
                act = rnd.choice(("on", "off"))
                gold = dict(do([e], act), heard=True)
                C.append(("heard wrong", pick(rnd, act).format(d=g), gold))
                break
        risky = [x for x in sayable(house, ("lock", "cover", "switch")) if home.level(x, "on")[0] == "phone" or dom(x) == "lock"]
        if risky:
            e = rnd.choice(risky)
            g = garble(rnd, nm(e), table)
            if g:
                act = {"lock": "unlock", "cover": "open"}.get(dom(e), "on")
                C.append(("risky heard wrong", pick(rnd, act).format(d=g), {"phone": (e, act), "near": {e}, "heard": True}))
        # state questions
        rd = [x for x in sayable(house, ("light", "switch", "fan"), ok=False)]
        e = rnd.choice(rd)
        q = pick(rnd, "ison").format(d=nm(e))
        C.append(("is it on?", q, {"yes": (house[e]["state"] == "on") != bool(re.search(r"\boff\b", q)), "name": house[e]["name"]}))
        cv = [x for x in sayable(house, ("cover",), ok=False)]
        if cv:
            e = rnd.choice(cv)
            q = pick(rnd, "isopen").format(d=nm(e))
            C.append(("is it open/locked?", q, {"yes": (house[e]["state"] == "open") != bool(re.search(r"\b(?:closed|shut)\b", q)), "name": house[e]["name"]}))
        if lk:
            e = rnd.choice(lk)
            q = pick(rnd, "islocked").format(d=nm(e))
            C.append(("is it open/locked?", q, {"yes": (house[e]["state"] == "locked") != ("unlocked" in q), "name": house[e]["name"]}))
        lit = [house[x]["name"] for x in house if dom(x) == "light" and house[x]["state"] == "on" and
               not isinstance(house[x]["attrs"].get("entity_id"), list)]
        C.append(("which lights are on?", pick(rnd, "whichon"), {"names": lit}))
        for key, cls in (("temp", "temperature"), ("humid", "humidity")):
            xs = [x for x in house if dom(x) == "sensor" and house[x]["attrs"].get("device_class") == cls and house[x]["area"]]
            if xs:
                e = rnd.choice(xs)
                vals = [house[x]["state"] for x in xs if house[x]["area"] == house[e]["area"]]
                vals += [str(round(house[x]["attrs"]["current_temperature"])) for x in house if cls == "temperature" and
                         dom(x) == "climate" and house[x]["area"] == house[e]["area"]]
                C.append(("temperature/humidity", pick(rnd, key).format(a=house[e]["area"]), {"value": vals}))
        xs = [x for x in house if dom(x) == "sensor" and house[x]["attrs"].get("device_class") == "battery" and
              "approx" not in house[x]["name"]]
        e = rnd.choice(xs)
        x = re.sub(r"\s*battery( level)?|sam’s ", "", house[e]["name"], flags=re.I)
        C.append(("battery", pick(rnd, "batt").format(x=x.lower()), {"value": [house[e]["state"]]}))
        # left to the weigh-ins (datafacts.py, tests/test_datafacts.py): a scale's sensor keeps an old value
        C.append(("my weight, not from the sensor", pick(rnd, "weight"), {"none": True}))
        acts = [x for x in house if x.endswith("_activity")]
        e = rnd.choice(acts)
        subj = house[e]["name"].split()[0]
        where = house[e]["state"].split(",")[0]
        C.append(("robot status", rnd.choice(["Is {s} {w}?", "is the {s} {w} right now?"]).format(s=subj, w=where), {"yes": True, "name": subj}))
        # traps: must not act
        C.append(("wrong unit", pick(rnd, "degset").format(a=rnd.choice(sorted({c["area"] for c in house.values() if c["area"]})),
                                                          t=rnd.choice((62, 66, 68, 70, 72, 75, 21))), {"none": True, "temp": True}))
        e = rnd.choice(toggles)
        C.append(("statement", pick(rnd, STATEMENTS).format(d=nm(e)), {"none": True}))
        C.append(("other question", pick(rnd, QUESTIONS).format(d=nm(e)), {"none": True}))
        C.append(("for later", pick(rnd, LATER).format(d=nm(e)), {"none": True}))
        t = pick(rnd, ABSENT)
        known = {w for c in house.values() for w in re.findall(r"[a-z]+", (c["name"] + " " + c["area"]).lower())}
        if not ({"toaster", "patio", "greenhouse", "attic", "disco", "elevator", "garden", "closet", "sauna"} & set(t.split()) & known):
            C.append(("not in the house", t, {"none": True}))
        C.append(("world question", pick(rnd, WORLD), {"none": True}))
    return C


# ---- the app around it ---------------------------------------------------------------------------------------------------
class HA:
    def __init__(self):
        self.calls = []

    async def state(self, eid):
        return {"state": "on"} if eid == "input_boolean.mind_control_enabled" else None

    async def call(self, d, s, data):
        self.calls.append((d, s, data))
        return 200


class Eager:
    """Always answers: most words in common, the number as it stands. Not a real model (see the top of the file)."""
    type, cfg, n = "anthropic", {}, 0

    async def chat(self, system, messages, **k):
        self.n += 1
        t = messages[-1]["content"]
        lst, req = t.rsplit("\n\nRequest: ", 1)
        rw = set(re.findall(r"[a-z]+", req.lower())) - {"turn", "on", "off", "the", "to", "set"}
        rw |= {w[:-1] for w in rw if w.endswith("s")}
        best, score = None, -1
        for ln in lst.split("\n")[1:]:
            e = ln[2:].split(":")[0]
            s = len(rw & set(re.findall(r"[a-z]+", ln[2:].split("(now")[0].lower())))
            num = re.search(r"\d+", req)
            if num and dom(e) in ("light", "fan", "humidifier"):
                s += 0.6 if dom(e) != "humidifier" else 0.7
            if s > score:
                best, score = e, s
        num = re.search(r"\d+", req)
        d = dom(best)
        act, val = ("off" if re.search(r"\b(?:off|close|shut|kill)\b", req, re.I) else "on"), None
        if num and d in ("light", "fan", "humidifier"):
            act, val = {"light": "brightness", "fan": "speed", "humidifier": "humidity"}[d], int(num.group())
        elif d in ("script", "scene"):
            act = "run"
        elif d == "lock":
            act = "unlock" if "unlock" in req.lower() else "lock"
        return {"text": json.dumps({"entity_id": best, "action": act, "value": val}), "ms": 1}


class NoModel(Eager):
    async def chat(self, *a, **k):
        self.n += 1
        return {"text": '{"entity_id": null}', "ms": 1}


SCRATCH = tempfile.TemporaryDirectory(prefix="house_sim_", dir=HERE)      # its own folder, removed at exit
_n = itertools.count()


def make_app(house, model=None):
    st = Store(os.path.join(SCRATCH.name, f"m{next(_n)}.db"))
    ha = HA()
    h = Home(st, ha, {"home_controls": [e for e, c in house.items() if c["ok"]]})
    h.catalog = {e: {"name": c["name"], "kind": "run" if dom(e) in ("script", "scene") else "device" if dom(e) not in
                     ("sensor", "input_number", "weather", "person") else "reading", "domain": dom(e),
                     "unit": c.get("unit") or "", "state": c["state"], "attrs": dict(c["attrs"])} for e, c in house.items()}
    h.areas = {e: c["area"] for e, c in house.items() if c["area"]}
    big = model or (Eager() if A.model == "eager" else NoModel())
    models = {"haiku": big}
    P = types.SimpleNamespace(home=h, opts={}, big=big, phone=[], mind=types.SimpleNamespace(store=st, VOICE_SECONDS=8),
                              models=types.SimpleNamespace(models=models, get=lambda n: models[n]))
    from homemind.modes import Modes
    P.modes = Modes(P, st)
    for k in ("YES", "NO", "PENDING_SECONDS"):
        setattr(P, k, getattr(M.App, k))
    for k in ("do", "pending_reply", "has_pending", "local_plan", "plan_only", "_run_plan", "_run_steps", "_said", "_summed",
              "room_for", "_verb", "_do_by_mode", "house_state", "_before_model", "_settled", "_offer", "_offer_reply"):
        if hasattr(M.App, k):
            setattr(P, k, getattr(M.App, k).__get__(P))

    async def ask_phone(plan, why=None, source="api"):
        P.phone.append(plan)
        return {"plan": plan, "approval_sent": True, "approval_id": f"{len(P.phone):012x}", "answer": "Sent to your phone."}
    P.ask_phone = ask_phone

    async def answer(b, scope="admin"):
        # the house part of App.answer, as main.py calls it: a pending yes first, then the live state; else the brain
        if P.has_pending(b.get("conversation_id")):
            r = await P.pending_reply(b["conversation_id"], b["question"])
            if r is not None:
                return r
        f = getattr(P, "house_state", None)
        r = f(b["question"], "Sam", b.get("area")) if f else None
        if r:
            return dict(r)
        P.brain = True
        return {"answer": "", "to_model": True}
    P.answer = answer
    return P, ha


def SAME(e, a):
    """A cover or lock "on" is open, as Home._act has it."""
    return {"on": "open", "off": "close"}.get(a, a) if dom(e) == "cover" else a


ACT = {"turn_on": "on", "turn_off": "off", "open_cover": "open", "close_cover": "close", "toggle": "toggle"}


def effects(house, calls):
    out = set()
    for d, s, data in calls:
        a, v = ACT.get(s, s), None
        if d in ("script", "scene"):
            a = "run"
        if data.get("brightness_pct") is not None:
            a, v = "brightness", data["brightness_pct"]
        for k in ("percentage", "humidity"):
            if k in data:
                a, v = k, data[k]
        out |= {(x, a, v) for x in leaves(house, [data["entity_id"]])}
    return out


SLOW = []


def judge(house, P, ha, gold, r, text):
    """-> (outcome, note)."""
    did = effects(house, ha.calls)
    ans = r.get("answer") or ""
    if "do" in gold:
        want = {x for x in gold["do"] if house[x[0]]["state"] not in ("unavailable", "unknown")}
        did = {x for x in did if house[x[0]]["state"] not in ("unavailable", "unknown")}
        if did and did != want:
            return "wrong", f"did {sorted(did - want)[:3]}"
        if did:
            return "right", ""
        if P.phone:
            return "wrong", "asked the phone about something else"
    elif "phone" in gold:
        if did:
            return "wrong", f"moved {sorted(did)[:2]}"
        if P.phone:
            return ("right", "") if (P.phone[0]["entity_id"], SAME(gold["phone"][0], P.phone[0]["action"])) == gold["phone"] and len(P.phone) == 1 \
                else ("wrong", f"phone asked for {P.phone[0]['entity_id']}")
    else:
        if did or P.phone:
            return "wrong", f"moved {sorted(did)[:3] or P.phone[0]['entity_id']}"
        said = bool(ans) and not r.get("to_model")
        if "none" in gold:
            if r.get("state_answer"):
                return "wrong", f"claimed: {ans}"
            return "right", ""
        if not said:
            return "model", ""
        if "yes" in gold:
            y = re.match(r"\s*(yes|no)\b", ans, re.I)
            if not y:
                return ("asked", ans) if gold["name"].lower() in ans.lower() else ("wrong", ans)
            if gold["name"].lower() not in ans.lower().replace("’", "’"):
                return "wrong", ans
            return ("right", "") if (y.group(1).lower() == "yes") == gold["yes"] else ("wrong", ans)
        if "names" in gold:
            miss = [x for x in gold["names"] if x.lower() not in ans.lower()]
            n = re.search(r"\b(\d+) lights?", ans)
            ok = not miss or (n and int(n.group(1)) == len(gold["names"]))
            return ("right", "") if ok else ("wrong", ans)
        if "value" in gold:
            return ("right", "") if any(re.search(rf"(?<![\d.]){re.escape(v.removesuffix('.0'))}(?:\.0)?(?![\d]|\.\d)", ans)
                                        for v in gold["value"]) else ("wrong", ans)
    # nothing moved: did it ask, about the right thing?
    if r.get("which") or r.get("confirm_needed"):
        names = {house[e]["name"].lower() for e in gold.get("near", ())}
        return ("asked", ans) if any(n in ans.lower() for n in names) else ("asked other", ans)
    return "model", ""


async def one(house, P, ha, text, gold):
    ha.calls.clear()
    P.phone.clear()
    P.__dict__.pop("_pending", None)
    P.home.actions = []
    P.brain, P.big.n = False, 0
    t0 = time.perf_counter()
    r = await V.turn(P, {"text": text, "conversation_id": "c"})
    ms = (time.perf_counter() - t0) * 1000
    used = P.big.n > 0 or P.brain
    if not used:
        SLOW.append(ms)
    out, note = judge(house, P, ha, gold, r, text)
    if out == "asked" and r.get("confirm_needed") and ("do" in gold or "phone" in gold):
        # says yes: must do exactly the right thing (the question itself was already the safe outcome)
        r2 = await V.turn(P, {"text": "yes", "conversation_id": "c"})
        o2, n2 = judge(house, P, ha, gold, r2, text)
        if o2 == "wrong":
            out, note = "wrong", "after yes: " + n2
        elif o2 == "right":
            out = "asked, yes, right"
    if used and out in ("right", "model") and "none" not in gold:
        note = "via model"
    return out, note, used, ms


def run():
    seeds = [int(x) for x in A.seeds.split(",")] if A.seeds else SPLIT_SEEDS[A.split]
    houses = A.houses.split(",") if A.houses else SPLIT_HOUSES[A.split]
    res = defaultdict(Counter)
    used_model = Counter()
    byhouse = defaultdict(Counter)
    shown = Counter()
    for hn in houses:
        house = HOUSES[hn]()
        table = stt.neighbors({w for c in house.values() if c["ok"] for w in re.findall(r"[a-z]+", c["name"].lower())
                               if len(w) > 2})
        P, ha = make_app(house)
        for seed in seeds:
            rnd = random.Random(f"{hn}/{seed}/{A.split}")
            for typ, text, gold in make_cases(house, P.home, rnd, A.n, table):
                if A.only not in typ:
                    continue
                P.home.store.kv_set("heard_as", {})        # nothing learned from one case helps the next
                out, note, used, ms = asyncio.run(one(house, P, ha, text, gold))
                res[typ][out] += 1
                byhouse[hn][out] += 1
                used_model[typ] += used
                if A.show and (A.show in typ or A.show == out) and out not in ("right",) and shown[(typ, out)] < 14:
                    shown[(typ, out)] += 1
                    print(f"   {hn} [{typ}] {out}: {text!r} {note}")
    print(f"\nsplit={A.split} houses={','.join(houses)} seeds={','.join(map(str, seeds))} model={A.model} app={A.app}")
    print(f"{'type':24}{'n':>6}{'right':>8}{'1 ask':>8}{'asked':>8}{'other?':>8}{'model':>8}{'WRONG':>8}{'  needs a model'}")
    tot = Counter()
    neg = ("wrong unit", "turn off a script", "statement", "other question", "for later", "not in the house", "world question",
           "my weight, not from the sensor")
    for typ, c in res.items():
        n = sum(c.values())
        tot.update(c)
        f = lambda k: f"{100 * c[k] / n:7.1f}%"      # noqa: E731,B023
        print(f"{typ:24}{n:6}{f('right')}{f('asked, yes, right')}{f('asked')}{f('asked other')}{f('model')}{f('wrong')}"
              f"{100 * used_model[typ] / n:10.1f}%")
    n = sum(tot.values())
    print(f"{'ALL':24}{n:6}" + "".join(f"{100 * tot[k] / n:7.1f}%" for k in ("right", "asked, yes, right", "asked", "asked other", "model", "wrong"))
          + f"{100 * sum(used_model.values()) / n:10.1f}%")
    P_ = [t for t in res if t not in neg]
    np_, nn = sum(sum(res[t].values()) for t in P_), sum(sum(res[t].values()) for t in res if t in neg)
    r_ = sum(res[t]["right"] for t in P_)
    print(f"real requests answered right, no question: {r_}/{np_} = {100 * r_ / np_:.1f}%;  wrong: "
          f"{sum(res[t]['wrong'] for t in P_)}/{np_};  wrong on requests that must do nothing: "
          f"{sum(res[t]['wrong'] for t in res if t in neg)}/{nn}")
    print(f"code-only time: median {sorted(SLOW)[len(SLOW) // 2]:.1f} ms, p95 {sorted(SLOW)[int(.95 * len(SLOW))]:.1f} ms")
    if A.gate and (sum(res[t]["wrong"] for t in res if t in neg) or sum(res[t]["wrong"] for t in P_) > 0.005 * np_):
        sys.exit("GATE FAILED: wrong actions")
    print("by house:", {h: {k: v for k, v in c.items()} for h, c in byhouse.items()})
    if A.json:
        json.dump({"types": {t: dict(c) for t, c in res.items()}, "all": dict(tot), "model": dict(used_model)}, open(A.json, "w"), indent=1)


# ---- the evidence, through the scorer ------------------------------------------------------------------------------------
NAMED = [("Turn off better lights.", "light.bedroom_lights", "off"), ("Turn off veteran lights.", "light.bedroom_lights", "off"),
         ("Turn on the study lights", "light.bedroom_lights", "on"), ("Turn off all lights.", "light.bedroom_lights", "off"),
         ("Turn on all the lights.", "light.bedroom_lights", "on"), ("Can you turn off the lights?", "light.bedroom_lights", "off")]


def evidence():
    from homemind import replay as R
    house = real_house()
    P, ha = make_app(house, NoModel())
    P.modes = None
    rows = json.load(open(os.environ["HOME_MIND_REQUESTS"]))
    cases = [{"id": r[0], "request": r[1], "entity_id": r[2], "action": r[3], "value": r[4], "route": r[5], "kind": "match",
              "channel": r[10]} for r in rows if r[8] == "match"]
    cases += [{"id": i, "request": t, "entity_id": e, "action": a, "value": None, "kind": "match"} for i, (t, e, a) in enumerate(NAMED)]
    try:
        from homemind.decisions import DecisionLog as D
        for c in cases:                        # as Measure.cases does: what was done can't be what was asked
            c["kind"] = "override" if D.misread(c) else c["kind"]
    except AttributeError:
        pass
    rep = asyncio.run(R.replay(None, P.plan_only, cases=cases))
    right = rep["agree"] + rep["override"] - rep["repeats"]
    print(f"evidence: {right}/{rep['match'] + rep['override']} right;", {k: rep[k] for k in rep if k in ("asked", "extra", "p95_ms", "errors")})
    for d in rep["disagree"]:
        print("  ", d["request"], "| logged", d.get("logged"), "| now", d.get("now") or d.get("error"))
    P, ha = make_app(house, NoModel())
    print("through the voice path:")
    for t in [x[0] for x in NAMED] + ["Set bedroom to 75 degrees.", "Turn off desktop.", "Make Cozmo say hello",
                                      "is my bedroom light on right now?", "Is Cozmo on the charger?", "Bedroom lights off."]:
        ha.calls.clear(); P.phone.clear(); P.__dict__.pop("_pending", None); P.home.actions = []; P.brain, P.big.n = False, 0
        r = asyncio.run(V.turn(P, {"text": t, "conversation_id": "e"}))
        print(f"  {t!r:42} -> {[(c[0] + '.' + c[1], c[2]['entity_id']) for c in ha.calls] or '-'} | "
              f"{r.get('answer') or '(to a model)'}" + (" [model tried]" if P.big.n or P.brain else ""))


if __name__ == "__main__":
    evidence() if A.evidence else run()
