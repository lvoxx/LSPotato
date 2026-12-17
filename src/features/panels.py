import bpy  # type: ignore
from .autosync.uni import draw_autosync_panel
from .node_codegen.ui import draw_codegen_panel


class LSPotatoPanel(bpy.types.Panel):
    bl_label = "LSPotato"
    bl_idname = "VIEW3D_PT_lspotato"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LSPotato"

    def draw(self, context):
        layout = self.layout

        draw_autosync_panel(layout, context)
        draw_codegen_panel(layout, context)
