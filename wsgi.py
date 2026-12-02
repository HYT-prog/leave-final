# -*- coding: utf-8 -*-
"""WSGI 入口：供 waitress / gunicorn 等生产级服务器使用。

    waitress-serve --host 127.0.0.1 --port 5000 wsgi:app
    gunicorn -w 2 -b 127.0.0.1:5000 wsgi:app
"""
from app import create_app

app = create_app()
