#!/bin/zsh
# Double-click to start Photo Studio. It opens in your browser.
# Leave this window open while you work; close it to stop.
cd "$(dirname "$0")/Photo Editor" || exit 1

URL="http://127.0.0.1:8771/"
if curl -s -o /dev/null "$URL"; then
  echo "Photo Studio is already running."
  open "$URL"
  exit 0
fi

mkdir -p bin
if [ ! -x bin/vision-mask ]; then
  echo "Setting up people finding (first run only)…"
  swiftc -O vision-mask.swift -o bin/vision-mask || { echo "Couldn't build bin/vision-mask."; exit 1; }
fi
if [ ! -x bin/eyes ]; then
  echo "Setting up the eye check (first run only)…"
  swiftc -O eyes.swift -o bin/eyes || { echo "Couldn't build bin/eyes."; exit 1; }
fi

if [ ! -x bin/faces ]; then
  echo "Setting up who's who (first run only)…"
  swiftc -O faces.swift -o bin/faces || { echo "Couldn't build bin/faces."; exit 1; }
fi

if [ ! -x bin/segments ]; then
  echo "Setting up masks (first run only)…"
  swiftc -O segments.swift -o bin/segments || { echo "Couldn't build bin/segments."; exit 1; }
fi

if [ ! -x bin/landmarks ]; then
  echo "Setting up portrait masks (first run only)…"
  swiftc -O landmarks.swift -o bin/landmarks || { echo "Couldn't build bin/landmarks."; exit 1; }
fi

if [ ! -x bin/depth ]; then
  echo "Setting up lens blur (first run only)…"
  swiftc -O depth.swift -o bin/depth || { echo "Couldn't build bin/depth."; exit 1; }
fi

if [ ! -x bin/aesthetics ]; then
  echo "Setting up Best Of scoring (first run only)…"
  swiftc -O -parse-as-library aesthetics.swift -o bin/aesthetics || { echo "Couldn't build bin/aesthetics."; exit 1; }
fi

if [ ! -x bin/scene ]; then
  echo "Setting up scene masks (first run only)…"
  swiftc -O scene.swift -o bin/scene || { echo "Couldn't build bin/scene."; exit 1; }
fi

(sleep 2; open "$URL") &
exec nice -n 5 /usr/bin/python3 server.py
