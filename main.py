"""
Quran Video Maker - by @zizorecites

Opens the app window. Also:
    python main.py --dev        run without a window, open the printed link in a browser
    python main.py --selftest   check everything the app needs works on this computer
"""

import os
import sys
import time
from pathlib import Path


def _quiet_console():
    """A built app has no Terminal to print to, so keep a log file instead."""
    from qvm import paths
    paths.make_dirs()
    if getattr(sys, "frozen", False) or sys.stdout is None:
        log = open(paths.HOME / "log.txt", "a", encoding="utf-8", buffering=1)
        log.write(f"\n--- opened {time.ctime()} ---\n")
        sys.stdout = sys.stderr = log


def selftest():
    """Run on GitHub for both Mac and Windows before anything is published."""
    import tempfile
    from qvm import core, paths
    print("python", sys.version)
    exe = core.setup_engine()
    print("ffmpeg:", exe)
    print("video codec:", core.q.VIDEO_CODEC[:2])
    assert exe, "no ffmpeg"
    import ctranslate2, faster_whisper, av, uharfbuzz, freetype  # noqa: F401
    print("listener parts load:", faster_whisper.__version__, ctranslate2.__version__)
    import arabic_text
    assert arabic_text.AVAILABLE, "Arabic drawing is not available"
    ar, en, counts = core.quran()
    assert counts[2] == 286
    work = Path(tempfile.mkdtemp())
    # a 4 second test sound
    audio = work / "test.wav"
    core.q.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                "sine=frequency=330:duration=4", str(audio)])
    total = core.q.audio_length(audio)
    print("test sound length:", total)
    words = core.q.mushaf_arabic(ar[(112, 1)])
    slide = work / "s.png"
    core.q.render_slide(words + " " + core.q.ayah_marker(1),
                        "Say, O Prophet, He is Allah, the One and Only.").save(slide)
    for size in ((1920, 1080), (1080, 1920)):
        out = work / f"out_{size[0]}.mp4"
        core.q.render_slide(words, "Say", size).save(slide)
        core.q.build(audio, [slide], [(0.0, total)], out, None,
                     progress=lambda f: None, size=size)
        got = core.q.audio_length(out)
        print("made", out.name, out.stat().st_size, "bytes,", got, "s")
        assert out.stat().st_size > 10000 and got > 3
    # a long recording: this many screens used to be too much for Windows
    many = 150
    long_audio = work / "long.wav"
    core.q.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                f"sine=frequency=330:duration={many}", str(long_audio)])
    core.q.render_slide(words, "Say", (640, 360)).save(slide)
    out = work / "it's long.mp4"                  # an awkward name on purpose
    core.q.build(long_audio, [slide] * many, [(float(i), i + 1.0) for i in range(many)],
                 out, None, progress=lambda f: None, size=(640, 360))
    got = core.q.audio_length(out)
    print("made a video with", many, "screens:", got, "s")
    assert abs(got - many) < 1
    # mosque echo mode: the same length, louder than silence, and it rings on
    import numpy as np
    import mosque_echo
    voice = work / "voice.wav"
    core.q.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                "sine=frequency=330:duration=2,apad=whole_dur=6", str(voice)])
    wet = mosque_echo.apply(core.q.FFMPEG, voice, work / "echo.flac", 6, hidden=core.q.HIDDEN)
    assert abs(core.q.audio_length(wet) - 6) < 0.05
    db = core.q.loudness(wet)
    after = float(np.mean(db[int(2.5 / core.q.HOP):int(3.0 / core.q.HOP)]))
    print("mosque echo half a second after the voice stops:", round(after), "dB")
    assert after > -70
    # one engine-only listen check: the model is not downloaded on GitHub
    print("listener ready here:", core.model_ready())
    print("SELFTEST OK")


def recordtest():
    """
    Run on GitHub: open the real window on a real Mac and Windows, and record a
    few seconds of pretend microphone and camera through the app's own recorder.
    """
    import threading
    if sys.platform == "win32":
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--use-fake-device-for-media-stream --use-fake-ui-for-media-stream "
            "--autoplay-policy=no-user-gesture-required")
    from qvm import core, native, server
    core.setup_engine()
    httpd, url = server.serve()
    import webview
    window = webview.create_window("recording test", url, width=1000, height=700)
    native.WINDOW = window
    result = {"ok": False}

    def go():
        try:
            window.events.loaded.wait(60)
            if sys.platform == "darwin":
                from PyObjCTools import AppHelper
                from webview.platforms.cocoa import BrowserView

                def pretend():
                    prefs = BrowserView.instances[window.uid].webview.configuration().preferences()
                    prefs.setValue_forKey_(True, "mockCaptureDevicesEnabled")
                    prefs.setValue_forKey_(False, "mockCaptureDevicesPromptEnabled")
                AppHelper.callAfter(pretend)
                time.sleep(1)
            print("window:", window.evaluate_js(
                "JSON.stringify([isSecureContext, !!navigator.mediaDevices, !!window.MediaRecorder, navigator.userAgent])"))
            for kind in ("audio", "video"):
                window.evaluate_js("""
                    window.__out = "";
                    (async () => {
                        const s = await app.recorder.open("KIND");
                        const t = await app.recorder.start(s, "KIND");
                        await new Promise((r) => setTimeout(r, 4000));
                        const d = await t.stop();
                        s.getTracks().forEach((x) => x.stop());
                        window.__out = JSON.stringify({ type: t.mimeType, ...d });
                    })().catch((e) => (window.__out = "FAILED " + e.name + ": " + e.message));
                    0""".replace("KIND", kind))
                out = ""
                for _ in range(120):
                    time.sleep(0.5)
                    out = window.evaluate_js("window.__out") or ""
                    if out:
                        break
                print(kind, out or "no answer")
                import json
                d = json.loads(out)
                assert d["duration"] > 2.5 and d["video"] == (kind == "video")
            result["ok"] = True
        except BaseException:
            import traceback
            traceback.print_exc()
        finally:
            window.destroy()

    threading.Timer(240, lambda: os._exit(3)).start()
    threading.Thread(target=go, daemon=True).start()
    webview.start()
    print("RECORDING OK" if result["ok"] else "RECORDING FAILED", flush=True)
    os._exit(0 if result["ok"] else 1)


def main():
    args = sys.argv[1:]
    here = Path(__file__).resolve().parent
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(here))
    if "--selftest" in args or "--recordtest" in args:
        # a built app may have no console, so the result also goes to a file
        log_path = os.environ.get("QVM_SELFTEST_LOG")
        if log_path or sys.stdout is None:
            log = open(log_path or "selftest.txt", "w", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = log
        try:
            if "--recordtest" in args:
                recordtest()
            selftest()
        except BaseException:
            import traceback
            traceback.print_exc()
            print("SELFTEST FAILED", flush=True)
            sys.exit(1)
        sys.exit(0)
    _quiet_console()
    from qvm import core, native, paths, server
    core.setup_engine()
    httpd, url = server.serve()
    if "--dev" in args or os.environ.get("QVM_DEV"):
        print("open", url, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return
    import webview
    from webview.dom import DOMEventHandler

    window = webview.create_window(paths.APP_NAME, url, width=1280, height=820,
                                   min_size=(1000, 680), background_color="#0e1311")
    native.WINDOW = window

    def on_drop(e):
        files = (e.get("dataTransfer") or {}).get("files") or []
        got = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if got:
            core.add_paths(got)
            try:
                window.evaluate_js("window.app && app.refresh()")
            except Exception:
                pass

    def nothing(e):
        pass

    def bind(win):
        try:
            win.dom.document.events.dragenter += DOMEventHandler(nothing, True, True)
            win.dom.document.events.dragover += DOMEventHandler(nothing, True, True, debounce=500)
            win.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception as e:                       # older systems: buttons still work
            print("drag and drop not available:", e)

    webview.start(bind, window)
    core.stop()


if __name__ == "__main__":
    main()
