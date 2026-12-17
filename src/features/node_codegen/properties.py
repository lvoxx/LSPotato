"""
NodeCodeGen Properties
Scene-level properties for the Dev Mode / NodeCodeGen feature.
"""

import bpy  # type: ignore


class NodeCodeGenProperties(bpy.types.PropertyGroup):
    codegen_folder: bpy.props.StringProperty(
        name="Output Folder",
        description="Destination folder for CodeGen node files (relative to the .blend file)",
        default="./codegen",
        subtype="DIR_PATH",
    )  # type: ignore

    include_nested: bpy.props.BoolProperty(
        name="Include Nested Groups",
        description="Recursively run CodeGen on node groups that are used inside other groups",
        default=True,
    )  # type: ignore

    copy_blend: bpy.props.BoolProperty(
        name="Copy .blend File",
        description="Save a copy of the current .blend file into the output folder",
        default=True,
    )  # type: ignore

    codegen_geometry: bpy.props.BoolProperty(
        name="CodeGen Geometry Nodes",
        description=(
            "Also export geometry node groups into <output>/geometry/ as a "
            "library.blend + hashes.json (instead of generating Python)."
        ),
        default=True,
    )  # type: ignore
