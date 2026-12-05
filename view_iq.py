import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "sdrline"))
os.chdir(os.path.join(os.path.dirname(__file__), "sdrline"))
import view_iq  # noqa: F401
