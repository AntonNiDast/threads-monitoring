#!/usr/bin/env python3
"""Кроссплатформенный запуск Threads Monitor.

Windows:  python start.py
macOS/Linux: python3 start.py

Сам ставит зависимости при первом запуске и поднимает сервер на 0.0.0.0:8000.
Требуется Python 3.10+ (рекомендуется 3.11/3.12).
"""
import importlib.util
import os
import subprocess
import sys

REQUIRED = ["fastapi", "uvicorn", "sqlalchemy", "httpx", "apscheduler"]


def main() -> None:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    missing = [m for m in REQUIRED if importlib.util.find_spec(m) is None]
    if missing:
        print("[start] Устанавливаю зависимости:", ", ".join(missing))
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
        except subprocess.CalledProcessError:
            # на некоторых системах pip требует --break-system-packages (PEP 668)
            subprocess.check_call([sys.executable, "-m", "pip", "install",
                                   "--break-system-packages", "-r", "requirements.txt"])
    port = os.environ.get("PORT", "8000")
    print(f"[start] Threads Monitor → http://localhost:{port}  (admin / admin123)")
    subprocess.call([sys.executable, "-m", "uvicorn", "app.api:app",
                     "--host", "0.0.0.0", "--port", port])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
