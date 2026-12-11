"""Offline regression suite: .venv/bin/python -m unittest discover -s tests -t . -v."""

import os
import tempfile

# Choosing a model saves it; never into the real ~/.chatgpt/config.toml.
os.environ["GPTY_CONFIG"] = os.path.join(tempfile.mkdtemp(prefix="gpty-test-"), "config.toml")
