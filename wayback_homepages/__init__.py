"""Fetch archived homepages from the Internet Archive's Wayback Machine at chosen dates, as clean text."""
__version__ = "0.1.0"

from .captures import Capture, choose, find_capture, normalize_target, parse_cdx  # noqa: F401
from .http import Client  # noqa: F401
from .text import extract, mask_emails  # noqa: F401
