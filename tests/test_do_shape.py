"""A device plan always has its action (0.88.0). The schema a small model is held to left "action" optional, so it wrote
{"entity_id": "light.den_lamp", "value": "off"} and nothing could be carried out. And an Ollama model is asked in plain
words first: held to a schema, a small one printed blanks."""
import asyncio
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import home as H, models as MD, thinktools as T  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


one, many = H.DO_SCHEMA["anyOf"]
check("one action: every part is required", one["required"] == ["entity_id", "action", "value"], one)
check("several: each has every part", many["properties"]["actions"]["items"]["required"] == ["entity_id", "action", "value"], many)
for plan, want in (
        ({"entity_id": "light.den", "value": "off"}, ("off", None)), ({"entity_id": "lock.front", "value": "Lock"}, ("lock", None)),
        ({"entity_id": "light.den", "value": 30}, ("brightness", 30)), ({"entity_id": "fan.den", "value": 25}, ("speed", 25)),
        ({"entity_id": "light.den", "value": "green"}, ("color", "green")), ({"entity_id": "light.den", "action": "on", "value": None}, ("on", None)),
        ({"entity_id": "light.den", "action": "brightness", "value": 40}, ("brightness", 40)),
        ({"entity_id": "switch.kettle", "value": 30}, (None, 30)), ({"entity_id": "switch.kettle"}, (None, None))):
    got = H._shape(plan)
    check(f"{plan}", (got["action"], got["value"]) == want, got)
check("nothing on the list", H._shape({"entity_id": None, "action": None, "value": None})["entity_id"] is None)
check("a clock time with the day in front", T.date_tool("2026-12-23 20:40 + 172 minutes").startswith("23:32"), T.date_tool("2026-12-23 20:40 + 172 minutes"))
check("a date plus days is still a date", T.date_tool("2026-12-23 + 45 days").startswith("2027-02-06"), T.date_tool("2026-12-23 + 45 days"))


class Ollama:
    """Answers from a list; notes which calls were held to a schema."""
    type = "ollama"

    def __init__(self, *replies):
        self.replies, self.held, self.systems = list(replies), [], []

    async def chat(self, system, messages, schema=None, **kw):
        self.held.append(schema is not None)
        self.systems.append(system)
        return {"text": self.replies.pop(0)}


def ask(model, schema, system="Reply with JSON only."):
    return asyncio.run(MD.chat_json(model, system, [{"role": "user", "content": "q"}], schema=schema, max_tokens=50))["text"]


GOOD = '{"entity_id": "light.den", "action": "off", "value": null}'
m = Ollama(GOOD)
check("a good plain reply: one call, not held to the schema", ask(m, H.DO_SCHEMA) == GOOD and m.held == [False], m.held)
m = Ollama("```json\n" + GOOD + "\n```")
check("... in a code fence too", "light.den" in ask(m, H.DO_SCHEMA) and m.held == [False], m.held)
m = Ollama('{"entity_id": "light.den", "value": "off"}', GOOD)
check("a part left out: asked again, held to the schema", ask(m, H.DO_SCHEMA) == GOOD and m.held == [False, True], m.held)
m = Ollama("Sure, turning it off.", GOOD)
check("no JSON: asked again, held to the schema", ask(m, H.DO_SCHEMA) == GOOD and m.held == [False, True], m.held)
m = Ollama('{"entity_id": "light.den", "value": "off"}', "   \n  ")
check("... and blanks from that keep the first reply", "light.den" in ask(m, H.DO_SCHEMA), m.held)
m = Ollama(GOOD)
ask(m, H.DO_SCHEMA, "Plan it.")
check("a prompt that never says JSON is told", "JSON only" in m.systems[0], m.systems)
m = Ollama(GOOD)
m.type = "openai"
check("other servers get the schema at once", ask(m, H.DO_SCHEMA) == GOOD and m.held == [True], m.held)
BOTH = ('{"actions": [{"entity_id": "light.den", "action": "off", "value": null}, '
        '{"entity_id": "lock.front", "action": "lock", "value": null}]}')
for what, first in (("cut off", BOTH[:-30]), ("with a slip in the second part", BOTH.replace('"lock",', "lock,"))):
    m = Ollama(first, BOTH)
    check(f"two devices, the reply {what}: asked again, never only the first of them",
          ask(m, H.DO_SCHEMA) == BOTH and m.held == [False, True], m.held)
    check(f"... json_in finds nothing in a reply {what}", MD.json_in(first) is None, MD.json_in(first))
check("json_in: past a bracketed remark", MD.json_in("For [both]: " + BOTH) == MD.json_in(BOTH) is not None)
check("json_in: a lead-in and a remark around it", MD.json_in('Here: {"a": [1]} ok?') == {"a": [1]} and MD.json_in("none") is None and MD.json_in('{"a": ') is None)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
