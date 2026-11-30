# -*- coding: utf-8 -*-
"""WSGI 入口，供 gunicorn / waitress 等生产服务器使用。

示例：
  Linux:  gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app
  Windows: waitress-serve --listen=0.0.0.0:8000 wsgi:app
"""

from app import app  # noqa: F401
