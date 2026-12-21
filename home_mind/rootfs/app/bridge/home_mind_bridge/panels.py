"""Home Mind's pages as their own sidebar entries (Home Mind, Fitness, Food, Health, House, 3D Print, Slicer, Files, Databases, System).

Each entry is an app panel like the one Home Assistant makes for the add-on itself: it opens the add-on through
ingress, and the page reads which entry it was opened from (/hm-print and so on) and shows just that page."""
import logging
from urllib.parse import urlparse

_LOGGER = logging.getLogger(__name__)

PAGES = (
    ("hm-home", "Home Mind", "mdi:brain"),
    ("hm-fitness", "Fitness", "mdi:run"),
    ("hm-food", "Food", "mdi:food-apple"),
    ("hm-health", "Health", "mdi:heart-pulse"),
    ("hm-house", "House", "mdi:home-outline"),
    ("hm-print", "3D Print", "mdi:printer-3d"),
    ("hm-slicer", "Slicer", "mdi:layers-triple-outline"),
    ("hm-files", "Files", "mdi:folder-outline"),
    ("hm-data", "Databases", "mdi:database-search-outline"),
    ("hm-system", "System", "mdi:cog-outline"),
)


def addon_slug(conn):
    """The add-on's slug: written by the app, or read from its host name (220ab8a9-home-mind -> 220ab8a9_home_mind)."""
    if conn.get("addon"):
        return conn["addon"]
    host = urlparse(conn.get("url", "")).hostname or ""
    return host.replace("-", "_")


def _installed(hass, slug):
    """Whether Supervisor lists the add-on (True when that can't be read, so nothing is lost)."""
    try:
        from homeassistant.components.hassio import get_addons_info
        info = get_addons_info(hass)
    except Exception:  # noqa: BLE001
        return True
    return True if info is None else slug in info


def add(hass, conn):
    """Register the pages; returns the ones added. Older Home Assistant without app panels just gets none."""
    slug = addon_slug(conn)
    if not slug:
        return []
    try:
        from homeassistant.components import frontend
    except ImportError:
        return []
    done = []
    for path, title, icon in PAGES:
        target = slug + "_slicer" if path == "hm-slicer" else slug       # the Slicer item opens Home Mind Slicer itself
        if path == "hm-slicer" and not _installed(hass, target):
            continue
        try:
            frontend.async_register_built_in_panel(
                hass, "app", sidebar_title=title, sidebar_icon=icon, frontend_url_path=path,
                config={"addon": target}, require_admin=True, update=True)
            done.append(path)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("panel %s not added: %s", path, e)
    return done


def remove(hass, paths):
    try:
        from homeassistant.components import frontend
    except ImportError:
        return
    for path in paths:
        try:
            frontend.async_remove_panel(hass, path)
        except Exception:  # noqa: BLE001
            pass
