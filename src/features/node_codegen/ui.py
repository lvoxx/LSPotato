"""
NodeCodeGen UI
Call draw_codegen_panel(layout, context) from panels.py.
The entire section is hidden unless Dev Mode is enabled in addon preferences.
"""

import bpy  # type: ignore
from ..addon_preferences import get_addon_prefs


def draw_codegen_panel(layout, context):
    prefs = get_addon_prefs(context)
    if prefs is None or not prefs.dev_mode:
        return

    if not hasattr(context.scene, "lspotato_codegen"):
        return

    props = context.scene.lspotato_codegen
    box = layout.box()

    col = box.column(align=False)
    col.label(text="Node Group CodeGen", icon="NODETREE")

    col.prop(props, "codegen_folder", text="Output")

    row = col.row(align=True)
    row.prop(props, "include_nested", text="Nested Groups")
    row.prop(props, "copy_blend", text="Copy .blend")

    col.prop(props, "codegen_geometry", text="CodeGen Geometry Nodes")

    col.separator(factor=0.5)
    col.operator(
        "lspotato.codegen_node_groups",
        text="CodeGen All Node Groups",
        icon="EXPORT",
    )
