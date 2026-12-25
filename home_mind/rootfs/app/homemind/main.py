"""Home Mind server: web UI (through HA ingress), REST API, MCP endpoint, and background upkeep."""
import asyncio
import json
import logging
import math
import os
import random
import re
import secrets
import time
import urllib.parse
from datetime import date, datetime, timedelta

from aiohttp import web

from .comfort import Comfort
from .control import Control, quiet_window
from .body import Body
from .home import Home, plan_action
from .approval import Approvals
from .automations import Engine
from .journal import Journal
from .calendars import Calendars
from .wakealarm import WakeAlarm
from .morning import Morning
from .evening import Evening
from .overnight import ConvLog, Overnight
from .pantry import Pantry
from .fitness import Fitness
from .phrasebook import Phrasebook
from .persona import Persona
from . import briefs, freeze
from . import nutrition
from .patterns import FACTOR, Patterns
from .knowledge import Knowledge
from .ha import HA
from .mcp import MCP
from .mind import Mind
from .models import ModelError, Models, default_model
from .suites import SUITE_INFO
from .updater import Updater
from .usage import Usage
from . import models as models_mod
from .version import VERSION

DATA = os.environ.get("HOME_MIND_DATA", "/data")


_NOUNS = {"light": "lights", "fan": "fans", "cover": "blinds", "switch": "switches", "lock": "locks",
          "media_player": "speakers", "humidifier": "humidifiers", "climate": "heaters"}   # "6 lights off"


def meal_time(when, now=None):
    """'8am', '8:30', '7:45 pm' or an ISO time -> a timestamp today (yesterday if that's still in the future);
    None for nothing or something unreadable."""
    if not when:
        return None
    now = now or datetime.now()
    w = str(when).strip().lower().replace(".", "")
    try:
        return datetime.fromisoformat(w).timestamp()
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", w)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if t > now:
        t -= timedelta(days=1)
    return t.timestamp()
PORT = int(os.environ.get("HOME_MIND_PORT", "8099"))
STOP_GRACE = 30                 # config.yaml timeout: seconds between SIGTERM and SIGKILL
REQUESTS_GRACE, TASKS_GRACE = 10, 10
INGRESS_IPS = {"172.30.32.2"}
HA_CORE_IP = "172.30.32.1"      # Home Assistant itself, as an add-on sees it (the bridge's webhook)
# events that carry what someone asked or wrote: not for a token tied to another person (#48)
PRIVATE_EVENTS = {"ask", "recall", "mdsync_edit", "forget_about", "feedback", "email", "revise", "remember", "browse"}
WEB = os.path.join(os.path.dirname(__file__), "web")
log = logging.getLogger("home_mind")

DEFAULTS = {"models": [{"name": "haiku", "type": "ha_ai_task", "entity_id": "ai_task.claude_ai_task"}],
            "update_url": "https://raw.githubusercontent.com/Yitz42/home-mind/main/packs/manifest.json",
            "auto_update_packs": True, "auto_test_hours": 0, "fade_days": 60, "log_level": "info", "comfort": True,
            "home": True, "home_controls": [], "home_fan_max": 100, "voice_heater": False, "house_log_days": 90,
            "fallback": ["haiku"], "voice_seconds": 8, "morning_time": "07:30", "morning_notify": "", "overnight_time": "03:00", "overnight_model": "",
            "overnight_enabled": True, "morning_enabled": True, "evening_enabled": True, "evening_time": "21:00",
            "evening_notify": "", "house_notices": True, "automation_pin": "", "people": [],
            "personal_rule": "first_person", "unknown_caller": "admin", "embed_model": "",
            "encrypt_secrets": False, "backup_target": "", "backup_url": "", "backup_user": "", "backup_password": "",
            "backup_passphrase": "", "backup_every_hours": 6, "backup_keep": 14, "backup_region": "",
            "learn_filing": True, "docs_folder": "/share/home-mind/docs", "obsidian": True, "homebox_url": "", "homebox_token": "",
            "ticktick_client_id": "", "ticktick_client_secret": "", "ticktick_redirect": "", "ticktick_reminders": True,
            "paperless_url": "", "paperless_token": "", "rerank_model": "", "librarian_model": "", "archivist_model": "", "control_model": "", "trainer_url": "", "trainer_token": "", "rule_planner": True,
            "markdown_folder": "", "markdown_minutes": 10, "compare_models": [], "compare_days": 0,
            "compare_suites": ["recall", "tricky", "hard"], "use_preferences": True, "label_url": "",
            "telegram_token": "", "telegram_chats": [], "web_search": "off", "web_search_url": "", "web_search_key": "",
            "email_host": "", "email_user": "", "email_password": "", "email_folder": "INBOX", "email_senders": [],
            "email_minutes": 10,
            "answer_edges": True, "answer_notes_first": False, "knowledge_wiki_cite_check": True,
            "events_keep_days": 90, "quiet_hours": True, "quiet_start": "22:00", "quiet_end": "07:00",
            "notify_daily_cap": 0, "checkin_old_facts": True, "checkin_after_days": 180,
            "overnight_structure": False, "phrasebook_grow": True, "persona_model": "", "away_alert_hours": 3, "router": True, "router_local": [], "router_cloud": [], "db_snapshots": 7,
            "calendar_quiet": ["calendar.hebcal_baltimore", "calendar.hebcal_baltimore_2", "calendar.hebcal_baltimore_3",
                               "calendar.jewish_holidays"]}


def load_options():
    path = os.environ.get("HOME_MIND_OPTIONS", os.path.join(DATA, "options.json"))
    opts = dict(DEFAULTS)
    try:
        with open(path) as f:
            opts.update({k: v for k, v in json.load(f).items() if v is not None})
    except (OSError, ValueError):
        pass
    return opts


def load_token():
    path = os.path.join(DATA, "token")
    try:
        with open(path) as f:
            t = f.read().strip()
            if t:
                return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    os.makedirs(DATA, exist_ok=True)
    with open(path, "w") as f:
        f.write(t)
    return t


def time_ask(app, b, res, t_ask, kind="ask"):
    """One answer's time in the decision log (GET /api/timing). fallback = another model than the usual first one
    answered, or none did: the first one is in the fallback list as well, so being on the list means nothing
    (90% of voice answers were counted as fallbacks when bolt, the first choice, had answered)."""
    if getattr(app, "decisions", None) is None:
        return
    try:
        fe = b.get("front_end") or ("voice" if b.get("voice") else "api")
        m = res.get("model")
        chosen = b.get("model") not in (None, "", "auto") and not b.get("mode_model")
        first = getattr(app.mind, "first_choice", lambda: None)()
        fell = bool(res.get("fallback")) or (not chosen and m != first and m in (app.mind.FALLBACK or []))
        if kind == "ask":
            app.decisions.count("requests")
        app.decisions.timing(kind, (time.monotonic() - t_ask) * 1000, fe, m, fell)
        if kind == "ask" and res and (not res.get("answer") or res.get("weak")):
            app.decisions.count("abstains")
    except Exception:  # noqa: BLE001
        log.exception("measure")


def too_late(app, text, source, t0):
    """Planning ran out of time: nothing is done, and it counts in the times (GET /api/timing left these out, so
    the slowest commands were missing from it)."""
    res = {"error": "the model took too long; nothing was done",
           "answer": "Sorry, that took too long, so I didn't do anything."}
    getattr(app, "_measure_do", lambda *a: None)(res, text, source, t0)
    return res


class App:
    def __init__(self):
        self.opts = load_options()
        from .speakers import set_body_owner
        set_body_owner(self.opts)
        logging.basicConfig(level=getattr(logging, str(self.opts.get("log_level", "info")).upper(), logging.INFO),
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.token = load_token()
        self.models = Models(self.opts.get("models"))
        from . import dbguard
        self.db_report = dbguard.guard(os.path.join(DATA, "mind.db"))   # a damaged database: the newest good snapshot
        self.mind = Mind(DATA, self.models)
        self.usage = Usage(self.mind.store, {m["name"]: (float(m["price_in"]), float(m["price_out"]))
                                             for m in (self.opts.get("models") or [])
                                             if m.get("price_in") is not None and m.get("price_out") is not None})
        models_mod.USAGE = self.usage.record
        self.updater = Updater(self.mind.store, self.opts.get("update_url"))
        self.decisions = None       # the decision log (decisions.py), started with the house in setup
        self.measure = None         # scorecard, shadow, labelling, burden (measure.py), started with the log
        self.mcp = MCP(self)
        self.ha = None
        self.comfort = None
        self.bridge = None
        self.control = None
        self.started = time.time()
        self.tasks = []
        self._bg = {}

    def status(self):
        return {"version": VERSION, "uptime_s": int(time.time() - self.started), **self.mind.store.stats(),
                "packs": self.updater.installed(), "models": [m["name"] for m in self.models.list()],
                "bridge": self.bridge, "in_home_assistant": bool(self.ha and self.ha.available),
                "time": __import__("homemind.tz", fromlist=["status"]).status(),
                "database": dict(__import__("homemind.dbguard", fromlist=["status"]).status(self.mind.store.path),
                                 restored=self.db_report and {k: v for k, v in self.db_report.items() if k != "told"}),
                "updates": self.updater.last and {k: v for k, v in self.updater.last.items() if k != "manifest"}}

    # ---- lifecycle --------------------------------------------------------------------------------------------
    async def on_start(self, _app):
        await self.models.start()
        self.mind.rerank_model = self.opts.get("rerank_model") or None
        self.mind.librarian_model = self.opts.get("librarian_model") or None
        em_name = self.opts.get("embed_model") or next(
            (m.name for m in self.models.models.values() if (getattr(m, "cfg", None) or {}).get("embed_model")), "")
        self.embed_name = em_name
        if em_name:
            # option embed_model, or else the first model that names an embedding model (its embed_model field)
            from .embeddings import Embeddings
            try:
                self.mind.embeddings = Embeddings(self.mind.store, self.models.get(em_name),
                                                  is_up=lambda n=em_name: self.models.up(n) is not False)
            except Exception as e:  # noqa: BLE001 - a missing model name: keyword search only
                log.warning("embed_model: %s", e)
        self.ha = HA(self.models.session)
        self.models.on_probe = self.away_alert
        from . import tz
        tz.apply(os.environ.get("TZ"))
        if self.ha.available:
            try:        # Home Assistant's own time zone wins: "today" and "last night" end when the house's day does
                conf = await asyncio.wait_for(self.ha.get_json("config"), 10)
                tz.apply((conf or {}).get("time_zone"))
                self._home_at = ((conf or {}).get("latitude"), (conf or {}).get("longitude"))
            except Exception as e:  # noqa: BLE001
                log.warning("time zone from Home Assistant: %s", e)
        st = tz.status()
        (log.info if st["ok"] else log.warning)("time zone %s (UTC%s)%s", st["time_zone"], st["utc_offset"],
                                                f": {st['problem']}" if st["problem"] else "")
        self.ha.user_token = (self.opts.get("ha_user_token") or "").strip()
        self.ha.user_url = (self.opts.get("ha_url") or "").strip() or "http://homeassistant:8123"
        self.ha.quiet = quiet_window(self.opts)
        self.ha.cap = int(self.opts.get("notify_daily_cap") or 0)
        from .tokens import Tokens
        self.tokens = Tokens(self.mind.store)
        self.setup_vault()
        from .docs import Docs
        from .apps import Apps
        self.mind.docs = self.docs = Docs(self.mind.store, self.opts.get("docs_folder") or None)
        self.docs.encoder = lambda: (self.knowledge.sense.encoder
                                     if getattr(getattr(self, "knowledge", None), "sense", None) else None)
        self.docs.ranker = lambda: getattr(getattr(self, "knowledge", None), "ranker", None)
        if getattr(self, "maintenance", None) is not None:
            self.maintenance.docs = self.docs
        from .drive import Drive
        self.drive = Drive(self.mind.store, self.opts.get("docs_folder") or None, self.docs)    # Files (0.56)
        from .obsidian import Obsidian        # the Obsidian vault in Files, kept in step by Obsidian Sync (0.76)
        self.obsidian = Obsidian(self.mind.store, self.opts.get("docs_folder") or None, DATA,
                                 on_change=lambda: self._spawn("obsidian_scan", self._obsidian_scan))
        self.mind.apps = Apps(self.opts, lambda: self.models.session)
        if self.opts.get("learn_filing", True) is not False:
            from .filing import Filer
            self.mind.store.filer = Filer(self.mind.store)
        from .offsite import Offsite
        self.offsite = Offsite(self.mind.store, self.opts, lambda: self.models.session)
        from .mdsync import MdSync
        from .views import Views
        from .compare import Compare
        self.mdsync = MdSync(self.mind.store, self.opts.get("markdown_folder") or None)
        self.mind.views = self.views = Views(self.mind.store)
        from .prefs import Prefs
        from .photos import Photos
        self.prefs = Prefs(self.mind.store)
        self.photos = Photos(self.mind.store, os.path.join(DATA, "photos"))
        self.mind.store.on_purge = self.photos.sweep      # a purged note's photos go with it
        from .weblook import Web
        from .messaging import Telegram
        from .mailbox import Mailbox
        self.mind.web = Web(self.opts, lambda: self.models.session)
        self.telegram = Telegram(self, self.opts.get("telegram_token"), self.opts.get("telegram_chats"))
        self.mailbox = Mailbox(self, self.opts)
        self.compare = Compare(self.mind, self.opts.get("compare_models") or [], self.opts.get("compare_days") or 0,
                               self.opts.get("compare_suites") or None)
        self.comforts = self.comfort_rooms()
        self.comfort = self.comforts[0]
        self.body = Body(self.mind.store, self.ha)
        self.home = Home(self.mind.store, self.ha, self.opts)
        self.mind.home = self.home if self.opts.get("home", True) else None
        if self.opts.get("use_preferences", True) is not False:
            self.home.prefs = self.prefs
        self.engine = Engine(self.mind.store, self.ha, DATA)
        self._start_decisions()
        self.approvals = Approvals()
        from .modes import Modes, Warm
        from .nowboard import NowBoard
        from .worsening import Worsening
        self.warm = Warm(self.models)
        self.modes = Modes(self, self.mind.store, self.warm)
        self.board = NowBoard(self.mind.store)
        self.mind.board = self.board
        from .nowboard import situation
        self.mind.situation = lambda viewer, _a=self: situation(_a, viewer)
        self.worsening = Worsening(self.mind.store)
        from .learned import Learned
        em = getattr(self, "embed_name", "") or ""
        self.learned = Learned(self.mind.store, self.home, embed=(
            (lambda texts: self.models.get(em).embed(texts)) if em else None))
        from .learned_answers import LearnedAnswers
        from .cases import Cases
        self.learned_answers = LearnedAnswers(self.mind.store, cases=Cases(self.mind.store), embed=(
            (lambda texts: self.models.get(em).embed(texts)) if em else None))
        self.mind.learned_answers = self.learned_answers
        # phase 9: the forget list, the outbox, weekly saves of learned records
        from .upkeep import ForgetList, LearnedHistory
        from .outbox import Outbox
        st9 = self.mind.store
        self.forget = ForgetList(st9, DATA)
        def _forgotten(rows, vals):
            from .upkeep import scrub
            self.forget.record_notes(rows, vals)
            scrub(st9, [r["id"] for r in rows if "id" in r.keys()] if rows and hasattr(rows[0], "keys") else
                  [r.get("id") for r in rows or []], vals)
            self.mind._ask_traces = None        # read back without what was forgotten
        st9.on_forget = _forgotten
        st9.on_forget_name = self.forget.record_name
        self.ha.outbox = Outbox(st9)
        self.learned_history = LearnedHistory(st9)
        self.learned.history = self.learned_answers.history = self.learned_history
        # phase 10: limits per channel, the spend cap, consent on a clear day
        from .channels import Limits, over_cap, priced
        from .consent import Consent
        self.limits = Limits()
        self.mind.blocked_models = lambda: (priced(self.usage) if over_cap(self.usage, self.opts.get("monthly_spend_cap"))
                                            else set())
        self.consent = Consent(st9, getattr(self, "day", None))
        self.consent.appliers["automation_on"] = self._consent_automation_on
        # phase 11: the room model (in memory only), backing off, the surprises queue
        from .rooms import RoomModel, BackOff, Surprises
        self.rooms = RoomModel(self.home)
        self.backoff = BackOff(st9)
        # wired here: the decision log and the engine were set up earlier (_start_decisions), before back-off existed
        if getattr(self, "decisions", None) is not None:
            self.decisions.on_override = lambda eid: self.backoff.mark(eid, "a person undid what Home Mind did")
        if getattr(self, "engine", None) is not None:
            self.engine.backoff = self.backoff
        self.surprises = Surprises(st9)
        # phase 12: things, and scenes drafted from a description
        from .things import Things, Scenes
        self.things = Things(st9)
        self.mind.things = self.things
        self.scenes = Scenes(self)
        # phase 13: trackers, the medicines log, events, nudges, exertion zones, travel mode
        from .tracking import Tracking, Zones
        self.mind.tracking = self.tracking = Tracking(st9, None, folder=DATA)
        self.zones = Zones(st9, self.opts, None, folder=DATA)
        self.ha.travelling = self.tracking.travelling
        # connected answers: the symptom log, your own known issues, the brief (connect.py)
        from .connect import Symptoms, KnownIssues, Brief
        self.symptoms = Symptoms(st9)
        self.known_issues = KnownIssues(st9)
        self.brief = Brief(self)
        from .memgraph import MemGraph, Archivist
        self.memgraph = MemGraph(st9)
        self.mind.memgraph = self.memgraph
        self.archivist = Archivist(
            self.memgraph, self.models,
            model_name=self.opts.get("archivist_model") or None,
            personal_rule=self.opts.get("personal_rule") or "first_person",
        )
        self.mind.archivist = self.archivist
        if self.archivist.model_name:
            self.tasks.append(self.archivist.start())
        from .talk import Talk
        self.talk = Talk(self)          # the panel's conversation: by voice or typing, with choices (talk.py)
        _forget_name = st9.on_forget_name

        def _forget_name_too(name):
            if _forget_name:
                _forget_name(name)
            self.symptoms.purge_owner(name)
            self.memgraph.purge_owner(name)
        st9.on_forget_name = _forget_name_too
        # phase 14: experiments and proposals
        from .experiments import Experiments
        from .proposals import Proposals
        self.experiments = Experiments(st9, None, None, self.tracking)
        self.proposals = Proposals(st9, self.surprises)
        self.consent.appliers["experiment_start"] = self.experiments.start
        self.tracking.on_new_medicine = lambda name: self.experiments.medicine_changed(name, date.today())
        self.mind.tiebreak = self.tiebreak
        from .day import Day
        self.day = Day(self.mind.store)
        from .checkins import Checkins
        self.checkins = Checkins(self.mind.store)    # check-ins by time, water and coffee (0.31)
        self.consent.day = self.day             # a clear day reads the check-in (consent.py)
        self.tracking.day = self.zones.day = self.day
        self.experiments.day = self.day
        self.engine.event_handlers.setdefault("mobile_app_notification_action", []).append(
            lambda d: self.on_nudge_action(d.get("action")))
        self.ha.day = self.day           # the day's ask budget and rough-day quiet (ha.push)
        from .day import AskBatch
        self.ha.batcher = AskBatch(self.mind.store)      # routine notices wait for the morning check-in
        self.engine.event_handlers.setdefault("mobile_app_notification_action", []).append(
            lambda d: self.on_day_tap(d.get("action")))
        from . import heardlog
        self.engine.event_handlers.setdefault(heardlog.EVENT, []).append(self.on_heard)
        self.engine.event_handlers.setdefault(heardlog.TEST_EVENT, []).append(self.on_voice_test)
        self.home.on_tell = self.tell_after
        self.mind.on_red_flag = self.on_red_flag
        self.engine.event_handlers.setdefault("mobile_app_notification_action", []).append(
            lambda d: self.on_approval(d.get("action")))
        self.mind.FALLBACK = list(self.opts.get("fallback") or [])
        self.models.preferred = self.mind.FALLBACK
        self.mind.CONTROL_MODEL = self.opts.get("control_model") or None
        self.mind.ROUTER = self.opts.get("router", True) is not False
        self.mind.ROUTE_LOCAL = list(self.opts.get("router_local") or [])
        self.mind.ROUTE_CLOUD = list(self.opts.get("router_cloud") or [])
        self.mind.LOCAL_MODEL = self.opts.get("local_model") or None
        # small models trained for one job (keeping project notes, house control, styling, embedding) never answer
        self.mind.SPECIALISTS = {self.opts.get(k) for k in ("project_model", "control_model", "persona_model",
                                                            "embed_model", "rerank_model") if self.opts.get(k)}
        self.mind.PRIVATE_CLOUD = "never" if self.opts.get("private_to_cloud") == "never" else "when_local_away"
        self.mind.VOICE_SECONDS = float(self.opts.get("voice_seconds") or 8)
        self.mind.ORDER = "edges" if self.opts.get("answer_edges") else "default"
        self.mind.NOTES_FIRST = bool(self.opts.get("answer_notes_first"))
        from .toolloop import ToolLoop
        self.mind.toolloop = ToolLoop(self, self.opts.get("tool_model") or None, bool(self.opts.get("tool_writes")),
                                      self.opts.get("tool_daily_limit") if self.opts.get("tool_daily_limit") is not None else 50)
        self.journal = Journal(self.mind.store, self.models, mind=self.mind)
        self.calendars = Calendars(self.mind.store, self.ha, self.opts.get("calendar_quiet"))
        self.wake_alarm = WakeAlarm(self.ha, self.opts)      # the watch alarm from the calendar (0.77)
        from .ownfacts import OwnFacts
        self.own = OwnFacts(self)                            # alarm, schedule, forecast, tasks, meals: worked out (0.82)
        from .ticktick import TickTick
        self.ticktick = TickTick(self.mind.store, self.opts, lambda: self.models.session,
                                 os.path.join(DATA, "ticktick.json"))
        from .printing import Printing
        from .bambu import Bambu
        self.printing = Printing(os.path.join(DATA, "flashforge.json"), self.opts, self.ha)
        self.bambu = Bambu(os.path.join(DATA, "bambu_a1.json"))      # the A1: what its AMS lite has loaded (0.70.1)
        self._mark_secrets()
        if self.mind.store.kv_get("structure_backfill") != 1:
            from . import structure
            n = structure.backfill(self.mind.store)
            self.mind.store.kv_set("structure_backfill", 1)
            log.info("structure read from %d notes filed before 0.19", n)
        if self.mind.store.kv_get("structure_unread_system") != 1:
            from . import structure
            n = structure.unread_system(self.mind.store)
            self.mind.store.kv_set("structure_unread_system", 1)
            if n:
                log.info("structure taken off %d notes Home Mind wrote itself", n)
        self._fix_kg_backfill()
        self.convlog = ConvLog(self.mind.store)
        self.mind.convlog = self.convlog
        self.overnight = Overnight(self.mind.store, self.models, self.convlog, self.opts.get("overnight_time") or "03:00",
                                   self.opts.get("overnight_model") or None)
        self.overnight.enabled = self.opts.get("overnight_enabled", True) is not False
        self.overnight.structure_on = bool(self.opts.get("overnight_structure"))
        self.overnight.memgraph = self.memgraph
        self.overnight.live_archivist = bool(self.archivist.model_name)
        self.overnight.personal_rule = self.opts.get("personal_rule") or "first_person"
        self.morning = Morning(self.mind.store, self.ha, self.calendars, self.opts.get("morning_time") or "07:30",
                               self.opts.get("morning_notify") or "")
        self.morning.enabled = self.opts.get("morning_enabled", True) is not False
        self.morning.day = getattr(self, "day", None)
        self.morning.batch = getattr(self.ha, "batcher", None)
        self.morning.checkin_on = self.opts.get("checkin_old_facts", True) is not False
        self.morning.checkin_days = int(self.opts.get("checkin_after_days") or 180)
        self.evening = Evening(self.mind.store, self.ha, self.opts.get("evening_time") or "21:00",
                               self.opts.get("evening_notify") or self.opts.get("morning_notify") or "",
                               phone=self.morning._phone)
        self.evening.enabled = self.opts.get("evening_enabled", True) is not False
        if (datetime.now().hour, datetime.now().minute) >= self.evening.at:
            self.evening.done_for = datetime.now().date()      # started after the time: wait for tomorrow
        self.house_notices = self.opts.get("house_notices", True) is not False
        self.overnight.known_only = bool(self.opts.get("people"))
        self.convlog.who = self.who_by_device
        self.pantry = Pantry(self.mind.store, self.ha, self.models, DATA)
        self.pantry.memgraph = self.memgraph
        self.pantry.calendars = self.calendars
        self.mind.pantry = self.pantry
        self.knowledge = Knowledge(DATA, self.opts)
        if all(x is not None for x in (getattr(self, "_home_at", None) or (None, None))):
            self.knowledge.library.set_home(*self._home_at)   # "nearest pharmacy" is measured from home
        self.mind.knowledge = self.knowledge
        self.mind.store.REAL_NAME = self.knowledge.has_title   # real topics aren't "repaired" to note words (0.53.3)
        self.mind.store.REAL_PLACE = self.knowledge.is_place   # nor are real places ("Rome" isn't "Home") (0.55.3)
        self.pantry.knowledge = self.knowledge
        from .think import Thinker
        self.thinker = Thinker(self.mind, self.opts, knowledge=self.knowledge)   # general tasks (think.py)
        self.mind.thinker = self.thinker
        self.morning.pantry = self.pantry
        self.morning.projects = getattr(self.thinker, "projects", None)
        self.evening.cal = self.calendars
        self.evening.pantry = self.pantry
        self.evening.projects = getattr(self.thinker, "projects", None)
        self.patterns = Patterns(self.mind.store, self.ha, self.calendars, self.opts, phone=self.morning._phone)
        self.fitness = Fitness(self.mind.store, self.patterns, self.pantry)
        self.mind.patterns = self.patterns
        _ppl = self.people() or []
        mg_owner = _ppl[0]["name"] if len(_ppl) == 1 else None
        self.home.memgraph = self.memgraph
        self.morning.memgraph = self.memgraph
        self.patterns.memgraph = self.memgraph
        self.patterns.memgraph_owner = mg_owner
        self.fitness.memgraph = self.memgraph
        self.fitness.calendars = self.calendars
        self.overnight.patterns = self.patterns
        self.overnight.memgraph_owner = mg_owner
        self.overnight.projects = getattr(self.thinker, "projects", None)
        self.overnight.pantry = self.pantry
        self.overnight.calendars = self.calendars
        from .trainer import Trainer
        self.trainer = Trainer(self, self.opts)
        from .recipes import Recipes
        from .meds import MedsHabits
        from .maintenance import Maintenance
        self.recipes = Recipes(self.mind.store, self.pantry, self.knowledge)
        try:      # 0.75.0: medicines taken and weigh-ins become the household's own, not any voice's
            n = self.mind.store.make_personal(("body/meds", "body/weight"), "personal_body_notes_v1")
            n += self.mind.store.make_personal(("body/workouts",), "personal_workouts_v1")
            if n:
                log.info("made %s medicine and weigh-in notes personal", n)
        except Exception as e:  # noqa: BLE001
            log.warning("personal body notes: %s", e)
        self.mind.meds = self.meds = MedsHabits(self.mind.store)
        self.mind.maintenance = self.maintenance = Maintenance(self.mind.store)
        from .pages import Pages                 # the pages, findable like notes (0.75.0)
        self.mind.pages = self.pages = Pages(self.mind.store)
        # pantry names and the words for nutrients and kinds of places are typo-repair targets too (0.75.2)
        from .pantry import pantry_words
        self.mind.store.vocab_sources = [lambda: pantry_words(self.pantry)]
        self.pages.recipes, self.pages.meds, self.pages.maintenance = self.recipes, self.meds, self.maintenance
        self.pages.tracking, self.pages.known_issues, self.pages.symptoms = \
            self.tracking, self.known_issues, self.symptoms
        try:
            self.pages.sync(force=True)
        except Exception as e:  # noqa: BLE001
            log.warning("pages sync: %s", e)
        try:      # once: workouts logged before 0.75.0 get their search words ("5k", "off the floor")
            st = self.mind.store
            if not st.kv_get("workout_keys_v1"):
                from .fitness import exercise_keys
                for r in st.db.execute("SELECT id, meta FROM items WHERE shelf='body/workouts'").fetchall():
                    try:
                        ks = exercise_keys((json.loads(r["meta"] or "{}") or {}).get("workout") or [])
                    except ValueError:
                        ks = []
                    if ks:
                        st.add_keys(r["id"], ks, by="workout")
                st.kv_set("workout_keys_v1", 1)
        except Exception as e:  # noqa: BLE001
            log.warning("workout keys: %s", e)
        try:
            synced = self.memgraph.sync_patterns(self.patterns, days=60, owner=mg_owner)
            if synced.get("ingested"):
                log.info("memgraph synced %d sensor readings from %d days", synced["ingested"], synced["days"])
        except Exception as e:  # noqa: BLE001
            log.warning("memgraph sensor sync: %s", e)
        if getattr(self, "experiments", None) is not None:
            self.experiments.patterns = self.patterns
        from .datafacts import DataFacts
        self.mind.datafacts = DataFacts(self.mind.store, self.fitness, self.patterns)
        from .health import Health
        self.mind.health = Health(self.patterns, getattr(self, "day", None), self.ha)   # "how's my health today?"
        self.persona = Persona(self.mind.store)
        self.mind.PERSONA = self.persona        # the butler speaks in the answer itself
        for brief in (self.morning, self.evening):
            brief.persona, brief.tired, brief.people = self.persona, self.tired, self.people
        self.phrasebook = Phrasebook(self.mind.store)
        self.mind.phrasebook = self.overnight.phrasebook = self.phrasebook
        self.overnight.grow_phrasebook = self.opts.get("phrasebook_grow", True) is not False
        self.mind.fitness = self.morning.fitness = self.evening.fitness = self.fitness
        self.engine.event_handlers.setdefault("mobile_app_notification_action", []).append(
            lambda d: self.patterns.on_action(d.get("action")))
        self.engine.event_handlers["mobile_app_notification_action"].append(
            lambda d: self.morning.on_action(d.get("action")))
        try:
            n = nutrition.file_into(self.mind.store)
            if n:
                log.info("filed %d nutrition studies", n)
        except Exception as e:                       # the studies are a nice-to-have, never block start-up
            log.warning("nutrition studies not filed: %s", e)
        mt = self.morning.at
        if (datetime.now().hour, datetime.now().minute) >= mt:
            self.morning.done_for = datetime.now().date()      # started after the time: wait for tomorrow
        self.mind.calendars = self.calendars
        self.mind.ticktick = self.ticktick
        self.morning.ticktick = self.ticktick
        # started after 23:30: the journal's tick summarizes today unless a summary for today is already filed
        self.mind.on_test_done = self.test_done
        for r in self.updater.install_bundled():
            log.info("installed bundled pack %s %s", r["id"], r["version"])
        try:
            self.bridge = self.ha.install_bridge(self.token, PORT)
        except Exception as e:  # noqa: BLE001
            self.bridge = f"error: {e}"
        if self.bridge in ("installed", "updated"):
            await self.ha.notify("Home Mind", "The **Home Mind Bridge** integration was " + self.bridge +
                                 ". Restart Home Assistant, then add it under Settings > Devices & services > Add "
                                 "integration > Home Mind Bridge. It will show the address to link Claude to.",
                                 "home_mind_bridge")
        # switches, numbers and buttons for Home Assistant (through the bridge); put back changes made there
        self.control = Control(self)
        self.control.load()
        # build the word list for typo/sound repair now, so the first question doesn't wait for it
        await asyncio.get_running_loop().run_in_executor(None, self.mind.store.vocab)
        self.tasks += [asyncio.create_task(self.upkeep()), asyncio.create_task(self.one_sidebar_item()),
                       asyncio.create_task(self.keep_warm()), asyncio.create_task(self.read_in()),
                       asyncio.create_task(freeze.watch())]
        if self.telegram.on:
            self.tasks.append(asyncio.create_task(self.telegram.run_forever()))      # #52
        if self.ha.available:
            self.tasks.append(asyncio.create_task(self.engine.run_forever()))
        if getattr(self, "warm", None) is not None:
            self.tasks.append(asyncio.create_task(self.warm.run_forever(
                lambda: [self.modes.local_planner(), self.modes.local_chat()])))
        if self.opts.get("obsidian", True) is not False and self.obsidian.start():
            log.info("obsidian: syncing %s", self.obsidian.vault().get("name"))
        log.info("Home Mind %s up on port %s (bridge: %s)", VERSION, PORT, self.bridge)

    async def _obsidian_scan(self):
        """Notes Obsidian Sync just brought in (or changed, or removed): into Files and the documents now, not at the
        next five-minute look."""
        r = await asyncio.to_thread(self.drive.scan)
        await asyncio.sleep(6)                  # Files leaves a file changed in the last 5 s for the next look
        r2 = await asyncio.to_thread(self.drive.scan)
        r = {k: r.get(k, 0) + r2.get(k, 0) for k in r2}
        if any(r.values()):
            log.info("obsidian: files %s", r)

    async def read_in(self, wait=60):
        """What the first question would read from the disk, once everything else has started (mind.warm)."""
        await asyncio.sleep(wait)
        t = time.time()
        try:
            await asyncio.to_thread(self.mind.warm)
            log.info("read in for the first question (%.1f s)", time.time() - t)
        except Exception as e:  # noqa: BLE001 - the first question reads it then
            log.info("not read in ahead: %s", e)

    async def keep_warm(self, every=600):
        """The first answering model stays loaded: Ollama unloads an idle model after 5 minutes by default, and
        loading one again took 20-25 s, so a question after a quiet spell timed out (live, 0.75.11). Every 10
        minutes it's touched with keep_alive keep_warm_minutes (default 30; 0 turns this off). A model with its own
        keep_alive set is left to it. Loaded right away at start, so the first question after an update is quick.
        When Home Mind itself used another model (the think consultant, the overnight one), the answering model comes
        back a minute after that one is done, not at the next ten-minute mark. No other model is ever kept."""
        await asyncio.sleep(5)
        due = 0.0
        while True:
            try:
                mins = int(self.opts.get("keep_warm_minutes", 30) or 0)
                name = self.mind.first_choice()
                m = self.models.models.get(name) if name else None
                if mins > 0 and m is not None and m.type == "ollama" and not m.cfg.get("keep_alive") \
                        and self.models.up(name) is not False and \
                        (time.monotonic() >= due or self.models.displaced(name)):
                    due = time.monotonic() + every
                    t1 = time.time()
                    await self.models.keep_loaded(name, f"{mins}m")
                    log.info("keep warm: %s loaded (%d ms)", name, int((time.time() - t1) * 1000))
            except Exception as e:  # noqa: BLE001 - asleep or busy: try again next time
                log.debug("keep warm: %s", e)
            await asyncio.sleep(min(every, 30))

    async def one_sidebar_item(self, wait=90, tries=5):
        """Home Mind once in the sidebar: the bridge adds its own Home Mind item (with Fitness, Food, House…), so the
        add-on's built-in item goes; without the bridge it comes back, so there's always one. The page used to hide
        the second item in each browser, which missed browsers that hadn't opened that page (0.75.9)."""
        for i in range(tries):
            await asyncio.sleep(wait if i == 0 else 60)
            try:
                bridged = bool(await self.ha.state("conversation.home_mind"))
                now = await self.ha.own_panel(not bridged)
                if now is not None:
                    log.info("sidebar: bridge %s, Home Mind's own item %s", "on" if bridged else "off",
                             "shown" if now else "hidden")
                    return now
            except Exception as e:  # noqa: BLE001
                log.debug("sidebar: %s", e)
        return None

    async def on_stop(self, _app):
        if getattr(self, "obsidian", None) is not None:
            try:
                await asyncio.wait_for(self.obsidian.stop(), 8)    # ob lets go of the vault's lock
            except Exception:  # noqa: BLE001
                pass
        live = self.tasks + list(self._bg.values())
        for t in live:
            t.cancel()
        if live:
            # let them finish before the session closes (never hang). Home Assistant kills the add-on STOP_GRACE
            # seconds after SIGTERM (config.yaml timeout), so the whole shutdown has to fit inside it.
            await asyncio.wait(live, timeout=TASKS_GRACE)
        if getattr(self, "printing", None) is not None:
            await self.printing.stop()
        await self.models.stop()

    def _start_decisions(self):
        """The decision log (decisions.py, its own file log.db): every action, refused ones too, with what should
        happen; outcomes are checked from the engine's event stream and by the upkeep loop's sweep."""
        from .decisions import DecisionLog
        try:
            self.decisions = DecisionLog(os.path.join(DATA, "log.db"))
        except Exception:  # noqa: BLE001 - without the log the house still works
            log.exception("decision log not started")
            self.decisions = None
        if self.decisions is not None:
            for c in getattr(self, "comforts", None) or []:
                c.by_hand = self.decisions.set_by_hand      # the heater as you set it teaches the comfort target (0.92)
        if self.decisions is not None and getattr(self, "backoff", None) is not None:
            self.decisions.on_override = lambda eid: self.backoff.mark(eid, "a person undid what Home Mind did")
        if getattr(self, "backoff", None) is not None:
            self.engine.backoff = self.backoff
        self.home.call_service = self._call_service
        self.home.live = lambda e: self.engine.states.get(e) if getattr(self.engine, "_ws", None) else None
        if self.decisions is None:
            return
        self.home.decisions = self.decisions
        self.engine.decisions = self.decisions
        self.ha.on_push = lambda tier: self.decisions.count("asks") if tier != "safety" else None
        from .measure import Measure
        rate = self.opts.get("shadow_rate")
        self.measure = Measure(self, rate=0.1 if rate in (None, "") else rate)
        self.engine.state_listeners.append(self.decisions.on_state)

    async def _call_service(self, domain, service, data):
        """Service calls for the decision log: over the websocket when it is connected (its answer always carries
        the call's context id), else REST (whose answer carries it when a state changed)."""
        from .ha import guard
        guard(domain, service, data, approved=True)      # Home.act's checks (and any phone approval) have passed
        if getattr(self.engine, "_ws", None) and not self.ha.user_token:
            try:
                res = await self.engine.ws_call({"type": "call_service", "domain": domain, "service": service,
                                                 "service_data": data})
            except RuntimeError as e:
                if "not connected" not in str(e):
                    return 400, None, None          # Home Assistant refused it (act() reports the failure)
            else:
                return 200, ((res or {}).get("context") or {}).get("id"), None
        return await self.ha.call_ctx(domain, service, data, approved=True)

    async def _state_for_check(self, eid):
        s = self.engine.states.get(eid) if getattr(self.engine, "_ws", None) else None
        return s if s is not None else await self.ha.state(eid)

    def _fix_kg_backfill(self):
        """0.8.x filed the scale's early kilogram readings with 'lb'. Rewrite them once, converted."""
        st = self.mind.store
        if st.kv_get("fixed_kg_backfill"):
            return
        cutoff = datetime.fromisoformat("2026-11-11T19:26:55-05:00").timestamp()
        n = 0
        for r in st.db.execute("SELECT id FROM items WHERE source='home' AND created < ? AND status='active' AND "
                               "meta LIKE '%\"backfill\": true%' AND meta LIKE '%sensor.yitz_%'", (cutoff,)).fetchall():
            d = st.get(r["id"])
            eid, v = d["meta"].get("entity_id", ""), d["meta"].get("state")
            if not re.search(r"weight|mass", eid) or v is None:
                continue
            try:
                lb = float(v) * 2.20462
            except ValueError:
                continue
            body = re.sub(r": [\d.]+ lb\.$", f": {lb:.1f} lb.", d["body"])
            title = re.sub(r": [\d.]+ lb$", f": {lb:.1f} lb", d["title"])
            st.db.execute("UPDATE items SET body=?, title=? WHERE id=?", (body, title, r["id"]))
            n += 1
        st.db.commit()
        st.kv_set("fixed_kg_backfill", True)
        if n:
            log.info("converted %d early kilogram readings to lb", n)

    def _mark_secrets(self):
        """Notes filed before secrets were flagged get the flag once (by the same guess as new notes)."""
        from .privacy import is_sensitive
        st = self.mind.store
        n = 0
        for r in st.db.execute("SELECT id, kind, title, body, meta FROM items WHERE meta NOT LIKE '%\"sensitive\"%'").fetchall():
            if r["kind"] != "procedure" and is_sensitive(r["title"] + " " + r["body"]):
                m = json.loads(r["meta"] or "{}")
                m["sensitive"] = True
                st.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(m), r["id"]))
                n += 1
        st.db.commit()
        if n:
            log.info("marked %d older notes as secret", n)

    HANDOFF_SECONDS = 6          # by voice, an answer not ready by then goes to the person's phone instead
    HANDOFF_LATE = 60            # ... and is given this long to finish
    LATE_GRACE = 1.0             # with no phone: this long past the voice limit, the wait ends whatever is running
    # a lock, alarm or garage door asked for in words waits for a spoken "yes" in the same conversation for this long
    async def on_heard(self, d):
        """The watch app says how a try at talking to it went (heardlog.py)."""
        from . import heardlog
        heardlog.add(self.mind.store, d)

    async def on_voice_test(self, d):
        """One sentence of the watch app's voice test: what each speech-to-text engine wrote."""
        from . import heardlog
        heardlog.add_test(self.mind.store, d)

    PENDING_SECONDS = 30
    # only a bare yes: "yes, and also unlock the back door" or "yes, but only if…" isn't one (red-team)
    YES = re.compile(r"^\s*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|confirm(?:ed)?|do it|go ahead|please do|affirmative)"
                     r"(?:[\s,]+(?:please|do it|go ahead|thanks|thank you))?[\s.!]*$", re.I)
    NO = re.compile(r"^\s*(?:no|nope|don'?t|do not|stop|cancel|never ?mind|nevermind|forget it|wait|hold on|abort)\b",
                    re.I)

    def has_pending(self, conversation_id):
        return bool(conversation_id) and conversation_id in (self.__dict__.get("_pending") or {})

    async def pending_reply(self, conversation_id, text):
        """The answer to "Do you want me to open the garage door? Say yes": a yes within PENDING_SECONDS does it, a
        no drops it, and anything else drops it and is handled as a new request (None)."""
        p = (self.__dict__.get("_pending") or {}).pop(conversation_id, None) if conversation_id else None
        if not p:
            return None
        said = (text or "").replace("’", "'")
        if p.get("offers"):
            return await self._offer_reply(p, said, conversation_id)
        if p.get("cut") and time.time() - p["t"] <= self.PENDING_SECONDS and p.get("who", _asker()) == _asker() and \
                not self.YES.match(said) and not self.NO.match(said):
            # "Turn off what?" "the desk"
            named = f"{p['cut']} {re.sub(r'^(?:(?:um|uh|the|my|i said|i meant?)[ ,]+)+|[.!?]+$', '', said.strip(), flags=re.I)}"
            from . import planner
            if len(named.split()) <= 8 and (planner.plan(named, self.home.catalog, self.home.allowed) or
                                            (self._before_model(named) or {}).get("offers")):
                return await self.do(named, source=p["source"], conversation_id=conversation_id)
            return None
        if not (p.get("plans") or p.get("plan")):       # "Turn off what?" "yes"
            return {"answer": "OK, I didn't do anything."} if self.NO.match(said) else \
                {"answer": "Say its name, like \"turn off the lights\".", "which": True} if self.YES.match(said) else None
        if time.time() - p["t"] > self.PENDING_SECONDS:
            if self.YES.match(said):
                return {"answer": f"That was too long ago, so I didn't {p['verb']} the {p['name']}. Ask me again.",
                        "expired": True}
            return None
        if self.YES.match(said) and p.get("who", _asker()) != _asker():
            # the yes has to come from whoever asked (red-team: a yes from the TV's device confirmed a phone's ask)
            return {"answer": f"Only whoever asked can say yes, so I didn't {p['verb']} the {p['name']}.",
                    "refused": True}
        if self.YES.match(said):
            plans = p.get("plans") or [p["plan"]]
            whys = p.get("whys") or [p.get("why")] * len(plans)
            done, errs = [], []
            batch = f"yes:{time.time()}"
            for plan, why in zip(plans, whys):
                try:
                    done.append(await self.home.act(plan["entity_id"], plan.get("action"), plan.get("value"),
                                                    p["source"], confirm=True, batch=batch,
                                                    why=dict(why or {}, confirmed=True)))
                except (ValueError, PermissionError) as e:
                    errs.append(str(e))
            if errs and not done:
                return {"plan": plans[0], "error": "; ".join(errs),
                        "answer": f"I couldn't {p['verb']} the {p['name']}: {errs[0]}"}
            if p.get("swaps"):              # "did you mean the Desk?" "yes": known from now on
                from . import hearing
                hearing.remember(self.home.store, p["swaps"])
            r = {"plan": plans[0], "done": done[0] if len(plans) == 1 else done, "confirmed": True,
                 "answer": f"OK, I'll {p['verb']} the {p['name']}."}
            if errs:
                r["error"] = "; ".join(errs)
            return r
        if self.NO.match(said):
            return {"answer": f"OK, I won't {p['verb']} the {p['name']}.", "cancelled": True}
        return None

    async def _offer_reply(self, p, said, conversation_id):
        """The answer to "Which one: ...?": a name (or "the second one") among those offered does it, through the same
        checks as any action. Anything else is a new request (None)."""
        from .localctl import resolve
        if time.time() - p["t"] > self.PENDING_SECONDS or p.get("who", _asker()) != _asker() or self.NO.match(said):
            return {"answer": "OK, I didn't do anything.", "cancelled": True} if self.NO.match(said) else None
        offers = p["offers"]
        n = re.match(r"^\s*(?:the )?(first|second|third|fourth|last)(?: one)?[\s.!]*$", said, re.I)
        if n:
            i = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": len(offers) - 1}[n.group(1).lower()]
            pick = offers[i] if i < len(offers) else None
        else:
            ids = {o["entity_id"] for o in offers}
            words = re.sub(r"^\s*(?:i meant?|yes,?|the)\s+|[.!?]+$|\s+(?:one|please)\b", "", said, flags=re.I)
            eid, _c = resolve(words, self.home.catalog, lambda e: e in ids) if len(words) <= 60 else (None, [])
            pick = next((o for o in offers if o["entity_id"] == eid), None)
        if pick is None:
            return None
        r = await self._run_plan(dict(pick), p["text"], p["source"], conversation_id)
        if r.get("done") and pick.get("heard"):
            from . import hearing
            hearing.remember(self.home.store, pick["heard"])
        return r if r.get("answer") else dict(r, answer=f"OK: {self._said(pick)}." if r.get("done") else "")

    def _offer(self, conversation_id, offers, text, source):
        """Keep the choices of a "which one?" for the next thing said in this conversation."""
        offers = [o for o in offers if o.get("entity_id")]
        if not conversation_id or not offers:
            return {}
        self.__dict__.setdefault("_pending", {})[conversation_id] = {
            "offers": offers, "t": time.time(), "text": text, "source": source, "who": _asker()}
        return {"open_question": True}

    def _before_model(self, text, conversation_id=None):
        """What code can settle about a house command the rules couldn't read, before any model is asked (do() and
        plan_only() both use it, so a replay measures what the house does). One of:
          {"steps"}                     a misheard name that is clearly one device ("better lights"): do it
          {"offers", "answer", "swaps"} not clear enough: ask which, or "did you mean ...?"
          {"answer", "cannot"}          it can't be done: a temperature, or a device that isn't on the control list
          None                          a model's turn."""
        from . import hearing, planner
        from .voice import COMMAND
        home, cat = self.home, self.home.catalog
        t = text or ""
        if getattr(home, "voice_heater", False):
            from . import heat
            h = heat.read(t, home)
            if h:
                return {"steps": [h]} if h.get("entity_id") else {"cannot": True, "answer": h["answer"]}
        # "Turn off, desk": speech-to-text puts a comma where someone breathed
        whole = re.sub(r"^(\W*(?:please\s+)?(?:turn|switch|shut)\s+(?:on|off))\s*[,.;:]+\s+(?=\w)", r"\1 ", t, flags=re.I)
        if whole != t:
            t = whole
            steps = planner.plan(t, cat, home.allowed)
            if steps and all(s.get("entity_id") for s in steps):
                return {"steps": steps}
        clean = planner._clean(t)
        way = hearing.cut(clean)
        if way:                         # "Turn off." and nothing more: asked about, not looked up in Wikipedia
            e = hearing.usual(getattr(self, "decisions", None), home, way.split()[1], conversation_id)
            if e:
                return {"offers": [{"entity_id": e, "action": way.split()[1], "value": None}], "confirm": True, "cut": way,
                        "answer": f"{way.capitalize()} what? The {(cat.get(e) or {}).get('name') or e}?"}
            on = hearing.usual(getattr(self, "decisions", None), home, "on", conversation_id) if way == "turn off" else None
            if on:                      # what's nearly always meant is off already: "on" was heard as "off"
                name = (cat.get(on) or {}).get("name") or on
                from .housestate import _be
                return {"offers": [{"entity_id": on, "action": "on", "value": None}], "confirm": True, "cut": way,
                        "answer": f"Turn off what? The {name} {_be(name)} already off. Did you mean on?"}
            return {"cut": way, "answer": f"{way.capitalize()} what?"}
        off_verb = hearing.garbled(clean, cat, home.allowed)
        if off_verb:
            step, words = off_verb
            return {"offers": [step], "confirm": True, "answer": f"Did you mean {words} the {(cat.get(step['entity_id']) or {}).get('name')}?"}
        if not (COMMAND.match(t) or planner.BARE.match(clean) or planner.VERB.match(clean)) or planner.QUESTION.match(clean):
            return None

        def names(eids):
            return [(cat.get(e) or {}).get("name") or e for e in eids]
        here = hearing.house_words(cat) | {w for a in (getattr(home, "areas", None) or {}).values() for w in planner._words(a)}
        if planner.TEMPERATURE.search(t) and not re.search(r"%|percent|\bdegrees? (?:left|right)\b", t, re.I) and \
                (here & set(planner._words(t)) or re.search(r"\b(?:temperature|thermostat|heat(?:ing|er)?)\b", t, re.I)):
            heat = names(sorted(e for e in cat if e.startswith(("climate.", "water_heater."))))
            return {"cannot": True, "answer": "I can't set temperatures, so I didn't change anything."
                    + (f" The {heat[0]} isn't something I can set." if len(heat) == 1 else "")}
        every = planner.plan(t, cat, lambda e: True)
        if every and all(s.get("entity_id") and not home.allowed(s["entity_id"]) for s in every):
            n = names([s["entity_id"] for s in planner.merge_groups(every, cat)])
            return {"cannot": True, "answer": f"The {n[0]} isn't on my control list, so I didn't do anything."
                    if len(n) == 1 else "Those aren't on my control list, so I didn't do anything."}
        off = re.match(r"^(?:turn|switch|shut)\s+(?:off\s+(?:the\s+|my\s+)?(.+)|(?:the\s+|my\s+)?(.+?)\s+off)$",
                       planner._clean(t), re.I)
        run = [e for e in sorted(cat) if off and e.startswith(("script.", "scene.")) and home.allowed(e) and
               set(planner._words(off.group(1) or off.group(2))) == set(planner._words(cat[e].get("name")))]
        if run:
            return {"cannot": True, "answer": f"{names(run)[0]} is something I start, not something I can turn off, so "
                                              "I didn't do anything."}
        got = hearing.repair(t, cat, home.allowed, lambda x: planner.plan(x, cat, home.allowed),
                             hearing.aliases(getattr(home, "store", None)))
        room = hearing.unknown_room(t, cat, getattr(home, "areas", None))
        if got and not (room and got["best"]["score"] < hearing.ACT):
            def ready(r):
                return planner.merge_groups(r["steps"], cat)
            best = got["best"]
            steps = ready(best)
            open_ = all(home.level(s["entity_id"], s.get("action"), s.get("value"))[0] == "open" for s in steps)
            if got["sure"] and open_:
                return {"steps": [dict(s, heard=best["swaps"]) for s in steps]}
            if got["others"]:
                offers = [dict(ready(r)[0], heard=r["swaps"]) for r in [best] + got["others"] if len(ready(r)) == 1]
                if offers:
                    ns = names([o["entity_id"] for o in offers])
                    return {"offers": offers, "which": ns, "answer": "Did you mean the " + " or the ".join(ns) + "?"}
            if len(steps) <= 3:
                return {"offers": steps, "confirm": True, "swaps": best["swaps"],
                        "answer": f"Did you mean the {' and the '.join(names([s['entity_id'] for s in steps]))}?"}
        noun = next((w for w in re.findall(r"[a-z]+", t.lower()) if w in planner.NOUN_DOMAINS), None)
        if room and noun:
            doms = planner.NOUN_DOMAINS[noun]
            swap = re.compile(rf"\b{re.escape(room)}(?:\s+room)?\b\s*", re.I)
            steps = [s for s in planner.plan(swap.sub("", t), cat, home.allowed) or [] if s.get("entity_id")]
            have = [e for e in sorted(cat) if home.allowed(e) and e.split(".")[0] in doms and
                    cat[e].get("state") != "unavailable"][:5]
            act = steps[0] if steps else None
            offers = [dict(act, entity_id=e) for e in have] if act and act.get("action") in ("on", "off") else []
            if have:
                return {"offers": offers, "which": names(have),
                        "answer": f"I don't know of a {room} here. Which one: {', '.join(names(have))}?"}
        return None

    async def _settled(self, b, text, source, conversation_id, t0):
        """Carry out what _before_model decided."""
        if b.get("steps"):
            return await self._run_steps(b["steps"], text, source, conversation_id, "heard", t0=t0)
        if b.get("cannot"):
            return {"answer": b["answer"], "cannot": True}
        if b.get("cut") and not b.get("offers"):
            if conversation_id:
                self.__dict__.setdefault("_pending", {})[conversation_id] = {
                    "plans": [], "cut": b["cut"], "t": time.time(), "source": source, "who": _asker(), "name": "", "verb": b["cut"]}
            return {"answer": b["answer"], "which": True, **({"open_question": True} if conversation_id else {})}
        if b.get("confirm"):
            steps = [dict(s, by="heard", unsure=True) for s in b["offers"]]
            if any(self.home.level(s["entity_id"], s.get("action"), s.get("value"))[0] == "phone" for s in steps) or \
                    not conversation_id:
                # a lock or garage door is named back and asked for again by its name: a sound-alike never even sends
                # an approval request
                return {"answer": b["answer"] + " If so, say it again by that name.", "which": True}
            names = [(self.home.catalog.get(s["entity_id"]) or {}).get("name") or s["entity_id"] for s in steps]
            self.__dict__.setdefault("_pending", {})[conversation_id] = {
                "plans": steps, "plan": steps[0], "t": time.time(), "source": source, "who": _asker(),
                "name": " and the ".join(names), "verb": self._verb(steps[0]), "swaps": b.get("swaps"), "cut": b.get("cut"),
                "whys": [decision_why(getattr(self, "opts", None), s, text, source, conversation_id, t0) for s in steps]}
            return {"answer": b["answer"], "confirm_needed": True, "which": names}
        risky = any(self.home.level(o["entity_id"], o.get("action"), o.get("value"))[0] == "phone" for o in b["offers"])
        return {"answer": b["answer"], "which": b.get("which") or True,
                **({} if risky else self._offer(conversation_id, b["offers"], text, source))}

    OWN_FOR_ANYONE = ("weather", "food", "printer", "room")

    async def own_answer(self, b, who=None):
        """The asker's schedule, forecast, tasks, meals and logs, worked out by code (ownfacts.py), or None. A follow-up
        ("and tomorrow?") is read with the question before it."""
        q = b["question"]
        from .daysheet import theirs
        if theirs(q):
            return None                 # when somebody else gets home isn't on this calendar
        if hasattr(self, "_just_before") and self._just_before(b):
            return None                 # "what have I got after that": the day sheet's, with what was just said
        try:
            if b.get("conversation_id") and hasattr(self.mind, "resolve"):
                q = self.mind.resolve(q, b["conversation_id"], self.mind.store, save=False) or q
            r = await self.own.answer(q, who)
        except Exception:  # noqa: BLE001 - the brain still answers
            log.exception("own facts")
            return None
        if r is None or (who == "" and (r.get("personal") or r["kind"] not in self.OWN_FOR_ANYONE)):
            return None                 # a voice nobody knows isn't told someone's schedule, alarm or tasks
        return dict(r, state_answer=True, via="own", hits=[], model=None)

    def sheet_ok(self, b, who, other=None):
        """A question that may be about the asker's own days, for the day sheet (daysheet.py)."""
        from . import daysheet
        if other or not who or getattr(self, "own", None) is None or b.get("use_brain") is False or not self.models.models:
            return False
        if b.get("model") not in (None, "", "auto") and not b.get("mode_model"):
            return False
        return bool(self._just_before(b)) or daysheet.wants(b.get("question") or "", self.own)

    async def sheet_answer(self, b, who, quick):
        """Answered from the day sheet by the house's own model, or the usual path's (quick) when the sheet doesn't hold it."""
        from . import daysheet
        res = None
        try:
            q = b["question"]
            if b.get("conversation_id") and hasattr(self.mind, "resolve"):
                q = self.mind.resolve(q, b["conversation_id"], self.mind.store, save=False) or q
            before = self._just_before(b)
            name = self.mind.first_choice()
            m = self.models.get(name) if name else None
            df = getattr(self.mind, "datafacts", None)
            if df is not None and not daysheet.DOUBLE.search(q) and df.answer(q):
                m = None                # "how did I sleep last night": the usual path's code has it
            if m is not None and m.type in ("ollama", "mock"):          # the page stays in the house
                sheet, until = daysheet.DaySheet(self, self.own), time.monotonic() + (b.get("path_seconds") or b.get("deadline") or 30)
                ask = None if before else sheet.picking(q, datetime.now())
                if ask:                 # "the foot doctor": which entry is that? a list and a number, a quarter of a second
                    try:
                        r = await asyncio.wait_for(m.chat(ask[0], ask[1], max_tokens=ask[2], temperature=0.0), 3)
                        n = re.match(r"\s*(\d+)", r.get("text") or "")
                        if n and int(n.group(1)) <= len(ask[3]):
                            sheet.pick = ask[3][int(n.group(1)) - 1] if int(n.group(1)) else ""
                    except asyncio.TimeoutError:
                        pass
                if sheet.pick == "" and not daysheet.ABOUT_ME.search(q) and not sheet.names(q) and not sheet.shares:
                    raise LookupError       # nothing of theirs is meant: the usual path
                page, body = await sheet.text(q, who, about=before[0] if before else "")
                r = None
                got = None if before or daysheet.TWO_PART.search(q) else daysheet.plain(page)
                for n_, how in enumerate(() if got else daysheet.order(q, page)):
                    left = until - time.monotonic()
                    if left <= 0 or (n_ and left < 3):
                        break
                    system, msgs, n = daysheet.prompt(page, q, who, how, before)
                    r = await asyncio.wait_for(m.chat(system, msgs, max_tokens=n, temperature=0.0), left)
                    got = daysheet.read(r.get("text"), page + (" " + before[1] if before else ""), q, how)
                    if got:
                        break
                gone = None if got or before or re.search(r"\bshould (?:i|we|you)\b|^(?:when|where) (?:was|were|did)\b(?!.*\b(?:i|my|we|our)\b)", q, re.I) else daysheet.absent(page)       # advice isn't about an entry
                if gone and not self._noted(gone):
                    # nothing on the calendar, the tasks or in the notes goes by that name: said, not left to a small
                    # model that then names the nearest other thing
                    got = f"I don't see anything called \"{gone}\" on your calendar or in your notes."
                if got:
                    res = {"answer": got, "hits": [], "model": name, "ms": (r or {}).get("ms"), "via": "sheet", "personal": body, "page_chars": len(page)}
        except Exception as e:  # noqa: BLE001 - the usual path answers instead
            log.info("day sheet: %s", type(e).__name__)
        if res is None:
            return await quick
        quick.close()
        if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
            self.mind._record_turn(b["conversation_id"], b["question"], res["answer"])
        self._day_said(b, q, res["answer"])
        return res

    def _noted(self, word):
        """Does any note visible to the current viewer (not one Home Mind filed itself) have this word?"""
        from .speakers import VIEWER, visible
        from .store import _MACHINE_SQL
        try:
            esc = str(word).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = self.mind.store.db.execute(
                f"SELECT meta FROM items WHERE status IN ('active','faded') AND source NOT IN ({_MACHINE_SQL}) AND "
                "(title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\') LIMIT 20", (f"%{esc}%", f"%{esc}%")).fetchall()
            who = VIEWER.get()
            return any(visible(json.loads(r["meta"] or "{}"), who) for r in rows)
        except Exception:  # noqa: BLE001 - then the usual path looks
            return True

    def _day_said(self, b, q, answer):
        """Kept for a few minutes, in memory: what was asked and said about someone's day, for "and where is it?"."""
        if b.get("conversation_id"):
            d = self.__dict__.setdefault("_day_talk", {})
            d[b["conversation_id"]] = (time.monotonic(), q, answer)
            for k in list(d)[:-20]:
                d.pop(k)

    def _just_before(self, b):
        """(question, answer) when this one only makes sense after the last one about their day ("how long is that?"), or None."""
        from . import daysheet
        t = (self.__dict__.get("_day_talk") or {}).get(b.get("conversation_id") or "")
        q = b.get("question") or ""
        if not t or time.monotonic() - t[0] > 180:
            return None
        bare = daysheet.BARE_WH.match(q) and not daysheet.DaySheet(self, self.own).names(q)      # "where are we meeting?"
        return t[1:] if daysheet.FOLLOWS.search(q) or bare else None

    def house_state(self, question, who=None, area=None):
        """A question about how the house is now, answered from its live state with no model ("is the bedroom light
        on?"), or None. A person's own readings (weight, sleep) are left to the usual path when nobody is known."""
        from . import housestate
        try:
            r = housestate.answer(question, self.home, area, who)
        except Exception:  # noqa: BLE001 - the brain still answers
            log.exception("house state")
            return None
        if r is None or (r["personal"] and not who):
            return None
        return {"answer": r["answer"], "entities": r["entities"], "personal": r["personal"], "state_answer": True,
                "via": "house", "hits": [], "model": None}

    async def do(self, text, model=None, source="api", conversation_id=None, deadline=None, area=None):
        """A request in words ("dim the desk light to 30%") -> one checked action, planned by a model. A lock, alarm
        or garage door is never moved on words alone: with a conversation_id it asks, and a "yes" in the same
        conversation within PENDING_SECONDS does it (pending_reply). deadline (seconds; voice): planning that takes
        longer does nothing, so a voice request that already timed out never moves the house afterwards."""
        r = await self.pending_reply(conversation_id, text)
        if r is not None:
            return r
        from . import redflags
        flag = redflags.check(text)
        if flag:
            hook = getattr(self, "on_red_flag", None)
            if hook:
                try:
                    await hook(flag, text, None, conversation_id, source)
                except Exception:  # noqa: BLE001
                    log.exception("red flag notice")
            return {"answer": flag.reply, "red_flag": flag.kind}
        c = self.checkin_reply(text) if hasattr(self, "checkin_reply") else None
        if c:
            return c
        from . import conversation as conv
        if conv.UNDO.match(text or "") and getattr(self, "decisions", None) is not None:
            return await conv.undo(self, conversation_id, source)
        if getattr(self, "decisions", None) is not None:
            w = conv.why(self, text)
            if w:
                return w
        task = conv.help_request(text)
        if task and getattr(self, "mind", None) is not None:
            r = await self.mind.ask(conv.HELP_PROMPT + task, voice=bool(deadline))
            return dict(r, help=True)
        from . import planner as _pl
        if _pl.LATER.search(text or "") and not re.search(r"\b(?:now|right now|immediately)\b", text or "", re.I):
            # "turn off the den fan in an hour": a schedule, not a command for now (red-team: it ran at once)
            return {"answer": "I can't schedule that yet, so I didn't do anything. Ask me again when it's time, or set "
                              "a timer or an automation for it.", "scheduled": False}
        from .mind import CORRECTION as _CORR
        if (_CORR.search(text or "") or re.search(r"\b(?:never ?mind|scratch that|forget it)\b", text or "", re.I)) \
                and re.search(r"\b(?:lock|unlock|open|close|disarm|arm|door|garage|alarm)\b", text or "", re.I):
            # "unlock the front door, no wait, lock it": a changed mind about the house is asked, not guessed
            return {"answer": "You changed your mind partway, so I didn't do anything. Say just the one you want.",
                    "which": True}
        t0 = time.monotonic()
        left = (lambda: max(0.1, deadline - (time.monotonic() - t0))) if deadline else (lambda: None)
        if not self.home.catalog:
            await self.home.refresh()
        opts = getattr(self, "opts", None) or {}
        if not model and opts.get("rule_planner", True) is not False:
            # plain commands need no model at all: "kitchen light off", "den lamp to 40%", "lights off and lock up"
            from . import planner
            room = self.room_for(text, area) if area else None
            if room:
                # said in a room without naming one: "lights off" means this room's lights, if that's clear
                sub = {e: c for e, c in self.home.catalog.items() if (self.home.areas or {}).get(e) == room}
                steps = planner.plan(text, sub, self.home.allowed) if sub else None
                g = re.search(r"\bthe (light|lamp|fan|blinds?|shades?|curtains?)\b", text, re.I)
                if sub and g and not (steps and all(s.get("entity_id") for s in steps)):
                    # "the light" in a room with one light: that one, by its name
                    dom = {"light": "light", "lamp": "light", "fan": "fan"}.get(g.group(1).lower(), "cover")
                    one = [e for e in sub if e.split(".")[0] == dom]
                    if len(one) == 1:
                        named = text[:g.start()] + (sub[one[0]].get("name") or one[0]) + text[g.end():]
                        steps = planner.plan(named, sub, self.home.allowed)
                if steps and all(s.get("entity_id") for s in steps):
                    res = dict(await self._run_steps(steps, text, source, conversation_id, "rules", t0=t0), room=room)
                    getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                    return res
            steps = planner.plan(text, self.home.catalog, self.home.allowed)
            if steps:
                res = await self._run_steps(steps, text, source, conversation_id, "rules", t0=t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
        lr = getattr(self, "learned", None)
        if lr is not None and not model:
            m = await lr.reflex(text, self.tiebreak if hasattr(self, "tiebreak") else None)
            if m and not m.get("audit"):
                # a trusted template: no model call (it still goes through every check in _run_plan / Home.act)
                plan = dict(m["plan"], confidence=m["sim"])
                res = await self._run_plan(plan, text, source, conversation_id, t0=t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
            if m and m.get("audit"):
                # about 1 in 20: planned the usual way instead, and the template is judged against it
                from .replay import same_action
                try:
                    plan = await asyncio.wait_for(self.plan_only(text, reflex=False), left())
                except asyncio.TimeoutError:            # an audit never costs the command: the trusted template acts
                    plan = dict(m["plan"], confidence=m["sim"])
                else:
                    ok = bool(plan.get("entity_id")) and same_action(plan, m["plan"])
                    lr.evidence(m["record"], ok, "" if ok else "an audit disagreed")
                res = await self._run_plan(dict(plan, audit_of=m["record"]["id"]), text, source, conversation_id, t0=t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
        if not model and opts.get("rule_planner", True) is not False:
            b = self._before_model(text, conversation_id) if hasattr(self, "_before_model") else None
            if b:
                res = await self._settled(b, text, source, conversation_id, t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
        if getattr(self, "modes", None) is not None and not model:
            return await self._do_by_mode(text, source, conversation_id, deadline, t0)
        names = [n for n in self.models.models if n != "mock"]
        local = opts.get("control_model") or ""
        things = self.home.controllable()
        if local and local in self.models.models and not model:
            # the small local model first (localctl): one tool call, resolved against the control list
            r = await self.local_plan(local, text, left())
            if r.get("entity_id") or r.get("which") or r.get("answer"):
                plan = r
                if r.get("which"):
                    return {"plan": r, "answer": "Which one: " + ", ".join(r["which"]) + "?", "which": r["which"]}
                if r.get("answer"):
                    return r
                res = await self._run_plan(plan, text, source, conversation_id, t0=t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
            names = [n for n in names if n != local]          # not a command for it: the general model decides
        model = model or default_model(self.models, names)
        if not model:
            return {"error": "no model connected"}
        try:
            coro = plan_action(self.models.get(model), text, things)
            plan = await (asyncio.wait_for(coro, left()) if deadline else coro)
        except asyncio.TimeoutError:
            return too_late(self, text, source, t0)
        plan.setdefault("by", model)
        if plan.get("actions"):
            res = await self._run_steps(plan["actions"], text, source, conversation_id, model, t0=t0)
        else:
            res = await self._run_plan(plan, text, source, conversation_id, t0=t0)
        getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
        return res

    async def _do_by_mode(self, text, source, conversation_id, deadline, t0):
        """Planning by model mode (modes.py): the local model for the kinds it has earned, the cloud model for the
        rest (the local plan kept beside it as a comparison), private = local only. Then confidence: below the line,
        the cloud model gets a say, else Home Mind asks back."""
        from .modes import confidence, kind_of
        # one limit for the whole command, not one per model asked (two or three in a row took 16 to 24 s)
        left = (lambda: max(0.1, deadline - (time.monotonic() - t0))) if deadline else (lambda: None)
        modes = self.modes
        mode = modes.mode(None)
        local, cloud = modes.local_planner(), modes.cloud()
        if not cloud:       # every model is at home: the first answering model plans what the rules can't (0.75.13)
            cloud = next(iter(self.mind._chain(None) or []), None)
        local_ok = bool(local) and modes.is_warm(local)
        if mode == "private" and not local_ok:
            return {"error": "private mode, and the local model isn't awake",
                    "answer": "In private mode I only use the computer at home, and it's asleep right now, so I "
                              "didn't do anything."}

        async def by_cloud():
            coro = plan_action(self.models.get(cloud), text, self.home.controllable())
            p = await (asyncio.wait_for(coro, left()) if deadline else coro)
            p.setdefault("by", cloud)
            return p
        lp = {}
        if local_ok and mode != "cloud":
            lp = await self.local_plan(local, text, left())
            if lp:
                modes.warm.saw(local) if modes.warm else None
            if lp.get("which"):
                return {"plan": lp, "answer": "Which one: " + ", ".join(lp["which"]) + "?", "which": lp["which"]}
            if lp.get("answer"):
                return lp
        try:
            if lp.get("entity_id") and (mode == "private" or not cloud or modes.earned(kind_of(lp))):
                plan, other = lp, None
            elif cloud and mode != "private":
                plan, other = await by_cloud(), (lp if lp.get("entity_id") else None)
            else:
                return {"error": "nothing on the control list fits", "plan": lp}
            if plan.get("actions"):
                # the cloud model planned several actions ("lights off and lock up"): each one goes through
                # _run_plan's checks and the safety ladder, as the rules' several actions do
                # and each is as sure as a single one would have to be (a device nobody named is asked about)
                acts = [dict(a, unsure=True) if confidence(self.home, text, a, getattr(self, "decisions", None))[0]
                        < modes.dial() else a for a in plan["actions"]]
                res = await self._run_steps(acts, text, source, conversation_id, plan.get("by"), t0=t0)
                getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
                return res
            conf, why = confidence(self.home, text, plan, getattr(self, "decisions", None))
            if plan.get("entity_id") and conf < modes.dial() and plan.get("by") == local and cloud and \
                    mode != "private":
                other, plan = plan, await by_cloud()        # unsure on the local model: the cloud model decides
                conf, why = confidence(self.home, text, plan, getattr(self, "decisions", None))
        except asyncio.TimeoutError:
            return too_late(self, text, source, t0)
        plan["confidence"] = conf
        if plan.get("entity_id") and conf < modes.dial():
            plan["unsure"], plan["unsure_why"] = True, why
        if other is not None:
            plan["compared"] = True
        res = await self._run_plan(plan, text, source, conversation_id, t0=t0)
        m = getattr(self, "measure", None)
        if other is not None and m is not None:
            m.record_pair((res.get("done") or {}).get("decision_id"), plan, other)
        getattr(self, "_measure_do", lambda *a: None)(res, text, source, t0)
        return res

    async def tiebreak(self, text, answers):
        """Step 12: two learned answers too close to call. The small local model picks one (0 or 1), or None. Only
        when it is warm, so the voice never waits on a sleeping laptop."""
        from .learned_answers import tie_prompt, tie_pick
        modes = getattr(self, "modes", None)
        name = (modes.local_planner() or modes.local_chat()) if modes is not None else None
        if not name or (modes is not None and not modes.is_warm(name)):
            return None
        r = await asyncio.wait_for(self.models.get(name).chat("", [{"role": "user", "content": tie_prompt(text, answers)}],
                                                             max_tokens=4, temperature=0), 2.0)
        return tie_pick((r or {}).get("text"))

    async def plan_only(self, text, model=None, reflex=True, include=()):
        """What do() would plan for these words, without acting (replay), in the order do() uses: the rules (option
        rule_planner), a trusted template (and, for the nightly gate, provisional ones in `include`), then the local
        control model when set, then the general model."""
        if not self.home.catalog:
            await self.home.refresh()
        opts = getattr(self, "opts", None) or {}
        if not model and opts.get("rule_planner", True) is not False:
            from . import planner
            steps = planner.plan(text, self.home.catalog, self.home.allowed)
            if steps:
                # as _run_steps does it: a group's step covers its members ("all the lights" is one switch here)
                steps = [dict(s, by="rules") for s in planner.merge_groups(steps, self.home.catalog)]
                return steps[0] if len(steps) == 1 else {"actions": steps, "by": "rules"}
        lr = getattr(self, "learned", None)
        if lr is not None and reflex and not model:
            from .learned import REFLEX_SIM, REFLEX_MARGIN
            m = await lr.match(text, statuses=("trusted", "provisional"))
            if m and m["named"] and m["sim"] >= REFLEX_SIM and m["margin"] >= REFLEX_MARGIN and \
                    (m["record"]["status"] == "trusted" or m["record"]["id"] in include):
                return m["plan"]
        if not model and opts.get("rule_planner", True) is not False:
            b = self._before_model(text) if hasattr(self, "_before_model") else None
            if b and b.get("steps"):
                steps = [dict(s, by="heard") for s in b["steps"]]
                return steps[0] if len(steps) == 1 else {"actions": steps, "by": "heard"}
            if b:
                return {"entity_id": None, "by": "rules", "answer": b["answer"], "offers": b.get("offers") or []}
        names = [n for n in self.models.models if n != "mock"]
        local = opts.get("control_model") or ""
        if local and local in self.models.models and not model:
            r = await self.local_plan(local, text)
            if r.get("entity_id") or r.get("which") or r.get("answer"):
                return r
            names = [n for n in names if n != local]
        model = model or default_model(self.models, names)
        if not model:
            raise RuntimeError("no model connected")
        plan = await plan_action(self.models.get(model), text, self.home.controllable())
        plan.setdefault("by", model)
        return plan

    def room_for(self, text, area):
        """The room to keep a command to: where it was said, unless the words name a room (or the whole house)."""
        if not area or not getattr(self.home, "areas", None):
            return None
        rooms = set(self.home.areas.values())
        t = " " + re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()) + " "
        if any(f" {r} " in t for r in rooms) or re.search(r"\b(?:all|every|everywhere|whole house|house|downstairs|"
                                                         r"upstairs|outside)\b", t):
            return None
        a = area.lower()
        return a if a in rooms else None

    def _summed(self, plans):
        """What was done, short enough to say: three or more of a kind with the same action become one phrase
        ("6 lights off"); one or two keep their names ("Desk Light off, kettle on")."""
        groups = {}
        for p in plans:
            k = (p["entity_id"].split(".")[0], p.get("action"), p.get("value"))
            groups.setdefault(k, []).append(p)
        out = []
        for (dom, _a, _v), ps in groups.items():
            if len(ps) >= 3:
                what = self._said(ps[0])[len((self.home.catalog.get(ps[0]["entity_id"]) or {}).get("name")
                                             or ps[0]["entity_id"]):].strip()
                out.append(f"{len(ps)} {_NOUNS.get(dom, dom.replace('_', ' ') + 's')} {what}")
            else:
                out.extend(self._said(p) for p in ps)
        return ", ".join(out)

    def _said(self, plan):
        name = (self.home.catalog.get(plan.get("entity_id")) or {}).get("name") or plan.get("entity_id")
        a, v = plan.get("action"), plan.get("value")
        what = {"on": "on", "off": "off", "toggle": "switched", "run": "started", "open": "opened", "close": "closed",
                "lock": "locked", "unlock": "unlocked"}.get(a)
        if what is None:
            what = f"{v}%" if a in ("brightness", "speed", "humidity") and v is not None else f"{a} {v}".strip()
        return f"{name} {what}"

    async def _run_steps(self, steps, text, source, conversation_id, by, t0=None):
        """Several actions from one request ("lights off and lock up"). A "which one?" anywhere asks first and does
        nothing. The ordinary ones run; locks, alarms and garage doors among them wait for one yes together."""
        ask = next((s for s in steps if s.get("which")), None)
        if ask:
            return {"steps": steps, "by": by, "which": ask["which"],
                    "answer": f"Which {ask.get('device') or 'one'}: " + ", ".join(ask["which"]) + "?"}
        from .planner import merge_groups
        steps = merge_groups([dict(s, by=by) for s in steps if s.get("entity_id")], self.home.catalog)
        if len(steps) == 1:
            return await self._run_plan(steps[0], text, source, conversation_id, t0=t0)
        def need(s):
            eid = s["entity_id"]
            if not (eid in self.home.catalog and self.home.allowed(eid)):
                return "open"
            if hasattr(self.home, "level"):          # the safety ladder: phone > confirm (a spoken yes) > open
                lv = self.home.level(eid, s.get("action"), s.get("value"))[0]
                return "confirm" if lv == "open" and s.get("unsure") else lv
            return "confirm" if self.home.sensitive(eid) else "open"
        # the ones needing a spoken yes wait for one yes together; phone-level ones (locks, garage doors, heaters)
        # each go through _run_plan, which sends a phone approval; the rest run now
        sens = [s for s in steps if need(s) == "confirm"]
        results, said, ran = [], [], []
        batch = f"{time.time()}:{id(steps)}"         # one request: counts once against the actions-per-minute limit
        for s in steps:
            if s in sens:
                continue
            r = await self._run_plan(s, text, source, conversation_id, batch=batch, t0=t0)
            results.append(r)
            if r.get("done"):
                said.append(self._said(s))
                ran.append(s)
        errors = [r["error"] for r in results if r.get("error")]
        out = {"steps": steps, "by": by, "results": results, "done": [r["done"] for r in results if r.get("done")]}
        answer = ("Done: " + self._summed(ran) + ".") if said else ""
        sent = [r for r in results if r.get("approval_sent")]
        if sent:
            out["approvals"] = [r["approval_id"] for r in sent]
            names = [(self.home.catalog.get(r["plan"]["entity_id"]) or {}).get("name") or r["plan"]["entity_id"]
                     for r in sent]
            answer += (" " if answer else "") + f"I've sent a request to your phone for the {', '.join(names)}."
        if errors:
            out["error"] = "; ".join(errors)
            answer += (" " if answer else "") + f"{len(errors)} didn't work."
        if sens:
            names = [(self.home.catalog.get(s["entity_id"]) or {}).get("name") or s["entity_id"] for s in sens]
            verbs = sorted({self._verb(s) if hasattr(self, "_verb") else s.get("action") or "change" for s in sens})
            what = f"{' and '.join(verbs)} the {', '.join(names)}"
            if conversation_id:
                pend = self.__dict__.setdefault("_pending", {})
                pend[conversation_id] = {"plans": sens, "plan": sens[0], "t": time.time(), "source": source,
                                         "who": _asker(),
                                         "name": ", ".join(names), "verb": " and ".join(verbs),
                                         "whys": [decision_why(getattr(self, "opts", None), s, text, source,
                                                               conversation_id, t0) for s in sens]}
                out["confirm_needed"] = True
                answer += (" " if answer else "") + f"Do you want me to {what}? Say yes to go ahead."
            else:
                out["error"] = (out.get("error", "") + "; " if out.get("error") else "") + \
                    f"{', '.join(names)} need the person's yes, and this request has no conversation_id"
                answer += (" " if answer else "") + f"I need a yes before I {what}, and I can't take one here."
        out["answer"] = answer.strip()
        return out

    async def _learned_score(self, include):
        """The house scorecard's rate with trusted templates, plus the provisional ones in `include`: the nightly
        gate's replay. Model plans are shared between the two runs, so they cost one call per request."""
        from . import replay as R
        m = self.measure
        ids = m.ensure_v1()
        if not ids:
            return None
        cache = self.__dict__.setdefault("_score_cache", {})

        from .learned import REFLEX_SIM, REFLEX_MARGIN

        async def planner(text):
            mm = await self.learned.match(text, statuses=("trusted", "provisional"))
            if mm and mm["named"] and mm["sim"] >= REFLEX_SIM and mm["margin"] >= REFLEX_MARGIN and \
                    (mm["record"]["status"] == "trusted" or mm["record"]["id"] in include):
                return mm["plan"]
            if text not in cache:
                cache[text] = await self.plan_only(text, reflex=False)
            return cache[text]
        cs = [c for c in m.cases(ids=ids) if c["kind"] != "device"]
        rep = await R.replay(self.decisions, planner, cases=cs, house=R.house_now(self.home))
        n = rep["match"] + rep["override"]
        if include == () and len(cache) > 500:
            cache.clear()
        return (rep["agree"] + rep["override"] - rep["repeats"]) / n if n else None

    async def shadow_plan(self, text, model):
        """A plan from one named model, for the shadow baseline (measure.py). Never acts."""
        local = (getattr(self, "opts", None) or {}).get("control_model") or ""
        if model == local:
            r = await self.local_plan(local, text)
            return {k: r.get(k) for k in ("entity_id", "action", "value")} if r else {}
        plan = await plan_action(self.models.get(model), text, self.home.controllable())
        return {k: plan.get(k) for k in ("entity_id", "action", "value")}

    async def local_plan(self, name, text, deadline=None):
        """The small local control model (option control_model; localctl): one tool call -> a plan, a "which one?",
        or {} when it isn't a single device action (then the general model decides). Never acts by itself."""
        from . import localctl
        catalog = {e: c for e, c in self.home.catalog.items()}
        try:
            coro = self.models.get(name).call_tool([{"role": "user", "content": text}], localctl.TOOLS,
                                                    system=localctl.SYSTEM)
            r = await (asyncio.wait_for(coro, deadline) if deadline else coro)
        except Exception as e:  # noqa: BLE001 - the general model is the fallback
            log.warning("control model %s: %s", name, e)
            return {}
        tool, args = localctl.parse_call(r)
        plan = localctl.to_plan(tool, args, catalog, self.home.allowed)
        plan["by"] = name
        if plan.get("not_a_command") or plan.get("log") or tool is None:
            return {}
        if not plan.get("entity_id") and not plan.get("which"):
            return {}          # a name it couldn't place: let the general model try with the whole list
        return plan

    async def _run_plan(self, plan, text, source, conversation_id, batch=None, t0=None):
        """The checks every planned action goes through, whichever model planned it."""
        why = decision_why(getattr(self, "opts", None), plan, text, source, conversation_id, t0)
        if not plan.get("entity_id"):
            try:
                self.mind.store.log("cant_do", None, request=text)        # the surprises queue (step 24)
            except Exception:  # noqa: BLE001
                pass
            return {"error": "nothing on the control list fits", "plan": plan}
        eid = plan["entity_id"]
        from .planner import clash
        wrong = clash(text, plan.get("action"))
        if wrong:                   # "75 degrees" planned as 75% humidity (live, twice): never, whoever planned it
            if hasattr(self.home, "_log_decision"):
                self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="refused",
                                        reason=wrong)
            return {"plan": plan, "error": wrong, "answer": "I can't set that, so I didn't change anything."}
        heat_ = hasattr(self.home, "heat_ok") and self.home.heat_ok(eid, plan.get("action"))
        if heat_ and (plan.get("action") or "") == "temperature":
            from .heat import refusal
            no = await refusal(self.home, eid, plan.get("value"))
            if no:                  # said before a yes is asked for
                self.home._log_decision(eid, "temperature", plan.get("value"), source, why, status="refused", reason=no)
                return {"plan": plan, "cannot": True, "answer": no}
        need = self.home.level(eid, plan.get("action"), plan.get("value"))[0] \
            if eid in self.home.catalog and (heat_ or self.home.allowed(eid)) and hasattr(self.home, "level") else "open"
        if plan.get("by") not in ("rules", "reflex", "heard", None) and not plan.get("unsure"):
            from .planner import doubt
            d = doubt(text, plan, self.home.catalog)
            if d:
                plan = dict(plan, unsure=True, unsure_why=[d])
        if need == "phone" and plan.get("unsure"):
            # a model's guess at a lock or garage door never even sends an approval request
            name = self.home.catalog[eid].get("name") or eid
            return {"plan": plan, "which": [name], "error": f"{eid} needs approval, and the words may not mean it",
                    "answer": f"Did you mean the {name}? If so, say it again by that name."}
        if str(source or "").startswith("other:") and need != "open":
            # another assistant's speaker: open-level actions only; nothing that needs a yes or the phone
            if hasattr(self.home, "_log_decision"):
                self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="refused",
                                        reason="another assistant: open-level actions only")
            return {"plan": plan, "error": "open-level actions only from another assistant",
                    "answer": "Please use Home Mind for that."}
        if need == "open" and plan.get("unsure") and eid in self.home.catalog:
            need = "confirm"            # low confidence (modes.confidence): ask back before acting
        if need == "phone":
            return await self.ask_phone(plan, why, source)
        if need == "confirm":
            name = self._thing(plan) if hasattr(self, "_thing") else self.home.catalog[eid].get("name") or eid
            a = (plan.get("action") or "").lower()
            verb = self._verb(plan) if hasattr(self, "_verb") else \
                {"on": "open", "off": "close", "toggle": "open or close"}.get(a, a or "change")
            if conversation_id:
                pend = self.__dict__.setdefault("_pending", {})
                for k in [k for k, v in pend.items() if time.time() - v["t"] > 10 * self.PENDING_SECONDS]:
                    pend.pop(k)
                pend[conversation_id] = {
                    "plan": plan, "t": time.time(), "source": source, "name": name, "verb": verb, "why": why,
                    "who": _asker()}
                return {"plan": plan, "confirm_needed": True,
                        "answer": (f"Just to check: {verb} the {name}? Say yes to go ahead." if plan.get("unsure")
                                   else f"Do you want me to {verb} the {name}? Say yes to go ahead.")}
            if hasattr(self.home, "_log_decision"):
                self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="refused",
                                        reason="needs a yes and there is no conversation to take one")
            return {"plan": plan, "error": f"{eid} is a lock or door: it needs the person's yes, and this request has "
                                           "no conversation_id to take one (or use mind_control with confirm: true)",
                    "answer": f"I need a yes before I {verb} the {name}, and I can't take one here. "
                              "Please use the Home Assistant app for that."}
        try:
            r = {"plan": plan, "done": await self.home.act(plan["entity_id"], plan.get("action"), plan.get("value"),
                                                           source, batch=batch, why=why)}
        except (ValueError, PermissionError) as e:
            return {"plan": plan, "error": str(e)}
        if hasattr(self, "_meant_on"):
            r.update(self._meant_on(plan, r["done"], text, source, conversation_id, batch, t0))
        return r

    def _meant_on(self, plan, done, text, source, conversation_id, batch, t0):
        """"Turn off desk" said to a desk that is off already: "on" is easily heard as "off", and few ask for what
        already is. The off is still sent (Home Assistant can be wrong about a light), and then: "Did you mean on?" """
        eid = plan["entity_id"]
        if source not in ("assist", "voice") or not conversation_id or batch or (plan.get("action") or "").lower() != "off" or \
                not isinstance(done, dict) or done.get("was") != "off" or eid.split(".")[0] not in ("light", "switch", "fan") or \
                not re.search(r"\boff\b", text or "", re.I) or re.search(r"\ball\b|\bevery", text or "", re.I) or \
                self.home.level(eid, "on", None)[0] != "open":
            return {}
        on = {"entity_id": eid, "action": "on", "value": None}
        name = (self.home.catalog.get(eid) or {}).get("name") or eid
        self.__dict__.setdefault("_pending", {})[conversation_id] = {
            "plan": on, "t": time.time(), "source": source, "name": name, "verb": "turn on", "who": _asker(),
            "why": decision_why(getattr(self, "opts", None), on, text, source, conversation_id, t0)}
        from .housestate import _be
        return {"confirm_needed": True, "answer": f"The {name} {_be(name)} already off. Did you mean on?"}

    async def answer(self, b, scope="admin"):
        """self question (or a remark) answered: check-in, undo and why first, a "yes" to a pending action, then the
        brain; by voice, privacy, the 6-second handoff and the check-in question. Shared by /api/ask and the voice
        agent (/api/converse). b: the request body ({"question", "conversation_id", "voice", "user"...})."""
        from .tokens import allows
        t_ask = b.get("t_start") or time.monotonic()       # when it was said (voice.turn may have tried a command first)
        if not (b.get("question") or "").strip():
            raise ValueError("give a question")
        from . import frontends as FE
        oa = FE.other_assistant(b, self.opts)
        if oa:
            # another assistant's speaker: a guest. Open-level only, nothing private, safety replies to the phone
            from . import redflags as _rf
            if FE.assistants_off(self.mind.store):
                return {"answer": f"{oa['name']} is turned off for Home Mind.", "hits": [], "model": None,
                        "other": oa["name"]}
            flag = _rf.check(b["question"])
            if flag:
                hook = getattr(self, "on_red_flag", None)
                if hook is not None:
                    try:
                        await hook(flag, b["question"], None, b.get("conversation_id"), f"other:{oa['name']}")
                    except Exception:  # noqa: BLE001
                        log.exception("red flag via another assistant")
                # the fixed reply itself is said: it holds nothing private, and "check Home Mind" helps nobody in a
                # crisis or an emergency
                return {"answer": flag.reply, "hits": [], "model": None, "red_flag": flag.kind, "other": oa["name"]}
            if FE.other_refuses(b["question"]):
                return {"answer": FE.OTHER_ANSWER, "hits": [], "model": None, "other": oa["name"], "private": True}
            from .speakers import VIEWER as _VW
            _VW.set("")                      # it can't say who is speaking: a guest sees no personal notes
            b = dict(b, speaker="", front_end=f"other:{oa['name']}")
        who, how = self.speaker_for(b)
        from . import redflags, conversation as conv
        urgent = redflags.check(b["question"])       # before every shortcut: "where's my wife, I have chest pain"
        sy = getattr(self, "symptoms", None)
        if sy is not None and who != "" and not oa and allows(scope, "write"):
            try:        # "why am I so gassy lately?" also says: gassy, today (connect.py's symptom log)
                ki = getattr(self, "known_issues", None)
                sy.mention(b["question"], who or None, ki.of(who or None) if ki is not None else None)
            except Exception:  # noqa: BLE001 - a log line is never a reason to fail an answer
                log.exception("symptom log")
        fly = self.mind.store.kv_get("firefly") if not urgent and FE.MONEY_Q.search(b["question"]) else None
        if fly is not None:
            owner = (self.opts.get("firefly_owner") or "").lower()
            if not owner or (who or "").lower() != owner:     # its owner only (firefly_owner)
                return {"answer": "That's private.", "hits": [], "model": None, "private": True}
            said = FE.say_money(fly.get("totals"), fly.get("at") or 0)
            if said:                         # money is said by code from the totals: never through a model
                return {"answer": said, "hits": [], "model": None, "personal": True}
        rm = getattr(self, "rooms", None)
        if rm is not None:
            if who and b.get("area"):
                rm.heard_in(b["area"], who)          # the room model: who was last heard where (memory only)
            from .rooms import where_question, WHERE_ANSWER
            try:
                names = [p["name"] for p in self.people()]
            except Exception:  # noqa: BLE001
                names = []
            if not urgent and where_question(b["question"], names):
                return {"answer": WHERE_ANSWER, "hits": [], "model": None, "where_refused": True}
        if not urgent:
            tk = getattr(self, "tracking", None)
            if tk is not None and allows(scope, "write"):
                med = tk.med_said(b["question"], who or None)       # "took ibuprofen 400": the medicines log
                if med:
                    # "took my meds, feeling rough": the dose is logged, and the check-in in the same breath too
                    c = self.checkin_reply(b["question"], who or None) if hasattr(self, "checkin_reply") else None
                    if c:
                        med = dict(med, answer=f"{med['answer']} {c['answer']}", checkin=c["checkin"])
                    return dict(med, hits=[], model=None, personal=True)
                lg = tk.log_said(b["question"], who or None)        # "log headache", "fog 2": one word, timed
                if lg:
                    return {"answer": lg, "hits": [], "model": None, "logged": True, "personal": True}
            c = self.checkin_reply(b["question"], who or None) if hasattr(self, "checkin_reply") else None
            if c:
                return (dict(c, hits=[], model=None))
            if getattr(self, "decisions", None) is not None:
                if conv.UNDO.match(b["question"]) and allows(scope, "admin"):
                    return (dict(await conv.undo(self, b.get("conversation_id"), "voice" if b.get("voice") else "ask"),
                                  hits=[], model=None))
                w = conv.why(self, b["question"], who)
                if w:
                    return (dict(w, hits=[], model=None))
            task = conv.help_request(b["question"])
            if task:
                b["question"] = conv.HELP_PROMPT + task
        if self.has_pending(b.get("conversation_id")) and allows(scope, "admin"):
            # "yes" right after "Do you want me to open the garage door?" (asked by /api/do in this conversation)
            done = await self.pending_reply(b["conversation_id"], b["question"])
            if done is not None:
                return await self._style(dict(done, hits=[], model=None), b["question"], who, bool(b.get("voice")),
                                         "do")
        if not urgent:
            from . import ask_actions
            act = await ask_actions.dispatch(self, b, who, oa, scope)
            if act is not None:
                if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
                    self.mind._record_turn(b["conversation_id"], b["question"], act.get("answer") or "")
                return await self._style(act, b["question"], who, bool(b.get("voice")))
        chosen = b.get("model") not in (None, "", "auto") and not b.get("mode_model")
        if not urgent and not oa and who != "" and not chosen and b.get("use_brain") is not False:
            hs = getattr(self, "house_state", None)
            st = hs(b["question"], who, b.get("area")) if hs is not None else None     # "is the bedroom light on?": read, not recalled
            if st is None and getattr(self, "own", None) is not None:
                st = await self.own_answer(b, who)                  # "what time is my alarm?": worked out, not guessed
            if st is not None:
                if st.get("via") == "own" and hasattr(self, "_day_said"):
                    self._day_said(b, b["question"], st["answer"])
                if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
                    self.mind._record_turn(b["conversation_id"], b["question"], st["answer"])
                if getattr(self, "decisions", None) is not None:
                    try:
                        self.decisions.count("requests")
                        self.decisions.timing("ask", (time.monotonic() - t_ask) * 1000,
                                              b.get("front_end") or ("voice" if b.get("voice") else "api"), st.get("via") or "house", False)
                    except Exception:  # noqa: BLE001
                        log.exception("measure")
                if b.get("voice") and who and hasattr(self, "private_by_voice"):
                    st = await self.private_by_voice(st, who)
                return await self._style(st, b["question"], who, bool(b.get("voice")))
        phone = self.phone_of(who) if b.get("voice") and who and hasattr(self, "phone_of") else None
        ak = getattr(self, "automation_ok", None)
        ar = ak(b, who, oa, scope) if not urgent and ak is not None else None
        mk = getattr(self, "meal_ok", None)
        mr = mk(b, who, oa) if not ar and not urgent and mk is not None else None
        dk = getattr(self, "deep_ok", None)
        sk = getattr(self, "sheet_ok", None)
        from .daysheet import WHICH_DAY
        dated = bool(sk is not None and WHICH_DAY.search(b.get("question") or ""))     # "my longest day this week": on the sheet, not the brief
        use_deep = bool(not ar and not mr and not urgent and not dated and dk is not None and dk(b, who, oa))
        tk = getattr(self, "think_ok", None)
        use_sheet = bool(not ar and not mr and not use_deep and not urgent and sk is not None and sk(b, who, oa))
        think_why = tk(b, who, oa) if not ar and not mr and not use_deep and not use_sheet and not urgent and tk is not None else None
        raw_on_sent = b.get("on_sentence") if not ar and not mr and not use_deep and not use_sheet and not think_why else None
        stream_state = {"started": False, "handed_off": False}

        def on_sent(s):
            if stream_state["handed_off"]:
                return
            stream_state["started"] = True
            raw_on_sent(s)

        # one time limit for the whole answer, counted from when it was said: a think, connected or meal answer that
        # gives up leaves the usual path what's left of it, not a fresh 8 s (16 s and more were heard)
        limit = b.get("deadline") or (self.HANDOFF_LATE if phone else getattr(self.mind, "VOICE_SECONDS", 8.0)
                                      if b.get("voice") else None)

        async def usual():
            return await self.mind.ask(
                b["question"], b.get("model"), use_brain=b.get("use_brain", True),
                expand=bool(b.get("expand")), voice=bool(b.get("voice")),
                deadline=None if limit is None else max(0.6, limit - (time.monotonic() - t_ask)),
                fallback=b.get("fallback", True), conversation_id=b.get("conversation_id"), speaker=who,
                auto_model=bool(b.get("mode_model")) or b.get("model") in (None, "", "auto"),
                **({"on_sentence": on_sent} if raw_on_sent is not None else {}))
        ask = usual()
        if limit is not None and b.get("voice"):
            # what a think, connected, meal or automation answer may take: by voice about two thirds, so the usual path
            # can still answer; when the rest goes to the phone anyway, long enough to finish
            b["path_seconds"] = self.HANDOFF_LATE / 2 if phone and not b.get("deadline") else \
                min(getattr(self, "DEEP_VOICE_SECONDS", 6.0), max(0.5, 0.7 * (limit - (time.monotonic() - t_ask))))
        if ar:
            ask = self.automation_answer(b, who, ar, ask)  # "set up an automation to...": autodraft.draft()
        elif mr:
            ask = self.meal_answer(b, who, mr, ask)  # "what can I make with the large eggs?": Pantry.suggest()
        elif use_deep:
            ask = self.deep_answer(b, who, ask)      # why / lately / how am I: the brief, connected (connect.py)
        elif use_sheet:
            ask = self.sheet_answer(b, who, ask)     # "uh whens that boiler guy coming": one page of their days (daysheet.py)
        elif think_why:
            ask = self.think_answer(b, who, think_why, ask)   # math, dates, plans, writing: think.py, tools + checks
        if phone:
            # past HANDOFF_SECONDS by voice: say so, and send the whole answer to the person's phone when it's ready
            # (design step 19); without a phone the voice deadline and its best-note fallback stand as before
            task = asyncio.ensure_future(ask)
            done, _ = await asyncio.wait({task}, timeout=max(0.1, self.HANDOFF_SECONDS - (time.monotonic() - t_ask)))
            if not done and not stream_state["started"]:
                stream_state["handed_off"] = True
                async def finish():
                    try:
                        r = await task
                        time_ask(self, b, r, t_ask, "ask, to the phone")
                        await self.ha.push(phone, {"title": "Home Mind", "message": r.get("answer") or
                                                "Sorry, I couldn't find an answer."}, tier="important", now=True)
                    except Exception:  # noqa: BLE001
                        log.exception("voice handoff")
                key = f"handoff-{id(task)}"
                self._bg[key] = asyncio.ensure_future(finish())
                self._bg[key].add_done_callback(lambda _t, k=key: self._bg.pop(k, None))
                time_ask(self, b, {}, t_ask)
                return ({"answer": "That's taking a moment. I'll send it to your phone.", "handoff": phone,
                          "hits": [], "model": None})
            res = task.result() if done else await task
        elif b.get("voice") and limit is not None:
            # every path ends in time, also the parts with no limit of their own (a search, a project's notes): a
            # second past it the person is told, and what's under way finishes on its own
            task = asyncio.ensure_future(ask)
            done, _ = await asyncio.wait({task}, timeout=max(0.1, limit + getattr(self, "LATE_GRACE", 1.0) - (time.monotonic() - t_ask)))
            if not done and not stream_state["started"]:
                stream_state["handed_off"] = True
                self._bg[f"late-{id(task)}"] = task
                task.add_done_callback(lambda t: (self._bg.pop(f"late-{id(t)}", None), t.cancelled() or t.exception()))
                time_ask(self, b, {}, t_ask)
                return {"answer": "Sorry, that's taking too long. Ask me again in a moment.", "hits": [], "model": None,
                        "late": True}
            res = task.result() if done else await task
        else:
            res = await ask
        if who is not None:
            res["speaker_how"] = how
        time_ask(self, b, res, t_ask)
        if b.get("voice") and who and not res.get("red_flag") and hasattr(self, "private_by_voice"):
            res = await self.private_by_voice(res, who)
        if b.get("voice") and not res.get("red_flag") and not res.get("deep") and getattr(self, "day", None) is not None:
            from .day import QUESTION, DAY_STARTS
            # the check-in starts when the person first speaks, never as an alarm: once, after what they asked
            if self.day.get(who or None) == "unknown" and datetime.now().hour >= DAY_STARTS and \
                    not self.day.asked(who or None):
                res["answer"] = f"{(res.get('answer') or '').rstrip()} {QUESTION}".strip()
                res["checkin_asked"] = True
        res["hits"] = [{"id": h["id"], "title": h["title"], "shelf": h["shelf"], "score": h.get("score") or 0} for h in res["hits"]]
        return await self._style(res, b["question"], who, bool(b.get("voice")))

    def think_ok(self, b, who, other=None):
        """Why a request belongs on the think path (think.wants, or "feedback" for "that's wrong" right after a think
        answer), or None. Not for another assistant's speaker, a model picked by hand, or a brain-off request."""
        th = getattr(self, "thinker", None)
        if th is None or not th.on() or other:
            return None
        chosen = b.get("model") not in (None, "", "auto") and not b.get("mode_model")
        if chosen or b.get("use_brain") is False:
            return None
        if th.is_feedback(b.get("question"), b.get("conversation_id")):
            return "feedback"
        from .think import wants
        why = wants(b.get("question") or "")
        if why is None and th.projects.find(b.get("question") or "", full_only=True):
            why = "project"                 # names a project kept in the notes, in full
        return why

    async def think_answer(self, b, who, why, quick):
        """The think path's answer; the usual path's (quick) when it leaves the question or fails."""
        th = self.thinker
        md = getattr(self, "modes", None)
        try:
            house_only = md is not None and md.mode(who or None) == "private"     # private mode: nothing leaves
        except Exception:  # noqa: BLE001
            house_only = False
        try:
            if why == "feedback":
                res = await th.feedback(b["question"], b.get("conversation_id"), who)
            else:
                res = await th.solve(b["question"], who=who, conversation_id=b.get("conversation_id"),
                                     voice=bool(b.get("voice")), deadline=b.get("path_seconds") or b.get("deadline"),
                                     why=why,
                                     house_only=house_only)
        except Exception:  # noqa: BLE001 - the usual path answers instead
            log.exception("think path")
            res = None
        if res is None or not res.get("answer"):
            return await quick
        quick.close()
        if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
            self.mind._record_turn(b["conversation_id"], b["question"], res["answer"])
        return res

    DEEP_VOICE_SECONDS = 6.0

    def automation_ok(self, b, who, other=None, scope="admin"):
        """An automation-creation request ('set up an automation to...'): drafted & validated via autodraft."""
        from .tokens import allows
        from .autodraft import automation_request
        if other or who == "" or not allows(scope, "write") or b.get("use_brain") is False:
            return None
        return automation_request(b.get("question") or "")

    async def automation_answer(self, b, who, req_text, quick):
        """Draft & check a Home Assistant automation using real HA entities/services; falls back cleanly on error."""
        from .autodraft import draft_summary, format_draft
        voice = bool(b.get("voice"))
        chosen = b.get("model") if b.get("model") not in (None, "", "auto") else None
        md = getattr(self, "modes", None)
        try:
            private = md is not None and md.mode(who or None) == "private"
        except Exception:  # noqa: BLE001
            private = False
        if chosen and b.get("fallback") is False:
            chain = [chosen]
        else:
            chain = self._deep_chain(who) if hasattr(self, "_deep_chain") else []
            if chosen and chosen not in chain and not private:
                chain = [chosen] + chain
            if not chain and not private:
                chain = [x for x in (getattr(getattr(self, "models", None), "models", None) or {})
                         if x != "mock"][:2]
        chain = [m for m in chain if m and m != "mock"] or ([chosen] if chosen == "mock" else [])

        async def run():
            last_err = None
            for m in chain:
                try:
                    res = await self.draft_automation(req_text, model=m)
                    info = draft_summary(res)
                    text = format_draft(res, voice=voice)
                    return {"answer": text, "hits": [], "model": m,
                            "automation_draft": info, "via": "autodraft"}
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    log.warning("automation draft with %s: %s", m, e)
            if last_err is not None:
                return {"answer": f"I couldn't reach Home Assistant or a model to draft that automation: {str(last_err)[:180]}",
                        "hits": [], "model": None}
            return None

        try:
            res = await (asyncio.wait_for(run(), b.get("path_seconds") or self.DEEP_VOICE_SECONDS) if voice else run())
        except asyncio.TimeoutError:
            res = None
        if res is None:
            return await quick
        quick.close()
        if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
            self.mind._record_turn(b["conversation_id"], b["question"], res["answer"])
        return res

    def meal_ok(self, b, who, other=None):
        """A meal/recipe idea or weekly meal plan request from what's at home: handled by Pantry."""
        if other or who == "" or b.get("use_brain") is False or getattr(self, "pantry", None) is None:
            return None
        from .pantry import meal_request, week_plan_request
        q = b.get("question") or ""
        w = week_plan_request(q)
        if w:
            return dict(w, kind="week")
        m = meal_request(q)
        return dict(m, kind="single") if m else None

    async def meal_answer(self, b, who, req, quick):
        """Meal ideas or a weekly meal plan + shopping list from Pantry; falls back to the usual ask path if no
        model returns a usable plan."""
        from .pantry import format_plan, format_week_plan
        voice = bool(b.get("voice"))
        chosen = b.get("model") if b.get("model") not in (None, "", "auto") else None
        md = getattr(self, "modes", None)
        try:
            private = md is not None and md.mode(who or None) == "private"
        except Exception:  # noqa: BLE001
            private = False
        if chosen and b.get("fallback") is False:
            chain = [chosen]
        else:
            chain = self._deep_chain(who)
            if chosen and chosen not in chain and not private:
                chain = [chosen] + chain
            if not chain and not private:
                chain = [x for x in (getattr(getattr(self, "models", None), "models", None) or {})
                         if x != "mock"][:2]
        chain = [m for m in chain if m and m != "mock"] or ([chosen] if chosen == "mock" else [])

        async def run():
            for m in chain:
                try:
                    if req.get("kind") == "week":
                        plan = await self.pantry.plan_week(
                            days=req.get("days", 7), meals=req.get("meals"),
                            request=req.get("request") or "", model=m, viewer=who,
                        )
                        text = format_week_plan(plan, voice=voice)
                        if text:
                            added_shop = []
                            if req.get("auto_shop") and plan.get("shopping_items"):
                                try:
                                    added_shop = await self.pantry.add_to_shopping(plan["shopping_items"])
                                    if added_shop:
                                        text += (f" I also added {len(added_shop)} items to your shopping list."
                                                 if voice else
                                                 f"\n\nAdded {len(added_shop)} items to your Home Assistant shopping list.")
                                except Exception as e:  # noqa: BLE001
                                    log.warning("auto-shop failed: %s", e)
                            return {"answer": text, "hits": [], "model": plan.get("model") or m,
                                    "week_plan": plan, "missing": [] if added_shop else (plan.get("shopping_items") or []),
                                    "pantry": True}
                    else:
                        plan = await self.pantry.suggest(req["meal"], model=m, n=2 if voice else 3, request=req["request"], viewer=who)
                        text = format_plan(plan, voice=voice)
                        if text:
                            return {"answer": text, "hits": [], "model": plan.get("model") or m,
                                    "meals": plan.get("meals"), "pantry": True}
                except Exception as e:  # noqa: BLE001 - try next model, then fall back to quick
                    log.warning("meal answer with %s: %s", m, e)
            return None

        try:
            res = await (asyncio.wait_for(run(), b.get("path_seconds") or self.DEEP_VOICE_SECONDS) if voice else run())
        except asyncio.TimeoutError:
            res = None
        if res is None:
            return await quick
        quick.close()
        if b.get("conversation_id") and hasattr(self.mind, "_record_turn"):
            self.mind._record_turn(b["conversation_id"], b["question"], res["answer"])
        return res

    def deep_ok(self, b, who, other=None):
        """A question for the connected path: why, lately, how am I, really, busy (connect.wants_deep), asked by
        someone who may see personal data (not a guest, not another assistant), with the option on."""
        from . import connect as CN
        chosen = b.get("model") not in (None, "", "auto") and not b.get("mode_model")    # a model picked by hand
        if other or who == "" or self.opts.get("connected_answers") is False or chosen or \
                b.get("use_brain") is False or getattr(self, "brief", None) is None:
            return False
        return bool(b.get("force_deep")) or CN.wants_deep(b.get("question") or "")

    def _deep_chain(self, who):
        name = self.opts.get("deep_model") or None
        chain = self.mind._chain(name)
        md = getattr(self, "modes", None)
        try:
            private = md is not None and md.mode(who or None) == "private"
        except Exception:  # noqa: BLE001
            private = False
        if private:     # private mode: nothing leaves the house
            local, _ = self.mind.route_lists()
            chain = [m for m in chain if m in local]
        elif getattr(self.mind, "PRIVATE_CLOUD", "") == "never":
            # connected answers read health data: with private_to_cloud "never" they stay on local models
            chain = self.mind.private_chain(chain)
        return chain[:2]

    async def deep_answer(self, b, who, quick):
        """The connected answer: the brief (code), a model to connect it, every number checked against the brief.
        quick is the usual path's coroutine: it runs alongside for the side-by-side, and answers if this can't."""
        from . import connect as CN
        from .mind import cloud_safe
        q, voice = b["question"], bool(b.get("voice"))
        conv_id = b.get("conversation_id")
        compare = self.opts.get("compare_answers", True) is not False and not voice and b.get("compare", True) is not False
        qt = asyncio.ensure_future(quick) if compare else None      # side by side: both at once

        async def deep():
            facts = self.brief.build(q, who or None)
            st = self.mind.store
            try:
                hits, _p, ctx = await self.mind.context_for(st, q, k=12, voice=voice)
            except Exception:  # noqa: BLE001
                hits, ctx = [], ""
            prior = self.mind._history(conv_id, st) if conv_id and hasattr(self.mind, "_history") else []
            system = CN.DEEP_SYSTEM + (CN.VOICE_DEEP if voice else "")
            chain = self._deep_chain(who)
            if voice and hasattr(self.mind, "askable"):
                chain = await self.mind.askable(chain, b.get("path_seconds") or self.DEEP_VOICE_SECONDS)
            for m in chain:
                try:
                    m_obj = self.models.get(m)
                    safe_ctx = cloud_safe(ctx, q, m_obj, st) if ctx else ""
                    content = f"QUESTION: {q}\n\nBRIEF (their own data, gathered by code):\n{facts['text']}\n\n" \
                              f"NOTES AND OTHER SOURCES:\n{safe_ctx or '(none)'}"
                    msgs = []
                    for pq, pa in prior:
                        msgs.append({"role": "user", "content": cloud_safe(pq, q, m_obj, st)})
                        msgs.append({"role": "assistant", "content": cloud_safe(pa, q, m_obj, st)})
                    msgs.append({"role": "user", "content": content})
                    r = await m_obj.chat(system, msgs, max_tokens=500 if not voice else 200, temperature=0.2)
                    text = (r.get("text") or "").strip()
                    src_blob = facts["text"] + "\n" + (ctx or "")
                    g_iss = CN.brief_grounding_issues(text, src_blob, q)
                    if g_iss:     # once more, told which numbers or weekdays aren't in the brief
                        parts_fix = []
                        if g_iss.get("bad_numbers"):
                            parts_fix.append(f"These numbers aren't in the brief: {', '.join(g_iss['bad_numbers'])}.")
                        if g_iss.get("bad_days"):
                            parts_fix.append(f"These weekdays aren't in the brief: {', '.join(g_iss['bad_days'])}.")
                        r = await m_obj.chat(system, msgs + [
                            {"role": "assistant", "content": text},
                            {"role": "user", "content": " ".join(parts_fix) +
                                                        " Answer again using only numbers and dates from the brief."}],
                            max_tokens=500 if not voice else 200, temperature=0)
                        text = (r.get("text") or "").strip()
                        if CN.brief_grounding_issues(text, src_blob, q):
                            log.info("deep answer from %s failed brief grounding: quick path instead", m)
                            continue
                    if text:
                        return {"answer": text, "hits": hits, "model": m, "deep": True, "personal": True,
                                "issues": facts.get("issues"), "sources": facts.get("sources") or []}
                except Exception as e:  # noqa: BLE001 - the next model, then the quick path
                    log.warning("deep answer with %s: %s", m, e)
            return None

        try:
            res = await (asyncio.wait_for(deep(), b.get("path_seconds") or self.DEEP_VOICE_SECONDS) if voice else deep())
        except asyncio.TimeoutError:
            res = None
        if res is None:
            return await (qt if qt is not None else quick)
        if compare:
            try:
                quick_res = await asyncio.wait_for(asyncio.shield(qt), 20)
            except Exception:  # noqa: BLE001
                quick_res = None
            if quick_res and quick_res.get("answer"):
                import secrets as _s
                cid = _s.token_hex(6)
                picks = list(self.mind.store.kv_get("answer_picks") or [])[-199:]
                picks.append({"id": cid, "at": time.time(), "deep_model": res.get("model"),
                              "quick_model": quick_res.get("model"), "issues": res.get("issues") or [], "pick": None})
                self.mind.store.kv_set("answer_picks", picks)
                res = dict(res, quick={"answer": quick_res["answer"], "model": quick_res.get("model")}, compare_id=cid)
        else:
            quick.close()           # never started
        if conv_id and hasattr(self.mind, "_record_turn"):
            self.mind._record_turn(conv_id, q, res["answer"])
        return res

    def answer_pick(self, cid, pick):
        """Which was better, the connected answer or the quick one ("deep", "quick", "same")."""
        if pick not in ("deep", "quick", "same"):
            raise ValueError("pick is deep, quick or same")
        picks = list(self.mind.store.kv_get("answer_picks") or [])
        for p in picks:
            if p["id"] == cid:
                p["pick"], p["picked"] = pick, time.time()
                self.mind.store.kv_set("answer_picks", picks)
                done = [x for x in picks if x.get("pick")]
                return {"ok": True, "so_far": {k: sum(1 for x in done if x["pick"] == k)
                                               for k in ("deep", "quick", "same")}}
        raise KeyError(f"no answer {cid}")

    async def _style(self, res, *a):
        """The persona (Jeeves) on an answer, when there is one; an app without it answers plainly."""
        f = getattr(self, "styled", None)
        return await f(res, *a) if f is not None and getattr(self, "persona", None) is not None else res

    async def push_counts(self):
        s = self.mind.store.stats()
        await self.ha.sensor("sensor.home_mind_items", s["items"],
                             {"friendly_name": "Home Mind items", "icon": "mdi:brain", "unit_of_measurement": "items",
                              "state_class": "measurement", "shelves": s["shelves"], "faded": s["faded"],
                              "versions": s["versions"], "by_kind": s["by_kind"]})

    def _thing(self, plan):
        """What a question about an action names: the device, and for a heater the temperature ("set the Heater to 70 degrees")."""
        name = (self.home.catalog.get(plan["entity_id"]) or {}).get("name") or plan["entity_id"]
        if (plan.get("action") or "") != "temperature":
            return name
        try:
            return f"{name} to {float(plan.get('value')):g} degrees"
        except (TypeError, ValueError):
            return name

    def _verb(self, plan):
        a = (plan.get("action") or "").lower()
        eid = plan.get("entity_id") or ""
        if eid.split(".")[0] in ("cover",):
            return {"on": "open", "off": "close", "toggle": "open or close"}.get(a, a or "change")
        # "I need a yes before I brightness the Den Lamp" was said
        return {"on": "turn on", "off": "turn off", "run": "start", "brightness": "change the brightness of",
                "color": "change the color of", "speed": "change the speed of",
                "humidity": "change the humidity of", "temperature": "set"}.get(a, a or "change")

    async def ask_phone(self, plan, why=None, source="api"):
        """The riskiest actions (locks, garage doors, alarms, heaters): an approval request to the owner's phone.
        Approve there (Face ID or the passcode) within 2 minutes and it is done; nothing else can do it."""
        eid = plan["entity_id"]
        name = self._thing(plan)
        verb = self._verb(plan)
        target = (self.opts.get("approval_phone") or "").strip() or await self.morning._phone()
        if not target:
            self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="refused",
                                    reason="needs phone approval and no phone is set up")
            return {"plan": plan, "error": "phone approval needed and no phone is set up (option approval_phone)",
                    "answer": f"I need an OK on your phone before I {verb} the {name}, and I can't reach a phone. "
                              "Please use the Home Assistant app."}
        from .speakers import VIEWER as _VW
        viewer = _VW.get()
        if viewer == "":
            # a voice or a link the house doesn't recognise never starts an unlock request (red-team: the owner was
            # asked "Unlock the Front Door? Asked by assist." with no idea a stranger or a TV said it)
            self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="refused",
                                    reason="asked by someone the house doesn't recognise")
            return {"plan": plan, "refused": True,
                    "answer": f"I don't recognise who's asking, so I can't {verb} the {name}. Use the Home Assistant "
                              "app."}
        aid = self.approvals.new(plan, why, source, name, verb)
        who = (why or {}).get("person") or viewer or source
        await self.ha.push(target, Approvals.message(aid, name, verb, who), tier="important", now=True)
        self.home._log_decision(eid, plan.get("action"), plan.get("value"), source, why, status="awaiting",
                                reason=f"phone approval {aid} sent to {target}")
        return {"plan": plan, "approval_sent": True, "approval_id": aid,
                "answer": f"I've sent a request to your phone. Approve it there and I'll {verb} the {name}."}

    async def on_approval(self, action):
        """An answer from the phone (mobile_app_notification_action): HM_APPROVE_<id> does it, HM_DENY_<id> drops it.
        An unknown, used or expired id does nothing."""
        m = re.fullmatch(r"HM_(APPROVE|DENY)_([0-9a-f]{12})", str(action or ""))
        if not m:
            return None
        p = self.approvals.take(m.group(2))
        if not p:
            return {"expired": True}
        plan = p["plan"]
        if m.group(1) == "DENY":
            self.home._log_decision(plan["entity_id"], plan.get("action"), plan.get("value"), p["source"], p["why"],
                                    status="refused", reason="denied on the phone")
            return {"denied": True}
        try:
            done = await self.home.act(plan["entity_id"], plan.get("action"), plan.get("value"), p["source"],
                                       why=dict(p["why"] or {}, channel=(p["why"] or {}).get("channel") or p["source"]),
                                       approved=True)
        except (ValueError, PermissionError) as e:
            await self.ha.notify("Home Mind", f"I couldn't {p['verb']} the {p['name']}: {e}", "home_mind_approval")
            return {"error": str(e)}
        await self.ha.notify("Home Mind", f"Done: {p['verb']} the {p['name']}.", "home_mind_approval")
        return {"done": done}

    async def act_checked(self, entity_id, action, value=None, source="api", confirm=False, why=None):
        """For callers that name the device themselves (/api/home/act, MCP mind_control): an action that needs the
        phone sends the request instead of failing."""
        from .approval import ApprovalNeeded, PHONE
        try:
            return await self.home.act(entity_id, action, value, source, confirm=confirm, why=why)
        except ApprovalNeeded as e:
            if e.level != PHONE:
                raise
            eid = entity_id if entity_id in self.home.catalog else (self.home.matching(entity_id, 1) or [entity_id])[0]
            return await self.ask_phone({"entity_id": eid, "action": action, "value": value}, why, source)

    async def on_red_flag(self, flag, text, speaker=None, conversation_id=None, source="ask"):
        """A red flag was answered: logged (an event, with its kind only, never the words), and the safety contact
        is told for emergency, double dose and decline if the person chose that (option safety_contact)."""
        self.mind.store.log("red_flag", kind=flag.kind, speaker=speaker or "", source=source)
        target = (self.opts.get("safety_contact") or "").strip()
        sent = self.__dict__.setdefault("_flag_sent", {})
        key = (flag.kind, speaker or "")
        if target and flag.notify and time.time() - sent.get(key, 0) < 6 * 3600:
            return              # the contact was told about this in the last 6 hours: once is enough
        if target and flag.notify:
            sent[key] = time.time()
            who = speaker or "Someone at home"
            what = {"emergency": "may need emergency help", "double_dose": "may have taken a double dose",
                    "decline": "described a big change in how they're managing"}[flag.kind]
            await self.ha.push(target, {"title": "Home Mind: please check in", "message": f"{who} {what}. "
                                        "Home Mind told them where to get help. Please check on them."}, tier="safety")

    def checkin_reply(self, text, person=None):
        """A check-in answer ("rough", "having a low day", or "good" right after the question): recorded, with the
        day's reply. None if it isn't one."""
        day = getattr(self, "day", None)
        if day is None:
            return None
        from .day import parse, REPLIES
        state = parse(text, expecting=day.expecting(person))
        if not state:
            return None
        day.set(state, person, how="said")
        return {"answer": REPLIES[state], "checkin": state}

    async def on_day_tap(self, action):
        """Good / Low / Rough tapped on the morning notification."""
        import re as _re
        m = _re.fullmatch(r"HM_DAY_(GOOD|LOW|ROUGH)", str(action or ""))
        if not m or getattr(self, "day", None) is None:
            return None
        return self.day.set(m.group(1).lower(), None, how="tap")

    def _measure_do(self, res, text, source, t0):
        """Phase 4: count the request, its time, an abstain ("nothing fits"), and maybe shadow it."""
        dlog = getattr(self, "decisions", None)
        if dlog is None:
            return
        try:
            dlog.count("requests")
            if "steps" in res:      # several actions, or a "which one?" (the rules / multi-action path): no shadow
                dlog.timing("do", (time.monotonic() - t0) * 1000, source, res.get("by"))
                if not res.get("which") and not any(s.get("entity_id") for s in res.get("steps") or []):
                    dlog.count("abstains")
                return
            plan = res.get("plan") or {}
            dlog.timing("do", (time.monotonic() - t0) * 1000, source, plan.get("by"))
            if not plan.get("entity_id"):
                dlog.count("abstains")
            m = getattr(self, "measure", None)
            if m is not None and plan.get("entity_id") and not plan.get("compared"):
                did = (res.get("done") or {}).get("decision_id")
                m.maybe_shadow(text, plan, did)
        except Exception:  # noqa: BLE001 - measuring never gets in the way of the answer
            log.exception("measure")

    def phone_of(self, person):
        """A person's phone (option people: notify), or None."""
        for p in self.people():
            if person and p["name"].lower() == str(person).lower() and p.get("notify"):
                t = p["notify"]
                return t if "." in t else "notify." + t
        return None

    def alone(self, person):
        """Is the person on their own? The house: the only one home, from person entities; with none known, not
        alone (be careful). The room model (rooms.py) only ever makes it less alone (someone else heard in their room
        lately): it hears voices, not the people who stay silent, so it can't say a room is empty."""
        rm = getattr(self, "rooms", None)
        if rm is not None and rm.where(person) and not rm.alone(person):
            return False
        if not any(e.startswith("person.") for e in self.home.catalog or {}):
            return False
        from .rooms import may_be_home
        return may_be_home(self.home.catalog) <= 1

    async def private_by_voice(self, res, person):
        """Who may hear it (design step 18): an answer drawn from someone's personal notes is spoken only when they
        were recognised and are alone; otherwise "you have a private note", sent to their phone if there is one."""
        st = self.mind.store
        private = bool(res.get("personal"))      # health readings (health.py) are personal too
        for h in res.get("hits") or []:
            d = st.get(h["id"]) if h.get("id") else None
            if d and (d.get("meta") or {}).get("scope") == "personal":
                private = True
                break
        if not private or self.alone(person):
            return res
        phone = self.phone_of(person)
        if phone:
            await self.ha.push(phone, {"title": "Home Mind (private)", "message": res.get("answer") or ""},
                               tier="important", now=True)
            return dict(res, answer="You have a private note. I've sent it to your phone.", private=True,
                        sent_to=phone)
        return dict(res, answer="That's in your private notes, and you're not on your own. Ask me when you are, "
                                "or look in Home Mind on your phone.", private=True)

    async def tell_house_notices(self):
        """What the house noticed: very few (#40), at most two at a time, held for the morning check-in. A dangerous
        reading (house.DANGER) goes to the phone now, quiet hours or not."""
        notes, self.home.notices = self.home.notices[:2], []
        if not self.house_notices:
            return
        target = self.evening.notify or await self.morning._phone()
        for title, msg in notes:
            try:
                await self.ha.notify(title, msg, "home_mind_house")
                if target and title == self.home.DANGER_TITLE:
                    await self.ha.push(target, {"title": title, "message": msg}, tier="important", now=True)
                elif target:
                    await self.ha.push(target, {"title": title, "message": msg}, batch=True)
            except Exception as e:  # noqa: BLE001
                log.warning("house notice: %s", e)

    async def tell_after(self, r):
        """"Tell me after": a short notice once it's done."""
        target = (self.opts.get("approval_phone") or "").strip() or await self.morning._phone()
        did = {"turn_on": "turned on", "turn_off": "turned off", "toggle": "switched", "open_cover": "opened",
               "close_cover": "closed", "set_percentage": "set the speed of", "set_humidity": "set the humidity of",
               "lock": "locked", "unlock": "unlocked"}.get(r["service"].split(".")[1], "changed")
        msg = f"I {did} the {r['name']}."
        if target:
            await self.ha.push(target, {"title": "Home Mind", "message": msg}, tier="routine")
        else:
            await self.ha.notify("Home Mind", msg, "home_mind_tell")

    async def test_done(self, run):
        if run["status"] != "done":
            return
        s = run["summary"]
        await self.ha.sensor(f"sensor.home_mind_test_{run['suite']}", round(100 * s.get("accuracy", 0), 1),
                             {"friendly_name": f"Home Mind test {run['suite']}", "unit_of_measurement": "%",
                              "state_class": "measurement", "icon": "mdi:test-tube", "arm": run["arm"],
                              "model": run["model"], "run": run["id"], "seed": run["seed"], **s})

    async def upkeep(self):
        last = {"fade": 0, "packs": 0, "test": time.time(), "counts": 0, "comfort": 0, "body": 0, "home": 0,
                "home_first": True}
        if self.ha.available:
            try:
                log.info("weigh-ins filed from history: %s", await self.body.backfill())
            except Exception:  # noqa: BLE001
                log.exception("body backfill")
        while True:
            try:
                await self._upkeep_step(last)
            except Exception:  # noqa: BLE001 - one bad step must never stop the loop for good
                log.exception("upkeep")
            await asyncio.sleep(20)

    async def _upkeep9(self, now, last):
        """Phase 9: retries from the outbox, the forget list after a restore and every night, the check, the weekly
        test restore and save of learned records, and records back on trial after a model change."""
        from . import upkeep as U
        if now - last.get("outbox", 0) > 60:
            last["outbox"] = now
            try:
                await self.ha.retry_failed()
            except Exception:  # noqa: BLE001
                log.exception("outbox")
        fl = getattr(self, "forget", None)
        if fl is None:
            return
        if not last.get("check_first"):
            last["check_first"] = True       # at startup: after a restore the list goes first, then the check
            try:
                n = fl.apply(await asyncio.to_thread(fl.matches_beside))
                if n:
                    log.warning("forget list: %d note(s) you had deleted for good were back and are deleted again", n)
                U.retest_if_swapped(self)
            except Exception:  # noqa: BLE001
                log.exception("forget list / model check")
            self.store_check = await asyncio.to_thread(U.check, self)
        if datetime.now().hour == 4 and now - last.get("check_night", 0) > 20 * 3600:
            last["check_night"] = now
            try:
                fl.apply(await asyncio.to_thread(fl.matches_beside))
                self.store_check = await asyncio.to_thread(U.check, self)
                if not self.store_check["ok"] and self.ha.available:
                    await self.ha.notify("Home Mind: a check found something", "\n".join(self.store_check["problems"]),
                                         "home_mind_check")
                U.retest_if_swapped(self)
                if self.learned_history.save_week():
                    log.info("learned records: this week saved")
                if datetime.now().weekday() == 6:
                    rt = await asyncio.to_thread(U.restore_test, self.mind.store, fl)
                    log.info("weekly test restore: %s", "ok" if rt["ok"] else rt.get("why"))
                self.ha.outbox.prune()
            except Exception:  # noqa: BLE001
                log.exception("nightly check")

    async def _consent_automation_on(self, payload):
        """An automation agreed on a clear day, 24 hours on: switched on."""
        eid = payload.get("entity_id")
        if not eid:
            return {"error": "no automation"}
        got = await self.ha.call("automation", "turn_on", {"entity_id": eid}, approved=True)
        return {"error": f"Home Assistant answered {got}"} if isinstance(got, int) and got >= 400 else {"on": eid}

    async def _upkeep12(self, now, last):
        """Phase 12: things from Home Assistant's devices (hourly), notes linked to things (10 min), scene previews
        nobody kept put back (every pass)."""
        th = getattr(self, "things", None)
        if th is None:
            return
        try:
            await self.scenes.undo_due()
        except Exception:  # noqa: BLE001
            log.exception("scene previews")
        if now - last.get("things_dev", 0) > 3600 and self.home.catalog:
            last["things_dev"] = now
            try:
                devs = {d["entity_id"] for d in self.home.controllable()}
                th.from_devices({e: c for e, c in self.home.catalog.items() if e in devs})
            except Exception:  # noqa: BLE001
                log.exception("things from devices")
        if now - last.get("things_link", 0) > 600:
            last["things_link"] = now
            try:
                th.link_notes()
            except Exception:  # noqa: BLE001
                log.exception("things links")

    async def on_nudge_action(self, action):
        import re as _re
        m = _re.fullmatch(r"HM_NUDGE_DONE_(\d+)", str(action or ""))
        if m and getattr(self, "tracking", None) is not None:
            self.tracking.nudge_done(int(m.group(1)))
            return {"done": int(m.group(1))}
        return None

    async def _upkeep13(self, now, last):
        """Phase 13: trackers and the weekly events checklist as routine asks, nudges, and exertion zones."""
        tk = getattr(self, "tracking", None)
        if tk is None or not self.ha.available:
            return
        if now - last.get("trackers", 0) > 300:
            last["trackers"] = now
            try:
                people = [p["name"] for p in self.people()] or [None]
                for who in people:
                    phone = self.phone_of(who) if who else await self.morning._phone()
                    if not phone:
                        continue
                    for t in tk.due(who):
                        await self.ha.push(phone, {"title": "Home Mind", "message": t["question"] + " (one word or a "
                                                   "number is plenty)"}, tier="routine", batch=True)
                        tk.asked(t["id"])
                    wk = tk.week()
                    if datetime.now().weekday() == 6 and self.mind.store.kv_get(f"events_asked:{who}") != wk \
                            and not tk.paused(who):
                        self.mind.store.kv_set(f"events_asked:{who}", wk)
                        await self.ha.push(phone, {"title": "Home Mind: this week", "message":
                                                   "Any of these this week: a cold, a trip, a hard week, a new "
                                                   "medicine, poor sleep, a big event? (Unanswered stays unknown.)"},
                                           tier="routine", batch=True)
                # arrive / leave nudges: where each person's state changed, and when
                pc = self.__dict__.setdefault("_place_changes", {})
                was = self.__dict__.setdefault("_places", {})
                for p in self.people():
                    for e in p.get("persons") or []:
                        s = ((self.home.catalog or {}).get(e) or {}).get("state")
                        if s and was.get(p["name"]) and was[p["name"]] != s:
                            pc[p["name"]] = {"from": was[p["name"]], "to": s, "at": now}
                        if s:
                            was[p["name"]] = s
                for n in tk.nudges_due({"states": {e: c.get("state") for e, c in (self.home.catalog or {}).items()},
                                        "place_changes": pc}):
                    phone = self.phone_of(n["owner"]) if n["owner"] else await self.morning._phone()
                    if phone:
                        got = await self.ha.push(phone, {"title": "Home Mind", "message": tk.nudge_message(n), "data": {
                            "actions": [{"action": f"HM_NUDGE_DONE_{n['id']}", "title": "Done"}]}},
                            tier="important" if n["trigger"].get("once") else "routine")
                        tk.sent(n["id"], got)
            except Exception:  # noqa: BLE001
                log.exception("trackers and nudges")
        z = getattr(self, "zones", None)
        if z is not None and z.on() and now - last.get("zones", 0) > 5:
            last["zones"] = now
            try:
                live = await self.mind.health.live_heart_rate() if getattr(self.mind, "health", None) else None
                rows = self.patterns.rows(14) if getattr(self, "patterns", None) else []
                resting = next((r.get("resting_hr") for r in reversed(rows) if r.get("resting_hr")), None)
                if live:
                    ch = z.reading(live[0], now - live[2] * 60, resting)
                    if ch == "above":
                        msg = z.notice()
                        if msg:
                            phone = await self.morning._phone()
                            if phone:
                                await self.ha.push(phone, {"title": "Home Mind", "message": msg}, tier="routine")
            except Exception:  # noqa: BLE001
                log.exception("exertion zones")

    async def _upkeep14(self, now, last):
        """Phase 14, once a day: the experiment's checks (travel days, a safety stop, the end), and gaps turned into
        proposals; a batch to Opus only when a gate failed or a gap is queued, and only with proposals_model set."""
        ex = getattr(self, "experiments", None)
        if ex is None or datetime.now().hour != 5 or now - last.get("exp_day", 0) < 20 * 3600:
            return
        last["exp_day"] = now
        try:
            r = ex.check()
            if r and self.ha.available:
                await self.ha.notify("Home Mind: experiment", r.get("text") or "The experiment ended.", "home_mind_exp")
        except Exception:  # noqa: BLE001
            log.exception("experiment check")
        try:
            self.proposals.build()
            await self._proposal_batch()
        except Exception:  # noqa: BLE001
            log.exception("proposals")

    async def _proposal_batch(self):
        name = self.opts.get("proposals_model") or ""
        m = (getattr(self.models, "models", {}) or {}).get(name)
        cfg = getattr(m, "cfg", None) or {}
        st = self.mind.store
        # models are configured with "type" (models.py); "provider" was never set, so the batch never ran
        if not m or (cfg.get("type") or cfg.get("provider")) != "anthropic" or not cfg.get("api_key"):
            return None
        base = (cfg.get("url") or "https://api.anthropic.com").rstrip("/")
        hdr = {"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"}
        import aiohttp
        pending = st.kv_get("proposals_batch")
        if pending:
            async with self.models.session.get(f"{base}/v1/messages/batches/{pending['id']}", headers=hdr,
                                               timeout=aiohttp.ClientTimeout(total=30)) as r:
                j = await r.json(content_type=None)
            if j.get("type") == "error" or j.get("processing_status") in ("canceled", "expired") or \
                    time.time() - (pending.get("at") or 0) > 3 * 86400:
                st.kv_set("proposals_batch", None)      # gone or stuck: try again next night, never wait forever
                return pending
            from urllib.parse import urlparse as _up
            ru = j.get("results_url") or ""
            if j.get("processing_status") == "ended" and ru and _up(ru).scheme == "https" and \
                    _up(ru).hostname == _up(base).hostname:
                # the key only goes back to the API's own host (red-team)
                async with self.models.session.get(ru, headers=hdr,
                                                   timeout=aiohttp.ClientTimeout(total=60)) as r:
                    lines = (await r.text()).splitlines()
                drafts = st.kv_get("proposal_drafts") or {}
                for ln in lines:
                    try:
                        x = json.loads(ln)
                        msg = (x.get("result") or {}).get("message") or {}
                        drafts[x["custom_id"]] = "".join(b.get("text", "") for b in msg.get("content") or [])
                    except (ValueError, KeyError):
                        continue
                st.kv_set("proposal_drafts", drafts)
                st.kv_set("proposals_batch", None)
            return pending
        gate_failed = any("replay got worse" in (c.get("note") or "") for c in self.learned_history.changes(1)) \
            if getattr(self, "learned_history", None) else False
        req = self.proposals.batch(gate_failed, cfg.get("model") or "claude-opus-5-5")
        if not req:
            return None
        import hashlib
        sig = hashlib.sha256(json.dumps(req, sort_keys=True, default=str).encode()).hexdigest()
        if st.kv_get("proposals_batch_sent") == sig:
            return None             # the same proposals were drafted already: nothing new to pay for
        st.kv_set("proposals_batch_sent", sig)
        async with self.models.session.post(f"{base}/v1/messages/batches", json=req, headers=hdr,
                                            timeout=aiohttp.ClientTimeout(total=60)) as r:
            j = await r.json(content_type=None)
        if j.get("id"):
            st.kv_set("proposals_batch", {"id": j["id"], "at": time.time()})
        return j

    async def _upkeep15(self, now, last):
        """Phase 15: Firefly III totals every 15 minutes (never while someone is speaking: off the voice path)."""
        url, tok = self.opts.get("firefly_url") or "", self.opts.get("firefly_token") or ""
        if not (url and tok) or now - last.get("firefly", 0) < 900:
            return
        last["firefly"] = now
        from . import frontends as FE
        try:
            t = await FE.firefly_totals(self.models.session, url, tok)
            self.mind.store.kv_set("firefly", {"totals": t, "at": now})
            b = getattr(self, "board", None)
            owner = self.opts.get("firefly_owner") or None
            if b is not None and t and owner:
                b.set("app:firefly", FE.say_money(t, now), "note", 1800, source="firefly", owner=owner)
        except Exception as e:  # noqa: BLE001
            log.warning("firefly: %s", e)

    async def _upkeep11(self, now, last):
        """Phase 11: the surprises queue from the decision log, corrections and asks, every 10 minutes."""
        sp = getattr(self, "surprises", None)
        if sp is not None and now - last.get("surprises", 0) > 600:
            last["surprises"] = now
            try:
                from .cases import Cases
                sp.collect(getattr(self, "decisions", None), Cases(self.mind.store))
            except Exception:  # noqa: BLE001
                log.exception("surprises")

    async def _upkeep10(self, now, last):
        """Phase 10: agreed changes whose 24 hours are up, and the spend cap said once."""
        c = getattr(self, "consent", None)
        if c is not None and now - last.get("consent", 0) > 60:
            last["consent"] = now
            try:
                for r in await c.due():
                    log.info("agreed change took effect: %s", r)
            except Exception:  # noqa: BLE001
                log.exception("consent")
        if now - last.get("spend", 0) > 3600:
            last["spend"] = now
            from .channels import over_cap, month_spend
            st = self.mind.store
            month = datetime.now().strftime("%Y-%m")
            if over_cap(self.usage, self.opts.get("monthly_spend_cap")) and st.kv_get("spend_told") != month:
                st.kv_set("spend_told", month)
                await self.ha.notify("Home Mind: spend cap reached",
                                     f"This month's cloud spend is ${month_spend(self.usage):.2f}, at the cap of "
                                     f"${float(self.opts.get('monthly_spend_cap')):.2f}. Until next month, answers come "
                                     "from local models or your notes.", "home_mind_spend")

    async def _upkeep_step(self, last):
        now = time.time()
        if now - last.get("snapshot", 0) > 3600:
            last["snapshot"] = now
            from . import dbguard
            try:
                st = self.mind.store
                made = dbguard.snapshot(st.db, st.path, int(self.opts.get("db_snapshots", 7) or 7))
                if made:
                    log.info("database snapshot: %s", made)
            except Exception as e:  # noqa: BLE001
                log.warning("database snapshot: %s", e)
        await self._upkeep9(now, last)
        await self._upkeep10(now, last)
        await self._upkeep11(now, last)
        await self._upkeep12(now, last)
        await self._upkeep13(now, last)
        await self._upkeep14(now, last)
        await self._upkeep15(now, last)
        rep = getattr(self, "db_report", None)
        if rep and self.ha.available and not rep.get("told"):
            rep["told"] = True
            await self.ha.notify("Home Mind: database restored", rep["message"], "home_mind_db")
        if now - last.setdefault("safety", now - 86400 + 300) > 86400:
            last["safety"] = now          # the daily safety suite: first 5 minutes after start, then every day
            from . import safety
            res = await safety.run_and_report(self)
            log.info("safety suite: %s (%d passed, %d failed)", "pass" if res["ok"] else "FAIL", res["passed"],
                     len(res["failed"]))
        board = getattr(self, "board", None)
        if board is not None:
            try:
                board.refresh(self)
            except Exception:  # noqa: BLE001
                log.exception("now board")
        wo = getattr(self, "worsening", None)
        if wo is not None and now - last.setdefault("worsening", 0) > 86400 and datetime.now().hour >= 10:
            last["worsening"] = now      # once a day, mid-morning: yesterday's values, then the trend
            try:
                wo.collect(self)
                r = wo.check()
                if r.get("alarm"):
                    from .worsening import MESSAGE
                    target = (self.opts.get("approval_phone") or "").strip() or await self.morning._phone()
                    await self.ha.notify("Home Mind", MESSAGE, "home_mind_worsening")
                    if target:
                        await self.ha.push(target, {"title": "Home Mind", "message": MESSAGE}, tier="important")
                    log.info("worsening alarm: %s", {k: r[k] for k in ("rough", "fog")})
            except Exception:  # noqa: BLE001
                log.exception("worsening")
        lr = getattr(self, "learned", None)
        la = getattr(self, "learned_answers", None)
        if lr is not None and getattr(self, "decisions", None) is not None and now - last.get("learn", 0) > 600:
            last["learn"] = now          # every 10 minutes: settled requests -> evidence and shadow templates
            for name, rec in (("learned", lr), ("learned answers", la)):
                if rec is None:
                    continue
                try:
                    got = rec.learn_from(self.decisions)
                    if got["created"] or got["evidence"]:
                        log.info("%s: %s", name, got)
                except Exception:  # noqa: BLE001
                    log.exception(name)
        if lr is not None and getattr(self, "measure", None) is not None and \
                datetime.now().hour == 3 and now - last.get("learned_night", 0) > 20 * 3600:
            last["learned_night"] = now  # the nightly gate: promotions checked by replay
            # one kind of record change a night (design step 26): house templates and answers take turns
            answers_night = la is not None and datetime.now().toordinal() % 2 == 1
            try:
                r = await (la.nightly() if answers_night else lr.nightly(self.decisions, self._learned_score))
                log.info("learned (%s), nightly: %s", "answers" if answers_night else "house",
                         {k: v for k, v in r.items() if k != "waiting"})
            except Exception:  # noqa: BLE001
                log.exception("learned nightly")
        mo = getattr(self, "modes", None)
        if mo is not None and getattr(self, "measure", None) is not None and \
                now - last.setdefault("modes", now - 86400 + 3600) > 86400:
            last["modes"] = now          # once a day: propose kinds the local model has earned, demote failures
            try:
                ch = mo.review(self.measure)
                if ch["proposed"]:
                    self.ha.batcher.add("The home computer could handle more", "It got " + ", ".join(
                        ch["proposed"]) + " right nearly every time lately. You can let it take these over "
                        "(Home Mind: model modes).") if getattr(self.ha, "batcher", None) else None
                if ch["proposed"] or ch["demoted"]:
                    log.info("model modes: %s", ch)
            except Exception:  # noqa: BLE001
                log.exception("model modes")
        m = getattr(self, "measure", None)
        if m is not None and now - last.setdefault("weekly", now - 7 * 86400 + 1800) > 7 * 86400:
            last["weekly"] = now        # the weekly replay against frozen v1: first 30 minutes after start
            try:
                sc = await m.weekly(lambda text: self.plan_only(text),
                                    notify=lambda t, msg: self.ha.notify(t, msg, "home_mind_scorecard"))
                log.info("weekly scorecard: %s", {k: v.get("verdict") for k, v in sc["sections"].items()})
            except Exception:  # noqa: BLE001
                log.exception("weekly scorecard")
        if getattr(self, "decisions", None) is not None:
            try:
                await self.decisions.sweep(self._state_for_check)      # outcomes that are due (every 20 s)
                if now - last.get("prune", 0) > 86400:
                    last["prune"] = now
                    n = self.decisions.prune()
                    if n:
                        log.info("decision log: %d old decisions dropped", n)
            except Exception:  # noqa: BLE001
                log.exception("decision log sweep")
        if self.ha.available and self.mind.home and now - last["home"] > 300:
            last["home"] = now
            if now - last.get("areas", 0) > 1800:
                last["areas"] = now
                try:
                    await self.home.load_areas()          # rooms, for "lights off" said in a room
                except Exception as e:  # noqa: BLE001
                    log.warning("areas: %s", e)
            try:
                await self.home.refresh()
                n = self.home.log_changes(first=last["home_first"])
                try:
                    self.prefs.observe(self.home.catalog, getattr(self.home, "own", {}), now,    # #30
                                       self.decisions.channel_of if self.decisions is not None else None)
                    if now - last.get("prefs", 0) > 6 * 3600:
                        last["prefs"] = now
                        self.prefs.file_notes({e: c["name"] for e, c in self.home.catalog.items()})
                        self.photos.sweep()
                except Exception:  # noqa: BLE001
                    log.exception("preferences")
                if last["home_first"]:
                    log.info("home: %d things, %d filed", len(self.home.catalog), n)
                last["home_first"] = False
            except Exception:  # noqa: BLE001
                log.exception("home")
        if self.ha.available and now - last.get("beat", 0) > 60:
            last["beat"] = now
            await self.ha.sensor("sensor.home_mind_heartbeat", datetime.now().astimezone().isoformat(timespec="seconds"),
                                 {"friendly_name": "Home Mind heartbeat", "icon": "mdi:heart-pulse",
                                  "device_class": "timestamp",
                                  "automations_run": sorted(e for e in self.engine.owned
                                                            if self.engine.autos.get(e, {}).get("ha_state") != "on")})
            try:        # the watch card (Pebble, or any dashboard): the most pressing few lines, every minute
                from .nowboard import glance
                from .speakers import VIEWER as _GV
                tv = _GV.set("")        # household only: a sensor anyone in Home Assistant can read keeps personal
                try:                    # notes, tasks and events out
                    g = glance(self, "")
                finally:
                    _GV.reset(tv)
                await self.ha.sensor("sensor.home_mind_now", g["text"][:250],
                                     {"friendly_name": "Home Mind now", "icon": "mdi:watch", "lines": g["lines"],
                                      "next": g.get("next"), "tasks": g.get("tasks", [])})
            except Exception:  # noqa: BLE001
                log.exception("glance sensor")
        await self.journal.tick()
        self._spawn("overnight", self.overnight.tick)      # can take a long while: the loop keeps ticking
        if self.ha.available and now - last.get("shop", 0) > 300:
            last["shop"] = now
            try:
                n = await self.pantry.sync_shopping()
                if n:
                    log.info("pantry: %d items from the shopping list", n)
            except Exception:  # noqa: BLE001
                log.exception("shopping list sync")
        if self.ha.available and now - last.get("conv", 0) > 60 and getattr(self.engine, "_ws", None):
            last["conv"] = now
            try:
                n = await self.convlog.poll(self.engine.ws_call)
                if n:
                    log.info("conversation log: %d new turns", n)
            except Exception as e:  # noqa: BLE001
                log.debug("conversation log: %s", e)
        if self.ha.available:
            await self.morning.tick()
            await self.evening.tick()
        if self.ha.available and self.home.notices:
            await self.tell_house_notices()
        if getattr(self, "drive", None) is not None and self.drive.ready and now - last.get("drive", 0) > 300:
            last["drive"] = now              # files dropped in over the network: found within five minutes
            try:
                r = await asyncio.to_thread(self.drive.scan)
                if any(r.values()):
                    log.info("files: %s", r)
            except Exception as e:  # noqa: BLE001
                log.warning("files folder: %s", e)
        if getattr(self.docs, "encoder", None) and now - last.get("docvec", 0) > 120:
            last["docvec"] = now             # Files by meaning: a batch of sections a pass, in a thread (0.75.0)
            try:
                await asyncio.to_thread(self.docs.index_meaning, 24)
            except Exception as e:  # noqa: BLE001
                log.warning("documents by meaning: %s", e)
        if now - last.get("docs", 0) > 3600:
            last["docs"] = now
            try:
                r = await asyncio.to_thread(self.docs.scan)
                if r.get("added") or r.get("removed"):
                    log.info("documents: %s", r)
            except Exception as e:  # noqa: BLE001
                log.warning("documents folder: %s", e)
        if self.mdsync.folder and now - last.get("md", 0) > 60 * float(self.opts.get("markdown_minutes") or 10):
            last["md"] = now
            try:
                r = await asyncio.to_thread(self.mdsync.run)
                if any(r.get(k) for k in ("updated_notes", "new_notes", "archived", "conflicts")):
                    log.info("markdown sync: %s", r)
            except Exception as e:  # noqa: BLE001
                log.warning("markdown sync: %s", e)
        if self.mailbox.on and now - last.get("mail", 0) > 60 * self.mailbox.minutes:
            last["mail"] = now
            try:
                r = await asyncio.to_thread(self.mailbox.run)       # #64
                if r.get("read"):
                    log.info("email: %s", r)
            except Exception as e:  # noqa: BLE001
                log.warning("email: %s", e)
                self.mailbox.last = {"error": str(e)[:200], "at": now}
        if self.compare.due(now):
            self._spawn("compare", self._compare)          # many suites per model: in the background
        if self.offsite.due(now):
            try:
                r = await self.offsite.run(now)
                log.info("off-site backup: %s", r.get("file") or r.get("error"))
            except Exception as e:  # noqa: BLE001
                log.warning("off-site backup: %s", e)
                self.offsite.last["at"] = now      # try again next period, not every few seconds
        emb = getattr(self.mind, "embeddings", None)
        if emb and now - last.get("embed", 0) > 30:
            last["embed"] = now
            try:
                await emb.index(32)         # new and changed notes, a batch at a time (#10)
            except Exception as e:  # noqa: BLE001
                log.warning("embedding notes: %s", e)
                last["embed"] = now + 600   # the model is down: try again in ten minutes
        if now - last.get("house", 0) > 86400 and self.home.catalog:
            last["house"] = now
            try:
                r = self.learn_house()
                log.info("house: %d habits, %d suggestions, %d baselines", *r)
            except Exception:  # noqa: BLE001
                log.exception("house learning")
        if now - last.get("knowledge", 0) > 60:
            last["knowledge"] = now
            try:
                await self.knowledge.tick()
            except Exception:  # noqa: BLE001
                log.exception("knowledge")
        if self.ha.available and now - last.get("patterns", 0) > 240:
            last["patterns"] = now
            try:
                if self.mind.store.kv_get("patterns_backfilled") != 3:      # 3: + naps, air, time away, button times
                    with self.mind.store.lock:
                        self.mind.store.db.execute("DELETE FROM days")
                        self.mind.store.db.commit()
                    n = await self.patterns.refresh(10)
                    for i in range(1, 11):
                        self.patterns.file_weather(date.today() - timedelta(days=i))
                    self.mind.store.kv_set("patterns_backfilled", 3)
                    log.info("patterns: %d days from history", n)
                await self.patterns.tick()
            except Exception:  # noqa: BLE001
                log.exception("patterns")
        if self.ticktick.connected and now - last.get("ticktick", 0) > 900:
            last["ticktick"] = now
            try:
                log.info("ticktick: %s", await self.ticktick.sync())
            except Exception as e:  # noqa: BLE001
                log.warning("ticktick: %s", e)
        if self.ha.available and now - last.get("cal", 0) > 3600:
            last["cal"] = now
            try:
                log.info("calendars: %s", await self.calendars.sync())
            except Exception:  # noqa: BLE001
                log.exception("calendars")
        if self.ha.available and now - last.get("wake_alarm", 0) > 900:
            last["wake_alarm"] = now
            try:
                await self.wake_alarm.tick()
            except Exception:  # noqa: BLE001
                log.exception("wake alarm")
        if self.ha.available and not last.get("backfilled") and self.home.catalog and \
                getattr(self.engine, "_ws", None):
            last["backfilled"] = True
            try:
                log.info("home history: %s", await self.home.backfill(self.engine.ws_call,
                                                                     path=os.path.join(DATA, "home_backfill.json")))
            except Exception:  # noqa: BLE001
                log.exception("home backfill")
        if self.ha.available and now - last["body"] > 60:
            last["body"] = now
            try:
                await self.body.poll()
            except Exception:  # noqa: BLE001
                log.exception("body")
        if self.opts.get("comfort") and self.ha.available:
            try:
                for c in self.comforts:
                    await c.poll_buttons()
                if now - last["comfort"] > 300:
                    last["comfort"] = now
                    for c in self.comforts:
                        await c.cycle()
            except Exception:  # noqa: BLE001
                log.exception("comfort")
        try:
            if now - last["counts"] > 600:
                last["counts"] = now
                await self.push_counts()
            if now - last["fade"] > 86400:
                last["fade"] = now
                self.mind.store.fade(int(self.opts.get("fade_days") or 0))
                from . import tidy
                pairs = tidy.run(self.mind.store)
                if pairs:
                    log.info("tidy: %d possible duplicate pairs flagged", len(pairs))
                n = self.mind.store.prune_events(int(self.opts.get("events_keep_days") or 0))
                if n:
                    log.info("event log: rolled up and removed %d rows older than %s days", n,
                             self.opts.get("events_keep_days"))
                n = self.mind.store.roll_up_house_log(int(self.opts.get("house_log_days", 90) or 0))
                if n:
                    log.info("house log: rolled %d notes older than %s days into daily notes", n,
                             self.opts.get("house_log_days", 90))
            if self.ha.available:
                n = await self.ha.flush_held()
                if n:
                    log.info("quiet hours over: sent %d held phone notifications", n)
            if now - last["packs"] > 12 * 3600:
                last["packs"] = now
                await (self.updater.apply() if self.opts.get("auto_update_packs") else self.updater.check())
            h = int(self.opts.get("auto_test_hours") or 0)
            if h and now - last["test"] > h * 3600:
                last["test"] = now
                self._spawn("auto_test", self._auto_tests)
        except Exception:  # noqa: BLE001
            log.exception("upkeep")


    def _spawn(self, name, job):
        """Run a long job (a comparison, the night's learning, test suites) beside the upkeep loop, one of each name at
        a time, keeping a reference so it isn't collected mid-run and its failure is logged, not lost."""
        t = self._bg.get(name)
        if t is not None and not t.done():
            return None
        from .speakers import VIEWER
        if name.startswith("estimate:"):
            coro = job()
        else:
            # Global background jobs (overnight, compare, cal_sync, auto_test) must not inherit an HTTP caller's VIEWER
            async def _global_job():
                tok = VIEWER.set(None)
                try:
                    return await job()
                finally:
                    VIEWER.reset(tok)
            coro = _global_job()
        t = asyncio.create_task(coro)
        self._bg[name] = t

        def done(t):
            if not t.cancelled() and t.exception() is not None:
                log.error("%s failed", name, exc_info=t.exception())
            if self._bg.get(name) is t:
                self._bg.pop(name, None)
        t.add_done_callback(done)
        return t

    async def _compare(self):
        try:
            r = await self.compare.run()
            if r.get("error"):
                return
            log.info("model comparison: best %s, dropped %s", r.get("best"), r.get("dropped"))
            for m, row in (r.get("models") or {}).items():
                if row.get("accuracy") is not None:
                    await self.ha.sensor(f"sensor.home_mind_compare_{re.sub(r'[^a-z0-9]+', '_', m.lower())}",
                                         round(100 * row["accuracy"], 1),
                                         {"friendly_name": f"Home Mind model {m}", "unit_of_measurement": "%",
                                          "state_class": "measurement", "icon": "mdi:scale-balance",
                                          "ms_avg": row.get("ms_avg"), "suites": row.get("suites")})
        except Exception as e:  # noqa: BLE001
            log.warning("model comparison: %s", e)

    async def _auto_tests(self):
        for suite in ("recall", "update", "locate", "tasks"):
            await self.mind.run_test_now(suite, "brain", seed=random.randint(1, 99999))

    def setup_vault(self):
        """Option encrypt_secrets (#66): seal secret notes with a key kept out of backups; turned off, open them."""
        from . import vault
        self.vault_status = vault.setup(self.mind.store, os.path.join(DATA, "vault.key"),
                                        self.opts.get("encrypt_secrets"))
        if self.vault_status.get("error"):
            log.warning("vault: %s", self.vault_status["error"])

    def comfort_rooms(self):
        """Option comfort_rooms (#29): each room's entities, person and helpers; empty = the original bedroom."""
        def pairs(text):         # "hrv=input_number.x, steps=sensor.y" -> dict
            out = {}
            for part in (text or "").split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    out[k.strip()] = v.strip()
            return out
        rooms = []
        for k, r in enumerate(self.opts.get("comfort_rooms") or []):
            ents = {x: r[x] for x in ("climate", "temp_sensor", "humidifier", "fan", "phone_battery", "alarm") if r.get(x)}
            sig = pairs(r.get("signals")) if r.get("signals") is not None else None
            rooms.append(Comfort(self.mind, self.ha, room=ents, signals=sig, vars_=pairs(r.get("helpers")),
                                 person=r.get("person") or "Yitz", name=r.get("name") or f"room{k + 1}", primary=k == 0))
        return rooms or [Comfort(self.mind, self.ha)]

    def comfort_for(self, name=None):
        return next((c for c in self.comforts if c.name == name), None) if name else self.comfort

    def people(self):
        """Option people plus Home Assistant's person entities (#3)."""
        from .speakers import people_from
        persons = [{"entity_id": e, "attributes": dict(c.get("attrs") or {}, friendly_name=c.get("name"))}
                   for e, c in (self.home.catalog or {}).items() if e.startswith("person.")]
        return people_from(self.opts.get("people") or [], persons)

    def who_by_device(self, device_id):
        from .speakers import resolve
        home = {e: c.get("state") for e, c in (self.home.catalog or {}).items() if e.startswith("person.")}
        return resolve(self.people(), device=device_id, home=home)

    async def away_alert(self, now=None):
        """A model computer away longer than away_alert_hours: one notification, and one when it's back."""
        hours = float(self.opts.get("away_alert_hours", 3) or 0)
        if hours <= 0 or not self.ha:
            return []
        sent = self.__dict__.setdefault("_away_sent", {})
        out = self.models.away_changes(sent, hours, now)
        for what, key, since in out:
            mine = self.models.on_host(key)
            names = ", ".join(mine) or key
            if what == "away":
                when = datetime.fromtimestamp(since).strftime("%a %I:%M %p").replace(" 0", " ")
                others = [m for m in (self.mind.FALLBACK or []) if m not in mine]
                msg = (f"The computer at {key} ({names}) hasn't answered since {when}. Answers are coming from "
                       f"{', '.join(others) or 'the best matching note'} meanwhile; if it runs Voicebox, the house "
                       "voice is Piper until it's back. It may be asleep, off, or stuck on an update.")
                await self.ha.notify("Home Mind: a model computer is away", msg, "home_mind_away")
            else:
                await self.ha.notify("Home Mind: it's back", f"The computer at {key} ({names}) is answering again.",
                                     "home_mind_away")
        return out

    async def tired(self):
        """Is today a tired day (readiness, sleep, fog)? Cached 10 minutes; stale-while-revalidate avoids stalling answers."""
        c = getattr(self, "_tired_cache", None)
        if c and time.time() - c[0] < 600:
            return c[1]
        if c is not None:
            if not getattr(self, "_tired_refreshing", False):
                self._tired_refreshing = True

                async def _refresh():
                    try:
                        t = bool((await asyncio.wait_for(self.pantry.today(), 3)).get("tired"))
                        self._tired_cache = (time.time(), t)
                    except Exception:  # noqa: BLE001
                        self._tired_cache = (time.time(), c[1])
                    finally:
                        self._tired_refreshing = False

                self._tired_task = asyncio.create_task(_refresh())      # kept: a task nobody holds can be dropped midway
            return c[1]
        try:
            t = bool((await asyncio.wait_for(self.pantry.today(), 3)).get("tired"))
        except Exception:  # noqa: BLE001
            t = False
        self._tired_cache = (time.time(), t)
        return t

    async def styled(self, res, question="", who=None, voice=False, kind="ask"):
        """The persona's voice and emotion marker on an answer (never on errors; facts checked, see persona.py)."""
        try:
            name = (who or "").strip().title() or None
            if not isinstance(res, dict) or not isinstance(res.get("answer"), str) or res.get("error"):
                return res
            if res.get("red_flag"):
                return res          # a red flag's fixed words are said exactly: no persona, closer or emotion
            if res.get("_streamed"):
                # already streamed live sentence-by-sentence (each one cleaned as it went: persona.clean_sentence); the
                # text shown afterwards (the watch, the panel) gets the same clean-up
                from .persona import strip_filler
                if "\n" not in res["answer"]:
                    res["answer"] = strip_filler(res["answer"])
                emotion = self.persona.emotion(res, question, name, await self.tired(), kind)
                res["emotion"] = emotion
                said = self.persona.__dict__.setdefault("_said", {})
                said[self.persona._key(res["answer"])] = emotion
                return res
            from . import frontends as FE
            from .mind import DONT_KNOW
            failed = bool(res.get("error")) or bool(DONT_KNOW.search(res.get("answer") or "")) or \
                (res.get("model") is None and bool(res.get("errors")))      # the models didn't answer: plain words
            unsure = bool(voice) and not who
            reg = FE.register(self.mind.store, name, getattr(self, "day", None), failed, unsure)
            if reg == "plain":
                return dict(res, register="plain")          # the plain voice: no persona at all
            emotion = self.persona.emotion(res, question, name, await self.tired(), kind)
            if reg == "quiet":
                return dict(self.persona.finish(res, "neutral", voice, name, None), register="quiet")
            by_model = None
            pm = self.opts.get("persona_model")
            if not pm and not voice:
                pm = res.get("model")       # no style model set: the model that answered rewords its own answer
            from .persona import reads_stiff
            if res.get("via") == "sheet" or res.get("voiced") and not reads_stiff(res.get("answer") or ""):
                pm = None           # already said as the butler and reads naturally: no second model call (0.75.12)
            if pm and pm in self.models.models and self.models.up(pm) is not False:
                # Jeeves's words from a model (on the GPU computer); slow, asleep or a changed fact: the rules instead
                t1 = time.time()
                by_model = await self.persona.style_model(self.models.get(pm), res["answer"], emotion, who=name,
                                                          voice=voice, timeout=1.5 if voice else 4.0)
                res.setdefault("timing", {})["reword"] = int((time.time() - t1) * 1000)
            return self.persona.finish(res, emotion, voice, name, by_model)
        except Exception as e:  # noqa: BLE001 - styling never costs an answer
            log.warning("persona: %s", e)
            return res

    def panel_person(self, user_id):
        """The person signed in to Home Assistant who opened the panel (ingress sends X-Remote-User-Id), or None."""
        from .speakers import resolve
        try:
            name, _ = resolve(self.people(), user=user_id)
        except Exception:  # noqa: BLE001
            return None
        return name

    def speaker_for(self, b):
        """From a request body: (viewer, how). viewer None = no speaker information given (sees everything) unless
        option unknown_caller is "guest"; "" = unknown; else a name."""
        from .speakers import resolve, VIEWER
        if VIEWER.get() is not None:
            # a token tied to a person (#48): always that person, whatever the body says; a guest token ("") stays a
            # guest: it can't claim a speaker in the body
            return VIEWER.get(), "token" if VIEWER.get() else "guest token"
        if b.get("speaker") is not None:
            return str(b["speaker"]).strip(), "given"
        clues = {k: b.get(k) for k in ("user", "user_id", "device_id", "area")}
        if not any(clues.values()):
            return (None, "no speaker information") if self.opts.get("unknown_caller") != "guest" else ("", "unknown")
        home = {e: c.get("state") for e, c in (self.home.catalog or {}).items() if e.startswith("person.")}
        name, how = resolve(self.people(), user=clues["user"] or clues["user_id"], device=clues["device_id"],
                            area=clues["area"], home=home)
        return (name or ""), how

    def scope_meta(self, meta, text, viewer):
        """A known person filing in the first person: personal (#48)."""
        from .speakers import scope_for
        if viewer and "scope" not in meta:
            scope, owner = scope_for(text, viewer, self.opts.get("personal_rule") or "first_person")
            meta = dict(meta, said_by=viewer, scope=scope, **({"owner": owner} if owner else {}))
        return meta

    def learn_house(self):
        """The nightly house model (#19, #39, #40, #41): habits filed as notes, suggestions kept for the panel."""
        from . import house
        st = self.mind.store
        # only the ones that run (in Home Assistant, or here with its copy off): a switched-off automation does nothing for
        # the habit, and kept its devices from ever being suggested (0.92)
        cfgs = [a.get("config") for eid, a in self.engine.autos.items() if a.get("config") and
                (a.get("ha_state") != "off" or eid in self.engine.owned)]
        model = house.learn(st, time.time(), cfgs, st.kv_get("suggestions_done") or [])
        st.kv_set("house_model", model)
        self.home.model = model
        house.file_habits(st, model)
        return len(model["habits"]), len(model["suggestions"]), len(model["baselines"])

    async def house_lists(self):
        states = await self.engine._get("states") or []
        services = await self.engine._get("services") or []
        return states, services

    def house_overview(self):
        from . import house
        st = self.mind.store
        m = st.kv_get("house_model") or {}
        done = st.kv_get("suggestions_done") or []
        notable = []
        for r in st.db.execute("SELECT id, created, title, meta FROM items WHERE source='home' AND created >= ? AND "
                               "meta LIKE '%salience%' ORDER BY created DESC LIMIT 300", (time.time() - 86400,)):
            mm = json.loads(r["meta"] or "{}")
            if (mm.get("salience") or 0) >= house.NOTABLE:
                notable.append({"id": r["id"], "created": r["created"], "title": r["title"],
                                "salience": mm["salience"], "why": mm.get("why"), "unusual": mm.get("unusual")})
        base = [{"entity_id": e, "name": b["name"], "low": round(b["all"]["lo"], 1), "high": round(b["all"]["hi"], 1),
                 "middle": round(b["all"]["med"], 1), "readings": b["all"]["n"]}
                for e, b in sorted((m.get("baselines") or {}).items(), key=lambda kv: kv[1]["name"])]
        return {"at": m.get("at"), "habits": [dict(h, text=house.habit_text(h)) for h in m.get("habits") or []],
                "suggestions": [x for x in m.get("suggestions") or [] if x["id"] not in done],
                "baselines": base, "notable": notable}

    async def suggestion(self, sid, op, enable=False):
        """Create (switched off unless enable) or dismiss a suggested automation. None if there's no such one."""
        from . import autodraft
        st = self.mind.store
        sug = next((x for x in (st.kv_get("house_model") or {}).get("suggestions") or [] if x["id"] == sid), None)
        if not sug or op not in ("create", "dismiss"):
            return None
        done = st.kv_get("suggestions_done") or []
        if op == "dismiss":
            st.kv_set("suggestions_done", done + [sid])
            return {"dismissed": sid}
        states, services = await self.house_lists()
        ents, svcs, names, _, _ = autodraft.house_lists(states, services)
        problems = autodraft.check(sug["config"], ents, svcs, names=names)
        if problems:
            return {"problems": problems}
        r = await self.engine.create(sug["config"], enable=enable)
        st.kv_set("suggestions_done", done + [sid])
        return r

    async def draft_automation(self, request, model=None):
        from . import autodraft
        if not request.strip():
            raise ValueError("say what the automation should do")
        states, services = await self.house_lists()
        name = model or self.opts.get("overnight_model") or (self.models.list() or [{}])[0].get("name")
        return await autodraft.draft(self.models.get(name), request, states, services,
                                     pin=str(self.opts.get("automation_pin") or ""))

    async def install_automation(self, cfg, enable=False, pin=""):
        """Install a drafted automation, checked again here: never trust a config because it was drafted."""
        from . import autodraft
        states, services = await self.house_lists()
        ents, svcs, names, _, _ = autodraft.house_lists(states, services)
        problems = autodraft.check(cfg, ents, svcs, pin=str(self.opts.get("automation_pin") or ""),
                                   given_pin=str(pin or ""), names=names)
        if problems:
            return {"installed": False, "problems": problems}
        return dict(await self.engine.create(cfg, enable=enable), installed=True)


# ---- HTTP ------------------------------------------------------------------------------------------------------
_KINDS = {str: "text", dict: "an object", list: "a list of text", float: "a number", bool: "true or false"}
TAGS = (list, str)              # tags: a list, or "a, b" (store.clean_tags splits it)


def as_who(b, field):
    """Who a request acts as: a token's person always; a guest token ("") can't name anyone in the body; with no
    token information (admin, the panel without a person) the body's field."""
    from .speakers import VIEWER
    v = VIEWER.get()
    return v if v is not None else (b.get(field) or None)


def check_types(b, types):
    """ValueError (a 400) when a field that is there has the wrong JSON type: str, dict, list (of text), bool, or
    float (any finite number), or a tuple of these. A missing field or null is left to the handler's default."""
    def fits(v, t):
        return (isinstance(v, bool) if t is bool else
                isinstance(v, str) if t is str else isinstance(v, dict) if t is dict else
                isinstance(v, list) and all(isinstance(x, str) for x in v) if t is list else
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v))
    for k, t in types.items():
        v, ts = b.get(k), t if isinstance(t, tuple) else (t,)
        if v is not None and not any(fits(v, x) for x in ts):
            raise ValueError(f"{k} should be {' or '.join(_KINDS[x] for x in ts)}")
    return b


from .privacy import guest_safe  # noqa: E402,F401  (kept importable from main)


def _asker():
    """Who is asking right now (a name, "" for someone unrecognised, None for no speaker information)."""
    from .speakers import VIEWER
    return VIEWER.get()


def decision_why(opts, plan, text, source, conversation_id, t0=None):
    """How a planned action was decided, for the decision log: the words, the channel, which model planned it
    (the local control model or a general one) and how long planning took."""
    local = (opts or {}).get("control_model") or ""
    by = plan.get("by")
    return {"request": text, "channel": source, "conversation_id": conversation_id, "model": by,
            "route": "reflex" if by == "reflex" else "local" if local and by == local else "cloud" if by else None,
            **({"records": plan["records"]} if plan.get("records") else {}),
            "latency_ms": round((time.monotonic() - t0) * 1000) if t0 else None,
            **({"confidence": plan["confidence"]} if plan.get("confidence") is not None else {})}


async def read_body(req, optional=False, **types):
    """The request's JSON body, which must be an object (a list, a string or no JSON at all is a 400). optional: no
    body (or null) is {}. types: field=str/dict/list/float, see check_types."""
    if optional and not req.can_read_body:
        b = {}
    else:
        try:
            b = await req.json()
        except ValueError:
            raise ValueError("send a JSON object as the body") from None
        if b is None and optional:
            b = {}
    if not isinstance(b, dict):
        raise ValueError("send a JSON object as the body")
    return check_types(b, types)


TRIES = {}              # /api/models/try runs in the background: id -> {"model", "of", "out", "task"}
BENCH = "https://raw.githubusercontent.com/Yitz42/home-mind/"


async def bench_set(session, name):
    """A test set from this app's own repository at one commit: nowhere else, no redirects, at most 6 MB."""
    if not re.fullmatch(r"[0-9a-f]{40}/bench/[A-Za-z0-9_-]{1,80}\.json", name):
        raise ValueError('set is "<40-digit commit>/bench/<name>.json"')
    import aiohttp
    async with session.get(BENCH + name, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=60)) as r:
        if r.status != 200:
            raise ValueError(f"no such set ({r.status})")
        raw = b""
        async for part in r.content.iter_chunked(1 << 16):
            raw += part
            if len(raw) > 6 << 20:
                raise ValueError("the set is over 6 MB")
    try:
        got = json.loads(raw)
    except ValueError:
        raise ValueError("the set isn't JSON") from None
    if not isinstance(got, list):
        raise ValueError("the set isn't a list")
    return got


def num(v, name, default, lo, hi, cast=int):
    """A number from a query parameter or body field, clamped to [lo, hi]: missing or empty is the default; text that
    isn't a number, nan and inf are a 400."""
    if v is None or v == "":
        return default
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} should be a number") from None
    if not math.isfinite(x):
        raise ValueError(f"{name} should be a number")
    return cast(min(hi, max(lo, x)))


def whole(v, name="id"):
    """A whole number id from a path or body (an int, or digits): 1.5, true or 'abc' are a 400, never rounded to
    another item's id."""
    if isinstance(v, bool) or not isinstance(v, (int, str)) or not re.fullmatch(r"\s*-?\d{1,19}\s*", str(v)):
        raise ValueError(f"{name} should be a whole number")
    return int(v)


# ---- other computers on the network (0.90.0) --------------------------------------------------------------------
# The Databases page (/db) and its key exchange (/api/db/key) are the only things on the direct port that answer
# without a token. A Databases-only key (tokens.py, scope "databases") sent in the X-Home-Mind-Token header, or kept
# in the HttpOnly cookie that /api/db/key sets, reaches /api/db, /api/db/search and /api/db/open and nothing else.
# A request that relies on the page or the cookie must name this machine in Host (an IP address, a one-word name or a
# home-network name: .local .lan .home .internal .home.arpa .ts.net, or one in option lan_hosts) and may only come
# from its own page (Origin), so a web page elsewhere can't use a browser on the network to reach it. Database
# requests are limited to 120 a minute per address, and 10 wrong keys in 10 minutes lock an address out for 10.
DB_COOKIE = "hm_db"
_LAN_SUFFIX = (".local", ".lan", ".home", ".internal", ".home.arpa", ".ts.net")
_BAD, _HITS = {}, {}


def _host_ok(host, extra=()):
    h = (host or "").strip().lower()
    h = h[1:h.index("]")] if h.startswith("[") and "]" in h else h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    if not h:
        return False
    try:
        import ipaddress
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    return "." not in h or h.endswith(_LAN_SUFFIX) or h in {x.strip().lower() for x in extra if x}


def _origin_ok(request):
    o = request.headers.get("Origin")
    if not o:
        return True
    from urllib.parse import urlsplit
    return urlsplit(o).netloc.lower() == _req_host(request).lower()


def _req_host(request):
    return getattr(request, "host", None) or (getattr(request, "headers", None) or {}).get("Host") or ""


def _locked(peer, now=None):
    now = now or time.time()
    _BAD[peer] = [t for t in _BAD.get(peer, []) if now - t < 600]
    return len(_BAD[peer]) >= 10


def _bad_key(peer):
    _BAD.setdefault(peer, []).append(time.time())
    if len(_BAD) > 5000:
        _BAD.clear()


def _too_many(peer, now=None):
    now = now or time.time()
    hits = [t for t in _HITS.get(peer, []) if now - t < 60]
    hits.append(now)
    _HITS[peer] = hits
    if len(_HITS) > 5000:
        _HITS.clear()
    return len(hits) > 120


def build(app_state):
    lan_hosts = [h for h in str((getattr(app_state, "opts", None) or {}).get("lan_hosts") or "").split(",") if h.strip()]

    @web.middleware
    async def auth(request, handler):
        if request.method == "OPTIONS":
            return web.Response(status=204)
        peer = request.remote or ""
        tok = request.headers.get("X-Home-Mind-Token") or request.headers.get("Authorization", "").removeprefix("Bearer ")
        if peer not in INGRESS_IPS:
            from .tokens import needed as _needed
            if _locked(peer):
                return web.json_response({"error": "too many wrong keys from this address: try again in 10 minutes"},
                                         status=429)
            open_page = (request.method in ("GET", "HEAD") and request.path == "/db") or request.path == "/api/db/key"
            cookie = (getattr(request, "cookies", None) or {}).get(DB_COOKIE) if not tok else None
            if open_page or cookie:
                if not _host_ok(_req_host(request), lan_hosts) or not _origin_ok(request):
                    return web.json_response({"error": "not from this machine's own address or page"}, status=403)
            if (open_page or cookie) and _too_many(peer):
                return web.json_response({"error": "too many requests: slow down"}, status=429)
            if open_page:
                return await handler(request)
            if cookie:
                rec = app_state.tokens.check(cookie)
                if rec and _needed(request.method, request.path) == "databases":
                    request["scope"], request["token"] = "databases", rec
                    from .speakers import VIEWER
                    tv = VIEWER.set("")
                    try:
                        return await handler(request)
                    finally:
                        VIEWER.reset(tv)
                if not rec:
                    _bad_key(peer)
                return web.json_response({"error": "sign in again on the Databases page" if not rec else
                                          "this key only reaches the Databases page"}, status=401 if not rec else 403)
        if peer in INGRESS_IPS or (tok and secrets.compare_digest(tok.encode("utf-8", "surrogateescape"),
                                                                  str(app_state.token).encode())):
            request["scope"] = "admin"
            hdr_v = (request.headers.get("X-Home-Mind-Viewer") or "").strip()
            uid = request.headers.get("X-Remote-User-Id") if peer in INGRESS_IPS else None
            who = app_state.panel_person(uid) if uid and hasattr(app_state, "panel_person") else None
            if hdr_v:
                if hdr_v.lower() == "household":
                    who = ""
                else:
                    known = {str(p.get("name") or "").lower(): p.get("name") for p in (app_state.people() or []) if p.get("name")}
                    if hdr_v.lower() in known:
                        who = known[hdr_v.lower()]
            if who is not None:     # admin viewer override or HA panel user
                from .speakers import VIEWER
                tv = VIEWER.set(who)
                try:
                    return await handler(request)
                finally:
                    VIEWER.reset(tv)
            return await handler(request)
        rec = app_state.tokens.check(tok) if tok else None
        if rec and rec["scope"] == "databases" and peer not in INGRESS_IPS and _too_many(peer):
            return web.json_response({"error": "too many requests: slow down"}, status=429)
        if rec:                     # a scoped token (#27)
            from .tokens import needed, allows
            need = needed(request.method, request.path)
            if not allows(rec["scope"], need):
                return web.json_response({"error": f"this token ({rec['name']}) can {rec['scope']}; this needs {need}"},
                                         status=403)
            request["scope"], request["token"] = rec["scope"], rec
            if rec.get("person") or rec["scope"] != "admin":
                # answered as that person (#48); a read/write token tied to no one is a guest (household notes only)
                from .speakers import VIEWER
                tv = VIEWER.set(rec.get("person") or "")
                try:
                    return await handler(request)
                finally:
                    VIEWER.reset(tv)
            return await handler(request)
        if os.environ.get("HOME_MIND_OPEN") == "1" and peer in ("127.0.0.1", "::1"):
            return await handler(request)
        if tok and peer not in INGRESS_IPS:
            _bad_key(peer)
        return web.json_response({"error": "not allowed: send the token from /data/token, or one made on the Models tab "
                                           "(Access tokens), as header X-Home-Mind-Token" if not tok else
                                           "not allowed: that token is unknown or was revoked"}, status=401)

    @web.middleware
    async def errors(request, handler):
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except KeyError as e:                           # b["question"] with no question: say which field
            msg = str(e.args[0]) if e.args else "missing field"
            return web.json_response({"error": f"missing {msg}" if re.fullmatch(r"\w+", msg) else msg}, status=400)
        except (ValueError, OverflowError) as e:        # bad input (OverflowError: a number too big for SQLite)
            return web.json_response({"error": str(e)}, status=400)
        except PermissionError as e:                    # allowed in general, not this (a guest changing personal data)
            return web.json_response({"error": str(e)}, status=403)
        except ModelError as e:                         # the model behind it failed: not this server's bug
            return web.json_response({"error": str(e)}, status=502)
        except Exception as e:  # noqa: BLE001
            log.exception("request failed")
            return web.json_response({"error": f"{type(e).__name__}: {e}"}, status=500)

    A, st = app_state, app_state.mind.store
    from .speakers import VIEWER, visible, sql as vis_sql
    from .tokens import allows
    seen_id = lambda i: bool(i) and st.seen(int(i)) is not None      # noqa: E731 - may the viewer see this item (#48)
    J = lambda x, status=200: web.json_response(x, status=status, dumps=lambda o: json.dumps(o, default=str))
    r = web.RouteTableDef()

    def model_ok(b):
        """An unknown model name is the caller's mistake (400), not a model failure."""
        m = b.get("model")
        if m in (None, ""):
            return b
        # the project suite takes "keeper+answerer": one model keeps the notes, the other answers
        names = m.split("+") if isinstance(m, str) and b.get("suite") in ("project", "project-wide", "project-hard") else [m]
        for nm in names:
            if not isinstance(nm, str) or nm.strip() not in A.models.models:
                raise ValueError(f"no model named {nm!r}; have: {', '.join(A.models.models)}")
        return b

    @r.get("/")
    async def index(_):
        return web.FileResponse(os.path.join(WEB, "index.html"), headers={"Cache-Control": "no-cache"})

    @r.get("/plate")
    async def plate_page(_):
        """The phone slicer: the printer's plate full screen (3D Print > Plate). Its calls go to /api/print (admin)."""
        return web.FileResponse(os.path.join(WEB, "plate.html"), headers={"Cache-Control": "no-cache"})

    @r.get("/vendor/{name}")
    async def vendor_file(q):
        """Libraries the pages load (three.js for the plate; the file viewers' PDF.js, epub.js, STEP reader, DXF reader
        and map), shipped in web/vendor: scripts, the STEP reader's WebAssembly, and the map's stylesheet."""
        name = q.match_info["name"]
        m = re.fullmatch(r"[A-Za-z0-9._-]+\.(js|wasm|css)", name)
        if not m:
            raise web.HTTPNotFound()
        path = os.path.join(WEB, "vendor", name)
        if not os.path.isfile(path):
            raise web.HTTPNotFound()
        ctype = {"js": "text/javascript", "wasm": "application/wasm", "css": "text/css"}[m.group(1)]
        return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "public, max-age=604800"})

    @r.get("/api/status")
    async def status(_):
        return J(A.status())

    @r.get("/api/recall")
    async def recall(q):
        p = q.query
        from .mind import lookup
        res = await asyncio.to_thread(lookup, st, p.get("q", ""), num(p.get("limit"), "limit", 10, 1, 200),
                                      p.get("shelf"), p.get("kind"), p.get("old") == "1", p.get("touch", "1") == "1",
                                      extras=_raw(p) is False,
                                      docs=A.docs if _raw(p) is False else None,
                                      pages=A.pages if _raw(p) is False else None,
                                      cloud_never=getattr(A.mind, "PRIVATE_CLOUD", "") == "never")
        if not _raw(p):
            # what leaves through this lookup goes to Jeeves (Claude in the cloud): hide secrets not asked for
            from . import privacy as sec
            from .store import words, names_in
            qq = st.fix_typos(p.get("q", ""))
            res = [dict(h, body=sec.mask(h.get("body") or "", qq, words, names_in),
                        title=sec.mask(h.get("title") or "", qq, words, names_in)) for h in res]
        if not p.get("shelf") and not p.get("kind"):
            # a question about a day ("what do I have Monday?") gets that day's calendar events first
            from .calendars import asked_days
            days = asked_days(p.get("q", ""), datetime.now().date())
            evs = list({e["id"]: e for d in reversed(days) for e in reversed(A.calendars.events_on(d, p.get("q", "")))}.values())[::-1]
            if evs:
                ids = {e["id"] for e in evs}
                res = [dict(e, score=99.0) for e in evs] + [h for h in res if h["id"] not in ids]
            # a question about food at home gets the pantry
            from .pantry import pantry_asked
            if pantry_asked(p.get("q", ""), A.pantry):
                res = [{"id": 0, "title": "Pantry", "body": A.pantry.lines(), "shelf": "pantry", "kind": "note",
                        "updated": time.time(), "score": 97.0}] + res
            # a question about how a reading went ("coldest this week") gets a summary of its dated readings
            if A.home.catalog:
                hist = A.home.series_lines(p.get("q", ""))
                if hist:
                    res = [{"id": 0, "title": "Reading history", "body": hist, "shelf": "home/history", "kind": "note",
                            "updated": time.time(), "score": 98.0}] + res
        return J(guest_safe(res))

    def _raw(p):
        """raw=1 (no masking, no extras) is for a person's own client, never a guest."""
        from .speakers import VIEWER
        return p.get("raw") == "1" and VIEWER.get() != ""

    @r.post("/api/remember")
    async def remember(q):
        b = await read_body(q, text=str, title=str, kind=str, shelf=str, tags=TAGS, key=str, meta=dict, scope=str,
                            owner=str, source=str)
        from .speakers import own_meta
        meta = own_meta(dict(b.get("meta") or {}, **({"inferred": True} if b.get("inferred") else {})))
        if b.get("scope") in ("personal", "household"):
            meta["scope"] = b["scope"]
            if b["scope"] == "personal":
                meta["owner"] = as_who(b, "owner") or A.speaker_for(b)[0] or ""
                if not meta["owner"]:
                    raise ValueError("a personal note needs an owner (a guest can't file one)")
        meta = A.scope_meta(meta, b.get("text", ""), A.speaker_for(b)[0])
        return J(st.remember(text=b.get("text", ""), title=b.get("title", ""), kind=b.get("kind", "note"),
                             shelf=b.get("shelf", "inbox"), tags=b.get("tags"), key=b.get("key"), meta=meta or None,
                             source=b.get("source", "api"), at=b.get("at")))

    @r.get("/api/glance")
    async def glance_get(q):
        # a watch-sized look at right now (the Pebble card): next event, top tasks, the day's check-in, approvals
        from .nowboard import glance
        return J(glance(A, A.speaker_for(dict(q.query))[0]))

    @r.post("/api/capture")
    async def capture_post(q):
        # one-tap capture from a watch or a shortcut: "idea: ...", "journal: ...", "note to self: ..." as by voice;
        # plain text is filed by kind (idea, journal or note; idea when not given)
        b = await read_body(q, text=str, kind=str)
        text = (b.get("text") or "").strip()
        if len(text) < 2:
            raise ValueError("text is needed")
        from .ask_actions import _handle_capture, capture_parse
        if not capture_parse(text):
            kind = (b.get("kind") or "idea").lower()
            if kind not in ("idea", "journal", "note"):
                raise ValueError("kind is idea, journal or note")
            text = {"idea": "idea: ", "journal": "journal: ", "note": "note to self: "}[kind] + text
        who = A.speaker_for(b)[0]
        r = await _handle_capture(A, text, who, voice=False)
        if not r:
            raise ValueError("nothing to save (a question isn't captured)")
        return J({"saved_to": r["captured"], "answer": r["answer"], "id": (r.get("remembered") or {}).get("id")})

    @r.get("/api/review")
    async def review(_):
        return J(st.review_queue())

    @r.get("/api/browse")
    async def browse(q):
        return J(st.browse(q.query.get("shelf")))

    @r.get("/api/item/{id}")
    async def item(q):
        i = whole(q.match_info["id"])
        d = st.seen(i, history=True)
        if d:
            # other versions of the same fact, as the brain groups them when searching
            res = st.recall(d["title"], limit=12, include_old=True, touch=False)
            mine = next((h for h in res if h["id"] == i), {})
            head = mine.get("newer") or i
            d["versions"] = [{"id": h["id"], "title": h["title"], "created": h["created"], "status": h["status"],
                              "current": not h.get("newer")}
                             for h in res if h["id"] != i and (h["id"] == head or h.get("newer") == head)]
            d["newer"] = mine.get("newer")
        return J(guest_safe(d))

    @r.get("/api/recent")
    async def recent(q):
        hours = num(q.query.get("hours"), "hours", 48.0, 0, 24 * 365 * 100, float)
        lim = num(q.query.get("limit"), "limit", 100, 1, 500)
        f = q.query.get("filter", "told")
        where = {"told": "source NOT IN ('home','calendar','ticktick','automations','habits','tidy','evening') AND source NOT LIKE 'pack:%'", "all": "1=1",
                 "calendar": "source='calendar'", "house": "source='home'", "automations": "source='automations'",
                 "archived": "status='archived'"}.get(f, "1=1")
        col = "updated" if f == "archived" else "created"
        vs, va = vis_sql()
        rows = st.db.execute(f"SELECT * FROM items WHERE {where} AND {vs} AND {col} >= ? ORDER BY {col} DESC LIMIT ?",
                             (*va, time.time() - hours * 3600, lim)).fetchall()
        return J(guest_safe([{k: v for k, v in st._row(r).items() if k in ("id", "title", "body", "shelf", "kind",
                                                                           "source", "created", "status", "meta")}
                              for r in rows]))

    @r.post("/api/item/{id}/{op}")
    async def item_op(q):
        i, op = whole(q.match_info["id"]), q.match_info["op"]
        try:
            st.check_seen(i)
        except KeyError:
            return J({"error": f"no item {i}"}, status=404)     # the same answer as missing: no counting by id
        if not st.get(i):                       # missing: not a silent "archived" for an item that isn't there
            return J({"error": f"no item {i}"}, status=404)
        if op == "forget":
            return J(st.set_status(i, "archived"))
        if op == "restore":
            return J(st.set_status(i, "active"))
        if op == "revise":
            b = await read_body(q, title=str, text=str, shelf=str, tags=TAGS, key=str, meta=dict)
            if not any(b.get(k) is not None for k in ("title", "text", "shelf", "tags", "key", "meta")):
                raise ValueError("nothing to change: give title, text, shelf, tags, key or meta")
            from .speakers import own_meta
            return J(st.revise(i, title=b.get("title"), body=b.get("text"), shelf=b.get("shelf"), tags=b.get("tags"),
                               key=b.get("key"), meta=own_meta(b.get("meta"))))
        if op == "sensitive":
            b = await read_body(q)
            d = st.get(i)
            meta = dict(d["meta"] or {}, sensitive=bool(b.get("value")))
            with st.lock:
                st.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(meta), i))
                st.db.commit()
            st.seal_item(i) if meta["sensitive"] else st.unseal_item(i)
            return J({"id": i, "sensitive": meta["sensitive"]})
        if op == "feedback":
            b = await read_body(q, note=str)
            return J(st.feedback(i, bool(b.get("helpful")), b.get("note", "")))
        if op == "confirm":
            return J(st.confirm(i))
        if op == "photo":                       # #36: multipart file (+ caption)
            if not q.content_type.startswith("multipart/"):
                return J({"error": "send the photo as multipart/form-data (a file, and a caption)"}, status=400)
            rd = await q.multipart()
            data, caption = None, ""
            async for part in rd:
                if part.name == "caption":
                    caption = (await part.text())[:200]
                elif part.filename:
                    data = await part.read(decode=False)
            try:
                return J(await asyncio.to_thread(A.photos.add, i, data, caption))
            except (ValueError, KeyError) as e:
                return J({"error": str(e)}, status=400)
        if op == "keep":                        # #32: leave it on its shelf, don't suggest another
            d = st.get(i)
            m = {k: v for k, v in (d["meta"] or {}).items() if k not in ("suggested_shelf", "suggested_p")}
            m["keep_shelf"] = True
            with st.lock:
                st.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(m), i))
                st.db.commit()
            return J({"id": i, "kept": d["shelf"]})
        if op == "move":           # to another shelf; filing learns from where notes are (#58, #59)
            b = await read_body(q, shelf=str)
            from .store import clean_shelf
            shelf = clean_shelf(b.get("shelf") or "")
            if not shelf or shelf == "inbox" and not b.get("allow_inbox"):
                raise ValueError("give a shelf")
            d = st.get(i)
            m = {k: v for k, v in (d["meta"] or {}).items() if k not in ("suggested_shelf", "suggested_p")}
            if d["shelf"] != shelf:
                m["moved_from"] = d["shelf"]
            with st.lock:
                st.db.execute("UPDATE items SET shelf=?, meta=?, updated=? WHERE id=?", (shelf, json.dumps(m), st.clock(), i))
                st.db.commit()
            if st.filer:
                st.filer._model = None
            st.log("move", i, shelf=shelf, was=d["shelf"])
            return J({"id": i, "shelf": shelf})
        if op == "scope":          # personal (one person) or household (everyone), #48
            b = await read_body(q, scope=str, owner=str)
            d = st.get(i)
            if not d or b.get("scope") not in ("personal", "household"):
                raise ValueError("scope is personal or household")
            m = dict(d["meta"], scope=b["scope"])
            if b["scope"] == "personal":
                m["owner"] = as_who(b, "owner") if VIEWER.get() is not None else \
                    (b.get("owner") or m.get("owner") or m.get("said_by") or "")
                if not m["owner"]:
                    raise ValueError("a personal note needs an owner")
            with st.lock:
                st.db.execute("UPDATE items SET meta=? WHERE id=?", (json.dumps(m), i))
                st.db.commit()
            return J({"id": i, "scope": b["scope"], "owner": m.get("owner")})
        if op == "purge":          # delete for good: needs {"confirm": true}
            b = await read_body(q, optional=True)
            if b.get("confirm") is not True:
                return J({"error": "send {\"confirm\": true} to delete for good (this cannot be undone)"}, status=400)
            return J(st.purge([i]))
        raise web.HTTPNotFound()

    @r.post("/api/purge_about")
    async def purge_about(q):
        b = await read_body(q, name=str)
        if b.get("confirm") is not True or not (b.get("name") or "").strip():
            return J({"error": "send {\"name\": ..., \"confirm\": true} to delete for good (this cannot be undone)"},
                     status=400)
        return J(st.purge_about(b["name"]))

    @r.get("/api/tasks")
    async def tasks(q):
        return J(st.tasks(project=q.query.get("project"), status=q.query.get("status", "open")))

    @r.get("/api/models")
    async def models(_):
        return J(A.models.list())

    @r.post("/api/models/check")
    async def models_check(_):
        return J(await A.models.check_all())

    @r.get("/api/models/loaded")
    async def models_loaded(_):
        """What each Ollama computer has in memory, and how much of each model is on its GPU (0.59.1)."""
        return J({"hosts": await A.models.loaded()})

    @r.post("/api/models/unload")
    async def models_unload(q):
        """{"name": a Home Mind model name or an Ollama model id; leave it out (or "all") for everything}: frees the
        GPU. Nothing is deleted: the next call loads the model again (0.59.1)."""
        b = await read_body(q, optional=True, name=str)
        try:
            return J(await A.models.unload(b.get("name") or None))
        except ModelError as e:
            return J({"error": str(e)}, status=400)

    @r.post("/api/models/try")
    async def models_try(q):
        """Prompts straight to one of your own models, for grading it: {"model", "items": [{"system"?, "messages" (or
        "prompt"), "schema"?, "max_tokens"?, "temperature"?}, ...]}, at most 60, one after another. Instead of items,
        "set": "<commit>/bench/<name>.json" reads them (a list, at most 400) from this app's own repository, with "from"
        and "count" for a part. With "job": true it answers at once with an id and works on in the background (one run at a
        time): GET ?id= has what is done so far, "stop": id ends it. Nothing is kept: no notes, no history, no learning. Cloud models (they cost money) are
        refused."""
        b = model_ok(await read_body(q, model=str, set=str))
        if b.get("stop"):
            t = TRIES.get(str(b["stop"]))
            if t is None:
                raise ValueError("no run with that id")
            t["task"].cancel()
            return J({"stopped": b["stop"]})
        if not b.get("model"):
            raise ValueError("say which model")
        m = A.models.get(b["model"].strip())
        if m.type not in ("ollama", "mock"):
            raise ValueError(f"{m.name} isn't one of your own (Ollama) models")
        items, most = b.get("items") or [], 60
        if b.get("set"):
            items, most = await bench_set(A.ha.session, b["set"]), 400
            a = num(b.get("from"), "from", 0, 0, len(items))
            items = items[a:a + num(b.get("count"), "count", 400, 1, 400)]
        if not isinstance(items, list) or not 1 <= len(items) <= most or not all(isinstance(i, dict) for i in items):
            raise ValueError(f"items is a list of 1 to {most} objects")
        jobs = []
        for i in items:
            msgs = i.get("messages") or [{"role": "user", "content": str(i.get("prompt") or "")}]
            if not isinstance(msgs, list) or not all(isinstance(x, dict) and x.get("role") in ("user", "assistant", "system") and
                                                     isinstance(x.get("content"), str) for x in msgs):
                raise ValueError("messages is a list of {role, content}")
            sch = i.get("schema")
            if sch is not None and not isinstance(sch, dict):
                raise ValueError("schema is an object")
            jobs.append((str(i.get("system") or ""), msgs, num(i.get("max_tokens"), "max_tokens", 300, 1, 4000),
                         num(i.get("temperature"), "temperature", 0.2, 0, 2, float), sch))
        out = []

        async def run():
            for system, msgs, mt, temp, sch in jobs:
                out.append(await one(system, msgs, mt, temp, sch))

        async def one(system, msgs, mt, temp, sch):
            try:
                r_ = await m.chat(system, msgs, max_tokens=mt, temperature=temp, **({"schema": sch} if sch else {}))
                return {"text": r_["text"], "ms": r_["ms"], "tokens_in": r_["tokens_in"], "tokens_out": r_["tokens_out"]}
            except ModelError as e:
                return {"error": str(e)}
            except Exception as e:  # noqa: BLE001 - report unexpected failures instead of letting a background run die silently
                log.warning("models/try: %s: %s", type(e).__name__, e)
                return {"error": f"{type(e).__name__}: {e}"}
        if b.get("job"):
            if any(not t["task"].done() for t in TRIES.values()):
                raise ValueError("a run is still going; stop it or wait")
            i = secrets.token_hex(4)
            TRIES[i] = {"model": m.name, "of": len(jobs), "out": out, "task": asyncio.create_task(run())}
            for old in list(TRIES)[:-3]:
                TRIES.pop(old)
            return J({"id": i, "of": len(jobs)})
        task = asyncio.create_task(run())
        while not task.done():              # whoever asked has gone: stop, the model is needed for people
            await asyncio.wait({task}, timeout=1)
            t = getattr(q, "transport", task)
            if not task.done() and (t is None or t is not task and t.is_closing()):
                task.cancel()
        await task
        return J({"model": m.name, "out": out})

    @r.get("/api/models/try")
    async def models_try_get(q):
        """A background run's answers so far: ?id=, &from= for the ones after that many."""
        t = TRIES.get(q.query.get("id") or "")
        if t is None:
            raise ValueError("no run with that id")
        a = num(q.query.get("from"), "from", 0, 0, 1000)
        return J({"model": t["model"], "of": t["of"], "done": len(t["out"]), "running": not t["task"].done(), "out": t["out"][a:]})

    @r.post("/api/converse")
    async def converse(q):
        """One voice turn for the bridge's conversation agent: {"text", "conversation_id"?, "user_id"?, "device_id"?,
        "area"?, "language"?, "front_end"?}. With Accept: application/x-ndjson the answer streams as events (an
        acknowledgement at 1.5 s, then one sentence at a time); otherwise the events come back together."""
        from . import voice
        b = await read_body(q, text=str, conversation_id=str, user_id=str, device_id=str, area=str, language=str,
                            front_end=str)
        scope = q.get("scope", "admin")
        if "ndjson" in (q.headers.get("Accept") or "") and hasattr(web, "StreamResponse"):
            resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson", "Cache-Control": "no-cache"})
            await resp.prepare(q)
            events = voice.converse(A, b, scope)
            try:
                async for ev in events:
                    await resp.write(voice.ndjson(ev))
                await resp.write_eof()
            except ConnectionResetError:        # whoever asked stopped listening; what they asked for still finishes
                log.info("voice: the listener left before the answer was done")
                await events.aclose()
            return resp
        events = [ev async for ev in voice.converse(A, b, scope)]
        return J(dict(events[-1], events=events[:-1]))

    @r.post("/api/ask")
    async def ask(q):
        b = model_ok(await read_body(q, question=str, conversation_id=str, speaker=str, user=str, deadline=float,
                                     front_end=str))
        b.pop("t_start", None)              # the clock is ours
        return J(await A.answer(b, q.get("scope", "admin")))

    @r.get("/api/daysheet")
    async def daysheet_get(q):
        """The page a question about your day is answered from (daysheet.py): ?q=, &who="""
        from . import daysheet
        from .speakers import VIEWER
        text = (q.query.get("q") or "").strip()[:400]
        who = as_who(dict(q.query), "who") or ""        # a token's own person, whoever the address names
        if not who and VIEWER.get() is not None:
            return J({"error": "that page is someone's day: a guest can't see it"}, 403)
        page, body = await daysheet.DaySheet(A, A.own).text(text, who)
        return J({"page": page, "personal": body, "used": daysheet.wants(text, A.own), "chars": len(page)})

    @r.get("/api/ask/inspect")
    async def ask_inspect(q):
        limit = num(q.query.get("limit"), "limit", 10, 1, 50)
        flagged = str(q.query.get("flagged") or "").lower() in ("1", "true", "yes")
        return J(A.mind.inspect_answers(limit=limit, flagged_only=flagged))

    @r.post("/api/organize")
    async def organize(q):
        b = model_ok(await read_body(q, text=str, model=str))
        if not (b.get("text") or "").strip() or not b.get("model"):
            raise ValueError("give text and model")
        return J(await A.mind.organize(b["text"], b["model"], source="api"))

    @r.get("/api/suites")
    async def suites_(_):
        return J(SUITE_INFO)

    @r.post("/api/tests")
    async def tests(q):
        b = model_ok(await read_body(q, suite=str, arm=str, seed=float, n=float, ingest=str, order=str, variant=str,
                                     split=str, guess_timeout=float, questions=str, switches=str, judge=str,
                                     rejudge=str))
        run = A.mind.start_test(b["suite"], b.get("arm", "brain"), b.get("model") or None, b.get("seed"),
                                b.get("n"), b.get("ingest", "raw"), bool(b.get("keyed")),
                                bool(b.get("expand")), b.get("order") or "default", bool(b.get("notes_first")),
                                variant=b.get("variant") or None, split=b.get("split") or None,
                                guess_timeout=b.get("guess_timeout"), questions=b.get("questions") or None,
                                switches=b.get("switches") or None, judge=b.get("judge") or None,
                                rejudge=b.get("rejudge") or None)
        return J({"id": run["id"], "status": run["status"], "seed": run["seed"]})

    @r.get("/api/think")
    async def think_get(q):
        th = getattr(A, "thinker", None)
        if th is None:
            raise ValueError("the think path isn't running")
        days = num(q.query.get("days"), "days", 30, 1, 60)
        return J({"on": th.on(), "chain": th.chain(), "stats": th.stats(days), "skills": th.skills.all()})

    @r.post("/api/think/skills")
    async def think_skills(q):
        b = await read_body(q, id=str, op=str)
        th = getattr(A, "thinker", None)
        if th is None:
            raise ValueError("the think path isn't running")
        op = b.get("op")
        if op == "delete":
            th.skills.delete(b.get("id") or "")
        elif op in ("retire", "restore", "trust"):
            th.skills.set_status(b.get("id") or "", {"retire": "retired", "restore": "trial", "trust": "trusted"}[op])
        else:
            raise ValueError("op is retire, restore, trust or delete")
        return J(th.skills.get(b["id"]) or {"deleted": b["id"]})

    @r.get("/api/think/projects")
    async def think_projects(q):
        th = getattr(A, "thinker", None)
        if th is None:
            raise ValueError("the think path isn't running")
        from .projects import render
        return J([dict(st, text=render(st)) for st in th.projects.all()])

    @r.post("/api/think/projects")
    async def think_projects_change(q):
        b = await read_body(q, name=str, op=str)
        th = getattr(A, "thinker", None)
        if th is None:
            raise ValueError("the think path isn't running")
        if b.get("op") != "delete":
            raise ValueError("op is delete")
        if not th.projects.delete(b.get("name") or ""):
            raise ValueError(f"no project {b.get('name')!r}")
        return J({"deleted": b["name"]})

    @r.post("/api/think/solve")
    async def think_solve(q):
        """The think path alone, for testing a task (the Ask box routes there by itself)."""
        b = model_ok(await read_body(q, question=str))
        th = getattr(A, "thinker", None)
        if th is None:
            raise ValueError("the think path isn't running")
        if not (b.get("question") or "").strip():
            raise ValueError("give a question")
        who, _how = A.speaker_for(b)
        res = await th.solve(b["question"], who=who, why="forced")
        return J(res or {"answer": None, "think": {"by": None}})

    @r.get("/api/runs")
    async def runs(q):
        return J(st.runs(limit=num(q.query.get("limit"), "limit", 50, 1, 500), suite=q.query.get("suite")))

    @r.get("/api/runs/{id}")
    async def run(q):
        return J(st.run(q.match_info["id"]))

    @r.get("/api/trend")
    async def trend(q):
        return J(st.trend(q.query["suite"], q.query.get("name", "accuracy"), q.query.get("arm")))

    @r.get("/api/structure")
    async def structure_get(_):
        from . import structure
        from .cases import Cases
        out = structure.overview(st, time.time())
        out["duplicates"] = [{"a": {k: x[k] for k in ("id", "title")}, "b": {k: y[k] for k in ("id", "title")}}
                             for x, y in ((st.seen(a), st.seen(b)) for a, b in (st.kv_get("tidy_pairs") or []))
                             if x and y and x["status"] == "active" and y["status"] == "active"]
        out["conflicts"] = [{"a": {k: x[k] for k in ("id", "title")}, "b": {k: y[k] for k in ("id", "title")}, "why": w}
                            for x, y, w in ((st.seen(a), st.seen(b), w) for a, b, w in (st.kv_get("tidy_conflicts") or []))
                            if x and y and x["status"] == "active" and y["status"] == "active"]
        out["cases"] = Cases(st).all()
        return J(out)

    @r.get("/api/profile")
    async def profile_get(_):
        from . import structure
        return J({"lines": structure.profile(st), "max": structure.PROFILE_MAX})

    @r.get("/api/tidy")
    async def tidy_get(q):
        from . import tidy
        if q.query.get("now") == "1" and not allows(q.get("scope", "admin"), "write"):
            return J({"error": "tidying now rolls up and archives old logs: this needs a write token"}, status=403)
        pairs = tidy.run(st) if q.query.get("now") == "1" else (st.kv_get("tidy_pairs") or [])
        return J({"pairs": [{"a": st.seen(a), "b": st.seen(b)} for a, b in pairs if seen_id(a) and seen_id(b)]})

    @r.get("/api/cases")
    async def cases_get(_):
        from .cases import Cases
        return J({"cases": Cases(st).all()})

    @r.post("/api/cases")
    async def cases_add(q):
        from .cases import Cases
        b = await read_body(q, question=str, right=str, wrong=str)
        return J({"id": Cases(st).add(b["question"], b["right"], b.get("wrong", ""))})

    @r.post("/api/cases/{id}/remove")
    async def cases_remove(q):
        from .cases import Cases
        i = whole(q.match_info["id"])
        Cases(st).remove(i)
        return J({"removed": i})

    @r.get("/api/usage")
    async def usage(q):
        days = num(q.query.get("days"), "days", 30, 1, 3650)
        return J(dict(A.usage.summary(days), rows=A.usage.rows(days)))

    @r.get("/api/events")
    async def events(q):
        rows = [dict(x) for x in st.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",
                                                (num(q.query.get("limit"), "limit", 100, 1, 1000),))]
        if VIEWER.get() is not None:    # a person-bound token: not what others asked, nor events about their notes
            rows = [x for x in rows if x["type"] not in PRIVATE_EVENTS and (not x["item_id"] or seen_id(x["item_id"]))]
        return J(rows)

    @r.get("/api/updates")
    async def updates(_):
        return J(await A.updater.check())

    @r.post("/api/updates/apply")
    async def updates_apply(_):
        return J(await A.updater.apply())

    @r.get("/api/home")
    async def home_status(q):
        if not A.home.catalog:
            await A.home.refresh()
        qs = q.query.get("q")
        if qs:
            return J({"now": A.home.now_lines(qs)})
        return J({"things": [{"entity_id": e, "name": c["name"], "kind": c["kind"], "now": A.home.describe(e),
                              "controllable": A.home.allowed(e)} for e, c in sorted(A.home.catalog.items())]})

    @r.post("/api/home/act")
    async def home_act(q):
        b = await read_body(q, entity_id=str, action=str, source=str)
        if not A.home.catalog:
            await A.home.refresh()
        try:
            return J(await A.act_checked(b["entity_id"], b["action"], b.get("value"), b.get("source", "api"),
                                         confirm=b.get("confirm") is True))
        except (ValueError, PermissionError) as e:
            return J({"error": str(e)}, status=400)

    @r.get("/api/decisions")
    async def decisions_list(q):
        """The decision log: newest first. ?entity_id= ?limit= ?status=done|refused"""
        if A.decisions is None:
            return J({"error": "the decision log isn't running"}, status=503)
        limit = num(q.query.get("limit"), "limit", 50, 1, 500)
        return J({"decisions": A.decisions.recent(limit, q.query.get("entity_id"), status=q.query.get("status"))})

    @r.get("/api/decisions/stats")
    async def decisions_stats(q):
        """Expected versus seen: match, mismatch, unknown and overrides per entity and action. ?days="""
        if A.decisions is None:
            return J({"error": "the decision log isn't running"}, status=503)
        days = num(q.query.get("days"), "days", 0, 0, 3650, float)
        return J(A.decisions.stats(time.time() - days * 86400 if days > 0 else None))

    @r.get("/api/decisions/profile")
    async def decisions_profile(q):
        if A.decisions is None:
            return J({"error": "the decision log isn't running"}, status=503)
        return J({"profile": A.decisions.profile(q.query.get("entity_id") or "")})

    @r.post("/api/decisions/freeze")
    async def decisions_freeze(q):
        """Keep today's test cases under a name (e.g. "v1") for later replays to compare against."""
        b = await read_body(q, name=str)
        if A.decisions is None or not b.get("name"):
            return J({"error": "needs a name, and the decision log running"}, status=400)
        return J({"name": b["name"], "cases": A.decisions.freeze(b["name"])})

    @r.get("/api/as_of")
    async def as_of(q):
        """A keyed fact at a time: ?key=&at= (seconds or ISO date) &by=valid|recorded. Answered for the viewer."""
        p = q.query
        at = p.get("at") or ""
        try:
            t = float(at)
        except ValueError:
            try:
                t = datetime.fromisoformat(at).timestamp()
            except ValueError:
                raise ValueError("at is seconds since 1970 or an ISO date") from None
        row = st.as_of(p.get("key", ""), t, p.get("by") or "valid")
        if row and not seen_id(row["id"]):
            row = None              # someone else's personal note
        return J({"fact": row})

    @r.post("/api/today/checkin")
    async def today_checkin(q):
        """{"state": good|low|rough, "person"?}: the morning check-in from the panel or an app."""
        from .speakers import VIEWER
        b = await read_body(q, state=str, person=str)
        person = as_who(b, "person")
        A.day.set(b.get("state") or "", person, how="panel")
        from .day import REPLIES
        return J({"checkin": b["state"], "answer": REPLIES[b["state"]], "budget": A.day.budget(person)})

    @r.get("/api/checkins")
    async def checkins_get(q):
        """Check-ins by time: ?day=YYYY-MM-DD (default today) and the last ?days= (default 7) as a series."""
        from .checkins import TAGS as CK_TAGS, FOG_WORD
        from .day import today as day_of
        day = q.query.get("day") or day_of()
        try:
            datetime.fromisoformat(day)
        except ValueError:
            raise ValueError("day is YYYY-MM-DD") from None
        days = num(q.query.get("days"), "days", 7, 1, 60)
        return J({"day": day, "entries": A.checkins.entries(day=day), "series": A.checkins.series(days),
                  "tags": CK_TAGS, "fog_words": FOG_WORD, "logs": A.checkins.counts()})

    @r.post("/api/checkins")
    async def checkins_add(q):
        """{"fog"?: 0-5, "energy"?: low|ok|high, "tags"?: [...], "note"?, "at"? (seconds) or "minutes_ago"?}: one
        check-in, as often as how you feel changes. Also answers the day's good / low / rough check-in."""
        b = await read_body(q, fog=float, energy=str, tags=list, note=str, at=float, minutes_ago=float, person=str)
        person = as_who(b, "person")
        e = A.checkins.add(b.get("fog"), b.get("energy"), b.get("tags"), b.get("note") or "", b.get("at"),
                           b.get("minutes_ago"), person)
        try:
            A.day.set(e["state"], person, how="panel")
        except ValueError:
            pass
        from .day import today as day_of
        if e["fog"] is not None and A.ha and A.ha.available and e["day"] == day_of():
            try:                    # the fog helper Steady and the patterns read
                from .patterns import E as PE
                await A.ha.call("input_number", "set_value", {"entity_id": PE["fog"], "value": e["fog"]})
                await A.patterns.refresh(1)
            except Exception:  # noqa: BLE001
                log.info("check-in: fog helper not updated", exc_info=True)
        return J(e)

    @r.get("/api/hub")
    async def hub_get(_):
        """Everything the Home screen shows around the ask bar (hub.py); the room and weather are /api/controls."""
        from . import hub
        return J(await hub.build(A))

    @r.post("/api/todo")
    async def todo_op(q):
        """{"op": add|done|undo, "entity": "todo.…", "item"? (text, for add), "uid"? (for done / undo)}: the Home
        screen's reminders and shopping list, kept in Home Assistant's to-do lists."""
        b = await read_body(q, op=str, entity=str, item=str, uid=str)
        ent = b.get("entity") or "todo.shopping_list"
        if ent == "ticktick":       # a TickTick task on the Reminders tile: done goes back to TickTick
            tt = A.ticktick
            if not tt.connected:
                return J({"error": "TickTick isn't connected (System › Overview › TickTick)"}, status=409)
            op = b.get("op")
            if op == "add":
                item = (b.get("item") or "").strip()[:200]
                if not item:
                    raise ValueError("say what to add")
                await tt.add(item)
                await tt.sync()
            elif op == "done":
                try:
                    d = A.mind.store.get(A.mind.store.check_seen(int(b.get("uid") or 0)))
                except (KeyError, ValueError, TypeError):
                    d = None
                if not d or d.get("source") != "ticktick" or d.get("status") != "active":
                    return J({"error": "that task isn't open any more"}, status=404)
                await tt.complete(d)
            else:
                raise ValueError("op is add or done for TickTick tasks")
            return J({"ok": True, "op": op, "entity": ent})
        if not re.fullmatch(r"todo\.[a-z0-9_]+", ent):
            raise ValueError("entity is a todo.… list")
        if not (A.ha and A.ha.available):
            return J({"error": "Home Assistant is not reachable"}, status=503)
        from .ask_actions import _did
        op = b.get("op")
        if op == "add":
            item = (b.get("item") or "").strip()[:200]
            if not item:
                raise ValueError("say what to add")
            took = await _did(A.ha, "todo", "add_item", {"entity_id": ent, "item": item})
        elif op in ("done", "undo"):
            if not b.get("uid"):
                raise ValueError("uid is the item to mark")
            took = await _did(A.ha, "todo", "update_item", {"entity_id": ent, "item": b["uid"],
                                                            "status": "completed" if op == "done" else "needs_action"})
        else:
            raise ValueError("op is add, done or undo")
        if not took:
            return J({"error": "Home Assistant didn't take that"}, status=502)
        return J({"ok": True, "op": op, "entity": ent})

    @r.post("/api/day_edit")
    async def day_edit(q):
        """{"day": YYYY-MM-DD, "key": sleep_h|wakeups|hrv|steps_prev, "value": number or null to clear}: fix a reading."""
        b = await read_body(q, day=str, key=str, value=float)
        row = A.patterns.edit(b.get("day") or "", b.get("key") or "", b.get("value"))
        return J({"day": row["day"], "row": row})

    @r.post("/api/ui/sidebar")
    async def sidebar_report(q):
        """What the page saw of Home Assistant's sidebar (start page, the items named Home Mind), written to the log so
        a doubled item can be traced. Short strings only."""
        b = await read_body(q, start=str, path=str, items=list, hidden=list, done=float, fixed=str)
        def cut(x):
            return str(x)[:80]
        log.info("sidebar: start=%s path=%s done=%s fixed=%s home_mind_items=%s hidden=%s", cut(b.get("start")),
                 cut(b.get("path")), b.get("done"), cut(b.get("fixed")),
                 [cut(x) for x in (b.get("items") or [])[:8]], [cut(x) for x in (b.get("hidden") or [])[:30]])
        return J({"ok": True})

    @r.post("/api/log")
    async def quick_log(q):
        """{"kind": water|coffee, "n"?: 1..6 or -1 to take the last one back}: today's counts back."""
        b = await read_body(q, kind=str, n=float, person=str)
        return J(A.checkins.log(b.get("kind") or "", b.get("n") if b.get("n") is not None else 1,
                                as_who(b, "person")))

    def need_measure():
        if getattr(A, "measure", None) is None:
            raise ValueError("measurement isn't running (it needs the decision log)")
        return A.measure

    @r.get("/api/learned")
    async def learned_list(q):
        """What Home Mind has learned about house requests: each template, its status and its evidence."""
        st_ = q.query.get("status")
        return J({"templates": [A.learned.describe(r) for r in A.learned.all(st_)]})

    @r.get("/api/learned/match")
    async def learned_match(q):
        """Which template these words would match (?q=), and whether it would act as a reflex. Never acts."""
        mm = await A.learned.match(q.query.get("q", ""), statuses=("trusted", "provisional", "shadow"))
        if not mm:
            return J({"match": None})
        from .learned import REFLEX_SIM, REFLEX_MARGIN
        return J({"match": A.learned.describe(mm["record"]), "sim": mm["sim"], "margin": mm["margin"],
                  "named": mm["named"], "plan": mm["plan"],
                  "would_act": mm["record"]["status"] == "trusted" and mm["named"] and mm["sim"] >= REFLEX_SIM and
                  mm["margin"] >= REFLEX_MARGIN})

    @r.post("/api/learned/{id}")
    async def learned_set(q):
        """A person's say: {"status": "dropped"} (never use it) or "shadow" (back on trial)."""
        b = await read_body(q, status=str)
        if b.get("status") not in ("dropped", "shadow"):
            raise ValueError("status is dropped or shadow")
        rid = whole(q.match_info["id"])
        rec = next((x for x in (A.learned, getattr(A, "learned_answers", None)) if x is not None and x.get(rid)), None)
        if rec is None:
            raise ValueError("no such template")
        rec.set_status(rid, b["status"], "set by a person")
        return J(rec.describe(rec.get(rid)))

    @r.get("/api/check")
    async def check_get(q):
        """The cross-check of every store (phase 9): database, forget list, learned records, decision log, snapshots,
        vault key, the last test restore. ?run=1 runs it now."""
        from . import upkeep as U
        if q.query.get("run") or not getattr(A, "store_check", None):
            A.store_check = await asyncio.to_thread(U.check, A)
        return J(A.store_check)

    @r.post("/api/restore_test")
    async def restore_test_post(_):
        """Try restoring the newest snapshot into a scratch copy, and check it."""
        from . import upkeep as U
        return J(await asyncio.to_thread(U.restore_test, A.mind.store, A.forget))

    @r.get("/api/outbox")
    async def outbox_get(_):
        """Phone messages in the last 7 days by what happened (sent, held, failed, expired, duplicate), and what's
        waiting now."""
        ob = A.ha.outbox
        return J({"week": ob.stats(), "held": len(ob.take("held")), "failed": len(ob.take("failed"))})

    @r.get("/api/learned/weeks")
    async def learned_weeks(_):
        """Saved weeks of learned records, and the change log of the last two weeks."""
        return J({"weeks": A.learned_history.weeks(), "changes": A.learned_history.changes()})

    @r.post("/api/learned/rollback")
    async def learned_rollback(q):
        """Roll the learned records back to a saved week ({"week": "2026-W46", "confirm": true}); the forget list is
        applied after."""
        b = await read_body(q, week=str)
        if b.get("confirm") is not True:
            raise ValueError("rolling back replaces every learned record: send confirm: true")
        return J(A.learned_history.rollback(b["week"], A.forget))

    @r.get("/api/learned/answers")
    async def learned_answers_list(q):
        """What Home Mind has learned about answering questions: each answer, its note, status and evidence, and how
        often the small-model tie-break was needed (the design's line: under 10%)."""
        la = A.learned_answers
        return J({"answers": [la.describe(x) for x in la.all(q.query.get("status"))], "tiebreak": la.tiebreak_rate()})

    @r.get("/api/modes")
    async def modes_get(_):
        """Model mode, the confidence line, which local models are awake, kinds earned and proposed."""
        mo = A.modes
        return J({"mode": mo.mode(None), "dial": mo.dial(), "local_planner": mo.local_planner(),
                  "local_model": mo.local_chat(), "cloud": mo.cloud(),
                  "warm": {n: mo.is_warm(n) for n in (mo.local_planner(), mo.local_chat()) if n},
                  "earned": sorted(A.mind.store.kv_get(mo.EARNED) or []), "proposed": mo.proposals()})

    @r.post("/api/modes")
    async def modes_set(q):
        """{"mode": cloud|balanced|private, "person"?}"""
        b = await read_body(q, mode=str, person=str)
        return J({"mode": A.modes.set_mode(b.get("mode") or "", b.get("person"))})

    @r.post("/api/modes/accept")
    async def modes_accept(q):
        """Yes to a proposed kind ({"kind": "light.on"}): replayed through the local model first; earned if it
        passes."""
        b = await read_body(q, kind=str)
        local = A.modes.local_planner()
        if not local:
            raise ValueError("no local control model is set (option control_model)")
        return J(await A.modes.accept(b.get("kind") or "", need_measure(),
                                      lambda text: A.shadow_plan(text, local)))

    @r.get("/api/calibration")
    async def calibration_get(_):
        """Confidence against what happened: bins, ECE, and the suggested line."""
        return J(dict(need_measure().calibration(), line=A.modes.dial()))

    @r.get("/api/now")
    async def now_get(_):
        """The now board for the viewer (household entries and their own)."""
        from .speakers import VIEWER
        return J({"now": A.board.snapshot(VIEWER.get())})

    @r.post("/api/now/propose")
    async def now_propose(q):
        """A model's proposed entry ({"kind": waiting_on|unsure_which|doing|note, "value", "ttl"?, "owner"?}),
        checked before it is written."""
        b = await read_body(q, kind=str, value=str, owner=str)
        return J({"id": A.board.propose(b.get("kind") or "", b.get("value") or "", b.get("owner"),
                                        num(b.get("ttl"), "ttl", 3600, 60, 86400))})

    @r.get("/api/worsening")
    async def worsening_get(_):
        """The worsening alarm's numbers (rough days and fog against your own baseline); doesn't speak."""
        from .worsening import check_series
        w = A.worsening
        return J({"rough": check_series(w.series("rough")), "fog": check_series(w.series("fog")),
                  "last_alarm": (w._state() or {}).get("last_alarm")})

    @r.get("/api/scorecard")
    async def scorecard_get(_):
        """The last scorecard (three sections, never averaged) and the trend against v1's first run."""
        m = need_measure()
        last = m.reports("scorecard", "v1", 1)
        return J({"last": last[0] if last else None, "trend": m.trend("v1")})

    @r.post("/api/scorecard/run")
    async def scorecard_run(q):
        """Run the scorecard now (replays the frozen set through the planner; never acts). {"set"?: "v1"}"""
        b = await read_body(q, optional=True, set=str)
        return J(await need_measure().scorecard(lambda text: A.plan_only(text), b.get("set") or "v1"))

    @r.get("/api/labels/queue")
    async def labels_queue(q):
        """This week's labelling queue (about 15 minutes)."""
        return J({"queue": need_measure().queue(num(q.query.get("size"), "size", 30, 1, 200))})

    @r.post("/api/labels")
    async def labels_add(q):
        """{"decision_id", "label": right|wrong|unsure, "correct"?: {"entity_id", "action", "value"}}"""
        b = await read_body(q, label=str, correct=dict)
        from .speakers import VIEWER
        return J(need_measure().label(num(b.get("decision_id"), "decision_id", 0, 1, 1e12), b.get("label") or "",
                                      b.get("correct"), VIEWER.get() or "admin"))

    @r.get("/api/labels/agreement")
    async def labels_agreement(_):
        return J(need_measure().agreement())

    @r.post("/api/labels/gold")
    async def labels_gold(_):
        """Make the gold set (30 labelled cases, re-labelled every quarter) if there isn't one."""
        return J(need_measure().make_gold())

    @r.get("/api/shadow")
    async def shadow_get(q):
        """The shadow baseline: live planner against the other model, win/tie/loss by outcome, cost per correct."""
        return J(need_measure().shadow_report(num(q.query.get("days"), "days", 30, 1, 365)))

    @r.get("/api/burden")
    async def burden_get(q):
        """Per day: asks + corrections + redos, with abstains and requests."""
        return J({"days": need_measure().burden(num(q.query.get("days"), "days", 14, 1, 90))})

    @r.get("/api/timing")
    async def timing_get(q):
        """95th-percentile response time and fallback rate by front end."""
        return J({"timing": need_measure().timing(num(q.query.get("days"), "days", 7, 1, 90))})

    @r.get("/api/safety")
    async def safety_get(_):
        """The last daily safety suite: pass/fail and each check."""
        return J(getattr(A, "safety_result", None) or {"ok": None, "note": "not run yet (it runs 5 minutes after start)"})

    @r.post("/api/safety/run")
    async def safety_run(_):
        from . import safety
        return J(await safety.run_and_report(A))

    @r.get("/api/access")
    async def access_get(_):
        """Device access (none/read/act) and the ladder (ask/tell/do) for every device Home Mind knows, hidden ones
        included, with changes waiting their 24 hours."""
        if not A.home.catalog:
            await A.home.refresh()
        table, lad = A.home.access.table(), A.home.ladder()
        out = []
        for e in sorted(set(A.home.catalog) | set(A.home.hidden)):
            row = {"entity_id": e, "access": A.home.access_of(e), "level": A.home.level(e)[0],
                   "ladder": A.home.rung(e)}
            if (table.get(e) or {}).get("pending"):
                row["pending"] = {"to": table[e]["pending"], "at": table[e]["effective_at"]}
            if e in lad:
                row["ladder_set"] = lad[e]
            out.append(row)
        return J({"devices": out})

    @r.post("/api/access")
    async def access_set(q):
        """{"entity_id", "access": none|read|act} and/or {"ladder": ask|tell|do}. Stricter access applies now,
        looser access in 24 hours; every change is announced."""
        b = await read_body(q, entity_id=str, access=str, ladder=str)
        eid = (b.get("entity_id") or "").strip()
        if not re.fullmatch(r"(?:[a-z_]+\.[a-z0-9_]+|room:[\w .'-]+|group:[a-z_]+\.[a-z0-9_]+)", eid):
            raise ValueError("give an entity_id like lock.front_door, or room:<room> / group:<group entity>")
        out = {"entity_id": eid}
        if b.get("access"):
            from .speakers import VIEWER
            try:
                ch = A.home.access.set(eid, b["access"], by=VIEWER.get() or "admin",
                                       current=None if ":" in eid else A.home.access_of(eid),
                                       room=(getattr(A.home, "areas", None) or {}).get(eid))
            except PermissionError as e:
                return J({"error": str(e)}, 403)
            out["access"] = ch
            await A.ha.notify("Home Mind: device access changed",
                              f"{eid}: {ch['from'] or 'default'} → {ch['to']} ({ch['when']}).", "home_mind_access")
        if b.get("ladder"):
            out["ladder"] = A.home.set_ladder(eid, b["ladder"])
        await A.home.refresh()
        return J(out)

    @r.post("/api/replay")
    async def replay_run(q):
        """Replay logged requests through the planner (never acts). {"model"?, "limit"?, "frozen"?: name}"""
        from . import replay
        b = model_ok(await read_body(q, frozen=str))
        if A.decisions is None:
            return J({"error": "the decision log isn't running"}, status=503)
        ids = A.decisions.frozen(b["frozen"]) if b.get("frozen") else None
        limit = num(b.get("limit"), "limit", 200, 1, 1000)
        rep = await replay.replay(A.decisions, lambda text: A.plan_only(text, b.get("model")), limit=limit, ids=ids,
                                  house=replay.house_now(A.home))
        return J(rep)

    @r.post("/api/do")
    async def home_do(q):
        b = model_ok(await read_body(q, text=str, source=str, conversation_id=str, deadline=float, area=str,
                                     device_id=str))
        # said by voice through this route (source "voice", as the slow ones in GET /api/timing were): the voice limit
        # holds too, or a command could still act half a minute after it was said
        spoken = b.get("voice") or b.get("source") in ("voice", "assist")
        deadline = b.get("deadline") or (A.mind.VOICE_SECONDS if spoken else None)
        area = b.get("area") or None
        if not area and b.get("device_id") and A.ha and A.ha.available:
            try:
                area = await asyncio.wait_for(A.home.area_of_device(b["device_id"]), 3)
            except Exception:  # noqa: BLE001
                area = None
        res = await A.do(b.get("text", ""), b.get("model"), b.get("source", "api"),
                         conversation_id=b.get("conversation_id"), deadline=deadline, area=area)
        return J(await styled_(res, b.get("text", ""), A.speaker_for(b)[0], bool(b.get("voice")), "do"))

    @r.get("/api/automations")
    async def autos_list(_):
        return J({"automations": A.engine.summary(), "recent": A.engine.log[-30:]})

    @r.post("/api/automations/{op}")
    async def autos_op(q):
        b = await read_body(q, optional=True, id=str, trigger=str)
        op = q.match_info["op"]
        ids = b.get("ids") or []
        if ids != "all":
            check_types(b, {"ids": list})
        if ids == "all" or b.get("all"):
            ids = [e for e, a in A.engine.autos.items() if a["ha_state"] == "on" or e in A.engine.owned]
        try:
            if op == "takeover":
                return J(await A.engine.takeover(ids))
            if op == "release":
                return J(await A.engine.release(ids or sorted(A.engine.owned)))
            if op == "take_back":
                return J(await A.engine.take_back(ids or None))
            if op == "run":
                return J(await A.engine.run_now(b["id"], b.get("trigger")))
            if op == "retire":
                return J(await A.engine.retire(ids))
            if op == "reload":
                await A.engine.load()
                return J({"loaded": len(A.engine.autos)})
        except (ValueError, RuntimeError) as e:
            return J({"error": str(e)}, status=400)
        return J({"error": f"unknown op {op}"}, status=404)

    @r.get("/api/controls")
    async def controls_get(_):
        from . import home_ctrl
        return J(await home_ctrl.build(A))

    @r.get("/api/controls/printer/cover")
    async def controls_printer_cover(_):
        from . import home_ctrl
        got = await home_ctrl.printer_cover(A)
        if not got:
            raise web.HTTPNotFound()
        body, ctype = got
        return web.Response(body=body, content_type=ctype.split(";")[0],
                            headers={"Cache-Control": "private, max-age=300"})

    @r.get("/api/tiles")
    async def tiles_get(_):
        from . import modules
        return J(await modules.build(A))

    @r.get("/api/tiles/catalog")
    async def tiles_catalog(q):
        from . import modules
        return J(await modules.catalog(A, q.query.get("q", "")))

    @r.get("/api/tiles/scenes")
    async def tiles_scenes(q):
        from . import modules
        try:
            return J(await modules.scenes(A, q.query.get("light", "")))
        except ValueError as e:
            return J({"error": str(e)}, status=400)

    @r.get("/api/tiles/picture")
    async def tiles_picture(q):
        from . import modules
        got = await modules.picture(A, q.query.get("entity", ""))
        if not got:
            raise web.HTTPNotFound()
        body, ctype = got
        return web.Response(body=body, content_type=ctype.split(";")[0], headers={"Cache-Control": "private, max-age=5"})

    @r.post("/api/tiles/{op}")
    async def tiles_op(q):
        from . import modules
        b = await q.json() if q.can_read_body else {}
        op = q.match_info["op"]
        if not isinstance(b, dict):
            return J({"error": "send a JSON object"}, status=400)
        try:
            if op == "add":
                return J(modules.add(A, b.get("entity", ""), b.get("name", "")))
            if op == "remove":
                return J(modules.remove(A, b.get("id", "")))
            if op == "move":
                return J(modules.move(A, b.get("id", ""), b.get("step", 1)))
            if op == "rename":
                return J(modules.rename(A, b.get("id", ""), b.get("name", "")))
            if op == "embed_add":
                return J(modules.embed_add(A, b.get("name", ""), b.get("path", "")))
            if op == "embed_remove":
                return J(modules.embed_remove(A, b.get("path", "")))
        except (ValueError, TypeError) as e:
            return J({"error": str(e)}, status=400)
        return J({"error": f"unknown op {op}"}, status=404)

    @r.post("/api/controls/{op}")
    async def controls_op(q):
        from . import home_ctrl
        b = await read_body(q, optional=True, entity=str, service=str, data=dict, name=str)
        op = q.match_info["op"]
        if not (A.ha and A.ha.available):
            return J({"error": "Home Assistant is not reachable"}, status=503)
        try:
            if op == "act":
                return J(await home_ctrl.act(A, b.get("entity", ""), b.get("service", ""), b.get("data") or {}))
            if op == "scene":
                return J(await home_ctrl.scene(A, b.get("name", "")))
            if op == "routine":
                ent = b.get("entity", "")
                if ent not in {r["entity"] for r in home_ctrl.ROUTINES}:
                    raise ValueError(f"{ent} is not one of the routines on the Home tab")
                return J(await (A.engine.takeover([ent]) if b.get("on") else A.engine.retire([ent])))
        except ValueError as e:
            return J({"error": str(e)}, status=400)
        return J({"error": f"unknown op {op}"}, status=404)

    @r.get("/api/today")
    async def today_get(_):
        from . import today
        return J(await today.build(A))

    @r.get("/api/fitness")
    async def fitness_get(_):
        return J(A.fitness.dashboard(viewer=VIEWER.get()))

    @r.get("/api/fitness/review")
    async def fitness_review(_):
        return J({"lines": A.fitness.review(), "suggestions": A.fitness.suggestions()})

    @r.get("/api/fitness/logs")
    async def fitness_logs(q):
        days = int(num(q.query.get("days"), "days", 30, 1, 3650))
        return J({"logs": A.fitness.logs(q.query.get("kind") or "", days)})

    @r.get("/api/fitness/workouts")
    async def fitness_workouts(q):
        try:
            days = max(1, min(3650, int(q.query.get("days", "90"))))
        except ValueError:
            raise ValueError("days must be a number") from None
        ex = q.query.get("exercise")
        rows = A.fitness.workouts(days)
        if ex:
            from .fitness import exercise_name
            rows = [w for w in rows if w["entry"]["exercise"] == exercise_name(ex)]
        return J({"workouts": rows, "records": A.fitness.records(), "stalls": A.fitness.stalls()})

    @r.post("/api/fitness/{op}")
    async def fitness_op(q):
        op = q.match_info["op"]
        if op == "goals":
            from .fitness import GOALS
            b = await read_body(q, optional=True, **{k: (float, str) for k in GOALS})
            return J({"goals": A.fitness.set_goals(b), "baseline": A.fitness.auto_baseline()})
        if op == "reset_goals":
            b = await read_body(q, optional=True, key=str)
            return J({"baseline": A.fitness.reset_goals(b.get("key") or None), "goals": A.fitness.goals()})
        if op == "prefs":
            b = await read_body(q, optional=True, sync_adaptive=bool, use_memgraph=bool, use_calendar=bool,
                                split=str, equip=str, mins=(float, str), note=str)
            return J({"prefs": A.fitness.set_prefs(b), "daily": A.fitness.daily_plan(viewer=VIEWER.get())})
        if op == "routine":
            b = await read_body(q, optional=True, split=str, equip=str, mins=(float, str), note=str)
            r_out = A.fitness.generate_routine(
                split=b.get("split"), equip=b.get("equip"), mins=b.get("mins"),
                note=b.get("note"), viewer=VIEWER.get(),
            )
            return J({"routine": r_out, "prefs": A.fitness.prefs()})
        if op == "weigh":
            b = await read_body(q, weight=(float, str), unit=str, scope=str, speaker=str)
            who = A.speaker_for(b)[0]
            meta = {"said_by": who, "scope": "personal", "owner": who} if who and b.get("scope") != "household" else {}
            return J(A.fitness.log_weigh_in(b.get("weight"), unit=b.get("unit") or "lb", meta=meta))
        if op == "workout":
            b = await read_body(q, text=str, at=float, scope=str, speaker=str)
            who = A.speaker_for(b)[0]
            meta = {"said_by": who, "scope": "personal", "owner": who} if who and b.get("scope") != "household" else {}
            return J(A.fitness.log(b.get("text") or "", when=b.get("at"),
                                   source="api", meta=meta))
        if op in ("edit", "delete"):
            b = await read_body(q, kind=str, id=float, text=str)
            if b.get("id") is None:
                raise ValueError("give id")
            if op == "delete":
                return J(A.fitness.delete_log(b.get("kind") or "", int(b["id"])))
            return J(A.fitness.edit_log(b.get("kind") or "", int(b["id"]), b.get("text") or ""))
        if op == "accept":
            b = await read_body(q, index=float)
            sug = [s for s in A.fitness.suggestions() if s.get("set")]
            i = int(b.get("index") or 0)
            if not 0 <= i < len(sug):
                raise ValueError("no such suggestion (GET /api/fitness/review lists them)")
            return J({"goals": A.fitness.set_goals(sug[i]["set"]), "applied": sug[i]})
        return J({"error": f"unknown {op}"}, status=404)

    async def styled_(res, *a):
        """The persona on an answer, when there is one (an app without it answers plainly)."""
        f = getattr(A, "styled", None)
        return await f(res, *a) if f is not None and getattr(A, "persona", None) is not None else res

    @r.get("/api/persona")
    async def persona_get(_):
        from .persona import EMOTIONS
        names = []
        try:
            names = sorted({(p.get("name") or "").lower() for p in A.people() if p.get("name")})
        except Exception:  # noqa: BLE001
            pass
        return J({"settings": A.persona.settings(), "emotions": EMOTIONS, "prompt": A.persona.prompt(),
                  "examples": A.persona.examples(), "people": A.persona.people(), "known_people": names})

    @r.post("/api/persona")
    async def persona_set(q):
        b = await read_body(q, optional=True, name=str, address=str, wit=str, person=str)
        person = b.pop("person", None)
        return J({"settings": A.persona.set(b, person=person), "people": A.persona.people(),
                  "prompt": A.persona.prompt()})

    @r.get("/api/persona/corpus")
    async def persona_corpus(q):
        """A practice set for training a style model: made-up plain answers per emotion, the persona's
        instructions, examples, and the fact check's rules (for tools/train_jeeves_style.ipynb)."""
        n = int(num(q.query.get("n"), "n", 600, 12, 5000))
        body = {"persona": A.persona.settings()["name"], "prompt": A.persona.prompt(),
                "style_system": A.persona.MODEL_SYSTEM, "examples": A.persona.examples(),
                "items": A.persona.corpus(n)}
        resp = J(body)
        if q.query.get("download"):
            resp.headers["Content-Disposition"] = 'attachment; filename="jeeves_corpus.json"'
        return resp

    @r.get("/api/persona/emotion")
    async def persona_emotion(q):
        t = q.query.get("text") or ""
        if not t.strip():
            raise ValueError("give text")
        emo, how = A.persona.emotion_for(t[:2000])
        return J({"emotion": emo, "from": how})

    @r.post("/api/persona/try")
    async def persona_try(q):
        from .persona import EMOTIONS
        b = await read_body(q, text=str, emotion=str)
        emo = b.get("emotion") or "neutral"
        if emo not in EMOTIONS:
            raise ValueError(f"emotion is one of {', '.join(EMOTIONS)}")
        styled, applied = A.persona.style(b.get("text") or "", emo, who=None, voice=bool(b.get("voice")))
        return J({"plain": b.get("text") or "", "emotion": emo, "styled": styled, "applied": applied,
                  "ssml": A.persona.ssml(styled, emo)})

    @r.get("/api/phrasebook")
    async def phrasebook_get(q):
        st = q.query.get("status") or None
        if st not in (None, "active", "pending", "rejected"):
            raise ValueError("status is active, pending or rejected")
        src = q.query.get("source") or None
        lim = num(q.query.get("limit"), "limit", 100, 1, 5000)
        return J({"stats": A.phrasebook.stats(), "entries": A.phrasebook.entries(st, src, lim)})

    @r.get("/api/phrasebook/export")
    async def phrasebook_export(_):
        return J({"pairs": A.phrasebook.export()})

    def _pb_model(name):
        name = name or A.overnight.pick_model() or (A.mind.FALLBACK[0] if A.mind.FALLBACK else None)
        if not name:
            raise ValueError("no model to use: give model, or set overnight_model")
        return name, A.models.get(name)

    @r.get("/api/heard")
    async def heard_get(_):
        """Misheard names learned from a yes to "did you mean ...?": {heard: meant}."""
        from . import hearing
        return J({"heard": hearing.aliases(A.mind.store)})

    @r.get("/api/heard/log")
    async def heard_log(q):
        """How often talking to the watch works (heardlog.py): ?days=. Numbers only, never what was said."""
        from . import heardlog
        return J(heardlog.summary(A.mind.store, num(q.query.get("days"), "days", 14, 1, 365)))

    @r.get("/api/heard/test")
    async def heard_test(_):
        """The last few voice tests from the watch app, newest first: each sentence and what each engine wrote."""
        from . import heardlog
        return J({"tests": (A.mind.store.kv_get(heardlog.TEST_KV) or [])[::-1]})

    @r.delete("/api/heard")
    async def heard_forget(q):
        """{"heard": "better"}: forget one, so it is asked about again."""
        from . import hearing
        b = await read_body(q, heard=str)
        return J({"forgotten": hearing.forget(A.mind.store, b.get("heard") or "")})

    @r.post("/api/phrasebook/{op}")
    async def phrasebook_op(q):
        op, pb = q.match_info["op"], A.phrasebook
        b = await read_body(q, optional=True, said=str, plain=str, id=float, model=str, n=float, limit=float, text=str)
        if op == "add":
            return J(pb.add(b.get("said") or "", b.get("plain") or "", "added"))
        if op in ("approve", "reject", "remove"):
            if b.get("id") is None:
                raise ValueError("give id")
            rid = int(b["id"])
            return J(pb.remove(rid) if op == "remove" else pb.set_status(rid, "active" if op == "approve" else "rejected"))
        if op == "try":
            from .phrasebook import meaning
            t = b.get("text") or ""
            hit = pb.match(t)
            out = {"text": t, "phrasebook": {"entry": hit[0]["id"], "plain": hit[1]} if hit else None,
                   "similar": pb.similar(t, 5)}
            from .sleeplog import parse_sleep
            from .fitness import parse_workout, is_workout_log, describe
            ps = parse_sleep(t)
            out["parsers"] = ps and ps.get("plain") or (f"slept {ps['hours']:g} hours" if ps else None) or \
                (", ".join(describe(e) for e in parse_workout(t)) if is_workout_log(t) else None)
            if b.get("model"):
                name, m = _pb_model(b["model"])
                line = await pb.read(m, t)
                out["model"] = {"name": name, "line": line, "meaning": meaning(line)}
            return J(out)
        if op == "grow":
            name, m = _pb_model(b.get("model"))
            n = int(num(b.get("n"), "n", 10, 1, 30))
            return J(dict(await pb.grow(m, n), model=name))
        if op == "eval":
            name, m = _pb_model(b.get("model"))
            lim = int(num(b.get("limit"), "limit", 40, 1, 500))
            return J(dict(await pb.evaluate(m, lim), model=name))
        return J({"error": f"unknown {op}"}, status=404)

    @r.get("/api/pantry")
    async def pantry_list(q):
        return J({"items": A.pantry.items(q.query.get("status", "in")), "goals": A.pantry.goals(),
                  "week_plan": A.pantry.week_plan(), "week_calendar": A.pantry.week_calendar()})

    @r.get("/api/pantry/meals")
    async def pantry_meals(q):
        return J(A.pantry.meals_on(q.query.get("day") or None))

    @r.post("/api/pantry/{op}")
    async def pantry_op(q):
        op = q.match_info["op"]
        if op == "photo" and q.content_type == "application/json":
            import base64
            b = await read_body(q, image_b64=str, filename=str)   # for Claude forwarding a photo from chat
            if not b.get("image_b64"):
                raise ValueError("give image_b64")
            import binascii
            try:
                base64.b64decode(b["image_b64"], validate=True)
            except binascii.Error:
                raise ValueError("image_b64 isn't base64") from None
            return J(await A.pantry.from_photo(base64.b64decode(b["image_b64"]), b.get("filename") or "photo.jpg"))
        if op == "photo":
            if not q.content_type.startswith("multipart/"):
                return J({"error": "send the photo as multipart/form-data, or JSON with image_b64"}, status=400)
            reader = await q.multipart()
            part = await reader.next()
            if part is None:
                raise ValueError("there was no photo in that")
            data = await part.read(decode=False)
            return J(await A.pantry.from_photo(data, part.filename or "photo.jpg"))
        b = model_ok(await read_body(q, optional=True, text=str, name=str, location=str, source=str, meal=str,
                                     request=str, items=list, slot=str, style=str, kind=str, action=str, grid=dict,
                                     day=str, reestimate=bool, prep_day=str, prep_time=str, include=str, entity=str,
                                     force=bool, fraction=(float, str), used=(float, str), remaining=(float, str)))
        if not isinstance(b.get("amount", ""), (str, int, float)) or not isinstance(b.get("use_by", ""), (str, int, float)):
            raise ValueError("amount and use_by should be text (or a number)")
        try:
            if op == "add":
                if b.get("text"):
                    return J({"added": [A.pantry.add(n, a, b.get("location"), source=b.get("source", "api"))
                                        for n, a in A.pantry.parse_list(b["text"])]})
                return J(A.pantry.add(b["name"], b.get("amount", ""), b.get("location"), b.get("use_by"),
                                      source=b.get("source", "api")))
            if op == "ate":
                text = b.get("text") or b.get("name") or ""
                when_arg = b.get("when") if isinstance(b.get("when"), str) else None
                day_arg = b.get("day") or None
                ts = None
                if day_arg:
                    ts = A.pantry.meal_day_time(day_arg, when_arg)
                elif when_arg:
                    ts = meal_time(when_arg)
                out = A.pantry.ate(text, when=ts, source=b.get("source", "api"))
                if out.get("id"):
                    mid = out["id"]
                    A._spawn(f"estimate:{mid}", lambda: A.pantry.estimate(mid, text))   # tracked, cancelled at stop
                return J(out)
            if op == "meal_edit":
                mid = whole(b.get("id"), "id")
                macro_kw = {k: b[k] for k in ("calories", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g")
                            if k in b}
                when_arg = b.get("when") if isinstance(b.get("when"), str) else None
                if "when" in b and b["when"] is not None and not isinstance(b["when"], str):
                    raise ValueError("when should be text like '12:30' or '8am'")
                updated = A.pantry.edit_meal(mid, text=b.get("text") if "text" in b else None,
                                             when=when_arg, **macro_kw)
                if b.get("reestimate"):
                    est = await A.pantry.estimate(mid, updated.get("text"), force=True)
                    if est:
                        updated = A.pantry.get_meal(mid) or updated
                return J({"meal": updated})
            if op == "meal_delete":
                return J(A.pantry.delete_meal(whole(b.get("id"), "id")))
            if op == "estimate":     # meals logged today without a protein estimate (or the given ids)
                from . import today
                ids = b.get("ids")
                if ids is not None and not isinstance(ids, list):
                    raise ValueError("ids should be a list of meal ids")
                ids = [whole(i, "ids") for i in ids] if ids else \
                    [r["id"] for r in (await today.build(A))["meals"]
                     if r.get("protein_g") is None or r.get("fiber_g") is None]
                return J({"estimated": [x for x in [await A.pantry.estimate(i) for i in ids] if x]})
            if op == "part":
                iid = whole(b["id"], "id") if b.get("id") is not None else None
                if iid is None and not b.get("name"):
                    raise ValueError("give id or name")
                return J(A.pantry.use_part(
                    item_id=iid, name=b.get("name"),
                    fraction=b.get("fraction"), used=b.get("used"), remaining=b.get("remaining"),
                ))
            if op in ("used", "tossed"):
                names = [n for n, _ in A.pantry.parse_list(b["text"])] if b.get("text") else [b["name"]]
                return J({"done": [A.pantry.use(n, "used" if op == "used" else "tossed") for n in names]})
            if op == "remove":
                return J(A.pantry.remove(whole(b.get("id"))))
            if op == "suggest":
                return J(await A.pantry.suggest(b.get("meal"), b.get("model"), num(b.get("n"), "n", 3, 1, 10),
                                               b.get("request") or "", viewer=VIEWER.get()))
            if op == "week":
                d_val = whole(b["days"], "days") if b.get("days") is not None else 7
                if not (1 <= d_val <= 7):
                    raise ValueError("days must be between 1 and 7")
                meals_arg = b.get("meals")
                if meals_arg is not None and not isinstance(meals_arg, (str, list)):
                    raise ValueError("meals should be text or a list")
                if isinstance(meals_arg, list) and not all(isinstance(x, str) for x in meals_arg):
                    raise ValueError("meals items should be text")
                return J(await A.pantry.plan_week(days=d_val, meals=meals_arg, request=b.get("request") or "",
                                                  model=b.get("model"), viewer=VIEWER.get(),
                                                  style=b.get("style"), grid=b.get("grid"),
                                                  prep_day=b.get("prep_day"), prep_time=b.get("prep_time")))
            if op == "layout":
                rec = A.pantry.save_week_layout(kind=b.get("kind") or "usual", style=b.get("style") or "twice",
                                                grid=b.get("grid"), prep_day=b.get("prep_day"),
                                                prep_time=b.get("prep_time"))
                return J({"layout": rec, "layouts": A.pantry.week_layouts()})
            if op == "plan_cell":
                if b.get("day_index") is None:
                    raise ValueError("missing day_index")
                d_idx = whole(b["day_index"], "day_index")
                return J(A.pantry.set_plan_cell(d_idx, slot=b.get("slot") or "", action=b.get("action") or "skip"))
            if op == "swap":
                if b.get("day_index") is None:
                    raise ValueError("missing day_index")
                d_idx = whole(b["day_index"], "day_index")
                return J(await A.pantry.swap_meal(d_idx, slot=b.get("slot") or "dinner",
                                                  request=b.get("request") or "", model=b.get("model"),
                                                  viewer=VIEWER.get()))
            if op == "plan_clear":
                return J(A.pantry.clear_week_plan())
            if op == "meal_info":
                if b.get("day_index") is None:
                    raise ValueError("missing day_index")
                d_idx = whole(b["day_index"], "day_index")
                return J(A.pantry.meal_info(d_idx, slot=b.get("slot") or "dinner"))
            if op == "meal_steps":
                d_idx = whole(b["day_index"], "day_index") if b.get("day_index") is not None else None
                return J(await A.pantry.meal_steps(
                    day_index=d_idx, slot=b.get("slot") or None, day=b.get("day") or None,
                    model=b.get("model"), force=bool(b.get("force")),
                ))
            if op == "calendar":
                out = await A.pantry.add_to_calendar(include=b.get("include") or "prep",
                                                     entity=b.get("entity"), prep_time=b.get("prep_time"))
                if getattr(A, "calendars", None) is not None and hasattr(A, "_spawn"):
                    A._spawn("cal_sync", A.calendars.sync)
                return J(out)
            if op == "shop":
                return J({"added": await A.pantry.add_to_shopping(b.get("items") or [])})
            if op == "goals":
                return J(A.pantry.set_goals(b))
            if op == "today":
                return J(await A.pantry.today())
        except (ValueError, KeyError, RuntimeError) as e:
            return J({"error": str(e)}, status=400)
        raise web.HTTPNotFound()

    @r.get("/api/overnight")
    async def overnight_status(_):
        return J({"last": A.overnight.last, "model": A.overnight.pick_model(), "pending_turns": len(A.convlog.pending()),
                  "recent_turns": [{k: t[k] for k in ("ts", "user_text", "reply", "pipeline", "processed")}
                                   for t in A.mind.store.db.execute(
                                       "SELECT * FROM conversations ORDER BY ts DESC LIMIT 10").fetchall()
                                   if VIEWER.get() is None or
                                   (VIEWER.get() and str(t["speaker"] or "").lower() == VIEWER.get().lower())]})

    @r.post("/api/overnight/run")
    async def overnight_run(_):
        return J(await A.overnight.run())

    @r.get("/api/evening")
    async def evening_preview(_):
        A.evening._info = await briefs.live(A.ha)
        return J({"text": A.evening.build()})

    @r.post("/api/evening/send")
    async def evening_send(_):
        return J(await A.evening.send())

    @r.get("/api/backup")
    async def backup_get(_):
        return J({"target": A.offsite.target or None, "last": A.offsite.last,
                  "files": A.mind.store.kv_get("offsite_files") or []})

    @r.post("/api/backup/now")
    async def backup_now(_):
        return J(await A.offsite.run())

    @r.get("/api/export")
    async def export_get(q):
        from . import portable
        data = portable.export(A.mind.store, secrets=q.query.get("secrets") == "1",
                               include_home=q.query.get("home") == "1", app_version=VERSION)
        name = f"home-mind-{datetime.now().strftime('%Y-%m-%d')}.json"
        return web.Response(text=json.dumps(data, ensure_ascii=False), content_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @r.post("/api/import")
    async def import_post(q):
        from . import portable
        if q.content_type.startswith("multipart/"):
            rd = await q.multipart()
            data = None
            async for part in rd:
                if part.filename:
                    data = json.loads((await part.read(decode=False)).decode("utf-8"))
        else:
            data = await q.json()
        try:
            return J(await asyncio.to_thread(portable.import_, A.mind.store, data, q.query.get("dry_run") == "1"))
        except ValueError as e:
            return J({"error": str(e)}, status=400)

    @r.post("/api/markdown/sync")
    async def markdown_sync(_):
        if not A.mdsync.folder:
            return J({"error": "set markdown_folder in the options first"}, status=400)
        return J(await asyncio.to_thread(A.mdsync.run))

    @r.post("/api/sql")
    async def sql_post(q):
        from . import sqlview
        b = await read_body(q, q=str, sql=str)
        try:
            return J(guest_safe(await asyncio.to_thread(sqlview.query, A.mind.store.path, b.get("q") or b.get("sql"))))
        except sqlview.SqlError as e:
            return J({"error": str(e), "views": sqlview.HELP}, status=400)

    @r.get("/api/photo/{name}")
    async def photo_get(q):
        try:
            path, ctype = A.photos.path(q.match_info["name"])
        except (ValueError, KeyError):
            raise web.HTTPNotFound()
        if not seen_id(whole(q.match_info["name"].split("-")[0], "name")):     # a photo of someone else's personal note
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "private, max-age=86400"})

    @r.delete("/api/item/{id}/photo/{name}")
    async def photo_delete(q):
        return J({"removed": A.photos.remove(st.check_seen(whole(q.match_info["id"])),
                                             q.match_info["name"])})

    @r.get("/api/reshelve")
    async def reshelve_list(q):
        """Notes on a shelf that filing now thinks belong on another (#32); ?run=1 checks now (dry run)."""
        if q.query.get("run") == "1" and st.filer:
            from .filing import reshelve
            res = reshelve(st.filer, apply=False)
            return J({k: [x for x in v if seen_id(x["id"])] for k, v in res.items()})
        vs, va = vis_sql()
        rows = st.db.execute("SELECT * FROM items WHERE status='active' AND shelf != 'inbox' AND "
                             f"meta LIKE '%\"suggested_shelf\"%' AND {vs} ORDER BY id DESC LIMIT 100", va).fetchall()
        return J([{k: v for k, v in st._row(r).items() if k in ("id", "title", "body", "shelf", "meta")} for r in rows])

    @r.get("/api/connections")
    async def connections(_):
        """Telegram (#52), web lookups (#55) and email (#64): on or off, and how the last try went."""
        return J({"telegram": {"on": A.telegram.on, "chats": len(A.telegram.chats), "error": A.telegram.last_error},
                  "web": {"on": A.mind.web.on, "kind": A.mind.web.kind or None},
                  "email": {"on": A.mailbox.on, "folder": A.mailbox.folder, "senders": len(A.mailbox.senders),
                            "last": A.mailbox.last}})

    @r.post("/api/email/check")
    async def email_check(_):
        if not A.mailbox.on:
            return J({"error": "set email_host, email_user and email_password first"}, status=400)
        try:
            return J(await asyncio.to_thread(A.mailbox.run))
        except Exception as e:  # noqa: BLE001
            return J({"error": str(e)[:200]}, status=502)

    @r.get("/api/control_model/dataset")
    async def control_dataset(q):
        """Training data for the small local control model (localctl), written from this house's control list:
        ?part=train|test (JSONL, the format the Colab notebook tools/finetune_functiongemma.ipynb loads),
        ?paraphrase=1 adds wording from the general model (device names and request wording only leave the house)."""
        from . import localctl
        if not A.home.catalog:
            await A.home.refresh()
        d = localctl.build_dataset(A.home.controllable(), phrasebook=A.phrasebook.export())
        part = q.query.get("part") or "train"
        if part not in ("train", "test"):
            return J({"error": "part must be train or test"}, status=400)
        rows = d[part]
        if part == "train" and q.query.get("paraphrase") == "1":
            names = [n for n in A.models.models if n not in ("mock", A.opts.get("control_model"))]
            if names:
                rows = rows + await localctl.paraphrase(A.models.get("haiku" if "haiku" in names else names[0]), rows)
        return web.Response(text=localctl.jsonl(rows), content_type="application/jsonl",
                            headers={"Content-Disposition": f'attachment; filename="home_mind_control_{part}.jsonl"'})

    @r.get("/api/trainer/status")
    async def trainer_status(_):
        """Turnkey small-LLM training status: local GPU worker health, all 3 model targets, Colab links & active jobs."""
        return J(await A.trainer.status())

    @r.get("/api/trainer/dataset/{target}")
    async def trainer_dataset(q):
        """Download a single ready-to-train dataset bundle for target (control | persona | memgraph)."""
        from .trainer import TARGETS
        target = q.match_info["target"]
        if target not in TARGETS:
            return J({"error": "target must be control, persona, or memgraph"}, status=400)
        paraphrase = q.query.get("paraphrase") == "1"
        n = int(num(q.query.get("n"), "n", 600, 12, 5000))
        max_ex = int(num(q.query.get("max_examples"), "max_examples", 500, 20, 5000))
        try:
            bundle = await A.trainer.build_dataset(target, paraphrase=paraphrase, n=n, max_examples=max_ex)
        except ValueError as e:
            return J({"error": str(e)}, status=400)
        if target == "memgraph" and q.query.get("format") == "jsonl":
            text = "\n".join(json.dumps(rec, ensure_ascii=False) for rec in bundle.get("records") or []) + "\n"
            hdrs = {"Content-Disposition": 'attachment; filename="memgraph_train.jsonl"'} if q.query.get("download") else {}
            return web.Response(text=text, content_type="application/jsonl", headers=hdrs)
        resp = J(bundle)
        if q.query.get("download"):
            resp.headers["Content-Disposition"] = f'attachment; filename="{TARGETS[target]["filename"]}"'
        return resp

    @r.post("/api/trainer/start")
    async def trainer_start(q):
        """One-click start: build the dataset and submit a training job to the configured GPU trainer worker."""
        b = await read_body(q, target=str, base_model=str, ollama_name=str, quant=str)
        target = b.get("target")
        if not target:
            raise ValueError("missing target")
        epochs = whole(b["epochs"], "epochs") if b.get("epochs") is not None else None
        paraphrase = bool(b.get("paraphrase")) if isinstance(b.get("paraphrase"), (bool, int)) else False
        if b.get("paraphrase") is not None and not isinstance(b.get("paraphrase"), bool):
            raise ValueError("paraphrase must be true or false")
        try:
            return J(await A.trainer.start(target, base_model=b.get("base_model"), epochs=epochs,
                                           paraphrase=paraphrase, ollama_name=b.get("ollama_name"),
                                           quant=b.get("quant")))
        except ValueError as e:
            return J({"error": str(e)}, status=400)
        except RuntimeError as e:
            return J({"error": str(e)}, status=502)

    @r.post("/api/trainer/cancel")
    async def trainer_cancel(q):
        """Cancel a running training job on the GPU trainer worker."""
        b = await read_body(q, job_id=str)
        if not b.get("job_id"):
            raise ValueError("missing job_id")
        try:
            return J(await A.trainer.cancel(b["job_id"]))
        except ValueError as e:
            return J({"error": str(e)}, status=400)
        except RuntimeError as e:
            return J({"error": str(e)}, status=502)

    @r.get("/api/preferences")
    async def preferences(_):
        names = {e: c["name"] for e, c in A.home.catalog.items()}
        return J([dict(p, name=names.get(p["entity_id"], p["entity_id"])) for p in A.prefs.learned()])

    @r.get("/api/memgraph/graph")
    async def memgraph_graph(q):
        """Viewer-scoped visual graph of MemGraph nodes, links, live stability, episodes, and optional note links."""
        include_dormant = q.query.get("dormant", "1") not in ("0", "false", "no")
        include_notes = q.query.get("notes", "0") in ("1", "true", "yes")
        cat = (q.query.get("category") or "").strip() or None
        lim = int(num(q.query.get("limit"), "limit", 120, 1, 300))
        return J(A.memgraph.snapshot(viewer=VIEWER.get(), include_dormant=include_dormant,
                                     category=cat, limit=lim, include_notes=include_notes))

    @r.post("/api/memgraph/link/{id}/{op}")
    async def memgraph_link_op(q):
        """Confirm, retire (mark past), hide (forget), or delete a single MemGraph link from the Brain Graph."""
        lid = whole(q.match_info["id"], "id")
        op = q.match_info["op"]
        if op not in ("confirm", "retire", "forget", "delete"):
            return J({"error": "op must be confirm, retire, forget, or delete"}, status=400)
        b = await read_body(q, optional=True, reason=str)
        try:
            if op == "confirm":
                return J(A.memgraph.confirm_link(lid, viewer=VIEWER.get()))
            if op == "retire":
                sup = whole(b["superseded_by"], "superseded_by") if b.get("superseded_by") is not None else None
                return J(A.memgraph.retire_link(lid, superseded_by=sup, reason=b.get("reason") or "", viewer=VIEWER.get()))
            return J(A.memgraph.forget_link(lid, viewer=VIEWER.get(), delete=(op == "delete")))
        except PermissionError as e:
            return J({"error": str(e)}, status=403)
        except KeyError as e:
            return J({"error": str(e)}, status=404)

    @r.post("/api/memgraph/add")
    async def memgraph_add(q):
        """Directly create a general data link (AT, PART_OF, DURING, REQUIRES, AFFECTS, SUPERSEDES, SAME_AS, etc.)."""
        b = await read_body(q, source=str, relation=str, target=str, category=str, quote=str, sign=float)
        try:
            return J(A.memgraph.add_link(
                b.get("source") or "user", b.get("relation") or "", b.get("target") or "",
                category=b.get("category") or "GENERAL", sign=b.get("sign", 1),
                quote=b.get("quote") or "", viewer=VIEWER.get(),
            ))
        except PermissionError as e:
            return J({"error": str(e)}, status=403)

    @r.post("/api/memgraph/close_era")
    async def memgraph_close_era(q):
        """Close an era/place (e.g. an old home when moving): retires all active links tied to it and optionally links replacement."""
        b = await read_body(q, name=str, replacement=str)
        try:
            return J(A.memgraph.close_era(
                b.get("name") or "", replacement=b.get("replacement") or None, viewer=VIEWER.get(),
            ))
        except PermissionError as e:
            return J({"error": str(e)}, status=403)
        except KeyError as e:
            return J({"error": str(e)}, status=404)

    @r.get("/api/thing")
    async def thing(q):
        """Everything known about one thing or place (#20), for the page a QR label opens (#63)."""
        from . import profiles
        name = (q.query.get("name") or "").strip()[:80]
        if not name:
            return J({"error": "give a name"}, status=400)
        return J({"name": name, "known": profiles.picture(st, name.lower(), time.time()),
                  "notes": [{k: h.get(k) for k in ("id", "title", "body", "shelf", "meta")}
                            for h in st.recall(name, limit=10, touch=False, quiet=True)]})

    @r.get("/api/label")
    async def label(q):
        """A QR label (SVG) for a thing, place or shelf (#63). url: where scanning it should go (the panel works it
        out; option label_url overrides), text: what's printed under it."""
        from . import qr
        from urllib.parse import quote
        text = (q.query.get("text") or q.query.get("name") or "").strip()[:60]
        base = A.opts.get("label_url") or q.query.get("base") or ""
        if not text or not base:
            return J({"error": "give text and base (or set label_url)"}, status=400)
        url = base + ("&" if "?" in base else "?") + "hm_thing=" + quote(text)
        try:
            return web.Response(text=qr.svg(url, scale=num(q.query.get("scale"), "scale", 6, 1, 40), label=text),
                                content_type="image/svg+xml")
        except ValueError as e:
            return J({"error": str(e)}, status=400)

    @r.get("/api/views")
    async def views_list(_):
        return J(A.views.all())

    @r.post("/api/views")
    async def views_save(q):
        from .speakers import VIEWER as _V
        if _V.get() == "":
            return J({"error": "a guest can't save views"}, status=403)
        b = await read_body(q, name=str, query=str, shelf=str, kind=str, tags=TAGS, days=float, sort=str, limit=float,
                            sql=str)
        try:
            return J(A.views.save(b.get("name"), b.get("query"), b.get("shelf"), b.get("kind"), b.get("tags"),
                                  b.get("days"), b.get("sort"), b.get("limit") or 20, b.get("sql")))
        except ValueError as e:
            return J({"error": str(e)}, status=400)

    @r.get("/api/views/{name}")
    async def views_run(q):
        try:
            return J(guest_safe(A.views.run(q.match_info["name"])))
        except KeyError as e:
            return J({"error": str(e)}, status=404)

    @r.delete("/api/views/{name}")
    async def views_delete(q):
        from .speakers import VIEWER
        if VIEWER.get() == "":
            return J({"error": "a guest can't delete views"}, 403)
        return J({"removed": A.views.remove(q.match_info["name"])})

    @r.get("/api/compare")
    async def compare_get(_):
        return J({**A.compare.table(), "running": A.compare.running, "every_days": A.compare.days,
                  "compares": A.compare.names()})

    @r.post("/api/compare/run")
    async def compare_run(q):
        b = await read_body(q, optional=True, seed=float)
        if A.compare.running or not A._spawn("compare", lambda: A.compare.run(b.get("seed"))):
            return J({"started": False, "error": "a comparison is already running"})
        return J({"started": True, "models": A.compare.names(), "suites": A.compare.suites})

    @r.get("/api/docs")
    async def docs_list(q):
        if q.query.get("q"):
            return J(A.docs.search(q.query["q"], k=5))
        return J(A.docs.list())

    @r.post("/api/docs")
    async def docs_add(q):
        if q.content_type.startswith("multipart/"):
            rd = await q.multipart()
            out = []
            async for part in rd:
                if part.filename:
                    out.append(await asyncio.to_thread(A.docs.add, part.filename, await part.read(decode=False)))
            return J(out)
        b = await read_body(q, name=str, text=str)
        if not (b.get("name") or "").strip():
            raise ValueError("give a name")
        return J(A.docs.add(b["name"], (b.get("text") or "").encode()))

    @r.delete("/api/docs/{did}")
    async def docs_remove(q):
        return J({"removed": A.docs.remove(q.match_info["did"])})

    # ---- Files (0.56, drive.py): a personal drive in the documents folder ----
    def drive_ok():
        if not A.drive.ready:
            raise ValueError("no files folder is set (option docs_folder)")
        return A.drive

    @r.get("/api/files")
    async def files_list(q):
        """Files: ?q= search (name, folder, note, the words inside), ?folder= one folder, ?recent=1 newest first."""
        dv = drive_ok()
        await asyncio.to_thread(dv.scan_if_stale)
        if q.query.get("q"):
            return J({"files": await asyncio.to_thread(dv.search, q.query["q"], 40, q.query.get("folder")),
                      "query": q.query["q"]})
        if q.query.get("recent"):
            return J({"files": dv.list(recent=True, limit=30)})
        if q.query.get("ext"):              # ?ext=stl,3mf,obj: those files from every folder (the plate page)
            return J({"files": dv.by_ext(q.query["ext"].split(","))})
        return J({"files": dv.list(q.query.get("folder")), "folders": dv.folders(), "stats": dv.stats(),
                  "sent": A.mind.store.kv_get("drive_sent")})

    @r.post("/api/files")
    async def files_add(q):
        """Upload: multipart (fields folder and note, then one or more files; streamed to disk, any size), or JSON
        {name, folder, note, data (base64) | text}."""
        dv = drive_ok()
        if not q.content_type.startswith("multipart/"):
            b = await read_body(q, name=str, folder=str, note=str, data=str, text=str)
            return J([await asyncio.to_thread(dv.add_json, b)])
        rd = await q.multipart()
        folder, note, out = "", "", []
        async for part in rd:
            if not part.filename:
                val = (await part.text())[:500]
                if part.name == "folder":
                    folder = val
                elif part.name == "note":
                    note = val
                continue
            tmp = dv.upload_tmp()
            try:
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = await part.read_chunk(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                fname = part.filename
                if re.search(r"%[0-9A-Fa-f]{2}", fname):      # some clients percent-encode the name
                    fname = urllib.parse.unquote(fname)
                out.append(await asyncio.to_thread(dv.add_file, fname, tmp, folder, note))
            except Exception as e:  # noqa: BLE001 - one bad file doesn't lose the others
                out.append({"name": part.filename, "error": str(e)})
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        return J(out)

    @r.get("/api/files/trash")
    async def files_trash(_):
        return J({"trash": drive_ok().trash()})

    @r.post("/api/files/trash")
    async def files_restore(q):
        b = await read_body(q, trash=str)
        return J(await asyncio.to_thread(drive_ok().restore, b.get("trash")))

    @r.post("/api/files/note")
    async def files_note(q):
        """A new note (Markdown) in a folder: {folder, name, text?}. In an Obsidian vault's folder it syncs out."""
        b = await read_body(q, folder=str, name=str, text=str)
        return J(await asyncio.to_thread(drive_ok().new_note, b.get("folder") or "", b.get("name") or "",
                                         b.get("text") or ""))

    @r.post("/api/files/folder")
    async def files_mkdir(q):
        b = await read_body(q, folder=str)
        return J(drive_ok().mkdir(b.get("folder")))

    @r.post("/api/files/folder/remove")
    async def files_rmdir(q):
        """A folder and everything in it to the trash: {folder}. Says which trash names to put back for undo."""
        b = await read_body(q, folder=str)
        try:
            return J(await asyncio.to_thread(drive_ok().remove_folder, b.get("folder")))
        except KeyError:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such folder"}), content_type="application/json")

    @r.get("/api/files/{fid}")
    async def files_get(q):
        dv = drive_ok()
        try:
            d = dv.get(q.match_info["fid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        return J(dict(d, text=dv.text_of(d["id"], 2000)))

    @r.get("/api/files/{fid}/raw")
    async def files_raw(q):
        """The file itself: shown in the browser when it can be (PDF, pictures, text), else downloaded; ?download=1
        always downloads."""
        from .drive import INLINE, guess_type
        from urllib.parse import quote
        dv = drive_ok()
        try:
            p = dv.path_of(q.match_info["fid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        name = os.path.basename(p)
        how = "inline" if name.lower().endswith(INLINE) and not q.query.get("download") else "attachment"
        dv.opened(q.match_info["fid"])
        ascii_name = name.encode("ascii", "replace").decode().replace('"', "'").replace("?", "_")
        return web.FileResponse(p, headers={
            "Content-Type": guess_type(name),
            "Content-Disposition": f"{how}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff",
            # files can change in place (notes written on a PDF, a sketch drawn on again): always ask whether there's
            # a newer one (a cheap "not modified" when not), instead of showing a copy the browser kept
            "Cache-Control": "private, no-cache",
            "Content-Security-Policy": "sandbox"})     # an uploaded HTML or SVG file can't run script here

    # --- what Files' viewer shows for Office files, emails, zips, calendar invites and contacts (0.72) ----------
    def _fv_file(q, cap=200 * 1024 * 1024):
        from . import fileview
        dv = drive_ok()
        try:
            row = dv.get(q.match_info["fid"])
            p = dv.path_of(q.match_info["fid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        if os.path.getsize(p) > cap:
            raise ValueError("that file is too big to look inside here; download it instead")
        with open(p, "rb") as fh:
            return dv, row, fh.read(), fileview

    def _fv_send(name, blob):
        from .drive import guess_type
        from urllib.parse import quote
        ascii_name = name.encode("ascii", "replace").decode().replace('"', "'").replace("?", "_")
        return web.Response(body=blob, headers={
            "Content-Type": guess_type(name), "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-cache",
            "Content-Disposition": f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})

    @r.get("/api/files/{fid}/view")
    async def files_view(q):
        """Word, Excel and PowerPoint as text and tables, an email with its attachments, a zip's list, a calendar
        invite's events, a contact card's people (fileview.py)."""
        def run():
            _dv, row, data, fv = _fv_file(q)
            return fv.view(row["name"], data)
        return J(await asyncio.to_thread(run))

    @r.get("/api/files/{fid}/part/{n}")
    async def files_email_part(q):
        """A saved email's attachment, to open or download."""
        def run():
            _dv, _row, data, fv = _fv_file(q)
            try:
                return fv.email_part(data, int(q.match_info["n"]))
            except (KeyError, ValueError):
                raise web.HTTPNotFound(text=json.dumps({"error": "no such attachment"}), content_type="application/json")
        name, _t, blob = await asyncio.to_thread(run)
        return _fv_send(name, blob)

    @r.get("/api/files/{fid}/entry")
    async def files_zip_entry(q):
        """One file from inside a zip (?name=its path in the zip), to open or download."""
        def run():
            _dv, _row, data, fv = _fv_file(q)
            return fv.zip_entry(data, q.query.get("name") or "")
        try:
            name, blob = await asyncio.to_thread(run)
        except KeyError as e:
            raise web.HTTPNotFound(text=json.dumps({"error": str(e).strip("'")}), content_type="application/json")
        return _fv_send(name, blob)

    @r.post("/api/files/{fid}/keep")
    async def files_keep_inner(q):
        """Keep a zip's file ({entry}) or an email's attachment ({part}) as a file of its own, in the same folder."""
        b = await read_body(q, entry=str, part=float)

        def run():
            dv, row, data, fv = _fv_file(q)
            if b.get("entry"):
                try:
                    name, blob = fv.zip_entry(data, b["entry"])
                except KeyError as e:
                    raise ValueError(str(e).strip("'")) from None
            elif b.get("part") is not None:
                try:
                    name, _t, blob = fv.email_part(data, int(b["part"]))
                except KeyError:
                    raise ValueError("no such attachment") from None
            else:
                raise ValueError("send entry (a file in the zip) or part (an attachment's number)")
            return dv.add(name, blob, folder=row.get("folder") or "", note=f"from {row['name']}")
        return J(await asyncio.to_thread(run))

    @r.post("/api/files/{fid}/replace")
    async def files_replace(q):
        """New contents for notes written on a PDF or a picture (Files › Write on it), saved as a PDF by the page.
        Only a Home Mind notes PDF replaces a Home Mind notes PDF: both must carry the strokes attachment (sketch.py)."""
        from . import sketch as SK
        dv = drive_ok()
        try:
            row = dv.get(q.match_info["fid"])
            path = dv.path_of(q.match_info["fid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        if not row["name"].lower().endswith(".pdf") or os.path.getsize(path) > SK.MAX_PDF:
            raise ValueError("only notes saved from Files › Write on it can be replaced")
        if not q.content_type.startswith("multipart/"):
            raise ValueError("send the notes as multipart/form-data, with a file")

        def ours():
            with open(path, "rb") as fh:
                return SK.is_notes_pdf(fh.read())
        if not await asyncio.to_thread(ours):
            raise ValueError("only notes saved from Files › Write on it can be replaced")
        data = None
        async for part in (await q.multipart()):
            if part.name == "file":
                buf = bytearray()
                while chunk := await part.read_chunk(1 << 20):
                    buf += chunk
                    if len(buf) > SK.MAX_PDF:
                        raise ValueError("the notes PDF is too big (over 200 MB)")
                data = bytes(buf)
        if not data or not SK.is_notes_pdf(data):
            raise ValueError("send the notes as a PDF made by the sketch page")
        return J(await asyncio.to_thread(dv.replace, row["id"], data))

    @r.post("/api/files/sketch")
    async def files_sketch(q):
        """Save a sketch from Files › New sketch: {svg, name, folder, id? (draw on an existing one again), png? (a picture
        of it, base64, for reading the handwriting)}. Saved at once; the words on it are read after (sketch.py)."""
        import base64
        from . import sketch as SK
        b = await read_body(q, svg=str, name=str, folder=str, id=float, png=str)
        svg = SK.check(b.get("svg"))
        dv = drive_ok()
        old = SK.words_of(svg)

        def save():
            if b.get("id"):
                fid = int(b["id"])
                row = dv.get(fid)
                with open(dv.path_of(fid), "rb") as fh:
                    head = fh.read(65536)
                if not row["name"].lower().endswith(".svg") or not SK.is_sketch(head):
                    raise ValueError("that file isn't a sketch")
                return dv.replace(fid, svg.encode())
            name = re.sub(r"\.svg$", "", (b.get("name") or "").strip(), flags=re.I) or f"{datetime.now():%b} {datetime.now().day}, {datetime.now().year}"
            return dv.add(name + ".svg", svg.encode(), folder=b.get("folder") or "", note="sketch")
        try:
            row = await asyncio.to_thread(save)
        except KeyError:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        png = None
        if b.get("png"):
            try:
                png = base64.b64decode(b["png"].split(",", 1)[-1], validate=False)
            except ValueError:
                png = None
        reading = bool(png and len(png) <= SK.MAX_PNG and getattr(A, "ha", None) and getattr(A.ha, "available", False))
        if reading:
            ent = next((m.get("entity_id") for m in (A.opts.get("models") or []) if isinstance(m, dict)
                        and m.get("type") == "ha_ai_task" and m.get("entity_id")), None) or "ai_task.claude_ai_task"
            fid, saved = int(row["id"]), svg

            async def read():
                try:
                    words = await SK.read_writing(A.ha, png, ent)
                except Exception as e:  # noqa: BLE001 - no AI Task, or no media folder: the sketch is saved anyway
                    log.info("sketch %s: the writing wasn't read (%s)", fid, e)
                    return
                if words == old:
                    return

                def put():
                    with open(dv.path_of(fid), "rb") as fh:
                        cur = fh.read().decode("utf-8", "replace")
                    if cur != saved:                        # drawn on again meanwhile: that save reads it
                        return
                    dv.replace(fid, SK.with_words(cur, words).encode())
                await asyncio.to_thread(put)
            A._spawn(f"sketch:{fid}", read)
        return J(dict(row, reading=reading))

    @r.post("/api/files/{fid}/calendar")
    async def files_ics_add(q):
        """Add event number {i} of a calendar invite (.ics) to the household calendar in Home Assistant."""
        b = await read_body(q, i=float)
        _dv, _row, data, fv = await asyncio.to_thread(_fv_file, q)
        evs = fv.ics_events(data)
        i = int(b.get("i") or 0)
        if not 0 <= i < len(evs):
            raise ValueError("no such event in the invite")
        ev = evs[i]
        if not getattr(A, "ha", None) or not getattr(A.ha, "available", False):
            raise ValueError("adding to the calendar needs Home Assistant")
        from .ask_actions import _did, _pick_calendar
        eid, cname = await _pick_calendar(A)
        if not eid:
            raise ValueError("there's no Home Assistant calendar to add it to")
        payload = {"entity_id": eid, "summary": (ev.get("title") or "Event")[:200]}
        if ev.get("where"):
            payload["location"] = ev["where"][:300]
        if ev.get("notes"):
            payload["description"] = ev["notes"][:2000]
        if ev.get("all_day"):
            payload["start_date"] = ev["start"]
            payload["end_date"] = ev.get("end") or (date.fromisoformat(ev["start"]) + timedelta(days=1)).isoformat()
        else:
            start = datetime.fromisoformat(ev["start"])
            end = datetime.fromisoformat(ev["end"]) if ev.get("end") else start + timedelta(hours=1)
            if start.tzinfo:                    # Home Assistant takes local wall time
                start, end = start.astimezone().replace(tzinfo=None), end.astimezone().replace(tzinfo=None)
            payload["start_date_time"] = start.strftime("%Y-%m-%d %H:%M:%S")
            payload["end_date_time"] = end.strftime("%Y-%m-%d %H:%M:%S")
        if not await _did(A.ha, "calendar", "create_event", payload):
            return J({"error": f"{cname} didn't take the event"}, status=502)
        cal = getattr(A, "calendars", None)
        if cal is not None and hasattr(A, "_spawn"):
            A._spawn("cal_sync", cal.sync)
        return J({"added": payload["summary"], "calendar": cname})

    @r.post("/api/files/{fid}")
    async def files_change(q):
        """Rename, move or note a file: {name?, folder?, note?}."""
        b = await read_body(q, name=str, folder=str, note=str)
        dv = drive_ok()
        fid = q.match_info["fid"]
        try:
            d = dv.get(fid)
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        if "note" in b:
            d = await asyncio.to_thread(dv.set_note, fid, b.get("note") or "")
        if b.get("name") or "folder" in b:
            d = await asyncio.to_thread(dv.move, fid, b.get("folder") if "folder" in b else None, b.get("name"))
        return J(d)

    @r.get("/api/files/{fid}/text")
    async def files_text(q):
        """A note's text and its version (sha) for the editor."""
        try:
            return J(await asyncio.to_thread(drive_ok().read_text, q.match_info["fid"]))
        except KeyError:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")

    @r.post("/api/files/{fid}/text")
    async def files_text_save(q):
        """Save a note: {text, sha (the version opened)}. 409 when it changed meanwhile (edited in Obsidian)."""
        b = await read_body(q, text=str, sha=str)
        if "text" not in b:
            raise ValueError("send the note's text")
        try:
            return J(await asyncio.to_thread(drive_ok().write_text, q.match_info["fid"], b["text"], b.get("sha")))
        except KeyError:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        except ValueError as e:
            if str(e) != "changed":
                raise
            return J({"error": "This note changed since you opened it (in Obsidian, maybe). Your text wasn't saved: "
                               "copy it, open the note again, and add it back.", "changed": True}, status=409)

    @r.get("/api/files/{fid}/link")
    async def files_link(q):
        """Where an Obsidian [[link]] in a note goes: ?to=Note name."""
        try:
            return J(await asyncio.to_thread(drive_ok().resolve, q.match_info["fid"], q.query.get("to") or ""))
        except KeyError:
            return J({"error": f"There's no note called {(q.query.get('to') or '').strip()[:80]} yet.",
                      "missing": True}, status=404)

    # ---- Obsidian (0.76, obsidian.py): the vault kept in step by Obsidian Sync, in Files ----
    def obs():
        if getattr(A, "obsidian", None) is None:
            raise ValueError("Obsidian isn't started yet")
        return A.obsidian

    @r.get("/api/obsidian")
    async def obsidian_status(_q):
        return J(obs().status())

    @r.post("/api/obsidian/login")
    async def obsidian_login(q):
        """Sign in to Obsidian: {email, password, mfa?}. {need_mfa: true} when the account wants its 2FA code."""
        b = await read_body(q, email=str, password=str, mfa=str)
        return J(await obs().login(b.get("email"), b.get("password"), b.get("mfa") or ""))

    @r.post("/api/obsidian/logout")
    async def obsidian_logout(_q):
        return J(await obs().logout())

    @r.get("/api/obsidian/vaults")
    async def obsidian_vaults(_q):
        return J({"vaults": await obs().remotes()})

    @r.post("/api/obsidian/connect")
    async def obsidian_connect(q):
        """Sync a vault into Files: {vault (its id), password? (its end-to-end encryption password)}."""
        b = await read_body(q, vault=str, password=str)
        return J(await obs().connect(b.get("vault") or "", b.get("password") or ""))

    @r.post("/api/obsidian/sync")
    async def obsidian_sync(q):
        """{on: true|false}: start or stop syncing (it starts by itself when Home Mind starts)."""
        b = await read_body(q, optional=True)
        o = obs()
        if b.get("on") is False:
            await o.stop()
        elif not o.start():
            raise ValueError("sign in and pick a vault first")
        return J(o.status())

    @r.post("/api/obsidian/unlink")
    async def obsidian_unlink(_q):
        return J(await obs().unlink())

    @r.post("/api/files/{fid}/send")
    async def files_send(q):
        """Send a file to a phone: a notification that opens it in the Home Mind panel."""
        from . import ask_actions
        dv = drive_ok()
        try:
            d = dv.get(q.match_info["fid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        from .speakers import VIEWER
        return J(await ask_actions.send_file(A, d, VIEWER.get(None)))

    @r.delete("/api/files/{fid}")
    async def files_remove(q):
        try:
            return J(await asyncio.to_thread(drive_ok().remove, q.match_info["fid"]))
        except KeyError:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")

    @r.get("/files/{fid}")
    async def files_page(q):
        """A link a phone notification opens (/hassio/ingress/<app>/files/<id>): the panel with that file open."""
        fid = re.sub(r"\D", "", q.match_info["fid"])[:12]
        return web.Response(text=f'<!doctype html><meta charset="utf-8"><script>location.replace("../?file={fid}")'
                                 f'</script><a href="../?file={fid}">Open the file</a>', content_type="text/html")

    @r.get("/api/inbox")
    async def inbox_get(_):
        """Notes in the inbox, newest first, with the shelf filing would suggest (#59)."""
        st = A.mind.store
        vs, va = vis_sql()
        rows = [st._row(r) for r in st.db.execute(
            f"SELECT * FROM items WHERE shelf='inbox' AND status='active' AND kind != 'procedure' AND {vs} "
            "ORDER BY created DESC LIMIT 100", va)]
        out = []
        for d in rows:
            sug = (d["meta"] or {}).get("suggested_shelf")
            if not sug and st.filer:
                s2, p = st.filer.guess(f"{d['title']} {d['body']}")
                sug = s2 if s2 and p >= 0.5 else None
            out.append({"id": d["id"], "title": d["title"], "created": d["created"], "suggested": sug})
        shelves = [r[0] for r in st.db.execute("SELECT shelf FROM items WHERE status='active' AND shelf != 'inbox' AND "
                                               "shelf NOT LIKE 'home/%' AND shelf NOT LIKE 'comfort/%' GROUP BY shelf "
                                               "ORDER BY COUNT(*) DESC LIMIT 40")]
        return J({"items": out, "shelves": shelves})

    @r.get("/api/vault")
    async def vault_get(_):
        return J(A.vault_status)

    @r.get("/api/vault/key")
    async def vault_key(_):
        """The key that opens sealed secrets: keep a copy somewhere safe (admin only)."""
        k = A.mind.store.vault_key
        return J({"key": k.hex() if k else None, "file": "/data/vault.key (left out of Home Assistant backups)"})

    @r.get("/api/tokens")
    async def tokens_list(_):
        return J(A.tokens.list())

    @r.post("/api/tokens")
    async def tokens_make(q):
        b = await read_body(q, name=str, scope=str, person=str)
        return J(A.tokens.make(b.get("name", ""), b.get("scope", "read"), b.get("person"), b.get("days")))

    @r.delete("/api/tokens/{tid}")
    async def tokens_revoke(q):
        return J({"revoked": A.tokens.revoke(q.match_info["tid"])})

    @r.get("/api/people")
    async def people_get(_):
        """Who Home Mind can recognise, and how (#3)."""
        return J({"people": A.people(), "learn_from_unknown_voices": not A.overnight.known_only,
                  "unknown_caller": A.opts.get("unknown_caller") or "admin"})

    @r.get("/api/house")
    async def house_get(_):
        return J(A.house_overview())

    @r.post("/api/house/learn")
    async def house_learn(_):
        h, sg, b = A.learn_house()
        return J({"habits": h, "suggestions": sg, "baselines": b})

    @r.post("/api/house/suggestion/{sid}/{op}")
    async def house_suggestion(q):
        b = await read_body(q, optional=True)
        r = await A.suggestion(q.match_info["sid"], q.match_info["op"], enable=bool(b.get("enable")))
        if r is None:
            raise web.HTTPNotFound()
        return J(r, status=400 if r.get("problems") else 200)

    @r.post("/api/automations/draft")
    async def automation_draft(q):
        b = model_ok(await read_body(q, request=str))
        return J(await A.draft_automation(b.get("request") or "", b.get("model")))

    @r.post("/api/automations/install")
    async def automation_install(q):
        b = await read_body(q, config=dict, pin=str)
        enable = bool(b.get("enable"))
        r = await A.install_automation(b.get("config"), False, b.get("pin") or "")
        if enable and r.get("installed") and r.get("entity_id"):
            # a new behaviour: installed switched off; on 24 hours after a yes on a clear day (consent.py)
            from .speakers import VIEWER
            c = A.consent.propose("automation_on", f"Switch on: {(b.get('config') or {}).get('alias') or r['entity_id']}",
                                  {"entity_id": r["entity_id"]}, VIEWER.get() or None)
            r = dict(r, consent=A.consent.yes(c["id"]))
        return J(r, status=400 if r.get("problems") else 200)

    @r.get("/api/consent")
    async def consent_list(q):
        """Changes waiting for a yes, agreed (taking effect 24 hours on), done or cancelled; and whether today is a
        clear day for whoever is asking."""
        from .speakers import VIEWER
        ok, why = A.consent.clear_day(VIEWER.get() or None)
        return J({"changes": A.consent.list(q.query.get("status")), "clear_day": ok, "why": why or None})

    @r.post("/api/consent/{id}")
    async def consent_answer(q):
        """{"answer": "yes" | "no" | "changed my mind"} for one change."""
        from .speakers import VIEWER
        b = await read_body(q, answer=str)
        cid = whole(q.match_info["id"])
        a = (b.get("answer") or "").strip().lower()
        if a == "yes":
            return J(A.consent.yes(cid, VIEWER.get() or None))
        if a == "no":
            return J(A.consent.no(cid))
        if a in ("changed my mind", "change my mind", "undo"):
            return J(A.consent.change_mind(cid))
        raise ValueError("answer is yes, no or changed my mind")

    @r.get("/api/surprises")
    async def surprises_get(q):
        """The surprises and gaps queue (step 24): missed predictions, failed actions, corrections, requests nothing
        could do, questions the notes couldn't answer (?kind), with counts for the last week."""
        sp = A.surprises
        return J({"open": sp.open(q.query.get("kind")), "week": sp.counts()})

    @r.post("/api/surprises/{id}/seen")
    async def surprises_seen(q):
        A.surprises.seen(whole(q.match_info["id"]))
        return J({"ok": True})

    @r.get("/api/backoff")
    async def backoff_get(_):
        """Devices Home Mind's own automations are leaving alone because a person changed them (step 25)."""
        return J(A.backoff.table())

    @r.get("/api/spaces")
    async def spaces_get(_):
        """Personal spaces: rooms whose devices only their person can open up (device access)."""
        return J(A.home.access.spaces())

    @r.post("/api/spaces")
    async def spaces_set(q):
        """{"room": "bedroom", "person": "Dana"} (or person empty to clear). Only that person, or the admin while it
        has no owner, can set it."""
        from .speakers import VIEWER
        b = await read_body(q, room=str, person=str)
        room = (b.get("room") or "").strip().lower()
        if not room:
            raise ValueError("give a room")
        owner = A.home.access.spaces().get(room)
        me = VIEWER.get()
        if owner and me and me.lower() != owner.lower():
            return J({"error": f"that's {owner}'s space"}, 403)
        A.home.access.set_space(room, (b.get("person") or "").strip())
        return J(A.home.access.spaces())

    @r.get("/api/things")
    async def things_list(_):
        """Things Home Mind keeps track of, things noticed in notes waiting for a yes, and look-alikes to merge."""
        th = A.things
        return J({"things": th.all(), "noticed": th.noticed()[:30], "duplicates": th.duplicates()})

    @r.get("/api/things/{id}")
    async def thing_get(q):
        """One thing with its links (only to notes you may see) and where it is."""
        from .speakers import VIEWER
        tid = whole(q.match_info["id"])
        t = A.things.get(tid)
        if not t:
            return J({"error": "no such thing"}, 404)
        return J(dict(t, links=A.things.links(tid, viewer=VIEWER.get()), where=A.things.where(tid, VIEWER.get())))

    @r.post("/api/things")
    async def thing_add(q):
        """Say yes to a thing ({"name"}), say no to one noticed ({"name", "dismiss": true}), merge look-alikes
        ({"keep", "merge"}), or link two ({"a", "b", "relation": about|in|part_of|belongs_to})."""
        b = await read_body(q, name=str, relation=str)
        th = A.things
        if b.get("merge") is not None:
            return J(th.merge(int(b["keep"]), int(b["merge"])))
        if b.get("relation"):
            th.link(int(b["a"]), int(b["b"]), b["relation"])
            return J({"ok": True})
        if not (b.get("name") or "").strip():
            raise ValueError("give a name")
        if b.get("dismiss"):
            th.dismiss(b["name"])
            return J({"dismissed": b["name"]})
        tid = th.create(b["name"])
        th.link_notes()
        return J(th.get(tid))

    @r.get("/api/scenes")
    async def scenes_list(_):
        """Kept scenes, previews running, and how each scene has done (edits; still kept after a week)."""
        sc = A.scenes
        return J({"scenes": sc.saved(), "previews": {k: v["until"] for k, v in sc.previews.items()},
                  "scores": sc.scores()})

    @r.post("/api/scenes/draft")
    async def scene_draft(q):
        """{"text": "make the living room cozy", "room"?, "preview"?: true}: a drafted scene (never heaters, locks,
        doors or covers); with preview, run for 10 minutes and undone unless kept."""
        b = await read_body(q, text=str, room=str)
        if not (b.get("text") or "").strip():
            raise ValueError("describe the scene")
        sc = await A.scenes.draft(b["text"], b.get("room"))
        if b.get("preview") and sc["steps"]:
            sc["preview"] = await A.scenes.preview(sc)
        return J(sc)

    @r.post("/api/scenes/{name}")
    async def scene_do(q):
        """{"do": "keep"} a preview (optionally with edited "steps"), {"do": "run"} a kept scene, or {"do": "remove"}."""
        b = await read_body(q, do=str)
        name = q.match_info["name"]
        what = b.get("do")
        if what == "keep":
            return J(A.scenes.keep(name, b.get("steps") if isinstance(b.get("steps"), list) else None))
        if what == "run":
            return J(await A.scenes.run(name))
        if what == "remove":
            A.scenes.remove(name)
            return J({"removed": name})
        raise ValueError("do is keep, run or remove")

    @r.get("/api/trackers")
    async def trackers_get(_):
        """Your trackers (at most 3), entries waiting for details on a good day, and whether they're paused."""
        from .speakers import VIEWER
        who = VIEWER.get() or None
        tk = A.tracking
        return J({"trackers": [dict(t, entries=tk.entries(t["id"])) for t in tk.trackers(who)],
                  "to_confirm": tk.to_confirm(who), "paused": tk.paused(who)})

    @r.post("/api/trackers")
    async def trackers_add(q):
        """{"name", "kind"?: scale|yesno|word, "cadence"?: weekly|daily} or {"stop": id} or {"confirm": entry id,
        "details"?}."""
        from .speakers import VIEWER
        b = await read_body(q, name=str, kind=str, cadence=str, details=str)
        tk = A.tracking
        if b.get("stop") is not None:
            tk.stop_tracker(int(b["stop"]))
            return J({"stopped": int(b["stop"])})
        if b.get("confirm") is not None:
            tk.confirm(int(b["confirm"]), b.get("details"))
            return J({"confirmed": int(b["confirm"])})
        tid = tk.add_tracker(b.get("name"), VIEWER.get() or None, b.get("kind") or "scale", b.get("cadence") or "weekly")
        return J({"id": tid})

    @r.get("/api/talk")
    async def talk_get(_):
        """This person's conversation in the panel: {"conversation_id", "turns": [{"who", "text", "choices"?}]}."""
        from .speakers import VIEWER
        return J(A.talk.thread(VIEWER.get()))

    @r.post("/api/talk")
    async def talk_post(q):
        """One turn ({"text", "spoken"?}): a house command or a question, answered in this person's conversation,
        with the answers it expects next as choices."""
        from .speakers import VIEWER
        b = await read_body(q, text=str)
        return J(await A.talk.turn(b.get("text") or "", VIEWER.get(), q.get("scope", "admin"),
                                   spoken=b.get("spoken") is True))

    @r.post("/api/talk/new")
    async def talk_new(_):
        from .speakers import VIEWER
        return J(A.talk.new(VIEWER.get()))

    @r.post("/api/answer_pick")
    async def answer_pick(q):
        """{"id", "pick": deep|quick|same}: which was better, the connected answer or the quick one."""
        b = await read_body(q, id=str, pick=str)
        return J(A.answer_pick(b.get("id") or "", b.get("pick") or ""))

    @r.get("/api/answer_picks")
    async def answer_picks(_):
        picks = [p for p in (A.mind.store.kv_get("answer_picks") or []) if p.get("pick")]
        return J({"picked": len(picks), **{k: sum(1 for p in picks if p["pick"] == k) for k in ("deep", "quick", "same")},
                  "recent": picks[-20:]})

    @r.get("/api/issues")
    async def issues_get(_):
        """Known issues: the built-in ones (with their general causes) and your own, with how often each symptom
        was mentioned in the last 30 and 90 days."""
        from .speakers import VIEWER
        from . import connect as CN
        if VIEWER.get() == "":
            return J({"issues": [], "note": "Private: a guest sees none of it."})
        who = VIEWER.get() or None
        mine = A.known_issues.of(who)
        now = time.time()
        out = []
        for k in list(CN.ISSUES) + [x for x in mine if x not in CN.ISSUES]:
            it = CN.ISSUES.get(k, {})
            d90 = A.symptoms.days(k, who, since=now - 90 * 86400)
            d30 = {d: n for d, n in d90.items() if d >= date.fromtimestamp(now - 30 * 86400).isoformat()}
            out.append({"key": k, "name": it.get("name") or k, "general": it.get("general"),
                        "suspects": (mine.get(k) or {}).get("suspects") or [], "yours": k in mine,
                        "days_30": len(d30), "days_90": len(d90)})
        return J({"issues": out})

    @r.post("/api/issues")
    async def issues_post(q):
        """{"name", "words"?, "suspects"?: [...], "source"?: you|doctor}: add an issue, or suspects to one."""
        from .speakers import VIEWER
        if VIEWER.get() == "":
            raise PermissionError("a guest can't add issues")
        b = await read_body(q, name=str, words=str, suspects=list, source=str)
        return J(A.known_issues.add(VIEWER.get() or None, b.get("name") or "", b.get("words"),
                                    b.get("suspects") or [], b.get("source") or "you"))

    @r.delete("/api/issues/{name}")
    async def issues_delete(q):
        from .speakers import VIEWER
        if VIEWER.get() == "":
            raise PermissionError("a guest can't change issues")
        A.known_issues.remove(VIEWER.get() or None, q.match_info["name"])
        return J({"ok": True})

    @r.get("/api/meds")
    async def meds_get(_):
        """Your medicines log (last 30 days). Nobody reviews this. No interaction checks."""
        from .speakers import VIEWER
        from .tracking import MEDS_NOTE
        if VIEWER.get() == "":
            return J({"log": [], "note": "The medicines log is private: a guest sees none of it."})
        return J({"log": A.tracking.meds(VIEWER.get() or None), "note": MEDS_NOTE})

    @r.post("/api/meds/window")
    async def meds_window(q):
        """{"name", "hours"}: how long after a log a second one gets "You logged that at ..."."""
        b = await read_body(q, name=str, hours=float)
        A.tracking.set_window(b["name"], b["hours"])
        return J({"ok": True})

    @r.get("/api/significant")
    async def events_get(_):
        from .speakers import VIEWER
        return J({"week": A.tracking.week(), "events": A.tracking.events(VIEWER.get() or None)})

    @r.post("/api/significant")
    async def events_post(q):
        """This week's checklist: {"a trip": "yes", "a cold or infection": "no", ...}; unanswered stays unknown."""
        from .speakers import VIEWER
        b = await read_body(q)
        return J({"events": A.tracking.events_answer(VIEWER.get() or None, b)})

    @r.get("/api/nudges")
    async def nudges_get(_):
        return J({"nudges": A.tracking.nudges(active=False)})

    @r.post("/api/nudges")
    async def nudges_add(q):
        """{"goal", "trigger": {"type": time|arrive|leave|nothing_logged_by|sensor_on, ...}, "message"}."""
        from .speakers import VIEWER
        b = await read_body(q, goal=str, trigger=dict, message=str)
        return J({"id": A.tracking.add_nudge(b.get("goal"), b.get("trigger"), b.get("message") or "",
                                            VIEWER.get() or None)})

    @r.post("/api/travel")
    async def travel_post(q):
        """{"on": true}: routine asks, trackers, nudges and experiments pause; the house goes to away where it has an
        away switch."""
        b = await read_body(q)
        on = bool(b.get("on"))
        out = A.tracking.set_travel(on)
        ent = A.opts.get("travel_away_entity") or ("input_boolean.away" if "input_boolean.away" in
                                                   (A.home.catalog or {}) else None)
        if ent and ent.split(".")[0] not in ("input_boolean", "switch"):
            out["away_error"] = "travel_away_entity must be an input_boolean or a switch"
            ent = None
        if ent:
            try:
                got = await A.ha.call(ent.split(".")[0], "turn_on" if on else "turn_off", {"entity_id": ent}, approved=True)
                if isinstance(got, int) and got >= 400:
                    raise RuntimeError(f"Home Assistant answered {got}")
                out["away"] = ent
            except Exception as e:  # noqa: BLE001
                out["away_error"] = str(e)
        return J(out)

    @r.get("/api/zones")
    async def zones_get(_):
        z = A.zones
        return J({"on": z.on(), "why_off": z.why_off(), "zone": z.zone})

    @r.post("/api/zones/mute")
    async def zones_mute(_):
        """"Not today": no exertion notice for the rest of the day."""
        A.zones.mute_today()
        return J({"muted": True})

    @r.post("/api/experiments/plan")
    async def experiment_plan(q):
        """A written plan ({"question", "change", "kind": reduce_load|sleep_timing|meal_timing, "outcome"?, "pairs"?,
        "block_days"?, "washout_days"?}), checked, and put to consent: it starts 24 hours after a yes on a clear day."""
        from .speakers import VIEWER
        from .experiments import DEFAULT_PAIRS
        b = await read_body(q, question=str, change=str, kind=str, outcome=str, pairs=float, block_days=float,
                            washout_days=float)
        plan = A.experiments.plan(b.get("question") or "", b.get("change") or "", b.get("kind") or "",
                                  b.get("outcome") or "fog", b.get("pairs") or DEFAULT_PAIRS, b.get("block_days") or 7,
                                  b.get("washout_days") if b.get("washout_days") is not None else 2,
                                  person=VIEWER.get() or None, underpowered_ok=b.get("underpowered_ok") is True)
        c = A.consent.propose("experiment_start", f"Experiment: {plan['change']}", plan, VIEWER.get() or None)
        return J({"plan": plan, "consent": c})

    @r.get("/api/experiments")
    async def experiment_get(_):
        e = A.experiments.current()
        return J({"experiment": e, "analysis": A.experiments.analyse() if e else None})

    @r.post("/api/experiments/adherence")
    async def experiment_adherence(q):
        """{"yes": true} for today (or "day": "2026-12-03")."""
        b = await read_body(q, day=str)
        d = date.fromisoformat(b["day"]) if b.get("day") else date.today()
        A.experiments.adhered(d, bool(b.get("yes")))
        return J({"ok": True})

    @r.post("/api/experiments/stop")
    async def experiment_stop(_):
        return J(A.experiments.stop("stopped by you"))

    @r.get("/api/proposals")
    async def proposals_get(_):
        """Gaps seen at least 3 times in two weeks, each with the cheapest fixes first, and any module drafts."""
        return J({"proposals": A.proposals.store.kv_get(A.proposals.KV) or A.proposals.build(),
                  "drafts": A.mind.store.kv_get("proposal_drafts") or {}})

    @r.post("/api/proposals/{topic}")
    async def proposals_set(q):
        """{"status": "done" | "dismissed" | "open"}."""
        b = await read_body(q, status=str)
        if b.get("status") not in ("done", "dismissed", "open"):
            raise ValueError("status is done, dismissed or open")
        A.proposals.set_status(q.match_info["topic"], b["status"])
        return J({"ok": True})

    @r.get("/api/plain/{view}")
    async def views_get(q):
        """The four plain views: today, asks, memory (?topic) and rules."""
        from . import frontends as FE
        from .speakers import VIEWER
        v, who = q.match_info["view"], VIEWER.get() or None
        if v == "today":
            return J(await FE.view_today(A, who))
        if v == "asks":
            return J(FE.view_asks(A, who))
        if v == "memory":
            return J(FE.view_memory(A, VIEWER.get(), q.query.get("topic")))
        if v == "rules":
            return J(FE.view_rules(A))
        return J({"error": "the views are today, asks, memory and rules"}, 404)

    @r.get("/api/assistants")
    async def assistants_get(_):
        """Other assistants set up as front ends, and who has turned them off."""
        return J({"assistants": A.opts.get("other_assistants") or [],
                  "off": A.mind.store.kv_get("assistants_off") or {}})

    @r.post("/api/assistants")
    async def assistants_set(q):
        """{"off": true}: other assistants can't reach Home Mind for you (or for anyone, from the admin)."""
        from . import frontends as FE
        from .speakers import VIEWER
        b = await read_body(q)
        return J(FE.set_assistants(A.mind.store, VIEWER.get() or "_", bool(b.get("off"))))

    @r.post("/api/plain_voice")
    async def plain_voice(q):
        """{"on": true}: answers without the persona, for you."""
        from . import frontends as FE
        from .speakers import VIEWER
        b = await read_body(q)
        return J(FE.set_plain(A.mind.store, VIEWER.get() or "_", bool(b.get("on"))))

    @r.get("/api/guest")
    async def guest_get(_):
        from .channels import guest_on
        return J({"on": guest_on(A.mind.store)})

    @r.post("/api/guest")
    async def guest_post(q):
        """Guest mode on or off ({"on": true}): microphones muted where they can be, nothing answered by voice but
        safety phrases, no transcripts kept."""
        from .channels import set_guest
        b = await read_body(q)
        return J(await set_guest(A, bool(b.get("on"))))

    @r.get("/api/spend")
    async def spend_get(_):
        """This month's cloud spend against the cap (models with prices set)."""
        from .channels import month_spend, over_cap
        cap = float(A.opts.get("monthly_spend_cap") or 0)
        return J({"month": month_spend(A.usage), "cap": cap or None, "over": over_cap(A.usage, cap)})

    @r.get("/api/morning")
    async def morning_preview(q):
        A.morning._info = await briefs.live(A.ha)          # as it would be sent: with the weather and when to leave
        return J({"text": A.morning.build(num(q.query.get("hours"), "hours", 24.0, 1, 24 * 14, float))})

    @r.post("/api/morning/send")
    async def morning_send(_):
        return J(await A.morning.send())

    @r.get("/api/knowledge")
    async def knowledge_get(q):
        return J(A.knowledge.summary())

    # the Databases page (0.78.0, dbsearch.py): search and read every reference database from one page
    @r.post("/api/links/tidy")
    async def links_tidy(q):
        """Old topic links that touch notes Home Mind filed itself: counted, and with {"drop": true} deleted (saved to a file first)."""
        b = await read_body(q, drop=bool)
        return J(await asyncio.to_thread(A.mind.store.machine_links, b.get("drop") is True))

    @r.get("/api/db")
    async def db_list(q):
        from . import dbsearch
        return J({"databases": dbsearch.listing(A.knowledge)})

    @r.get("/api/db/search")
    async def db_search(q):
        from . import dbsearch
        return J(await asyncio.to_thread(dbsearch.search, A.knowledge, q.query.get("q", ""),
                                         q.query.get("db", "all"), num(q.query.get("n"), "n", 5, 1, dbsearch.MAX_N)))

    # the Databases page for other computers (0.90.0): /db, signed in with a Databases-only key kept in a cookie
    @r.get("/db")
    async def db_page(q):
        return web.FileResponse(os.path.join(WEB, "db.html"), headers={
            "Cache-Control": "no-cache", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
                                       "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'"})

    @r.post("/api/db/key")
    async def db_key(q):
        try:
            b = await q.json() if q.can_read_body else {}
        except ValueError:
            b = {}
        key = str((b if isinstance(b, dict) else {}).get("key") or "").strip()
        rec = A.tokens.check(key) if key else None
        if not rec:
            if q.remote not in INGRESS_IPS:
                _bad_key(q.remote or "")
            return J({"error": "that key isn't right, or was revoked"}, status=401)
        if rec["scope"] != "databases":
            return J({"error": "use a Databases-only key here (System › Access tokens › scope: databases), not a "
                               f"{rec['scope']} one"}, status=400)
        resp = J({"ok": True, "name": rec["name"]})
        days = max(1, int(((rec.get("expires") or 0) - time.time()) // 86400)) if rec.get("expires") else 3650
        resp.set_cookie(DB_COOKIE, key, max_age=min(days, 3650) * 86400, httponly=True, samesite="Strict", path="/")
        return resp

    @r.delete("/api/db/key")
    async def db_key_forget(q):
        resp = J({"ok": True})
        resp.del_cookie(DB_COOKIE, path="/")
        return resp

    @r.get("/api/db/open")
    async def db_open(q):
        from . import dbsearch
        item = await asyncio.to_thread(dbsearch.open_item, A.knowledge, q.query.get("db", ""), q.query.get("id", ""),
                                       num(q.query.get("offset"), "offset", 0, 0, 100_000_000),
                                       num(q.query.get("chars"), "chars", dbsearch.OPEN_CHARS, 500, 50_000))
        if item is None:
            return J({"error": "that isn't on this machine"}, status=404)
        return J(item)

    @r.get("/api/knowledge/food")
    async def knowledge_food(q):
        if q.query.get("upc"):
            return J({"match": A.knowledge.by_upc(q.query["upc"])})
        return J({"matches": await asyncio.to_thread(A.knowledge.food, q.query.get("q", ""),
                                                            num(q.query.get("n"), "n", 3, 1, 20))})

    @r.get("/api/knowledge/search")
    async def knowledge_search(q):
        qq = q.query.get("q", "")
        if q.query.get("meaning"):                         # the raw by-meaning hits with their scores
            t0 = time.time()
            kw = {"nprobe": num(q.query.get("nprobe"), "nprobe", 0, 1, 2000)} if q.query.get("nprobe") else {}
            hits = await asyncio.to_thread(A.knowledge.by_meaning, qq, num(q.query.get("n"), "n", 5, 1, 20), 0.0,
                                           **kw)
            sense = A.knowledge.sense
            return J({"ready": sense is not None, "ms": round((time.time() - t0) * 1000),
                      "parts_ms": getattr(sense, "last_ms", None), "nprobe": kw.get("nprobe", getattr(sense, "nprobe", None)),
                      "hits": [{"title": h["title"], "score": round(h["score"], 4), "text": h["text"][:200]}
                               for h in hits]})
        if q.query.get("passages"):
            # guesses: article titles, "|" between them (as a model's title guesses); trace=1: every page looked at,
            # where it came from, its cover and superlative fit, and why it was dropped (0.58.1)
            guesses = [g.strip() for g in (q.query.get("guesses") or "").split("|") if g.strip()][:3]
            trace = [] if q.query.get("trace") else None
            # bm25=1 / bm25=0: BM25F page scoring on or off for this search, whatever the option says (0.64.0)
            bm = q.query.get("bm25")
            ps = await asyncio.to_thread(A.knowledge.passages, qq, num(q.query.get("n"), "n", 2, 1, 20),
                                         guesses=guesses, trace=trace, bm25=None if bm is None else bm == "1")
            return J({"passages": ps, **({"trace": trace} if trace is not None else {})})
        if q.query.get("articles"):
            # titles: exact article titles, "|" between them (0.61.0): each page's opening paragraphs and infobox, as
            # the wiki judge reads them, to check a question's answer is in its page
            titles = [t.strip() for t in q.query["articles"].split("|") if t.strip()][:30]
            paras = num(q.query.get("paras"), "paras", 3, 1, 12)

            def read():
                out = []
                for t in titles:
                    a = A.knowledge.article(t)
                    out.append({"asked": t, "title": a["title"], "text": [p[:1500] for p in a["text"][:paras]]}
                               if a else {"asked": t, "missing": True})
                return out
            return J({"articles": await asyncio.to_thread(read)})
        res = await asyncio.to_thread(A.knowledge.search, qq, num(q.query.get("n"), "n", 3, 1, 20))
        return J({"results": [{"title": x["title"], "intro": (x["text"] or [""])[0][:500]} for x in res]})

    @r.get("/api/knowledge/science")
    async def knowledge_science(q):
        qq = q.query.get("q", "")
        sc = A.knowledge.science
        if not qq:
            return J({"ready": sc.ready(), "status": A.knowledge.status.get("science", {})})
        subs = await asyncio.to_thread(sc.db.subjects, qq) if sc.ready() else []
        return J({"ready": sc.ready(), "lines": await asyncio.to_thread(sc.lines, qq),
                  "wanted": sc.db.wanted(qq) if sc.ready() else [],
                  "subjects": [{"label": s[1], "kind": s[2], "source": s[3], "words": s[5], "how": s[6]}
                               for s in subs[:8]]})

    @r.get("/api/knowledge/world")
    async def knowledge_world(q):
        qq = q.query.get("q", "")
        kn = A.knowledge
        out = {"ready": kn.world.parts_ready(), "status": kn.status.get("world", {})}
        if qq:
            from .worldkb import everyday
            out.update(lines=await asyncio.to_thread(kn.world_lines, qq, True), everyday=everyday(qq),
                       reference=await asyncio.to_thread(kn.reference_lines, qq))
        return J(out)

    @r.get("/api/knowledge/guides")
    async def knowledge_guides(q):
        qq = q.query.get("q", "")
        kn = A.knowledge
        out = {"ready": kn.guides.ready(), "status": kn.status.get("guides", {})}
        if qq:
            from .guides import wanted
            out.update(wanted=wanted(qq), passages=await asyncio.to_thread(kn.guides.db.search, qq, 3)
                       if kn.guides.ready() else [])
        return J(out)

    @r.get("/api/knowledge/library")
    async def knowledge_library(q):
        qq = q.query.get("q", "")
        kn = A.knowledge
        out = {"ready": kn.library.parts_ready(), "status": kn.status.get("library", {})}
        if qq:
            from .library import travel_wanted, local_wanted, books_wanted, papers_wanted
            out.update(wanted={"travel": travel_wanted(qq), "local": local_wanted(qq), "books": books_wanted(qq),
                                       "papers": papers_wanted(qq)},
                       lines=await asyncio.to_thread(kn.library_lines, qq, True))
        return J(out)

    @r.get("/api/library/books")
    async def library_books(q):
        lb = A.knowledge.library.books
        if lb is None:
            return J({"error": "the book catalog isn't downloaded yet"}, status=404)
        qq = q.query.get("q", "")
        n = num(q.query.get("n"), "n", 20, 1, 200)
        have = q.query.get("have", "1") not in ("0", "false", "no")
        if qq:
            books = await asyncio.to_thread(lb.search, qq, n, have)
        else:
            rows = lb.db.execute("SELECT id, title, authors, subjects, downloads, have, opening FROM books WHERE "
                                 "have >= ? ORDER BY downloads DESC LIMIT ?", (1 if have else 0, n)).fetchall()
            books = [{"id": r[0], "title": r[1], "authors": r[2], "subjects": r[3], "downloads": r[4],
                      "have": bool(r[5]), "opening": r[6]} for r in rows]
        total, texts = lb.count()
        return J({"books": books, "catalog": total, "texts": texts})

    @r.get("/api/library/book")
    async def library_book(q):
        lb = A.knowledge.library.books
        if lb is None:
            return J({"error": "the book catalog isn't downloaded yet"}, status=404)
        bid = num(q.query.get("id"), "id", 0, 1, 10_000_000)
        offset = num(q.query.get("offset"), "offset", 0, 0, 100_000_000)
        chars = num(q.query.get("chars"), "chars", 4000, 1, 200_000)
        t = await asyncio.to_thread(lb.text, bid, offset, chars)
        if t is None:
            return J({"error": "that book's text isn't on this machine"}, status=404)
        r = lb.db.execute("SELECT title, authors FROM books WHERE id = ?", (bid,)).fetchone()
        return J({**t, "title": r[0] if r else "", "authors": r[1] if r else ""})

    @r.post("/api/knowledge/{op}")
    async def knowledge_op(q):
        op = q.match_info["op"]
        if op in ("food", "wiki", "wiki_sense", "wiki_rerank", "wiki_df", "science", "science_compile", "world", "world_compile",
                  "guides", "guides_compile", "library", "extras", "shelf", "passages"):
            return J({"state": A.knowledge.start_now(op)})
        return J({"error": "unknown"}, status=404)

    @r.get("/api/patterns")
    async def patterns_get(q):
        from .speakers import visible
        if not visible({"scope": "personal", "owner": "*"}):        # sleep, heart, fog: whose body it is, like /api/trends
            return J({"error": "health readings are private"}, 403)
        days = num(q.query.get("days"), "days", 30, 1, 3650)
        rep = A.patterns.report()
        return J({"report": rep["text"], "findings": rep["findings"], "fog_days": rep["fog_days"],
                  "experiment": A.patterns.experiment(), "days": A.patterns.rows(days)})

    @r.get("/api/trends")
    async def trends_get(q):
        """The daily record as lines: every measure with its value for each day (null: no reading), and the pairs that
        move together (trends.py). What is about a person isn't for a viewer nobody knows."""
        from . import trends as T
        from .patterns import E, without_carried
        from .speakers import VIEWER as _V
        days, known = num(q.query.get("days"), "days", 90, 7, T.MAX_DAYS), _V.get() != ""
        rows, units = without_carried(A.patterns.rows(days + 9)), {}
        if A.ha.available:
            wx, room = await A.ha.state(E["weather"]) or {}, await A.ha.state(E["room_temp"]) or {}
            wa = wx.get("attributes") or {}
            for keys, u in ((("temp_min", "temp_max"), wa.get("temperature_unit")), (("pressure", "pressure_change"), wa.get("pressure_unit")),
                            (("room_night_temp",), (room.get("attributes") or {}).get("unit_of_measurement"))):
                units.update({k: str(u)[:12] for k in keys if u})

        def work():
            tab = T.table(rows, days, private=known, units=units)
            found = T.together(tab)
            if known:
                have = {frozenset((p["a"], p["b"])) for p in found["pairs"]}
                found["pairs"] += [p for p in T.from_patterns(A.patterns.report()["findings"], tab)
                                   if frozenset((p["a"], p["b"])) not in have]
            return dict(tab, **found)
        return J(await asyncio.to_thread(work))

    @r.post("/api/patterns/{op}")
    async def patterns_op(q):
        op = q.match_info["op"]
        b = await read_body(q, optional=True, factor=str, what=str, action=str)
        P = A.patterns
        if op == "refresh":
            return J({"days": await P.refresh(num(b.get("days"), "days", 3, 1, 365))})
        if op == "send":
            return J(await P.send_report())
        if op == "experiment":
            if b.get("stop"):
                return J({"result": P.stop_experiment()})
            f = b.get("factor")
            if not f:                       # "start the fog experiment": the one the report suggests
                cand = [x for x in P.report()["findings"] if x["status"] in ("holding", "candidate") and x["experiment"]]
                if not cand:
                    return J({"error": "no experiment suggested yet: not enough days or no clear link",
                              "factors": [k for k, v in FACTOR.items() if v[4]]}, status=400)
                f = sorted(cand, key=lambda x: (x["status"] != "holding", -x["diff"]))[0]["factor"]
            return J(P.start_experiment(f, num(b.get("days"), "days", 14, 1, 365)))
        if op == "ask":
            await P.ask(b.get("what", "fog"))
            return J({"asked": b.get("what", "fog")})
        if op == "answer":
            return J(await P.on_action(b.get("action")))
        if op == "weather":
            return J(await P.snapshot_weather())
        return J({"error": "unknown"}, status=404)

    @r.post("/api/journal/summarize")
    async def journal_sum(q):
        b = model_ok(await read_body(q, optional=True, day=str))
        from datetime import date
        day = date.fromisoformat(b["day"]) if b.get("day") else None
        return J(await A.journal.summarize(day, b.get("model")))

    @r.get("/api/journal")
    async def journal_list(q):
        from datetime import date
        day = date.fromisoformat(q.query["day"]) if q.query.get("day") else datetime.now().date()
        from .speakers import VIEWER as _V
        if _V.get() == "":
            return J({"day": str(day), "entries": []})        # the journal is the household's, not a guest's
        return J({"day": str(day), "entries": [e for e in A.journal.entries(day) if visible(e.get("meta"))]})

    @r.get("/api/calendar")
    async def cal_day(q):
        from datetime import date
        if q.query.get("q"):
            return J({"text": A.calendars.lines_for(q.query["q"])})
        day = date.fromisoformat(q.query["day"]) if q.query.get("day") else datetime.now().date()
        return J({"day": str(day), "events": [e["body"] for e in A.calendars.events_on(day)], "last_sync": A.calendars.last})

    @r.post("/api/calendar/sync")
    async def cal_sync(_):
        return J(await A.calendars.sync())

    @r.get("/api/ticktick")
    async def tt_status(q):
        if q.query.get("q"):
            return J({"text": A.ticktick.lines_for(q.query["q"])})
        return J(A.ticktick.status())

    @r.post("/api/ticktick/start")
    async def tt_start(_):
        url = A.ticktick.auth_url()
        if not url:
            raise ValueError("set ticktick_client_id and ticktick_client_secret in the app's Configuration first")
        return J({"url": url, "redirect": A.ticktick.redirect})

    @r.post("/api/ticktick/connect")
    async def tt_connect(q):
        b = await read_body(q, pasted=str)
        st = await A.ticktick.connect(b.get("pasted") or "")
        try:
            st["sync"] = await A.ticktick.sync()
        except Exception as e:  # noqa: BLE001
            st["sync"] = {"error": str(e)}
        return J(st)

    @r.post("/api/ticktick/sync")
    async def tt_sync(_):
        return J(await A.ticktick.sync())

    @r.post("/api/ticktick/disconnect")
    async def tt_disconnect(_):
        return J(A.ticktick.disconnect())

    # --- 3D printing (admin: /api/print is in ADMIN_PATHS; nothing starts a print but the Start press) ----------
    from .printing import PrintError, public_job

    async def _pr(coro):
        try:
            return J(await coro)
        except PrintError as e:
            return J({"error": str(e)}, status=502)

    @r.get("/api/print")
    async def print_status(_):
        P = A.printing
        out = {"settings": P.settings(), "slicer_url": P.slicer_url}
        if P.configured:
            try:
                out["printer"] = await P.status()
            except PrintError as e:
                out["printer_error"] = str(e)
        return J(out)

    @r.post("/api/print/settings")
    async def print_settings(q):
        b = await read_body(q, ip=str, serial=str, check_code=str, name=str)
        A.printing.save(b.get("ip"), b.get("serial"), b.get("check_code"), b.get("name"))
        out = {"settings": A.printing.settings()}
        try:
            out["printer"] = await A.printing.status()
        except PrintError as e:
            out["printer_error"] = str(e)
        return J(out)

    @r.get("/api/print/a1")
    async def print_a1(q):
        """The Bambu Lab A1: its AMS lite slots and state, read-only (?fresh=1 skips the 15-second cache)."""
        return J(await A.bambu.status(fresh=q.query.get("fresh") == "1"))

    @r.post("/api/print/a1/settings")
    async def print_a1_settings(q):
        b = await read_body(q, ip=str, serial=str, access_code=str)
        A.bambu.save(b.get("ip"), b.get("serial"), b.get("access_code"))
        return J(await A.bambu.status(fresh=True))

    @r.post("/api/print/a1/forget")
    async def print_a1_forget(_):
        return J({"configured": False, "settings": A.bambu.forget()})

    @r.post("/api/print/forget")
    async def print_forget(_):
        A.printing.forget()
        return J({"settings": A.printing.settings()})

    @r.post("/api/print/find")
    async def print_find(q):
        b = await read_body(q, optional=True, subnet=str)
        return await _pr(A.printing.find(b.get("subnet") or None))

    @r.get("/api/print/files")
    async def print_files(_):
        return await _pr(A.printing.files())

    @r.get("/api/print/slicer")
    async def print_slicer(q):
        try:
            health = await A.printing.slicer_health()
            if q.query.get("model"):
                return J({"health": health, "profiles": await A.printing.profiles(q.query["model"])})
            # the plate page: the Creator 5 Pro first, then the Bambu Lab A1 (slices only; Home Mind sends to the Creator)
            prof = await A.printing.profiles("Flashforge Creator 5 Pro")
            prof["machines"] = [dict(m, model="Flashforge Creator 5 Pro", send=True) for m in prof.get("machines") or []]
            try:
                a1 = await A.printing.profiles("Bambu Lab A1")
                for m in a1.get("machines") or []:     # not the A1 mini, whose names start the same way
                    if re.fullmatch(r"Bambu Lab A1 [\d.]+ ?(mm )?nozzle", m.get("name") or "", re.I):
                        prof["machines"].append(dict(m, model="Bambu Lab A1", send=False, slots=4))
            except PrintError:
                pass
            return J({"health": health, "profiles": prof})
        except PrintError as e:
            return J({"error": str(e), "slicer_url": A.printing.slicer_url}, status=502)

    @r.get("/api/print/slicer/files")
    async def print_slicer_files(_):
        return await _pr(A.printing.slicer_files())

    @r.post("/api/print/slicer/model")
    async def print_slicer_model(q):
        return await _pr(A.printing.slicer_save_model(q.query.get("name") or "model.stl", await q.read()))

    @r.get("/api/print/slicer/model/{name}")
    async def print_slicer_model_get(q):
        try:
            data = await A.printing.slicer_model(q.match_info["name"])
        except PrintError as e:
            return J({"error": str(e)}, status=502)
        return web.Response(body=data, content_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    @r.get("/api/print/job/{jid}/gcode")
    async def print_job_gcode(q):
        g = await A.printing.gcode(q.match_info["jid"])
        if not g:
            raise web.HTTPNotFound()
        return web.Response(body=g, content_type="text/plain", headers={"Cache-Control": "no-store"})

    @r.post("/api/print/slicer/send")
    async def print_slicer_send(q):
        b = await read_body(q, name=str)
        return await _pr(A.printing.send_export(b["name"]))

    @r.post("/api/print/files/send")
    async def print_files_send(q):
        """A G-code file from Files onto the printer, waiting there (Files > the file > Send to printer). Starting it
        stays the Print tab's Start, which asks first. Models (STL, 3MF, OBJ) go to the plate to be sliced instead."""
        b = await read_body(q, id=float)
        if b.get("id") is None:
            raise ValueError("send id: the file's number in Files")
        try:
            p = drive_ok().path_of(str(int(b["id"])))
        except (KeyError, ValueError):
            raise web.HTTPNotFound(text=json.dumps({"error": "no such file"}), content_type="application/json")
        if not p.lower().endswith((".gcode", ".gco")):
            raise ValueError("only a G-code file goes straight to the printer; open a model on the plate to slice it")
        if os.path.getsize(p) > 512 * 1024 * 1024:
            raise ValueError("that G-code file is over 512 MB")

        def read():
            with open(p, "rb") as fh:
                return fh.read()
        data = await asyncio.to_thread(read)
        from .printing import gcode_tools

        async def go():
            out = await A.printing.upload(os.path.basename(p), data, start=False)
            return dict(out, **gcode_tools(data))
        return await _pr(go())

    @r.post("/api/print/slice")
    async def print_slice(q):
        data = await q.read()
        params = {k: q.query.get(k) for k in ("machine", "process", "filaments", "supports", "infill", "orient", "set", "colours")}
        job = A.printing.slice_start(q.query.get("name") or "model.stl", data, params)
        return J(public_job(job))

    @r.get("/api/print/job/{jid}")
    async def print_job(q):
        job = A.printing.jobs.get(q.match_info["jid"])
        if not job:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such slice"}), content_type="application/json")
        return J(public_job(job))

    @r.get("/api/print/job/{jid}/thumb.png")
    async def print_thumb(q):
        png = await A.printing.thumb(q.match_info["jid"])
        if not png:
            raise web.HTTPNotFound()
        return web.Response(body=png, content_type="image/png")

    @r.get("/api/print/picture")
    async def print_picture(q):
        png = await A.printing.picture(q.query.get("name"))
        if not png:
            raise web.HTTPNotFound()
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "private, max-age=600"})

    @r.post("/api/print/job/{jid}/send")
    async def print_send(q):
        b = await read_body(q, optional=True, name=str)
        return await _pr(A.printing.send(q.match_info["jid"], b.get("name")))

    @r.post("/api/print/start")
    async def print_start(q):
        b = await read_body(q, name=str)
        if b.get("confirm") is not True:
            raise ValueError("starting a print needs confirm: true (the Start button's own question)")
        return await _pr(A.printing.start(b["name"], b.get("mappings"), bool(b.get("level"))))

    @r.post("/api/print/job_control")
    async def print_job_control(q):
        b = await read_body(q, action=str)
        return await _pr(A.printing.job(b["action"]))

    @r.post("/api/print/light")
    async def print_light(q):
        b = await read_body(q)
        return await _pr(A.printing.light(bool(b.get("on"))))

    @r.get("/api/print/camera.jpg")
    async def print_camera(_):
        try:
            jpg = await A.printing.camera_frame()
        except PrintError as e:
            return J({"error": str(e)}, status=502)
        if not jpg:
            raise web.HTTPNotFound()
        return web.Response(body=jpg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.get("/api/print/camera.mjpg")
    async def print_camera_live(q):
        """The printer's camera, live: its MJPEG stream relayed as it comes, for up to 15 minutes at a time."""
        try:
            live = await A.printing.camera_stream()
        except PrintError as e:
            return J({"error": str(e)}, status=502)
        if not live:
            raise web.HTTPNotFound()
        ctype, chunks = live
        resp = web.StreamResponse(headers={"Content-Type": ctype, "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        await resp.prepare(q)
        until = time.time() + 900
        try:
            async for chunk in chunks:
                await resp.write(chunk)
                if time.time() > until:
                    break
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            await chunks.aclose()
        return resp

    @r.get("/api/print/camera.ws")
    async def print_camera_ws(q):
        """The printer's camera, live, as JPEG frames over a WebSocket: each binary message is one picture. Home
        Assistant's app page passes WebSockets through, but not an MJPEG stream (it drops the boundary). (0.71.3)"""
        if (q.headers.get("Upgrade") or "").lower() != "websocket":
            return J({"error": "open this as a WebSocket"}, status=400)
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=0)
        await ws.prepare(q)
        frames = A.printing.camera_watch()
        reader = asyncio.ensure_future(ws.receive())   # ends when the page closes the socket
        until = time.time() + 1800
        try:
            while not ws.closed and time.time() < until:
                nxt = asyncio.ensure_future(frames.get())
                done, _ = await asyncio.wait({nxt, reader}, timeout=20, return_when=asyncio.FIRST_COMPLETED)
                if reader in done:
                    nxt.cancel()
                    break
                if nxt not in done:
                    nxt.cancel()
                    await ws.send_str("waiting")   # the printer sent nothing for a while
                    continue
                await ws.send_bytes(nxt.result())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            A.printing.camera_unwatch(frames)
            if not ws.closed:
                await ws.close()
        return ws

    @r.post("/api/body/backfill")
    async def body_backfill(_):
        n = await A.body.backfill()
        return J({"filed": n, "debug": getattr(A.body, "debug", None)})

    def _room(q, b=None):
        c = A.comfort_for((b or {}).get("room") or q.query.get("room"))
        if not c:
            raise web.HTTPNotFound(text=json.dumps({"error": "no such comfort room", "rooms": [x.name for x in A.comforts]}),
                                   content_type="application/json")
        return c

    @r.get("/api/comfort")
    async def comfort_status(q):
        out = _room(q).status()
        out["rooms"] = [c.name for c in A.comforts]
        return J(out)

    @r.post("/api/comfort/vote")
    async def comfort_vote(q):
        b = await read_body(q, room=str, feeling=str, source=str)
        return J(await _room(q, b).vote(b["feeling"], b.get("source", "api")))

    @r.post("/api/comfort/cycle")
    async def comfort_cycle(q):
        b = await read_body(q, optional=True, room=str)
        return J(await _room(q, b).cycle(reason="asked"))

    @r.get("/api/comfort/check")
    async def comfort_check(q):
        """Which of a room's configured entities Home Assistant doesn't have (#29)."""
        c = _room(q)
        states = {s["entity_id"] for s in (await A.engine._get("states") or [])}
        want = {**{f"room.{k}": v for k, v in c.room.items()}, **{f"signal.{k}": v for k, v in c.signals.items()},
                **{f"helper.{k}": v for k, v in c.vars.items()}}
        return J({"room": c.name, "person": c.person, "missing": {k: v for k, v in want.items() if v not in states},
                  "found": sum(1 for v in want.values() if v in states), "of": len(want)})

    # ---- controls for Home Assistant (the bridge makes switches, numbers, times, buttons and sensors of these) -------
    @r.get("/api/control")
    async def control_get(_):
        return J(A.control.describe())

    @r.post("/api/control/set")
    async def control_set(q):
        b = await read_body(q, key=str)
        return J(A.control.set(b["key"], b["value"]))

    @r.post("/api/control/reset")
    async def control_reset(q):
        b = await read_body(q, optional=True, key=str)
        return J(A.control.reset(b.get("key")))

    @r.post("/api/control/run/{action}")
    async def control_run(q):
        res = A.control.run(q.match_info["action"])
        return J(dict(res, control=A.control.describe()))

    @r.post("/mcp")
    async def mcp_post(q):
        try:
            msg = await q.json()
        except ValueError:
            return J({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, 400)
        if not isinstance(msg, (dict, list)) or msg == []:
            return J({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}, 400)
        scope = q.get("scope", "admin")
        via_link = (q.headers.get("X-Home-Mind-Via") or "").lower() == "webhook" or (q.remote or "") == HA_CORE_IP
        if scope == "admin" and q.get("token") is None and via_link and not A.opts.get("plain_link_admin"):
            # the main token coming through the bridge's plain Claude link, which is reachable from the internet
            # (newer bridges say so in a header; older ones are known by Home Assistant's own address). It may read
            # and write notes but not control the house, purge or install automations; a person's own link
            # (person_link, scope admin) or option plain_link_admin gives that
            scope = "write"
        out = await A.mcp.handle(msg, scope=scope)
        if out is None:
            return web.Response(status=202)
        return J(out)

    @r.get("/mcp")
    async def mcp_get(_):
        return web.Response(status=405, headers={"Allow": "POST"})

    @r.delete("/mcp")
    async def mcp_delete(_):
        return web.Response(status=204)

    from . import recipes as _recipes, meds as _meds, maintenance as _maint
    _recipes.register_routes(r, A, J, read_body, whole)
    _meds.register_routes(r, A, J, read_body, whole)
    _maint.register_routes(r, A, J, read_body, whole)

    app = web.Application(middlewares=[auth, errors], client_max_size=32 * 1024 * 1024)
    app.add_routes(r)
    app.on_startup.append(A.on_start)
    app.on_cleanup.append(A.on_stop)
    return app


def main():
    state = App()
    # aiohttp waits 60 s by default for requests in flight (a slow model answer); Home Assistant would SIGKILL the
    # add-on long before on_stop ran. Requests get REQUESTS_GRACE s, background tasks TASKS_GRACE s.
    web.run_app(build(state), host="0.0.0.0", port=PORT, access_log=None, shutdown_timeout=REQUESTS_GRACE)


if __name__ == "__main__":
    main()
