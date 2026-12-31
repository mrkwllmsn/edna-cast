#!/usr/bin/env bash
# Build the TV app, and with "install" put it on the TV and open it:
#   TV_IP=192.168.1.50 scripts/tv.sh install      (the address is remembered for next time)
# With "open" it only opens the app already on the TV.
# Building needs the Android SDK (ANDROID_HOME, default ~/Android/Sdk) and a JDK, 17 to 21 (JAVA_HOME).
set -euo pipefail
cd "$(dirname "$0")/../tv"
remembered=../.tv-ip
# A TV that has been asleep leaves a dead connection behind, which adb still calls connected.
reach_tv() {
    adb disconnect "$ip:5555" >/dev/null 2>&1 || true
    for _ in 1 2 3; do
        timeout 8 adb connect "$ip:5555" || true
        [ "$(timeout 5 adb -s "$ip:5555" get-state 2>/dev/null)" = device ] && return
        sleep 2
    done
    echo "Can't reach the TV at $ip. Is it on, with ADB debugging on?" >&2
    exit 1
}
if [ -d "$HOME/Android/jdk-21" ]; then export JAVA_HOME=$HOME/Android/jdk-21; fi
export ANDROID_HOME=${ANDROID_HOME:-$HOME/Android/Sdk}
if [ "${1:-}" = install ] || [ "${1:-}" = open ]; then
    ip=${TV_IP:-$(cat "$remembered" 2>/dev/null || true)}
    if [ -z "$ip" ]; then
        echo "Which TV? Run: TV_IP=<the TV's address> scripts/tv.sh $1" >&2
        exit 1
    fi
fi
if [ "${1:-}" = open ]; then
    reach_tv
    adb -s "$ip:5555" shell "input keyevent KEYCODE_WAKEUP; am start -n com.retrovoxelgames.edna/.MainActivity"
    exit
fi
./gradlew assembleDebug -q
apk=app/build/outputs/apk/debug/app-debug.apk
ls -lh "$apk"
if [ "${1:-}" = install ]; then
    reach_tv
    adb -s "$ip:5555" install -r "$apk"
    adb -s "$ip:5555" shell am start -n com.retrovoxelgames.edna/.MainActivity
    echo "$ip" > "$remembered"
fi
