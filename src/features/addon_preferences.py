import bpy  # type: ignore
import logging
import os

# The add-on's top-level package name (e.g. "bl_ext.<repo>.LSPotato"). As a
# sub-module we must import the *parent* package's __package__ so the value is
# the add-on root, not this sub-package — see the Blender extension docs:
# https://docs.blender.org/manual/en/dev/advanced/extensions/addons.html
from .. import __package__ as base_package

STARTER_PACKS = [
    ("aether_gazer",         "Aether Gazer",          "aether_gazer"),
    ("genshin_impact",       "Genshin Impact",        "genshin_impact"),
    ("girls_frontline_2",    "Girls Frontline 2",     "girls_frontline_2"),
    ("honkai_impact_3",      "Honkai Impact 3",       "honkai_impact_3"),
    ("honkai_star_rail",     "Honkai Star Rail",      "honkai_star_rail"),
    ("punishing_gray_raven", "Punishing: Gray Raven", "punishing_gray_raven"),
    ("strinova",             "Strinova / Calabiyou",  "strinova"),
    ("world_builder",        "World Builder",         "world_builder"),
    ("wuthering_waves",      "Wuthering Waves",       "wuthering_waves"),
    ("zenless_zone_zero",    "Zenless Zone Zero",     "zenless_zone_zero"),
]

# Resolved once at import time; stays valid for the lifetime of the addon session.
_STARTERS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "nodes", "shader", "lscherry", "starters",
)


def _is_starter_supported(folder_name: str) -> bool:
    return os.path.isdir(os.path.join(_STARTERS_DIR, folder_name))


def get_addon_prefs(context=None):
    ctx = context or bpy.context
    addon = ctx.preferences.addons.get(base_package)
    return addon.preferences if addon else None


# Last value the user set for "Skip Node Initialization" in THIS session (None =
# never toggled). Safety net for the rare moment the preferences lookup below
# cannot be resolved (e.g. a handler firing while the add-on entry is being
# reloaded): the toggle must never silently fall back to "initialize".
_session_skip = {"value": None}


def is_node_init_disabled(context=None):
    """True when "Skip Node Initialization" is on.

    Read live (never cached from a previous call) by every node-init entry point.
    The preferences value is authoritative; only when it cannot be read at all
    do we fall back to what the user last set in this session, and then to False
    (a broken lookup on a never-toggled install must not disable the add-on).
    """
    try:
        prefs = get_addon_prefs(context)
        if prefs is not None:
            return bool(prefs.skip_node_init)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("LSPotato.AddonPrefs").warning(
            "Could not read skip_node_init from preferences: %s", exc
        )
    return bool(_session_skip["value"])


# ── Starter-pack gating ──────────────────────────────────────────────────────
# Starter node bl_labels are namespaced as "lscherry.starters.<pack>.<NodeName>".
# Only packs the user explicitly enabled in preferences should be registered or
# surfaced in the Add Shader menu — the scan in NodeLib returns *all* of them.
_STARTER_LABEL_PREFIX = "lscherry.starters."


def _starter_pack_id(bl_label):
    """Return the starter-pack id encoded in a node's bl_label, or None.

    e.g. 'lscherry.starters.strinova.Face' -> 'strinova'.
    Non-starter labels return None (they are never gated).
    """
    if not bl_label:
        return None
    low = bl_label.lower()
    if not low.startswith(_STARTER_LABEL_PREFIX):
        return None
    return low[len(_STARTER_LABEL_PREFIX):].split(".", 1)[0].strip() or None


def filter_enabled_node_classes(node_classes, context=None):
    """Drop starter-pack node classes whose pack is not enabled in preferences.

    Non-starter classes are always kept. If preferences are unavailable, every
    starter pack is treated as disabled (matches each property's default=False).
    """
    prefs = get_addon_prefs(context)
    kept = []
    for cls in node_classes:
        pack = _starter_pack_id(getattr(cls, "bl_label", ""))
        if pack is None:
            kept.append(cls)
        elif prefs is not None and getattr(prefs, pack, False):
            kept.append(cls)
    return kept


# ── Starter-pack GEOMETRY gating ─────────────────────────────────────────────
# Geometry starter nodes do NOT use the dotted "lscherry.starters.<pack>." label
# namespace that shader starters do — they are appended as binary node groups
# whose names carry a short display prefix (e.g. "WB.View Culling By Active
# Camera"). This mapping ties each such prefix to the starter-pack id whose
# preference toggle gates it, so the geometry loader can honour the same on/off
# choice as the pack's shader nodes. Add a row when a new starter pack ships
# geometry node groups.
GEO_STARTER_PREFIXES = {
    "WB.": "world_builder",   # World Builder
}


def geo_starter_pack_id(group_name):
    """Return the starter-pack id a geometry group's name belongs to, or None.

    e.g. 'WB.View Culling By Active Camera' -> 'world_builder'; a core group
    like 'LS Outline' -> None (core groups are never gated).
    """
    if not group_name:
        return None
    for prefix, pack in GEO_STARTER_PREFIXES.items():
        if group_name.startswith(prefix):
            return pack
    return None


def is_geo_group_enabled(group_name, context=None):
    """Whether a geometry group may be initialized/synchronized into a file.

    Core (non-starter) groups are always enabled. A starter-pack geometry group
    is enabled only while its pack toggle is on — packs default to off, so their
    groups are neither appended (initialized) nor overwritten (synchronized)
    until the user enables the pack. If preferences cannot be read, starter
    groups are treated as disabled (matches the shader gate's behaviour).
    """
    pack = geo_starter_pack_id(group_name)
    if pack is None:
        return True
    prefs = get_addon_prefs(context)
    return bool(prefs is not None and getattr(prefs, pack, False))


def _on_starter_toggle(self, context):
    """Re-register the node library so the Add Shader menu reflects the new
    starter-pack selection without requiring a Blender restart, and re-run the
    geometry sync so a pack that also ships geometry node groups brings them
    into (or stops syncing them out of) the open file immediately."""
    log = logging.getLogger("LSPotato.AddonPrefs")
    try:
        from .. import refresh_node_library
        refresh_node_library()
    except Exception as e:  # defensive — never let a UI toggle raise
        log.error("Failed to refresh node library after starter toggle: %s", e)

    # A starter pack may also contribute geometry node groups (gated by this
    # same toggle via GEO_STARTER_PREFIXES). Schedule a one-shot geometry init
    # so enabling the pack appends its geometry groups now. Disabling leaves any
    # already-appended groups in place — the gate only stops further sync, it
    # never deletes the user's existing data.
    try:
        from ..nodes.geometry.loader import trigger_geometry_sync
        trigger_geometry_sync()
    except Exception as e:  # defensive — never let a UI toggle raise
        log.error("Failed to schedule geometry sync after starter toggle: %s", e)


def _show_reload_popup():
    """One-shot timer callback: notify the user that Blender needs a reload."""
    try:
        from ..utils.draw_ui import show_custom_popup
        show_custom_popup(
            "Please reload Blender for the Skip Node Initialization change to take effect.",
            title="Reload Blender Required",
            icon="INFO",
        )
    except Exception as e:  # defensive — never let a UI notification raise
        logging.getLogger("LSPotato.AddonPrefs").error(
            "Failed to show Skip Node Initialization reload popup: %s", e
        )
    return None  # returning None unregisters the timer (runs once)


def _notify_reload_required():
    """Defer the popup to a safe context (property update callbacks must not
    open UI directly)."""
    try:
        if not bpy.app.timers.is_registered(_show_reload_popup):
            bpy.app.timers.register(_show_reload_popup, first_interval=0.1)
    except Exception as e:  # defensive — never let a UI toggle raise
        logging.getLogger("LSPotato.AddonPrefs").error(
            "Failed to schedule Skip Node Initialization reload popup: %s", e
        )


def _update_skip_node_init(self, context):
    """Apply "Skip Node Initialization" immediately, like Dev Mode but live.

    ON  -> detach the load-time node handlers and cancel their pending startup
           timers, and unregister the LSCherry node library (node classes + Add
           Shader menu) so its category is not initialized in the shader editor.
           Nothing initializes, reconciles or checks geometry any more (not
           even a "skipped" log line on every file open).
    OFF -> re-attach them and register the node library again; the open file is
           initialized again right away.

    Either way, pop up a notification asking the user to reload Blender.
    """
    log = logging.getLogger("LSPotato.AddonPrefs")
    _session_skip["value"] = bool(self.skip_node_init)
    try:
        from .. import sync_node_init_handlers
        sync_node_init_handlers()
    except Exception as e:  # defensive — never let a UI toggle raise
        log.error("Failed to update node-init handlers after toggle: %s", e)
    try:
        from .. import refresh_node_library
        refresh_node_library()
    except Exception as e:  # defensive — never let a UI toggle raise
        log.error("Failed to refresh node library after toggle: %s", e)
    _notify_reload_required()


def _update_debug_mode(self, context):
    from ..utils.logger import LSPotatoLogger
    level = logging.DEBUG if self.debug_mode else logging.INFO
    LSPotatoLogger.set_console_level(level)


class LSPotatoAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = base_package

    dev_mode: bpy.props.BoolProperty(
        name="Dev Mode",
        description=(
            "Show the Node Group CodeGen in the sidebar panel and stop the addon "
            "from touching the open file on load — no shader-node init/reconcile and "
            "no geometry-node verify. Requires a Blender restart to take effect"
        ),
        default=False,
    )  # type: ignore

    skip_node_init: bpy.props.BoolProperty(
        name="Skip Node Initialization",
        description=(
            "Do not initialize any nodes: do not register the LSCherry node library "
            "(its Add Shader category is hidden), and no restore/refresh of generated "
            "shader nodes or append/sync of the packed geometry node library when a "
            "file is opened. Takes effect immediately; nodes already in the file are "
            "left untouched"
        ),
        default=False,
        update=_update_skip_node_init,
    )  # type: ignore

    debug_mode: bpy.props.BoolProperty(
        name="Debug Mode",
        description="Print DEBUG-level messages to the Blender console (default is INFO only)",
        default=False,
        update=_update_debug_mode,
    )  # type: ignore

    starter_packs_expanded: bpy.props.BoolProperty(
        name="Starter Packs",
        description="Expand or collapse the Starter Packs section",
        default=False,
    )  # type: ignore

    # ── Starter pack selections ──────────────────────────────────────────────
    # Each toggle re-registers the node library so the Add Shader menu updates
    # live, without a Blender restart.
    aether_gazer: bpy.props.BoolProperty(name="Aether Gazer", default=False, update=_on_starter_toggle)  # type: ignore
    genshin_impact: bpy.props.BoolProperty(name="Genshin Impact", default=False, update=_on_starter_toggle)  # type: ignore
    girls_frontline_2: bpy.props.BoolProperty(name="Girls Frontline 2", default=False, update=_on_starter_toggle)  # type: ignore
    honkai_impact_3: bpy.props.BoolProperty(name="Honkai Impact 3", default=False, update=_on_starter_toggle)  # type: ignore
    honkai_star_rail: bpy.props.BoolProperty(name="Honkai Star Rail", default=False, update=_on_starter_toggle)  # type: ignore
    punishing_gray_raven: bpy.props.BoolProperty(name="Punishing: Gray Raven", default=False, update=_on_starter_toggle)  # type: ignore
    strinova: bpy.props.BoolProperty(name="Strinova / Calabiyou", default=False, update=_on_starter_toggle)  # type: ignore
    world_builder: bpy.props.BoolProperty(name="World Builder", default=False, update=_on_starter_toggle)  # type: ignore
    wuthering_waves: bpy.props.BoolProperty(name="Wuthering Waves", default=False, update=_on_starter_toggle)  # type: ignore
    zenless_zone_zero: bpy.props.BoolProperty(name="Zenless Zone Zero", default=False, update=_on_starter_toggle)  # type: ignore

    def draw(self, context):
        layout = self.layout

        # ── Top row: Dev Mode / Debug Mode / Skip Node Initialization ────────
        row = layout.row()
        row.prop(self, "dev_mode")
        row.prop(self, "debug_mode")
        row.prop(self, "skip_node_init")

        layout.separator()

        # ── Starter Packs (collapsible) ──────────────────────────────────────
        header = layout.row()
        header.prop(
            self, "starter_packs_expanded",
            icon="TRIA_DOWN" if self.starter_packs_expanded else "TRIA_RIGHT",
            icon_only=True,
            emboss=False,
        )
        header.label(text="Starter Packs")

        if self.starter_packs_expanded:
            box = layout.box()
            for prop_name, label, folder_name in STARTER_PACKS:
                supported = _is_starter_supported(folder_name)
                row = box.row()
                if supported:
                    row.prop(self, prop_name, text=label)
                else:
                    row.enabled = False
                    split = row.split(factor=0.45)
                    split.prop(self, prop_name, text=label)
                    split.label(text="Not yet supported — coming in future updates", icon="INFO")
