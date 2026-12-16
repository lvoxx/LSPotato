"""
NodeCodeGen Exceptions
Append these classes into lspotato_exceptions.py manually,
or import from here directly.
"""

from .lspotato_exceptions import LSPotatoException


class NodeCodeGenException(LSPotatoException):
    """Base exception for NodeCodeGen feature"""
    pass


class BlendFileNotSavedException(NodeCodeGenException):
    """Raised when the blend file has not been saved yet"""
    def __init__(self):
        super().__init__(
            "Blend file is not saved",
            "Please save your .blend file before running CodeGen on node groups."
        )


class NodeGroupAnalysisException(NodeCodeGenException):
    """Raised when analysis of a node group fails"""
    def __init__(self, ng_name: str, reason: str):
        super().__init__(
            f"Failed to analyze node group: '{ng_name}'",
            reason
        )
        self.ng_name = ng_name


class NodeGroupCodeGenException(NodeCodeGenException):
    """Raised when code generation for a node group fails"""
    def __init__(self, ng_name: str, reason: str):
        super().__init__(
            f"CodeGen failed for node group: '{ng_name}'",
            reason
        )
        self.ng_name = ng_name


class ExportIOException(NodeCodeGenException):
    """Raised when writing CodeGen files fails"""
    def __init__(self, path: str, reason: str):
        super().__init__(
            f"Failed to write file: '{path}'",
            reason
        )
        self.path = path
