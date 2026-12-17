"""
Runtime geometry-node loader.

Appends the shipped geometry node groups (geometry/library.blend) into the
currently-open .blend and keeps them in step with the add-on version, using
geometry/hashes.json as the manifest (group name -> shipped hash).

Version tracking
----------------
Every group this loader installs is STAMPED with the manifest hash it was
installed from (custom property ``lspotato_geo_hash``). On each file open:

    absent                          -> append (+ stamp)
    stamp == shipped hash           -> up to date, skip (no hashing at all)
    stamp != shipped hash           -> a newer add-on shipped a new version:
                                       replace in place (+ stamp)
    no stamp (file from an older    -> compare the content hash once; equal
    add-on)                            -> stamp & skip, different -> replace
                                       (+ stamp, so it never happens again)

The stamp, not a content hash recomputed at runtime, decides "is this current?".
A recomputed hash depends on the Blender build that evaluates it (node
definitions gain/lose properties between releases), so on a different Blender
than the one that built hashes.json a perfectly current group could look stale
and be rewritten on every open.

Replacing a group (no ``.001`` copies, ever)
--------------------------------------------
The stale original is first renamed aside, so the incoming copy claims the
canonical name directly instead of landing as ``name.001``. Then
``old.user_remap(new)`` moves every user (modifiers, parent groups) over and the
original is removed. If anything fails before the new copy is in place, the
original gets its name back and the file is left exactly as it was.

Legacy ``.00x`` duplicates (e.g. ``LS Outline And Rim.001`` next to
``LS Outline And Rim``) left by older add-on versions are folded onto their
canonical group on every init, so objects pick up the current version.

The whole bring-in runs as ONE ``bpy.data.libraries.load`` call so shared nested
dependencies are resolved once. Dependency copies that Blender still pulls in
for groups we kept are folded back onto the existing group. Applying modifiers
onto objects is NOT done here — autosync owns that.

Guards:
  * Skip Node Initialization (preferences) on -> nothing is touched.
  * library.blend or hashes.json missing -> skip silently (no raise).
  * The bring-in retries once before the groups are reported failed.
"""

from __future__ import annotations
import os
import re
import json

import bpy  # type: ignore
from bpy.app.handlers import persistent  # type: ignore

from ...utils.logger import get_logger
from ...exception.model.geometry_exceptions import GeometryAppendException
from .hashing import hash_node_tree

logger = get_logger("GeometryLoader")

_GEO_DIR      = os.path.dirname(os.path.abspath(__file__))
_LIBRARY_PATH = os.path.join(_GEO_DIR, "library.blend")
_HASHES_PATH  = os.path.join(_GEO_DIR, "hashes.json")

# A failed attempt rolls the file back (see _bring_in), so one retry is safe:
# it can never leave a half-applied state behind.
_MAX_RETRIES = 2

# Custom property written on every group this loader installs: the manifest hash
# it was installed from. Survives save/reload (ID property on the node group).
_STAMP_KEY = "lspotato_geo_hash"
# Suffix used to park a stale original while its replacement is appended.
_ASIDE_SUFFIX = ".~old"
# Blender appends a ".001"-style suffix when a datablock name collides.
_DUP_SUFFIX_RE = re.compile(r"\.\d{3,}$")


def _base_name(name: str) -> str:
    """'lscherry.geo.Outline.001' → 'lscherry.geo.Outline' (strip dup suffix only)."""
    return _DUP_SUFFIX_RE.sub("", name)


def _canonical_manifest(hashes: dict) -> dict:
    """
    Drop legacy ``.00x``-duplicate keys from a hash manifest.

    Older dev .blends accumulated stale ``.00x`` copies of a group (an outdated
    version left behind by a previous botched sync). The geometry exporter wrote
    every group it found, so those copies were baked into hashes.json as if they
    were canonical. A key like ``'LS Outline And Rim.001'`` whose base name
    (``'LS Outline And Rim'``) is ALSO in the manifest is one of those stale
    copies: it must never be appended or preserved — the base group is the real
    one. A ``.00x`` key whose base is absent is kept (it is the only copy, hence
    canonical).
    """
    return {
        name: digest
        for name, digest in hashes.items()
        if _base_name(name) == name or _base_name(name) not in hashes
    }


def _node_init_disabled() -> bool:
    """Whether the "Skip Node Initialization" preference is on.

    Imported lazily (same reason as _gate_starter_packs): preferences may not be
    registered yet when the first handler fires. On any failure we fall back to
    False so core initialization is never blocked by a transient import error.
    """
    try:
        from ...features.addon_preferences import is_node_init_disabled
        return is_node_init_disabled()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Geometry: skip-init check unavailable ({exc}); initializing.")
        return False


def _gate_starter_packs(hashes: dict) -> dict:
    """
    Drop geometry groups that belong to a starter pack the user has not enabled.

    Starter-pack geometry groups (e.g. ``WB.*`` for World Builder) are gated by
    the same preference toggle as the pack's shader nodes. While a pack is off
    (the default), its geometry groups must be neither appended (initialized)
    nor overwritten (synchronized). Removing them from the manifest here makes
    every downstream pass — classify, bring-in and legacy migration — skip them
    without any per-group special-casing, and lets future packs join by adding a
    single ``GEO_STARTER_PREFIXES`` entry.

    Falls back to processing everything if the preferences helper is unavailable
    (e.g. called before the addon has finished registering) so that core groups
    are never blocked by a transient import failure.
    """
    try:
        from ...features.addon_preferences import is_geo_group_enabled
    except Exception as exc:  # noqa: BLE001 — gating must never block core init
        logger.warning(
            f"Geometry: starter-pack gating unavailable ({exc}); processing all groups."
        )
        return hashes

    gated, skipped = {}, []
    for name, digest in hashes.items():
        if is_geo_group_enabled(name):
            gated[name] = digest
        else:
            skipped.append(name)
    if skipped:
        logger.info(
            f"Geometry: skipping {len(skipped)} disabled starter-pack group(s): "
            f"{sorted(skipped)}"
        )
    return gated


def _local_group(name: str):
    """The LOCAL node group called *name* (ignores groups linked from other files)."""
    block = bpy.data.node_groups.get(name)
    return block if block is not None and block.library is None else None


def _same(a, b) -> bool:
    """Datablock identity. Compares the underlying pointer, never wrapper objects."""
    return a is not None and b is not None and a.as_pointer() == b.as_pointer()


def _stamp(block, shipped_hash: str) -> None:
    try:
        block[_STAMP_KEY] = shipped_hash
    except Exception as exc:  # noqa: BLE001 — a missing stamp only costs one re-check
        logger.warning(f"Geometry: could not stamp '{block.name}': {exc}")


def init_geometry_nodes() -> dict:
    """
    Ensure every shipped geometry node group exists in the current file at the
    shipped version.

    Returns a result dict::

        {
          "missing":     None | "<path>",   # set when an artifact is absent
          "appended":    int,               # absent -> added
          "overwritten": int,               # stale  -> replaced by the shipped version
          "skipped":     int,               # already current (stamp or content match)
          "stamped":     int,               # of "skipped": legacy groups newly stamped
          "failed":      int,
          "migrated":    int,               # legacy '.00x' duplicates folded onto canonical
          "disabled":    True,              # only present when Skip Node Initialization is on
        }
    """
    result = {"missing": None, "appended": 0, "overwritten": 0,
              "skipped": 0, "stamped": 0, "failed": 0, "migrated": 0}

    # ── Guard: user turned off node initialization in preferences ────────────
    # Checked here (not in each caller) so the load_post handler, the startup
    # one-shot and the starter-pack toggle's trigger_geometry_sync() are all
    # covered by the same switch. Nothing is appended, overwritten or migrated.
    if _node_init_disabled():
        logger.info("Geometry init skipped — Skip Node Initialization is on.")
        result["disabled"] = True
        return result

    # ── Guard: shipped artifacts must both exist ─────────────────────────────
    for path in (_LIBRARY_PATH, _HASHES_PATH):
        if not os.path.isfile(path):
            logger.warning(f"Geometry library artifact missing: {path}. Skipping.")
            result["missing"] = path
            return result

    # ── Load the manifest ────────────────────────────────────────────────────
    try:
        with open(_HASHES_PATH, "r", encoding="utf-8") as fh:
            hashes: dict = json.load(fh)
    except (OSError, ValueError) as exc:
        logger.warning(f"Could not read geometry hashes.json: {exc}. Skipping.")
        result["missing"] = _HASHES_PATH
        return result

    if not hashes:
        logger.info("Geometry hashes.json is empty — nothing to initialize.")
        return result

    # Ignore legacy '.00x' duplicate entries — they are stale older versions, not
    # real groups. The migration pass below cleans any copy still in the file.
    hashes = _canonical_manifest(hashes)

    # Gate starter-pack geometry groups (e.g. "WB.*" for World Builder) by the
    # pack's preference toggle: packs are off by default, so their groups are
    # neither appended (initialized) nor overwritten (synchronized) until the
    # user enables the pack. Dropping them from the manifest here makes every
    # pass below skip them. Core groups are untouched, so files with no starter
    # geometry behave exactly as before.
    hashes = _gate_starter_packs(hashes)

    # ── Classify each shipped group ──────────────────────────────────────────
    to_bring: list[str] = []        # names that are absent or stale
    old_blocks: dict = {}           # name → existing datablock to replace
    for name, shipped_hash in hashes.items():
        existing = _local_group(name)
        if existing is None:
            to_bring.append(name)                         # absent → append
            continue

        if getattr(existing, "type", None) != "GEOMETRY":
            # Something that is not a geometry group already owns this name.
            # Appending would force a '.001' copy — refuse instead.
            logger.warning(
                f"Geometry: '{name}' exists as a {existing.type} node group; "
                "cannot install the geometry group under that name. Skipped."
            )
            result["failed"] += 1
            continue

        stamp = existing.get(_STAMP_KEY)
        if stamp == shipped_hash:
            result["skipped"] += 1                        # current — nothing to do
            continue

        if stamp is None:
            # Installed by an older add-on (no stamp). One-time content check;
            # on a match we stamp so the group is never hashed again.
            try:
                if hash_node_tree(existing) == shipped_hash:
                    _stamp(existing, shipped_hash)
                    result["skipped"] += 1
                    result["stamped"] += 1
                    continue
            except Exception as exc:  # noqa: BLE001 — treat as stale
                logger.warning(f"Geometry: could not hash '{name}' ({exc}); replacing.")

        old_blocks[name] = existing                       # stale → replace
        to_bring.append(name)

    # ── Bring in absent / stale groups (single batch), with retry ────────────
    if to_bring:
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                outcome = _bring_in(to_bring, old_blocks, hashes)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001 — retried; reported below
                last_exc = exc
                logger.warning(
                    f"Geometry bring-in attempt {attempt}/{_MAX_RETRIES} failed: {exc}"
                )

        if last_exc is not None:
            result["failed"] += len(to_bring)
            logger.error(f"Geometry bring-in failed after {_MAX_RETRIES} attempts: {last_exc}")
            return result

        for name in to_bring:
            if name in outcome["failed"]:
                result["failed"] += 1
            elif name in old_blocks:
                result["overwritten"] += 1
            else:
                result["appended"] += 1

    # ── Migrate legacy '.00x' duplicates onto their canonical group ──────────
    # Runs every init (even when nothing was brought in): the bug shows up
    # precisely when the canonical group already matches and the stale '.001'
    # copy is the one still bound to objects.
    result["migrated"] = _migrate_legacy_duplicates(hashes)
    logger.info(
        "Geometry init done: appended=%(appended)d overwritten=%(overwritten)d "
        "skipped=%(skipped)d (stamped=%(stamped)d) migrated=%(migrated)d "
        "failed=%(failed)d" % result
    )
    return result


def _aside_name(name: str) -> str:
    # Datablock names max out at 63 chars; keep the park name valid & unique-ish.
    return f"{name[:63 - len(_ASIDE_SUFFIX)]}{_ASIDE_SUFFIX}"


def _restore_names(asides: dict) -> None:
    """Give parked originals their canonical name back (rollback)."""
    for name, old in asides.items():
        try:
            if bpy.data.node_groups.get(name) is None or _same(bpy.data.node_groups.get(name), old):
                old.name = name
            else:
                logger.warning(f"Geometry rollback: '{name}' is taken; '{old.name}' left parked.")
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Geometry rollback of '{name}' failed: {exc}")


def _remove_group(block) -> bool:
    """Remove a node group, dropping its fake user first. True on success."""
    ng = bpy.data.node_groups
    try:
        if block.use_fake_user:
            block.use_fake_user = False
        ng.remove(block)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Geometry: could not remove '{block.name}': {exc}")
        return False


def _bring_in(names: list[str], old_blocks: dict, hashes: dict) -> dict:
    """
    Append *names* from the shipped library in a single load, then reconcile:
      1. stale originals are parked under a temporary name FIRST, so each
         incoming copy takes the canonical name directly (no '.001'),
      2. every user of a parked original is redirected to the new copy, the
         original is removed, and the new copy is stamped with its shipped hash,
      3. any duplicate dependency Blender pulled in for a group we KEPT is
         folded back onto the existing group.

    Returns ``{"failed": set[str]}`` — names that could not be installed (their
    original, if any, is restored untouched).

    Raises (after rolling back the renames) if the library load itself fails or a
    requested name is not in library.blend, so the caller can retry cleanly.
    """
    ng = bpy.data.node_groups

    # 1. Park stale originals so the canonical name is free for the new copy.
    asides: dict = {}
    for name, old in old_blocks.items():
        old.name = _aside_name(name)
        asides[name] = old

    # Local names present BEFORE the load (parked names included). New datablocks
    # are recognised by NAME: Blender never hands a new block a name that is in
    # use, so "name not in this set" is exactly "created by this load". (Python
    # object identity / id() is not reliable for bpy datablocks.)
    before_names = {b.name for b in ng if b.library is None}

    try:
        with bpy.data.libraries.load(_LIBRARY_PATH, link=False) as (data_from, data_to):
            lib_groups = set(data_from.node_groups)
            available  = [n for n in names if n in lib_groups]
            missing    = [n for n in names if n not in lib_groups]
            # Assign a COPY of the name list: at context-manager exit Blender
            # rewrites the assigned list IN PLACE, replacing each name string
            # with the loaded datablock.
            data_to.node_groups = [] if missing else list(available)
    except Exception:
        _restore_names(asides)
        raise

    if missing:
        _restore_names(asides)
        raise GeometryAppendException(
            missing[0],
            f"{len(missing)} group(s) not present in library.blend: {missing}",
        )

    incoming = dict(zip(available, list(data_to.node_groups)))
    incoming_ptrs = {b.as_pointer() for b in incoming.values() if b is not None}
    # Snapshot dependency copies NOW, before any rename/remove changes the set.
    extras = [
        b for b in ng
        if b.library is None
        and b.name not in before_names
        and b.as_pointer() not in incoming_ptrs
    ]

    failed: set = set()

    # 2. Reconcile each requested group in isolation.
    for name, new in incoming.items():
        old = asides.get(name)
        try:
            if new is None:                                   # load failed for this one
                raise RuntimeError("datablock did not load")
            if new.name != name:
                # The canonical name is held by something we must not touch.
                raise RuntimeError(f"canonical name taken (got '{new.name}')")

            if old is not None:
                if old.use_fake_user:
                    new.use_fake_user = True                  # preserve user intent
                old.user_remap(new)                           # modifiers, parent groups…
                if not _remove_group(old):
                    logger.warning(f"Geometry: replaced '{name}', parked original kept as '{old.name}'.")
            _stamp(new, hashes[name])
        except Exception as exc:  # noqa: BLE001 — isolate per group
            logger.error(f"Geometry: could not install '{name}': {exc}")
            failed.add(name)
            if new is not None and not _same(new, old):
                new_still_unused = new.users == 0
                if new_still_unused:
                    _remove_group(new)                        # never leave a 'name.001'
            if old is not None:
                _restore_names({name: old})                   # original back, untouched

    # 3. Fold dependency copies pulled in for groups we KEPT onto the kept group.
    for dup in extras:
        try:
            base = _base_name(dup.name)
            if base == dup.name:
                continue                                      # new dependency, not a copy
            kept = _local_group(base)
            if kept is None or _same(kept, dup) or kept.type != dup.type:
                continue                                      # nothing to fold onto
            dup.user_remap(kept)
            _remove_group(dup)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Geometry: could not fold dependency copy: {exc}")

    _drop_library_reference()
    return {"failed": failed}


def _library_in_use(lib) -> bool:
    """True if any datablock in the file is still linked from *lib*."""
    for attr in dir(bpy.data):
        if attr.startswith("_"):
            continue
        try:
            coll = getattr(bpy.data, attr)
            if isinstance(coll, (str, bytes)) or not hasattr(coll, "__iter__"):
                continue
            for idb in coll:
                if getattr(idb, "library", None) == lib:
                    return True
        except Exception:  # noqa: BLE001 — non-ID attributes (functions, props)
            continue
    return False


def _drop_library_reference() -> None:
    """
    Remove the Library datablock Blender leaves behind after an append.

    It points at the add-on's absolute install path and would otherwise linger
    in the user's file. Only an entry for our own library.blend that nothing is
    linked from is removed; real linked-library setups are never touched.
    """
    try:
        ours = os.path.normcase(os.path.abspath(_LIBRARY_PATH))
        for lib in list(bpy.data.libraries):
            path = os.path.normcase(os.path.abspath(bpy.path.abspath(lib.filepath)))
            if path == ours and not _library_in_use(lib):
                bpy.data.libraries.remove(lib)
    except Exception as exc:  # noqa: BLE001 — cosmetic cleanup, never fatal
        logger.debug(f"Geometry: library reference cleanup skipped: {exc}")


def _migrate_legacy_duplicates(hashes: dict) -> int:
    """
    Repoint every user of a legacy ``.00x`` duplicate geometry group onto the
    canonical group, then remove the duplicate once nothing references it.

    Fixes files an older add-on version polluted: an object whose
    Geometry-Nodes modifier (or a parent group) still points at e.g.
    ``LS Outline And Rim.001`` is migrated to ``LS Outline And Rim`` so it picks
    up the current version. user_remap moves all users (modifiers, parent
    groups), so afterwards the duplicate is unused and safe to delete.

    Only local GEOMETRY groups whose stripped base name is a canonical shipped
    group (a key of *hashes*) are touched, and the duplicate is removed only
    when it has zero remaining users. Returns the number of duplicates removed.
    """
    ng = bpy.data.node_groups
    canonical_names = {n for n in hashes if _base_name(n) == n}
    removed = 0

    for block in list(ng):
        try:
            if block.library is not None or getattr(block, "type", None) != "GEOMETRY":
                continue
            base = _base_name(block.name)
            if base == block.name or base not in canonical_names:
                continue                              # not a recognised '.00x' dup
            canonical = _local_group(base)
            if canonical is None or _same(canonical, block):
                continue                              # no canonical to migrate onto
        except ReferenceError:                        # removed earlier in this loop
            continue

        dup_name = block.name
        try:
            block.user_remap(canonical)
            if block.use_fake_user:
                block.use_fake_user = False           # drop the fake user too
            if block.users == 0:
                ng.remove(block)
                removed += 1
                logger.info(f"Geometry: migrated '{dup_name}' → '{base}' and removed it")
            else:
                logger.warning(
                    f"Geometry: legacy duplicate '{dup_name}' still has "
                    f"{block.users} user(s) after remap; left in place."
                )
        except Exception as exc:  # noqa: BLE001 — a load handler must not raise
            logger.error(f"Geometry: could not migrate '{dup_name}': {exc}")

    return removed


# ---------------------------------------------------------------------------
# Automatic trigger
#
# Append the geometry groups whenever a .blend is opened (File > Open / New) so
# every working file has the full library available for autosync to use as
# modifiers. The hash check keeps this idempotent — re-opens skip unchanged
# groups instead of duplicating them.
# ---------------------------------------------------------------------------

@persistent
def geometry_load_post(dummy=None):
    """load_post handler — ensure the geometry library is present on file open."""
    try:
        init_geometry_nodes()
    except Exception as exc:  # noqa: BLE001 — a handler must never raise
        logger.error(f"geometry_load_post failed: {exc}")


def _deferred_init():
    """One-shot timer callback: cover the file already open at addon register."""
    try:
        init_geometry_nodes()
    except Exception as exc:  # noqa: BLE001
        logger.error(f"deferred geometry init failed: {exc}")
    return None  # returning None unregisters the timer (runs once)


def trigger_geometry_sync():
    """Schedule a one-shot geometry init outside the current operator/UI context.

    Called after a starter-pack preference toggle so a newly-enabled pack's
    geometry groups are brought into the open file without reopening it. Reuses
    the deferred-init timer, so it is a no-op when an init is already pending.
    """
    if _node_init_disabled():
        return                                  # nothing to sync while init is off
    try:
        if not bpy.app.timers.is_registered(_deferred_init):
            bpy.app.timers.register(_deferred_init, first_interval=0.1)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"could not schedule geometry sync: {exc}")


def register_geometry_handler():
    """Install the load_post handler and a one-shot init for the current file."""
    if geometry_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(geometry_load_post)
    # The startup file is loaded BEFORE this addon registers, so load_post won't
    # fire for it — defer a single init to a safe context to cover that file.
    try:
        if not bpy.app.timers.is_registered(_deferred_init):
            bpy.app.timers.register(_deferred_init, first_interval=0.5)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"could not schedule deferred geometry init: {exc}")


def unregister_geometry_handler():
    """Remove the load_post handler (and the deferred timer if still pending)."""
    if geometry_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(geometry_load_post)
    try:
        if bpy.app.timers.is_registered(_deferred_init):
            bpy.app.timers.unregister(_deferred_init)
    except Exception:
        pass
