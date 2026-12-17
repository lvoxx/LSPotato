"""
Geometry loader regression tests — runs the REAL loader against REAL bpy.

Needs the ``bpy`` module (Blender as a Python module):

    uv venv -p 3.11 .venv-bpy && uv pip install -p .venv-bpy bpy
    .venv-bpy/bin/python playground/test_geometry_sync.py

Without bpy the script prints SKIP and exits 0 (the other playground tests need
no Blender). Covers: stamped version tracking, no '.001'/parked leftovers,
replace-in-place when the shipped hash changes, rollback on a failed bring-in,
legacy '.00x' duplicates from older add-on versions, and a save/reopen/upgrade
round trip.
"""
import sys, os, json, tempfile, shutil, logging, importlib, importlib.util

try:
    import bpy
except ImportError:
    print("SKIP: this test needs the `bpy` module (see the docstring).")
    sys.exit(0)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))


def load_addon(root, pkg="lspkg"):
    """Expose <root> as top-level package `pkg`, the way Blender does."""
    sys.modules.pop(pkg, None)
    spec = importlib.util.spec_from_file_location(pkg, f"{root}/__init__.py", submodule_search_locations=[root])
    m = importlib.util.module_from_spec(spec)
    sys.modules[pkg] = m
    try:
        spec.loader.exec_module(m)
    except Exception as e:  # package-level register code is irrelevant here
        print("note: package __init__ raised (ignored):", type(e).__name__, e)
    return (importlib.import_module(f"{pkg}.nodes.geometry.loader"),
            importlib.import_module(f"{pkg}.nodes.geometry.hashing"))


ld, hs = load_addon(ROOT)
ld._gate_starter_packs = lambda h: h
KEY = ld._STAMP_KEY
MAN = json.load(open(os.path.join(ROOT, "nodes/geometry/hashes.json")))
CANON = ld._canonical_manifest(MAN)
N = len(CANON)

def fresh(init=True):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ld._LIBRARY_PATH = os.path.join(ROOT, "nodes/geometry/library.blend")
    ld._HASHES_PATH = os.path.join(ROOT, "nodes/geometry/hashes.json")
    return ld.init_geometry_nodes() if init else None
ng = lambda: bpy.data.node_groups
def names(): return sorted(g.name for g in ng())
def suspicious(): return [n for n in names() if ld._base_name(n) != n or n.endswith(ld._ASIDE_SUFFIX)]
def ptrs(): return {g.name: g.as_pointer() for g in ng()}
def only(r): return {k: v for k, v in r.items() if v}
ok = []
def check(label, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + label, extra if not cond else "")
    ok.append(bool(cond))

# T1 fresh file
r = fresh()
check("T1 fresh append installs all groups", r["appended"] == N and len(names()) == N, only(r))
check("T1 every group stamped with shipped hash", all(ng()[n].get(KEY) == CANON[n] for n in CANON))
check("T1 no .001/parked names, no leftover Library datablock", not suspicious() and len(bpy.data.libraries) == 0, (suspicious(), [l.filepath for l in bpy.data.libraries]))

# T2/T3 idempotent + immune to per-Blender hash drift (old code rewrote 7 groups here)
before = ptrs(); r = ld.init_geometry_nodes()
check("T2 second init: nothing appended/overwritten, all skipped", r["appended"] == 0 and r["overwritten"] == 0 and r["skipped"] == N, only(r))
check("T3 no datablock was replaced (hash drift no longer matters)", ptrs() == before)
for _ in range(3): ld.init_geometry_nodes()
check("T2 stays converged after more runs", ptrs() == before and not suspicious())

# T4 new add-on version ships a REAL content change for a child AND a parent chain
tmp = tempfile.mkdtemp()
def make_v2(change_names, tag="V2"):
    """Build a v2 library+manifest: add a marker node to *change_names* groups."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(os.path.join(ROOT, "nodes/geometry/library.blend"), link=False) as (df, dt):
        dt.node_groups = list(df.node_groups)
    for n in change_names:
        bpy.data.node_groups[n].nodes.new("NodeFrame").name = f"{tag}_MARK"
    lib = os.path.join(tmp, f"library_{tag}.blend")
    bpy.data.libraries.write(lib, set(bpy.data.node_groups), fake_user=True)
    man = {g.name: hs.hash_node_tree(g) for g in bpy.data.node_groups}
    mp = os.path.join(tmp, f"hashes_{tag}.json"); json.dump(man, open(mp, "w"))
    return lib, mp, man

lib2, man2p, man2 = make_v2(["LS Outline", "WB.Abstract View Culling"])
fresh()
bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.active_object
m = ob.modifiers.new("m", "NODES"); m.node_group = ng()["LS Outline"]
bpy.data.node_groups["WB.View Culling On Instance"].use_fake_user = True
fu_before = {n: ng()[n].use_fake_user for n in CANON}
ld._LIBRARY_PATH, ld._HASHES_PATH = lib2, man2p
r = ld.init_geometry_nodes()
changed = {n for n in CANON if CANON[n] != man2[n]}
check("T4 new version: exactly the groups whose hash changed are replaced", r["overwritten"] == len(changed) and r["appended"] == 0, (only(r), sorted(changed)))
check("T4 new content arrived (child + nested parents)", all(f"V2_MARK" in [x.name for x in ng()[n].nodes] for n in ("LS Outline", "WB.Abstract View Culling")))
check("T4 no '.001', no parked names, no library leftover", not suspicious() and len(bpy.data.libraries) == 0, (suspicious(), [l.filepath for l in bpy.data.libraries]))
check("T4 modifier still bound to the updated group", m.node_group is not None and m.node_group.name == "LS Outline" and "V2_MARK" in [x.name for x in m.node_group.nodes])
check("T4 stamps now equal the new hashes", all(ng()[n].get(KEY) == man2[n] for n in CANON))
check("T4 fake-user preserved on replaced group", ng()["WB.View Culling On Instance"].use_fake_user is True)
p_after = ptrs(); r = ld.init_geometry_nodes()
check("T4 re-run is a no-op", r["overwritten"] == 0 and r["appended"] == 0 and ptrs() == p_after, only(r))

# T5 stale PARENT only (child current): child must not be duplicated / re-created
lib3, man3p, man3 = make_v2(["WB.View Culling On Instance"], "V3")
fresh(); child_ptr = ng()["WB.Abstract View Culling"].as_pointer()
ld._LIBRARY_PATH, ld._HASHES_PATH = lib3, man3p
# only parent (and its own parents, whose hash embeds it) change; child hash identical in v3
r = ld.init_geometry_nodes()
nested = {n.node_tree.name for g in (ng()["WB.View Culling On Instance"],) for n in g.nodes if getattr(n, "node_tree", None)}
check("T5 stale parent replaced, child untouched & not duplicated",
      ng()["WB.Abstract View Culling"].as_pointer() == child_ptr and not suspicious() and nested == {"WB.Abstract View Culling"}, (only(r), suspicious(), nested))
check("T5 parent now references the kept child datablock",
      all(n.node_tree.as_pointer() == child_ptr for n in ng()["WB.View Culling On Instance"].nodes if getattr(n, "node_tree", None)))

# T6 legacy file (no stamps): content-equal groups just get stamped, modified get replaced
fresh()
for g in ng(): del g[KEY]
ng()["LS Outline"].nodes.new("NodeFrame").name = "USER_EDIT"          # local drift on an unstamped group
r = ld.init_geometry_nodes()
check("T6 legacy: modified unstamped group replaced, equal ones stamped, nothing duplicated",
      r["overwritten"] >= 1 and r["stamped"] >= 1 and not suspicious() and "USER_EDIT" not in [x.name for x in ng()["LS Outline"].nodes], only(r))
check("T6 legacy: every group stamped afterwards", all(ng()[n].get(KEY) == CANON[n] for n in CANON))
p_after = ptrs(); ld.init_geometry_nodes(); check("T6 legacy: then stable", ptrs() == p_after)

# T7 old file polluted by .001 duplicates bound to objects (what 2.0.1 produced)
fresh()
bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.active_object
canon = ng()["LS Outline And Rim"]
dup = canon.copy(); dup.name = "LS Outline And Rim.001"; dup.nodes.new("NodeFrame")
dup2 = canon.copy(); dup2.name = "LS Outline And Rim.002"
canon.nodes.new("NodeFrame"); del canon[KEY]                              # stale + unstamped canonical
m = ob.modifiers.new("m", "NODES"); m.node_group = dup
r = ld.init_geometry_nodes()
check("T7 .001/.002 duplicates folded onto the canonical, modifier migrated",
      not suspicious() and m.node_group is not None and m.node_group.name == "LS Outline And Rim" and r["migrated"] >= 1, (only(r), suspicious()))

# T8 only '.001' exists (canonical missing): canonical re-created, modifier migrated onto it
fresh()
bpy.ops.mesh.primitive_cube_add(); ob = bpy.context.active_object
c = ng()["LS Outline By Distance"]; c.name = "LS Outline By Distance.001"
m = ob.modifiers.new("m", "NODES"); m.node_group = c
r = ld.init_geometry_nodes()
check("T8 only-.001 file: canonical created, modifier moved, .001 removed",
      "LS Outline By Distance" in names() and not suspicious() and m.node_group.name == "LS Outline By Distance", (only(r), suspicious()))

# T9 rollback when the library cannot be loaded: stale original keeps its name, retry leaves no junk
fresh(); stale = ng()["LS Outline"]; stale.nodes.new("NodeFrame").name = "KEEP_ME"; stale[KEY] = "old-hash"
before = ptrs()
ld._LIBRARY_PATH = os.path.join(tmp, "broken.blend"); open(ld._LIBRARY_PATH, "wb").write(b"not a blend file")
open(os.path.join(tmp, "h.json"), "w").write(json.dumps(CANON)); ld._HASHES_PATH = os.path.join(tmp, "h.json")
for g in list(ng()):
    if g.name != "LS Outline": g[KEY] = CANON[g.name]
logging.disable(logging.CRITICAL)
r = ld.init_geometry_nodes()
logging.disable(logging.NOTSET)
check("T9 failed load: reported failed, original restored under its own name, file untouched",
      r["failed"] >= 1 and ptrs() == before and "KEEP_ME" in [x.name for x in ng()["LS Outline"].nodes] and not suspicious(), (only(r), suspicious()))

# T10 a shader group squatting on a canonical name must never cause a '.001' copy
fresh(init=False)
ng().new("LS Outline", "ShaderNodeTree")
r = ld.init_geometry_nodes()
check("T10 name held by a non-geometry group: refused, nothing suffixed", r["failed"] == 1 and "LS Outline.001" not in names() and not suspicious(), only(r))


# ── Round trip: save -> reopen -> upgrade the add-on -> reopen ───────────────
tmp2 = tempfile.mkdtemp()
LIB1, MAN1 = os.path.join(ROOT, "nodes/geometry/library.blend"), os.path.join(ROOT, "nodes/geometry/hashes.json")
bpy.ops.wm.read_factory_settings(use_empty=True)
with bpy.data.libraries.load(LIB1, link=False) as (df, dt): dt.node_groups = list(df.node_groups)
bpy.data.node_groups["LS Outline"].nodes.new("NodeFrame").name = "V2_MARK"
LIB2 = os.path.join(tmp2, "lib2.blend"); bpy.data.libraries.write(LIB2, set(ng()), fake_user=True)
MAN2 = os.path.join(tmp2, "man2.json")
json.dump({**json.load(open(MAN1)), "LS Outline": hs.hash_node_tree(ng()["LS Outline"])}, open(MAN2, "w"))

bpy.ops.wm.read_factory_settings(use_empty=True); ld._LIBRARY_PATH, ld._HASHES_PATH = LIB1, MAN1
ld.init_geometry_nodes()
bpy.ops.mesh.primitive_cube_add(); m = bpy.context.active_object.modifiers.new("m", "NODES"); m.node_group = ng()["LS Outline"]
f = os.path.join(tmp2, "work.blend"); bpy.ops.wm.save_as_mainfile(filepath=f)

bpy.ops.wm.open_mainfile(filepath=f)
check("RT stamp survives save/reload", ng()["LS Outline"].get(KEY) is not None)
before = ng()["LS Outline"].as_pointer(); r = ld.init_geometry_nodes()
check("RT same-version reopen: used group untouched, no dups", ng()["LS Outline"].as_pointer() == before and r["overwritten"] == 0 and not suspicious(), (r, suspicious()))
bpy.ops.wm.save_as_mainfile(filepath=f)

ld._LIBRARY_PATH, ld._HASHES_PATH = LIB2, MAN2
bpy.ops.wm.open_mainfile(filepath=f); r = ld.init_geometry_nodes()
m = bpy.data.objects["Cube"].modifiers["m"]
check("RT upgrade: replaced in place, modifier follows, no '.001'", r["overwritten"] == 1 and "V2_MARK" in [n.name for n in m.node_group.nodes] and m.node_group.name == "LS Outline" and not suspicious(), (r, suspicious()))
bpy.ops.wm.save_as_mainfile(filepath=f); bpy.ops.wm.open_mainfile(filepath=f); r = ld.init_geometry_nodes()
check("RT after upgrade+save+reopen: stable", r["overwritten"] == 0 and not suspicious(), (r, suspicious()))

shutil.rmtree(tmp, ignore_errors=True); shutil.rmtree(tmp2, ignore_errors=True)
print(f"\n{sum(ok)}/{len(ok)} checks passed")
sys.exit(0 if all(ok) else 1)
