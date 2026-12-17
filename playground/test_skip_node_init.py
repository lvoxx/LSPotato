"""
"Skip Node Initialization" toggle — real-bpy regression test.

Needs the ``bpy`` module (see playground/test_geometry_sync.py for setup);
without it the script prints SKIP and exits 0.

Checks the live behaviour of the preference: turning it ON detaches the three
load-time node handlers and cancels their startup timers (nothing initializes,
reconciles or checks geometry on file open), turning it OFF re-attaches them,
Dev Mode keeps them detached, and a stored ON value is honoured at startup.
"""
import sys, os, tempfile, importlib, importlib.util

try:
    import bpy
except ImportError:
    print("SKIP: this test needs the `bpy` module (see the docstring).")
    sys.exit(0)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
PKG = "lspkg"
spec = importlib.util.spec_from_file_location(PKG, f"{ROOT}/__init__.py", submodule_search_locations=[ROOT])
_m = importlib.util.module_from_spec(spec); sys.modules[PKG] = _m
spec.loader.exec_module(_m)
ld = importlib.import_module(f"{PKG}.nodes.geometry.loader")
lspkg = _m
rf = importlib.import_module(f"{PKG}.nodes.refresh"); ni = importlib.import_module(f"{PKG}.nodes.node_info")
ap = importlib.import_module(f"{PKG}.features.addon_preferences")
ok = []
def check(l, c, e=""): print(("PASS " if c else "FAIL ") + l, "" if c else e); ok.append(bool(c))
calls = {"geo": 0, "shader": 0, "restore": 0}
_g, _s, _r = ld.init_geometry_nodes, rf.reconcile_shader_nodes, ni.NodeLib
orig_init, orig_rec = ld.init_geometry_nodes, rf.reconcile_shader_nodes
def count_geo(*a, **k): calls["geo"] += 1; return orig_init(*a, **k)
def count_rec(*a, **k): calls["shader"] += 1; return orig_rec(*a, **k)
ld.init_geometry_nodes = count_geo; rf.reconcile_shader_nodes = count_rec
names = lambda: {h.__name__ for h in bpy.app.handlers.load_post}
OURS = {"restore_undefined_nodes", "shader_reconcile_load_post", "geometry_load_post"}
timers_pending = lambda: (bpy.app.timers.is_registered(ld._deferred_init), bpy.app.timers.is_registered(rf._deferred_init))
def prefs():
    a = bpy.context.preferences.addons.get("lspkg")
    if a is None: a = bpy.context.preferences.addons.new(); a.module = "lspkg"
    return a.preferences

bpy.ops.wm.read_factory_settings(use_empty=True)
f = os.path.join(tempfile.mkdtemp(), "t.blend"); bpy.ops.wm.save_as_mainfile(filepath=f)

has_lib = lambda: hasattr(bpy.types, "LSPOTATO_MT_LSCHERRY_ROOT")

lspkg.register()
check("default: all three handlers attached + startup timers scheduled", OURS <= names() and all(timers_pending()), (names(), timers_pending()))
check("default: LSCherry node library/menu registered", has_lib())

# live ON
prefs().skip_node_init = True
check("toggle ON: handlers detached immediately", not (OURS & names()), names() & OURS)
check("toggle ON: pending startup timers cancelled", not any(timers_pending()), timers_pending())
check("toggle ON: LSCherry node library/menu unregistered live", not has_lib())
calls.update(geo=0, shader=0)
bpy.ops.wm.open_mainfile(filepath=f)
check("toggle ON: opening a file runs NO init/reconcile/geometry check and adds no groups",
      calls == {"geo": 0, "shader": 0, "restore": 0} and len(bpy.data.node_groups) == 0, (calls, len(bpy.data.node_groups)))
ld.trigger_geometry_sync()
check("toggle ON: trigger_geometry_sync schedules nothing", not bpy.app.timers.is_registered(ld._deferred_init))

# live OFF
prefs().skip_node_init = False
check("toggle OFF: handlers re-attached + timers scheduled", OURS <= names() and all(timers_pending()), (names() & OURS, timers_pending()))
check("toggle OFF: LSCherry node library/menu registered again", has_lib())
calls.update(geo=0, shader=0)
bpy.ops.wm.open_mainfile(filepath=f)
check("toggle OFF: opening a file initializes again", calls["geo"] >= 1 and calls["shader"] >= 1 and len(bpy.data.node_groups) > 0, (calls, len(bpy.data.node_groups)))

# Dev Mode wins: skip OFF must not re-attach while dev_mode is on
prefs().skip_node_init = True; prefs().dev_mode = True; prefs().skip_node_init = False
check("dev_mode on: turning skip OFF keeps handlers detached", not (OURS & names()), names() & OURS)
prefs().dev_mode = False
prefs().skip_node_init = True; prefs().skip_node_init = False

# Preference lookup broken -> remembers the user's choice for this session
prefs().skip_node_init = True
real = ap.get_addon_prefs
def boom(*a, **k): raise RuntimeError("lookup broken")
ap.get_addon_prefs = boom
check("prefs lookup failure: still disabled (session fallback)", ap.is_node_init_disabled() is True)
ap.get_addon_prefs = real

# Startup with the toggle already stored ON
prefs().skip_node_init = True
lspkg.unregister(); lspkg.register()
bpy.ops.wm.read_factory_settings(use_empty=False) if False else None
stored = prefs().skip_node_init
check("restart with toggle stored ON: no handlers attached, no timers", stored and not (OURS & names()) and not any(timers_pending()), (stored, names() & OURS, timers_pending()))
check("restart with toggle stored ON: LSCherry node library/menu not registered", not has_lib())

print(f"\n{sum(ok)}/{len(ok)} checks passed"); sys.exit(0 if all(ok) else 1)
