"""ctxslice — semantic context pre-processor for Cursor."""
from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("ContextSlice")
except PackageNotFoundError:
    __version__ = "dev"
