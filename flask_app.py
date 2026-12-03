# -*- coding: utf-8 -*-
"""云端部署入口（PythonAnywhere 等平台使用）。

本地调试仍然运行 python app.py。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
os.chdir(BASE)

from app import create_app  # noqa: E402

application = create_app()
