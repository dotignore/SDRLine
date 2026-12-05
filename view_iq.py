import sys, os, runpy

_root = os.path.dirname(os.path.abspath(__file__))
_sdrline = os.path.join(_root, "sdrline")

_venv_site = os.path.join(_sdrline, ".venv", "Lib", "site-packages")
if os.path.isdir(_venv_site) and _venv_site not in sys.path:
    sys.path.insert(0, _venv_site)

sys.path.insert(0, _sdrline)
os.chdir(_sdrline)
runpy.run_path(os.path.join(_sdrline, "view_iq.py"), run_name="__main__")
