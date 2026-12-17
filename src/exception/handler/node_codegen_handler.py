"""
NodeCodeGen Exception Handler
Handler for NodeCodeGen feature - HANDLES EXCEPTIONS ONLY
"""

from ..base_handler import BaseExceptionHandler
from ..model.node_codegen_exceptions import (
    NodeCodeGenException,
    BlendFileNotSavedException,
    NodeGroupAnalysisException,
    NodeGroupCodeGenException,
    ExportIOException,
)


class NodeCodeGenHandler(BaseExceptionHandler):
    """Handler for NodeCodeGen feature"""

    def __init__(self):
        super().__init__("NodeCodeGen")

    def get_icon_for_exception(self, exception: Exception) -> str:
        if isinstance(exception, BlendFileNotSavedException):
            return 'FILE_BLEND'
        if isinstance(exception, (NodeGroupAnalysisException, NodeGroupCodeGenException)):
            return 'NODETREE'
        if isinstance(exception, ExportIOException):
            return 'FILE_FOLDER'
        if isinstance(exception, NodeCodeGenException):
            return 'ERROR'
        return super().get_icon_for_exception(exception)
