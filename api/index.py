"""Vercel serverless entry point: re-export the Flask app from ../app.py."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: F401  (Vercel looks for a top-level `app`)
