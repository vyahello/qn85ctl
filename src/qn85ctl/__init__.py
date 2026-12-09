"""qn85ctl — diagnostics and safe-optimization toolkit for Samsung Tizen TVs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("qn85ctl")  # single source of truth: pyproject.toml
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0+local"
