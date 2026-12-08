#!/bin/sh
# Сбор по кругу, пока контейнер не остановят:
#   Профи — раз в сутки (полный проход долгий, идёт параллельно);
#   YouDo — прогон, выгрузка в таблицу, час паузы, снова.
Xvfb :99 -screen 0 1280x900x24 -nolisten tcp &
export DISPLAY=:99

( while true; do python run.py profi; python run.py export; sleep 86400; done ) &

while true; do
  python run.py youdo
  python run.py export
  sleep 3600
done
