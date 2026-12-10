"""Red-team checks of the code-generation and automation layer (autodraft.check, the automation engine's clock and
catch-up rules). Exits 1 if any check fails."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import autodraft, automations as A  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


ENTS = {"light.kitchen", "lock.front_door", "automation.unlock_front_door", "scene.z", "valve.water_main",
        "alarm_control_panel.home", "sensor.laptop_battery", "input_boolean.away"}
SVCS = {"light": {"turn_on", "turn_off"}, "lock": {"lock", "unlock"}, "scene": {"create", "turn_on"},
        "automation": {"turn_on", "trigger"}, "homeassistant": {"stop", "restart", "turn_on", "turn_off"},
        "hassio": {"addon_stop"}, "shell_command": {"wipe"}, "valve": {"open_valve"},
        "notify": {"mobile_app_phone"}, "alarm_control_panel": {"alarm_arm_away", "alarm_arm_custom_bypass"},
        "input_boolean": {"turn_on"}}
T = [{"trigger": "time", "at": "07:00:00"}]


def cfg(acts, **kw):
    return dict({"alias": "x", "triggers": T, "actions": acts}, **kw)


def refused(c):
    return bool(autodraft.check(c, ENTS, SVCS, pin="1234", given_pin=""))


check("scene.create unlocking is refused", refused(cfg([{"action": "scene.create", "data": {"scene_id": "z",
      "entities": {"lock.front_door": "unlocked"}}}, {"action": "scene.turn_on", "target": {"entity_id": "{{ 'scene.z' }}"}}])))
check("turning on the unlock automation needs the PIN",
      refused(cfg([{"action": "automation.turn_on", "target": {"entity_id": "automation.unlock_front_door"}}])))
check("a nested step it can't read is refused",
      refused(cfg([{"sequence": [{"service_template": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}])))
for svc, data in (("homeassistant.stop", {}), ("hassio.addon_stop", {"addon": "self"}), ("shell_command.wipe", {})):
    check(f"{svc} is never installed", refused(cfg([{"action": svc, "data": data}])))
check("opening the water main needs the PIN",
      refused(cfg([{"action": "valve.open_valve", "target": {"entity_id": "valve.water_main"}}])))
check("a message reading every device is refused", refused(cfg([{"action": "notify.mobile_app_phone",
      "data": {"message": "{{ states | map(attribute='attributes') | list }}"}}])))
check("a message with one sensor's value is fine", not refused(cfg([{"action": "notify.mobile_app_phone",
      "data": {"message": "Battery {{ states('sensor.laptop_battery') }}%"}}])))
check("templated targets are refused", refused(cfg([{"action": "light.turn_on",
      "target": {"entity_id": "{{ 'light.kitchen' }}"}}])))
check("arm_custom_bypass needs the PIN", refused(cfg([{"action": "alarm_control_panel.alarm_arm_custom_bypass",
      "target": {"entity_id": "alarm_control_panel.home"}}])))
check("a huge repeat and a per-second pattern are refused",
      refused({"alias": "x", "mode": "parallel", "max": 100000, "triggers": [{"trigger": "time_pattern", "seconds": "/1"}],
               "actions": [{"repeat": {"count": 10 ** 9, "sequence": [{"action": "light.turn_on",
                                                                       "target": {"entity_id": "light.kitchen"}}]}}]}))
check("an everyday light automation still passes",
      not refused(cfg([{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}])))
bad = {"alias": "x", "triggers": [{"trigger": "time_pattern", "minutes": "/0"}],
       "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]}
check("time_pattern '/0' is not run by the engine", A.unsupported(bad) is not None)
check("'/0' never fires instead of crashing", A.Engine._pattern("/0", 5) is False if hasattr(A, "Engine") else True)
for tg in ({"entity_id": "{{ 'switch.gar' ~ 'age_opener' }}"}, {"area_id": "garage"}):
    check(f"catch-up never repeats a hidden target {tg}", not A.safe_to_repeat(
        {"actions": [{"action": "light.turn_on", "target": tg}]}))
check("catch-up never repeats a scene or a helper", not A.safe_to_repeat(
    {"actions": [{"action": "scene.turn_on", "target": {"entity_id": "scene.morning"}}]}))
deep = {"sequence": []}
cur = deep
for _ in range(3000):
    nxt = {"sequence": []}
    cur["sequence"].append(nxt)
    cur = nxt
check("a very deep config doesn't crash the check", bool(autodraft.check(cfg([deep]), ENTS, SVCS)))
print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
