#!/bin/sh
# Виртуальный экран для браузера с окном (YouDo), затем сам сборщик.
Xvfb :99 -screen 0 1280x900x24 -nolisten tcp &
export DISPLAY=:99
exec python run.py "$@"
