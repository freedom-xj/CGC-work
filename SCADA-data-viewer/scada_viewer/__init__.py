"""SCADA local data viewer."""

# Some managed Anaconda installations omit the Windows user site-packages
# directory even when pip falls back to a user install. Adding the standard
# user directory here keeps `python main.py` usable without hard-coded paths.
import site
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    _vendor_dir = Path(__file__).resolve().parent.parent / ".vendor"
    if _vendor_dir.is_dir() and str(_vendor_dir) not in sys.path:
        site.addsitedir(str(_vendor_dir))
    _user_site = site.getusersitepackages()
    try:
        if _user_site and Path(_user_site).is_dir() and _user_site not in sys.path:
            site.addsitedir(_user_site)
    except OSError:
        # Sandboxed or managed environments may deliberately deny this path.
        pass

__version__ = "0.1.0"
