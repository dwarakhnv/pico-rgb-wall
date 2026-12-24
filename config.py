# config.py - hardware, power and network settings.
#
# The physical layout (which triangles / lines exist, where they are, and the
# order they are chained on each data pin) lives in layout.json, not here.
# Runtime preferences (patterns, colours, brightness) are set from the web
# page and saved to settings.json on the Pico.

# ---------------------------------------------------------------- LEDs
# WS2812B colour order. Almost always "GRB".
COLOR_ORDER = "GRB"

# LED driver:
#   "auto"     PIO + DMA (best: all data pins in parallel, WiFi undisturbed),
#              falling back to "pio", then "neopixel" if anything fails
#   "pio"      PIO without DMA
#   "neopixel" the stock MicroPython module, same as the clock project
#   "off"      no LED output at all (for testing WiFi on its own)
LED_DRIVER = "auto"

# Power limiter. The firmware estimates the current each data output draws
# and dims that output if it would go over its "max_ma" (set per output in
# layout.json, so you can match each output to the PSU feeding it).
# WS2812B ~ 20 mA per colour channel at full, ~1 mA idle per LED.
MA_PER_CHANNEL = 20
IDLE_MA_PER_LED = 1
DEFAULT_MAX_MA = 8000          # used when an output in layout.json has no max_ma

TARGET_FPS = 40

# Start-up: a rainbow sweeps in from the left, then fades into the saved look.
# Plays once per boot, the first time the lights come on. 0 = skip.
INTRO_SWEEP_MS = 1800
INTRO_FADE_MS = 1200
# Turning off: the look keeps running while it goes dark from right to left.
OFF_SWEEP_MS = 1500

# ---------------------------------------------------------------- network
# The standard name. Give each Pico its own on its web page ("Name"), not here:
# an update would put this back.
DEVICE_NAME = "NanoPixel"        # in Home Assistant
HOSTNAME = "nanopixel"           # http://nanopixel.local once on your WiFi
AP_SSID = "NanoPixel-Setup"      # network broadcast when WiFi isn't available
AP_PASSWORD = "nanopixel"        # >= 8 chars, or "" for an open network
WIFI_COUNTRY = "US"              # 2-letter regulatory country code, or None

WIFI_CONNECT_TIMEOUT_S = 20      # how long one connection attempt may take
WIFI_LOST_GRACE_S = 60           # WiFi dropped: keep retrying this long before
                                 # opening the setup network
WIFI_RETRY_S = 45                # in setup mode, try the saved WiFi this often, for ever
PORTAL_BUSY_S = 90               # ...but not while someone is using the setup page
                                 # (a scan briefly disturbs the setup network)
AP_LINGER_S = 60                 # after you enter WiFi details and it connects, keep
                                 # the setup network up this long so the phone can
                                 # show the new address

NTP_HOST = "pool.ntp.org"        # internet time, for the night schedule
NTP_RESYNC_S = 6 * 3600

# While the setup network is up, the first few LEDs of the chain pulse blue
# (amber while connecting) so you can tell what state it is in.
STATUS_LEDS = 3

# Reboot automatically (~8 s) if the program ever freezes. Only armed when
# running without USB, so uploads from MicroPico are never interrupted.
WATCHDOG = True

# ---------------------------------------------------------------- updates
# Public GitHub repo with this folder's files at the top level, as "user/repo".
# The Pico compares itself with this branch and updates from the web page or
# Home Assistant, only when you press the button.
GITHUB_REPO = "dwarakhnv/pico-rgb-wall"
GITHUB_BRANCH = "main"
UPDATE_CHECK_CERT = True         # make sure it really is GitHub answering
