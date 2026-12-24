# NanoPixel: triangles & lines (Pico 2 W, MicroPython)

WS2812B art piece: about 16 triangles × 27 pixels plus 8 lines × 18–20 pixels,
driven by a Raspberry Pi Pico 2 W.

## Setup

1. Flash MicroPython for the **Pico 2 W** (RPI_PICO2_W, v1.24 or newer).
2. In VS Code with **MicroPico**, open this folder and run *Upload project to
   Pico*. The `www/` folder and `layout.json` must be uploaded too.
3. Reset the Pico.

## WiFi

- **First boot (or no saved WiFi):** the Pico broadcasts **NanoPixel-Setup**
  (password `nanopixel`). Join it from your iPhone, and the setup page pops up
  automatically (or open `http://192.168.4.1`). Pick your network, enter the
  password, and tap **Save & connect**. The page shows the new address, then
  the setup network closes after a minute.
- **Normal use:** open `http://nanopixel.local` (or the IP the setup page showed).
- **WiFi lost:** it retries quietly for 60 s, then opens the setup network
  again. While that's up, it tries your saved network every 45 s and
  rejoins it as soon as it's back, with no reboot, for as long as it takes.
  The lights keep running throughout, exactly as they were.
- **Status LEDs:** the first 3 pixels pulse **blue** while the setup network is
  up and blink **amber** while connecting, but only until the first connection
  after power-up. A later WiFi drop-out doesn't touch the lights.

Timings, the AP name and the password are in `config.py`.

## Using it

- **Triangles + lines together** sets one pattern for both. Changing either one
  on its own still works, and the combined box then shows "Different patterns".
- **Favourites** (up to 20) save both patterns, the speed and the colours under a
  name. Brightness is left alone. *Update* replaces a favourite with the current look.
- **Cycle mode** switches between a list of patterns and favourites, every X minutes
  or hours, with a slow fade. Edit the list on the page. Plain patterns use your
  current colours and speed; favourites use their own. Anything you pick by hand
  stays for one full turn, then the cycle carries on. It waits during night mode and
  while the lights are off.
- **Night mode** swaps in its own look (or lights off) between two times.
  Changes made while it's active are temporary: when it ends, the normal look
  comes back. The **Night mode** button turns it on or off by hand, until the
  schedule next starts or ends. The schedule needs internet time, so it starts
  working once the Pico is on WiFi.
- **Home Assistant** (optional): fill in the MQTT broker on the control page. See
  `../HomeAssistant_Docker/README.md`. The lights then appear in Home Assistant as a
  light, pattern selects, speed, night-mode and cycle-mode switches, the cycle interval, and a scene per favourite.
- **Start-up:** a rainbow sweeps in from the left, then fades to the saved look.
  Once per boot. **Turning off** goes dark from right to left. Timings are
  `INTRO_*` and `OFF_SWEEP_MS` in `config.py`.

## Several Picos on one network

Give each its own **Name** on its web page, e.g. *Kitchen Clock*. That one name is
used for the address (`http://kitchen-clock.local`) and for the device in Home
Assistant. Its scenes start with it too. It is kept in `name.json` on the Pico, so
updates don't touch it. Two new Picos running this project both start as
`nanopixel.local`: open them by IP address first and name them.

Give the Pico a fixed address in your router as well: `.local` names don't work on
every device and network, the IP address does.

## Updating from GitHub

The files of this folder are the top level of a **public** GitHub repo, named in
`config.py` (`GITHUB_REPO = "user/repo"`). To update: push to `main`, then press
**Check for updates** → **Update now** on the web page, or **Install** in Home
Assistant. The Pico never checks or updates by itself, so Home Assistant only shows
an update after you pressed **Check for updates**.

- A check downloads the repo as one compressed file (about 90 KB) and compares every
  program file by checksum. **Update now** installs only what differs, from that file.
- Each check is 1 request to GitHub, or 2 when there is an update (the second gets its
  description). The page shows when the last check was, and how many there have been.
- `boot.py` swaps the files in at the restart. The new version must run without
  errors and be on WiFi for 30 seconds within 3 minutes. If it doesn't manage that in
  two starts, the old version is put back.
- Never updated this way: `boot.py`,
  MicroPython itself, and `wifi.json` / `mqtt.json` / `settings.json` / `name.json`, which stay on
  the Pico and must never be committed.
- Files deleted from the repo stay on the Pico, unused.
- Editing `config.py` on the Pico only? The next update overwrites it. Change it in
  the repo.

## Files

| File | What it does |
|------|--------------|
| `layout.json` | **Your build:** pieces, their shapes, and the chain on each data pin (see LAYOUT_GUIDE.md). |
| `config.py` | Colour order, power estimate, frame rate, WiFi/AP settings |
| `main.py` | Boot: LEDs first, then WiFi + web server |
| `wifi_manager.py` | Joins WiFi, falls back to the setup network + captive portal, reconnects |
| `naming.py` | The name of this Pico: `.local` address and Home Assistant |
| `fast.py` | Smoothing: eases every change in so nothing flickers |
| `PixelLayoutMapper/` | PC tool to redo the layout; never goes on the Pico |
| `leds.py` | PIO + DMA WS2812B driver, one state machine per data pin, power limiter |
| `layout.py` | Turns layout.json into per-pixel x/y/radius/angle/position data |
| `engine.py` | Patterns (triangles and lines each get their own) + wiring-test modes |
| `boot.py` / `updater.py` / `ca_certs.py` | GitHub updates: safe swap at start-up, download, GitHub's certificates |
| `ha_link.py` / `homeassistant.py` | Home Assistant: MQTT client + auto-discovery / what the NanoPixel offers |
| `timekeeping.py` | Internet time, time zones and daylight saving (for night mode) |
| `app.py` / `web_server.py` | Settings, favourites, night mode, JSON API, page serving |
| `www/index.html` | Control page with a live layout preview |
| `www/setup.html` | WiFi setup page |

## API

`GET /api/state`, `GET /api/layout`, `GET /api/frame` (raw RGB),
`POST /api/set {"tri_pattern":"rainbow","brightness":50,...}`,
`{"pattern":"fire"}` sets both layers,
`POST /api/favorites {"action":"add","name":"Movie"}` / `{"action":"apply|update|delete","id":1}` / `{"action":"rename","id":1,"name":"..."}`,
`POST /api/night {"enabled":true,"start":"22:00","end":"07:00","brightness":10,...}` / `{"active":true}` (the button),
`POST /api/cycle {"enabled":true,"minutes":30,"items":["aurora",1]}` (a number is a favourite's id) / `{"next":true}`,
`POST /api/name {"name":"Living Room Art"}`, `GET /api/timezones`, `POST /api/homeassistant {"host","port","user","password"}`,
`POST /api/test {"mode":"piece","piece":"T3"}` / `{"mode":"walk"}` / `{"mode":"outputs"}` / `{}`,
`POST /api/update {"action":"check|install"}`, `GET|POST /api/wifi`, `GET /api/scan`, `POST /api/forget`, `POST /api/reboot`.

Crashes and watchdog reboots are logged to `crash.log` on the Pico.
