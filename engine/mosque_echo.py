"""
Mosque echo mode: the sound @zizorecites makes in Audacity, done for you.

It copies the steps exactly:
    1. the recitation is duplicated into two tracks
    2. MAIN gets a small reverb, then a gentle compressor
    3. BACK gets a big reverb with hardly any plain voice - the mosque behind you
    4. the two are played together

The reverb is the one Audacity uses (from SoX). It always does the same thing to
every sound, so its whole effect can be worked out once and then applied in big
blocks, which is fast even for a long surah.
"""

import math
import re
import subprocess

RATE = 44100

# the numbers from the Audacity windows
MAIN = {"room": 70, "pre_delay": 30, "reverberance": 30, "damping": 35,
        "tone_low": 50, "tone_high": 100, "wet": -9, "dry": 0, "width": 100}
BACK = {"room": 95, "pre_delay": 40, "reverberance": 80, "damping": 35,
        "tone_low": 50, "tone_high": 100, "wet": -5, "dry": -20, "width": 100}
COMPRESSOR = {"threshold": -18.0, "makeup": 3.0, "knee": 5.0, "ratio": 2.0,
              "lookahead": 1.0, "attack": 10.0, "release": 100.0}

COMBS = (1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617)
ALLPASSES = (225, 341, 441, 556)
SPREAD = 12
HEADROOM = 0.25             # room to spare while the two tracks are added up


def _db(x):
    return 10 ** (x / 20)


def _wet_response(p, offset, rate, n):
    """What the echo does to a single click, as n samples (SoX's reverb)."""
    import numpy as np

    zi = np.exp(-2j * np.pi * np.arange(n // 2 + 1) / n)          # one sample of delay

    def later(samples):
        return np.exp(-2j * np.pi * ((np.arange(n // 2 + 1) * samples) % n) / n)

    def note(m):
        return 440.0 * 2 ** ((m - 69) / 12)

    scale = p["room"] / 100 * 0.9 + 0.1
    a = -1 / math.log(1 - 0.3)
    b = 100 / (math.log(1 - 0.98) * a + 1)
    feedback = 1 - math.exp((p["reverberance"] - b) / (a * b))
    damp = p["damping"] / 100 * 0.3 + 0.2
    r = rate / 44100

    total, side = 0, offset
    for length in COMBS:
        d = later(int(scale * r * (length + SPREAD * side) + 0.5))
        total = total + d / (1 - feedback * (1 - damp) * d / (1 - damp * zi))
        side = -side
    for length in ALLPASSES:
        d = later(int(r * (length + SPREAD * side) + 0.5))
        total = total * (d / (1 - 0.5 * d) - 1)
        side = -side

    low = -math.exp(-2 * math.pi * note(72 - p["tone_low"] / 100 * 48) / rate)
    total = total * ((1 - low) / 2) * (1 - zi) / (1 + low * zi)
    high = -math.exp(-2 * math.pi * note(72 + p["tone_high"] / 100 * 48) / rate)
    total = total * (1 + high) / (1 + high * zi)
    total = total * later(int(p["pre_delay"] / 1000 * rate + 0.5)) * _db(p["wet"]) * 0.015
    return np.fft.irfft(total, n)


def responses(p, channels, rate=RATE):
    """One response for a mono recording; near and far side for a stereo one."""
    import numpy as np

    n = 1 << 20                                   # about 24 seconds, long enough to die away
    if channels == 1:
        out = _wet_response(p, 0, rate, n)[None]
    else:
        depth = p["width"] / 100
        out = np.stack([_wet_response(p, 0, rate, n), _wet_response(p, depth, rate, n)])
    loud = np.flatnonzero(np.abs(out).max(axis=0) > np.abs(out).max() * 1e-5)
    return out[:, :int(loud[-1]) + 1]


class Reverb:
    """Applies one reverb to sound that arrives a block at a time."""

    def __init__(self, p, channels, block, amount=1.0):
        import numpy as np

        h = responses(p, channels) * amount
        self.size = 1
        while self.size < block + h.shape[1]:
            self.size *= 2
        self.h = np.fft.rfft(h, self.size)
        self.tail = np.zeros((channels, self.size))
        self.dry = _db(p["dry"])

    def __call__(self, x):
        import numpy as np

        n = x.shape[1]
        spec = np.fft.rfft(x, self.size)
        if x.shape[0] == 1:
            wet = spec * self.h[0]
        else:                                     # both sides ring in both ears
            both = (spec[0] + spec[1]) / 2
            wet = np.stack([both * self.h[0], both * self.h[1]])
        self.tail += np.fft.irfft(wet, self.size)
        out = self.tail[:, :n] + self.dry * x
        self.tail = np.concatenate([self.tail[:, n:], np.zeros((x.shape[0], n))], axis=1)
        return out


class Compressor:
    """Audacity's compressor: evens out the loud and quiet parts of the voice."""

    def __init__(self, p, rate=RATE):
        self.p = p
        self.state = 0.0
        self.ahead = max(1, int(p["lookahead"] / 1000 * rate))
        self.up = 1 - math.exp(-1 / (rate * p["attack"] / 1000))
        self.down = 1 - math.exp(-1 / (rate * p["release"] / 1000))
        self.held = self.held_gain = None

    def _gain(self, x):
        """How far to turn each sample down, in decibels."""
        import numpy as np

        p = self.p
        over = 20 * np.log10(np.abs(x).max(axis=0) + 1e-10) - p["threshold"]
        slope, half = 1 / p["ratio"] - 1, p["knee"] / 2
        want = np.where(over <= -half, 0.0, np.where(
            over > half, slope * over, 0.5 * slope * (over + half) ** 2 / max(1e-9, p["knee"])))
        s, up, down, out = self.state, self.up, self.down, []
        keep = out.append
        for w in want.tolist():
            d = w - s
            s += (up if d < 0 else down) * d
            keep(s)
        self.state = s
        return np.array(out)

    def __call__(self, x, last=False):
        """Gives back sound one moment late, so it can see loud parts coming."""
        import numpy as np

        g = self._gain(x) if x.shape[1] else np.zeros(0)
        if self.held is not None:
            x, g = np.concatenate([self.held, x], axis=1), np.concatenate([self.held_gain, g])
        n = x.shape[1] if last else max(0, x.shape[1] - self.ahead)
        padded = np.concatenate([g, np.zeros(self.ahead)])
        use = g[:n].copy()
        for k in range(1, self.ahead):            # ease into a loud part, just before it
            use = np.minimum(use, padded[k:k + n] * (1 - k / self.ahead))
        self.held, self.held_gain = x[:, n:], g[n:]
        return x[:, :n] * 10 ** ((use + self.p["makeup"]) / 20)


def one_microphone(ffmpeg, source, hidden):
    """A "stereo" recording from one microphone has the same voice on both sides."""
    def level(mix):
        out = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(source), "-map",
                              "0:a:0", "-af", f"pan=mono|c0={mix},volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", **hidden).stderr
        m = re.search(r"mean_volume: (-?[\d.]+) dB", out)
        return float(m.group(1)) if m else None

    same, apart = level("0.5*c0+0.5*c1"), level("0.5*c0-0.5*c1")
    return same is not None and apart is not None and apart < same - 35


def apply(ffmpeg, source, dest, total=None, progress=None, hidden=None, amount=1.0):
    """
    Read the sound of `source` (a recording or a video), add the mosque echo,
    and write it to `dest` (a .flac). Same length, so the words stay in time.
    amount: 1 is the echo from Audacity, 0.5 is half of it, 2 is double.
    """
    import numpy as np

    hidden = hidden or {}
    info = subprocess.run([ffmpeg, "-hide_banner", "-i", str(source)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", **hidden).stderr
    first = re.search(r"Audio:.*", info)
    if not first:
        raise SystemExit("There's no sound in this recording, so the mosque echo can't be added.")
    channels = 1 if re.search(r"\bmono\b|\b1 channels\b", first.group(0)) else 2
    if channels == 2 and one_microphone(ffmpeg, source, hidden):
        channels = 1                              # one track, the way Audacity shows it

    block = 1 << 19                               # about 12 seconds at a time
    main, back = Reverb(MAIN, channels, block, amount), Reverb(BACK, channels, block, amount)
    squeeze = Compressor(COMPRESSOR)
    rough = dest.with_name(dest.stem + "_mix.flac")
    reader = subprocess.Popen(
        [ffmpeg, "-v", "error", "-i", str(source), "-map", "0:a:0",
         "-af", "aresample=async=1:first_pts=0", "-ac", str(channels), "-ar", str(RATE),
         "-f", "f32le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL, **hidden)
    writer = subprocess.Popen(
        [ffmpeg, "-y", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", str(channels),
         "-i", "-", "-c:a", "flac", "-sample_fmt", "s32", str(rough)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **hidden)
    peak, done, waiting = 0.0, 0, np.zeros((channels, 0))
    finished = False
    try:
        while True:
            raw = reader.stdout.read(block * channels * 4)
            raw = raw[:len(raw) // (4 * channels) * (4 * channels)]
            last = len(raw) < block * channels * 4
            x = np.frombuffer(raw, dtype="<f4").astype(np.float64).reshape(-1, channels).T
            waiting = np.concatenate([waiting, back(x)], axis=1) if x.shape[1] else waiting
            front = squeeze(main(x) if x.shape[1] else x, last=last)
            n = front.shape[1]
            mix = front + waiting[:, :n]
            waiting = waiting[:, n:]
            if n:
                peak = max(peak, float(np.abs(mix).max()))
                writer.stdin.write((mix * HEADROOM).T.astype("<f4").tobytes())
            done += x.shape[1]
            if progress and total:
                progress(min(1.0, done / RATE / total))
            if last:
                break
        finished = True
    except OSError as e:
        raise SystemExit("The mosque echo couldn't be added (the disk may be full).") from e
    finally:
        if not finished:                          # Stop was pressed, or it broke
            reader.kill()
            writer.kill()
        reader.stdout.close()
        try:
            writer.stdin.close()
        except OSError:
            pass
        reader.wait()
        writer.wait()
    if reader.returncode or writer.returncode or not done:
        raise SystemExit("The mosque echo couldn't be added to this recording.")

    # Two tracks together can be too loud and crackle. Only those loudest moments are
    # held back; turning everything down made the echo weaker than in Audacity.
    sound = f"volume={1 / HEADROOM:.6f}:precision=double"
    if peak > 0.97:
        sound += ",alimiter=limit=0.97:attack=3:release=60:level=false:latency=true"
    res = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(rough),
                          "-af", sound, "-c:a", "flac",
                          "-sample_fmt", "s32", str(dest)], capture_output=True, **hidden)
    rough.unlink(missing_ok=True)
    if res.returncode:
        raise SystemExit("The mosque echo couldn't be added to this recording.")
    return dest
