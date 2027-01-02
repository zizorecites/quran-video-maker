"""
Does the app really split a recitation the way it was recited?

Runs on GitHub with the real listener and slow recitations of An'am 36-38. It
also builds the hard case: stop at "أَن يُنَزِّلَ ءَايَةٗ", take a breath, go back to
"أَن" and carry on to the end of the ayah in one go. That must be one repeat.
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QVM_HOME", str(Path(tempfile.gettempdir()) / "qvm-listen"))

import numpy as np                      # noqa: E402
from qvm import core                    # noqa: E402

core.setup_engine()
import listen                           # noqa: E402
q = core.q
RATE = 16000
RECITERS = ["Minshawy_Mujawwad_192kbps", "Husary_128kbps_Mujawwad", "Abdul_Basit_Mujawwad_128kbps"]
work = Path(tempfile.mkdtemp())
ar, en, _ = core.quran()
bad = []


def note(title, text, kind="notice"):
    print(f"\n### {title}\n{text}", flush=True)
    print(f"::{kind} title={title}::" + text[-3400:].replace("%", "%25").replace("\n", "%0A"), flush=True)


def save(name, sound):
    f = work / name
    subprocess.run([q.FFMPEG, "-y", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1",
                    "-i", "-", str(f)], input=sound.astype("<f4").tobytes(), check=True)
    return f


def split(title, sound, first, last, rule):
    f = save(title.replace(" ", "_") + ".wav", sound)
    total = q.audio_length(f)
    db = q.loudness(f)
    b, e = q.speech_bounds(db, total)
    info = {}
    parts = q.build_parts_heard(f, [(6, a) for a in range(first, last + 1)], ar, en, db, total,
                                info=info)
    lines = [f"{total:.0f}s, soft spots {[round(t, 1) for t in q.strong_breaths(db, b, e)]}, "
             f"real breaths {[round(t, 1) for t in q.real_breaths(db, b, e)]}",
             "quiet for " + " ".join(f"{t:.0f}:{q.breath_check(db, b, e).quiet_for(t):.2f}"
                                     for t in q.strong_breaths(db, b, e))]
    reach = -1
    for p in parts:
        again = " REPEAT" if p["lo"] <= reach else ""
        reach = max(reach, p["hi"])
        lines.append(f"{p['start']:6.1f}  {p['lo']}-{p['hi']}{again}  {p['arabic']}")
    lines.append("heard: " + " ".join(h["word"] for h in info["heard"]))
    wrong = rule(parts)
    if wrong:
        bad.append(title)
        lines.insert(0, "WRONG: " + wrong)
    note(title, "\n".join(lines), "error" if wrong else "notice")


def repeats(parts):
    reach, out = -1, []
    for p in parts:
        if p["lo"] <= reach:
            out.append((p["lo"], p["hi"]))
        reach = max(reach, p["hi"])
    return out


core.download_model()
while core.SETUP["downloading"]:
    time.sleep(2)
if core.SETUP["error"]:
    sys.exit("could not get the listener: " + core.SETUP["error"])

quiet = np.random.default_rng(0).normal(0, 1e-4, int(0.9 * RATE)).astype(np.float32)
for who in RECITERS:
    ayah = {}
    # this reciter really does say these again (by first word)
    really_repeats = {17, 29, 41} if "Minshawy" in who else set()
    try:
        for a in (36, 37, 38):
            f = work / f"{who}{a}.mp3"
            req = urllib.request.Request(f"https://everyayah.com/data/{who}/006{a:03d}.mp3",
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60, context=core._ssl_context()) as r:
                f.write_bytes(r.read())
            ayah[a] = listen.load_sound(f)
    except OSError as e:
        note(who, f"could not download it: {e}", "warning")
        continue

    def plain_rule(parts):
        lone = [p["arabic"] for p in parts if p["hi"] == p["lo"]]
        if lone:
            return f"a screen with one word: {lone}"
        extra = [r for r in repeats(parts) if r[0] not in really_repeats]
        return f"repeats that were never said: {extra}" if extra else None
    split(f"{who} 36-38", np.concatenate([ayah[36], quiet, ayah[37], quiet, ayah[38]]), 36, 38,
          plain_rule)

    # where "أَن" starts and "ءَايَةٗ" ends, in this recording
    words = q.mushaf_arabic(ar[(6, 37)]).split()
    f = save("find.wav", ayah[37])
    heard = listen.transcribe(f, fresh=True)
    where = listen.align(heard, words)
    at = {j: h for h, j in zip(heard, where) if j is not None}
    if 11 not in at or 15 not in at:
        note(who + " repeat", "could not find the words to build it: "
             + " ".join(h["word"] for h in heard), "warning")
        continue
    x = ayah[37]
    go_back, stop = int((at[11]["end"] - 0.05) * RATE), int((at[15]["start"]) * RATE)
    first_go = x[:stop].copy()
    first_go[-800:] *= np.linspace(1, 0, 800)
    again = x[go_back:].copy()
    again[:800] *= np.linspace(0, 1, 800)

    def repeat_rule(parts):
        r = repeats(parts)
        if len(r) != 1 + (17 in really_repeats):
            return f"wrong number of repeats: {r}"
        # (a bit of the word before can be left in by how this test is put together)
        return None if r[-1] in ((12, 18), (11, 18)) else f"the last one should be 12-18: {r}"
    split(f"{who} with your repeat", np.concatenate([first_go, quiet, again]), 37, 37, repeat_rule)

print("\nALL GOOD" if not bad else f"\nWRONG: {bad}")
sys.exit(1 if bad else 0)
