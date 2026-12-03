"""Root entry point for Streamlit Cloud: runs RETRACTION CHECKER/frontend.py.

The repo keeps the app in the 'RETRACTION CHECKER' folder (space in the name),
so deployment targets this root-level app.py instead.
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(HERE, "RETRACTION CHECKER")
sys.path.insert(0, FRONTEND_DIR)
runpy.run_path(os.path.join(FRONTEND_DIR, "frontend.py"), run_name="__main__")
