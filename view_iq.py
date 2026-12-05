import sys, os

_root = os.path.dirname(__file__)
_sdrline = os.path.join(_root, "sdrline")

# Підключити venv якщо є
_venv_site = os.path.join(_sdrline, ".venv", "Lib", "site-packages")
if os.path.isdir(_venv_site) and _venv_site not in sys.path:
    sys.path.insert(0, _venv_site)

sys.path.insert(0, _sdrline)
os.chdir(_sdrline)
import view_iq  # noqa: F401
