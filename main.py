# main.py - runs automatically when the Pico 2 W boots.
#
# Same start-up as the RGB clock:
#   1. LEDs start (a failure here is logged, never fatal)
#   2. saved WiFi?  -> join it, start the web server
#      otherwise    -> scan, open the "NanoPixel-Setup" network + captive
#                      portal, start the web server
#   3. a background task keeps WiFi alive / falls back to setup / rejoins
# Every step prints a "[boot]" line, visible in the MicroPico terminal.

import asyncio
import gc
import sys
import machine
import config
import settings

LOG_FILE = "crash.log"


def log(msg, exc=None):
    """Print, and append to crash.log so problems can be read later even when
    no USB terminal was attached (open crash.log from MicroPico)."""
    print(msg)
    if exc is not None:
        sys.print_exception(exc)
    try:
        import os
        with open(LOG_FILE, "a") as f:
            f.write(msg + "\n")
            if exc is not None:
                sys.print_exception(exc, f)
        if os.stat(LOG_FILE)[6] > 8000:
            os.remove(LOG_FILE)
    except Exception:
        pass


def usb_connected():
    """True when USB power is present (Pico W / 2 W sense VBUS on WL_GPIO2)."""
    try:
        return bool(machine.Pin("WL_GPIO2", machine.Pin.IN).value())
    except Exception:
        return True          # unknown -> behave as if a computer is attached


# Hardware watchdog: reboots the Pico if the program freezes. Only armed when
# running from the PSU without USB, so uploads are never interrupted.
wdt = None


def arm_watchdog():
    global wdt
    if not config.WATCHDOG:
        return
    if usb_connected():
        print("[boot] USB present: watchdog not armed")
        return
    wdt = machine.WDT(timeout=8000)
    print("[boot] watchdog armed")


def load_layout():
    import layout
    try:
        return layout.load(), None
    except Exception as e:
        # Bad layout.json: run on a tiny fallback so the web page still works
        # and shows the error.
        msg = "layout.json problem: %r" % e
        log(msg, e)
        return layout.Layout({"outputs": [{"pin": 0, "chain": ["T1"]}],
                              "pieces": {"T1": {"leds": 27,
                                                "path": [[0, 26], [15, 0], [30, 26]]}}}), msg


render_errors = 0


async def render_loop(app):
    global render_errors
    from time import ticks_ms, ticks_diff
    frame_ms = 1000 // config.TARGET_FPS
    while True:
        t0 = ticks_ms()
        try:
            app.tick_status()
            app.tick_night()
            app.tick_cycle()
            app.engine.render()
            app.save_if_due()
        except Exception as e:      # a pattern bug must never kill the show
            render_errors += 1
            if render_errors <= 3:
                log("render error: %r" % e, e)
        if wdt:
            wdt.feed()
        await asyncio.sleep_ms(max(1, frame_ms - ticks_diff(ticks_ms(), t0)))


async def main():
    print("[boot] NanoPixel starting")
    if machine.reset_cause() == machine.WDT_RESET:
        # The chip reports an ordinary software restart the same way.
        log("restarted by the program (reboot button, update, crash) or the watchdog")
    else:
        log("started after power was off or dipped (or the reset pin)")

    # ---- 1. LEDs
    from leds import Strips
    from engine import Engine
    from app import App
    lay, err = load_layout()
    try:
        strips = Strips(lay)
    except Exception as e:
        log("LED init failed, continuing without LEDs: %r" % e, e)
        import leds
        leds.HW = False
        strips = Strips(lay)
    engine = Engine(lay, strips)
    app = App(lay, strips, engine, layout_error=err)
    print("[boot] LEDs: %d total, smooth %s, %s" % (lay.n, "on" if strips.smooth else "OFF", ", ".join(
        "GP%d=%d (%s)" % (o.pin, o.count, o.driver) for o in strips.outputs)))
    for o in strips.outputs:
        if o.error:
            log("GP%d driver note: %s" % (o.pin, o.error))

    arm_watchdog()
    asyncio.create_task(render_loop(app))
    await asyncio.sleep_ms(0)

    # Joining WiFi blocks for a moment here and there, which would make the
    # start-up rainbow stutter, so let it finish first.
    for _ in range(100):
        if not app.engine.intro_running():
            break
        await asyncio.sleep_ms(50)

    # ---- 2. WiFi (imported here so a WiFi problem can't stop the LEDs)
    from wifi_manager import WifiManager, AP_IP
    from web_server import WebServer
    import naming
    wifi = WifiManager(log=log)
    app.wifi = wifi
    creds = settings.load_wifi()
    print("[boot] saved WiFi:", creds[0] if creds else "none")
    ip = await wifi.boot()
    if ip:
        print("[boot] on WiFi '%s' -> http://%s  or  http://%s.local"
              % (wifi.ssid, ip, naming.host()))
    else:
        print("[boot] setup network '%s' (password '%s') -> http://%s"
              % (config.AP_SSID, config.AP_PASSWORD, AP_IP))
    await WebServer(app).start()

    # ---- 3. keep WiFi alive / fall back / rejoin
    asyncio.create_task(wifi.supervise())
    import timekeeping
    asyncio.create_task(timekeeping.run(lambda: wifi.state == "connected",
                                        config.NTP_HOST, config.NTP_RESYNC_S))

    # ---- 4. extras: never in the way of the lights
    try:
        from updater import Updater
        app.updater = Updater(lambda: wifi.state == "connected", app.flush,
                              lambda: app.settings["tz"])
        asyncio.create_task(app.updater.run(lambda: render_errors == 0))
        print("[boot] firmware:", app.updater.installed_name())
    except Exception as e:
        log("updater failed to start: %r" % e, e)
    try:
        from homeassistant import HomeAssistant
        app.ha = HomeAssistant(app, wifi, app.updater)
        asyncio.create_task(app.ha.run())
        print("[boot] Home Assistant:", app.ha.cfg["host"] if app.ha.cfg else "not set up")
    except Exception as e:
        log("Home Assistant link failed to start: %r" % e, e)
    print("[boot] ready")

    while True:
        gc.collect()
        await asyncio.sleep(10)


try:
    asyncio.run(main())
except KeyboardInterrupt:
    print("stopped")             # MicroPico stop / Ctrl+C: stay in the REPL
except Exception as e:
    log("CRASH: %r" % e, e)
    # On USB, stay in the REPL so MicroPico can connect and you can see the
    # error. Rebooting here would put a bug into a reboot loop that locks
    # VS Code out. On the PSU alone, reboot and try again.
    if not usb_connected():
        machine.reset()
finally:
    asyncio.new_event_loop()
