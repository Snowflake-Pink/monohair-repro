"""Open the local haircut workbench, reusing an existing demo server if present."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8765/'


def is_ready():
    try:
        with urlopen(URL + 'api/health', timeout=.8) as response:
            return (response.headers.get('Server', '').startswith('MonoHairLocalDemo/')
                    and json.load(response).get('status') == 'ready')
    except (OSError, URLError, ValueError):
        return False


def open_when_ready():
    for _ in range(40):
        if is_ready():
            webbrowser.open(URL)
            return
        time.sleep(.5)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    if not (ROOT / 'web/haircut-demo/vendor/three.module.js').is_file():
        print('缺少本地三维显示依赖，请先阅读 交互Demo_使用指南.md。')
        return 1
    if is_ready():
        print('交互 Demo 已在运行，正在打开：' + URL)
        webbrowser.open(URL)
        return 0
    from haircut_demo_server import main as serve
    threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        return serve(['--port', '8765'])
    except OSError as exc:
        print('Demo 启动失败：' + str(exc))
        print('若 8765 端口被其他程序占用，可运行：python scripts/haircut_demo_server.py --port 8766')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
