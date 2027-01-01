# Songsearch

Identify music playing on your Linux desktop using Google Song Search on an Android phone. Connect over USB or wireless ADB, play something, and run:

```console
$ songsearch --art
AiScReam — AI SCREAM!
```

The result goes to standard output and a desktop notification. If the song just ended, you can [search the last 15 seconds](#catch-a-song-that-just-ended) instead.

Songsearch captures the desktop audio output, not the PC microphone. It streams stereo audio over ADB to a small Android receiver, plays it on the phone, and reads the Google app's result screen. **The phone can make sound.** Songsearch uses low playback gain and doesn't change your system volume.

## Setup

### 1. Prepare the desktop and phone

- **Linux:** Python 3.10+, ADB, and PulseAudio or PipeWire with PulseAudio compatibility. No Python packages to install.
- **Android 10+:** Install the Google app, check that Song Search works manually, and grant it microphone access. Enable USB debugging and authorize your computer.
- **To build the receiver:** Bash, `zip`, JDK 17, and Android SDK Platform and Build Tools. The tested versions are API 34 and Build Tools 34.0.0.

On Fedora, install the desktop tools, including notification and optional keyring support:

```bash
sudo dnf install python3 android-tools pulseaudio-utils libnotify libsecret zip
```

### 2. Build and install the receiver

Install JDK 17 and the Android SDK Command-Line Tools. From the repository root, with `javac` and `sdkmanager` on your `PATH`:

```bash
export SDK_DIR="$HOME/Android/Sdk"  # change to your Android SDK root
sdkmanager --sdk_root="$SDK_DIR" "platforms;android-34" "build-tools;34.0.0"
./build.sh
adb devices -l
adb install -r build/songsearch.apk
```

If several devices are attached, use `adb -s SERIAL install -r build/songsearch.apk` on each phone you want to use. The receiver runs through Android instrumentation; there's no launcher icon.

`build.sh` uses the first `aapt2` and `android.jar` it finds under `SDK_DIR`. It looks for a JDK in `$SDK_DIR/jdk` first, then uses tools on `PATH`. Keep `build/local.jks` private and retain it to sign future updates. Don't commit `build/`.

### 3. Run a search

Unlock the phone, leave its media volume above zero, and start playing music on the desktop.

```bash
./songsearch
```

To run it from anywhere, put a symlink in a directory on your `PATH`:

```bash
mkdir -p ~/.local/bin
ln -s "$PWD/songsearch" ~/.local/bin/songsearch
```

## Choose a phone

With one online ADB device, Songsearch selects it automatically. With several, it lists the available serials and models instead of guessing.

```bash
songsearch -s SERIAL                 # USB serial from adb devices -l
songsearch -s 192.0.2.5:5555        # replace with your phone's IP and ADB port
songsearch -s "$M31I" --art         # shell variables work too
```

An explicit `-s` overrides `SONGSEARCH_DEVICE`, which overrides automatic selection. For a network address, Songsearch tries `adb connect` if needed. Pair or authorize the phone first. A failed selection never falls back to another phone.

## Catch a song that just ended

Start the optional rolling buffer **before** the music plays. It runs as a systemd user service and holds the last 15 seconds of desktop output in RAM. It doesn't write audio files or need a connected phone until you search.

```bash
songsearch --buffer          # start monitoring
songsearch --last 10 --art   # identify the previous 10 seconds
songsearch --stop-buffer     # stop monitoring and discard the buffer
```

`--last` accepts 1–15 seconds. While buffering, ordinary live searches also include up to two seconds of earlier audio. The buffer captures **everything** routed to that output, including calls.

To choose a different output, run `pactl list short sinks` and set `SONGSEARCH_SINK` to the sink name without `.monitor`. Restart the buffer after changing it.

## Optional features

**Cover art:** `--art` sends the recognized artist and title to Apple's iTunes Search API and caches matching artwork under `$XDG_RUNTIME_DIR/songsearch/`. A `cover unavailable` warning doesn't invalidate the song result.

**Automatic unlock:** By default, Songsearch waits for you to unlock the phone. `--unlock` uses a numeric PIN from the desktop keyring and puts the phone back to sleep afterward if it started locked or asleep. The keypad automation was tested on a Samsung Galaxy M31 and depends on Samsung's lock-screen layout.

Only use this on a trusted computer and connection. Anyone with access to your unlocked keyring may be able to retrieve the PIN. To store it, replace `SERIAL` with the USB serial and enter the PIN at the prompt, **not** on the command line:

```bash
secret-tool store --label="Songsearch phone" application songsearch device SERIAL
songsearch -s SERIAL --unlock --art
```

The keyring entry normally uses the exact ADB selector. If you export `M31` as the USB serial and `M31I` as the network address, `-s "$M31I"` reuses the USB entry only after verifying the phone's hardware serial. Songsearch checks for an empty PIN pad and makes at most one attempt per invocation.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| No online devices | Run `adb devices -l`. Accept the debugging prompt or reconnect wireless ADB. |
| Receiver not installed | Install `build/songsearch.apk` on the selected phone, not just the first one listed. |
| Silence warning | Check the desktop output with `pactl get-default-sink`. If using scrcpy, try `--no-audio` so it doesn't redirect phone playback. |
| Possible matches | Google returned candidates with confidence scores. Songsearch prints them as unconfirmed instead of picking one. |
| Missing artist or long title | Google sometimes returns web or video results instead of a song card. The fallback may be a video title or the raw query. |

Songsearch relies on the Google app's UI, not a stable recognition API. Changes to the app, language, or Android skin can affect recognition and metadata extraction.

## Development

The Python CLI is [`songsearch`](songsearch). The Android receiver is [`Player.java`](Player.java). Rebuild and reinstall the APK after changing the receiver. Run the desktop regression tests without a connected phone:

```bash
python3 -B -m unittest
```
