#!/bin/sh
exec python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8390/api/health', timeout=5).read()"
