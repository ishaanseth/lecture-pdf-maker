"""Lecture video -> notes PDF. The processing engine behind app.py (no UI here).

Pipeline: download (<=720p, video only) -> decode at 1 fps / 320 px gray -> auto-configure
(board polarity, static toolbars/logos) -> page detection on temporal-median ink -> dedupe
and non-board filtering -> instructor removal (MediaPipe person mask) at full res -> PDF.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass

import cv2
import img2pdf
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SMALL_W, SMALL_H = 320, 180
MODEL_NAME = "selfie_multiclass_256x256.tflite"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/"
             "selfie_multiclass_256x256/float32/latest/" + MODEL_NAME)
# VP9 / H.264 decode fast on any CPU; AV1 only as a last resort.
VIDEO_FORMAT = ("bv*[height<=720][vcodec^=vp9]/bv*[height<=720][vcodec^=vp09]/"
                "bv*[height<=720][vcodec^=avc1]/bv*[height<=720]/b[height<=720]")

_FLAGS = 0
if os.name == "nt":  # no console windows, and stay out of the way of whatever else is running
    _FLAGS = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


FFMPEG = ffmpeg_exe()


class Cancelled(Exception):
    pass


class FriendlyError(Exception):
    """An error whose message is fit to show the user as-is."""


@dataclass
class Settings:
    light_on_dark: bool = True
    window: int = 7            # frames in the temporal median
    spacing: int = 3           # seconds between them
    drop_ratio: float = 0.45   # cut when ink falls this far below the page peak
    change_ratio: float = 0.5  # cut when this share of the old ink vanished
    gain_ratio: float = 0.6    # cut when this share of the current ink is new
    sustain: int = 5           # seconds a cut condition must hold
    min_page: int = 20
    min_ink: float = 0.02
    ssim_dup: float = 0.92
    contain: float = 0.9
    c: float = 20              # adaptive threshold offset
    block: int = 15
    mask_frames: int = 20
    mask_spacing: int = 2
    mask_dilate: int = 24
    mask_thresh: float = 0.3
    mask_latest: int = 3
    bg_tolerance: float = 45   # page background this far from the board's = not a board


def mmss(t):
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


# ---------------------------------------------------------------- ffmpeg helpers
def probe(video):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", video], capture_output=True, text=True,
                       errors="replace", creationflags=_FLAGS)
    d = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    v = re.search(r"Video: (\w+).*?[ ,](\d{2,5})x(\d{2,5})[ ,\[]", r.stderr)
    if not d or not v:
        raise FriendlyError("Couldn't read the downloaded video.")
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    return int(v.group(2)), int(v.group(3)), dur


def ink_mask(gray, light_on_dark, block, c):
    if light_on_dark:
        return cv2.adaptiveThreshold(gray, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, -c)
    return cv2.adaptiveThreshold(gray, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, c)


def window_idx(t, window, spacing):
    return [t - k * spacing for k in range(window) if t - k * spacing >= 0]


def ssim(a, b):
    a, b = a.astype(np.float32), b.astype(np.float32)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2

    def blur(x):
        return cv2.GaussianBlur(x, (7, 7), 1.5)
    ma, mb = blur(a), blur(b)
    va, vb, cov = blur(a * a) - ma * ma, blur(b * b) - mb * mb, blur(a * b) - ma * mb
    m = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(m.mean())


class Masks:
    """Bit-packed per-frame ink masks; masks[t] returns a uint8 0/1 array."""

    def __init__(self, packed, w):
        self.packed, self.w = packed, w

    def __getitem__(self, t):
        return np.unpackbits(self.packed[t], axis=1, count=self.w)


class PersonMasker:
    """MediaPipe multiclass selfie segmenter -> dilated 'person' mask at full res."""

    def __init__(self, model, dilate_px, thresh):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        self.mp = mp
        opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=model),
                                            output_confidence_masks=True, output_category_mask=False)
        self.seg = vision.ImageSegmenter.create_from_options(opts)
        self.kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * dilate_px + 1, 2 * dilate_px + 1))
        self.thresh = thresh

    def __call__(self, bgr):
        h, w = bgr.shape[:2]
        small = cv2.cvtColor(cv2.resize(bgr, (640, int(640 * h / w)), interpolation=cv2.INTER_AREA),
                             cv2.COLOR_BGR2RGB)
        res = self.seg.segment(self.mp.Image(image_format=self.mp.ImageFormat.SRGB,
                                             data=np.ascontiguousarray(small)))
        person = 1 - np.squeeze(res.confidence_masks[0].numpy_view())  # class 0 = background
        m = cv2.resize((person > self.thresh).astype(np.uint8), (w, h), interpolation=cv2.INTER_LINEAR)
        return cv2.dilate(m, self.kern).astype(bool)

    def close(self):
        self.seg.close()


def unoccluded_composite(frames, masks, latest_k):
    """Per pixel: median of the latest `latest_k` frames where the person isn't covering it.
    Pixels covered in every frame fall back to the plain temporal median."""
    import warnings
    frames, masks = frames[::-1], masks[::-1]  # newest first
    free = ~masks
    use = free & (np.cumsum(free, axis=0) <= latest_k)
    f = frames.astype(np.float32)
    f[~use] = np.nan
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = np.nanmedian(f, axis=0)
    never = ~free.any(axis=0)
    out[never] = np.median(frames[:, never], axis=0)
    return np.nan_to_num(out).astype(np.uint8)


def _font(size, bold=False):
    for name in (["seguisb.ttf", "segoeuib.ttf"] if bold else ["segoeui.ttf"]) + ["arial.ttf", "DejaVuSans.ttf"]:
        for d in ("C:/Windows/Fonts", "/Library/Fonts", "/System/Library/Fonts/Supplemental",
                  "/usr/share/fonts/truetype/dejavu"):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def safe_filename(s):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", s or "Lecture notes")
    s = re.sub(r"\s+", " ", s).strip(" .")[:110]
    return s or "Lecture notes"


# ---------------------------------------------------------------- the job
class Job:
    """One link -> one PDF. Call run() in a worker thread; cancel() from anywhere."""

    STAGES = [  # (key, label, start %, end %)
        ("lookup", "Looking up the video", 0, 2),
        ("download", "Downloading the lecture", 2, 30),
        ("decode", "Watching the lecture", 30, 55),
        ("detect", "Finding every board", 55, 62),
        ("export", "Erasing the teacher from each page", 62, 97),
        ("pdf", "Putting your PDF together", 97, 100),
    ]

    def __init__(self, url, out_dir, on_progress=None, settings=None, test_seconds=None, name=None):
        self.url = url.strip()
        self.out_dir = out_dir
        self.name = name  # PDF file name (without .pdf); default: the video title
        self.on_progress = on_progress or (lambda d: None)
        self.s = settings
        self.test_seconds = test_seconds  # dev only: process just the first N seconds
        self._cancel = threading.Event()
        self._proc = None
        self._t0 = None
        self._stage = None
        self.work = None

    # ---- progress / cancel
    def cancel(self):
        self._cancel.set()
        p = self._proc
        if p and p.poll() is None:
            p.kill()

    def _check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def _progress(self, key, frac, detail="", **extra):
        self._check()
        _, label, a, b = next(s for s in self.STAGES if s[0] == key)
        pct = a + (b - a) * max(0.0, min(1.0, frac))
        eta = None
        el = time.time() - self._t0
        if pct > 3 and el > 20:
            eta = el * (100 - pct) / pct
        self.on_progress({"pct": round(pct, 2), "stage": label, "detail": detail, "eta": eta, **extra})

    # ---- main
    def run(self):
        self._t0 = time.time()
        _lower_priority()
        self.work = tempfile.mkdtemp(prefix="lecture-pdf-")
        frames = valid = pages = masks = kept = None
        try:
            info = self._lookup()
            video = self._download(info)
            W, H, dur = probe(video)
            frames = self._decode(video, dur)
            self._check()
            s, valid, board_bg = self._auto_config(frames)
            pages, masks = self._detect(frames, valid, s)
            kept = self._dedupe(pages, frames, masks, valid, s, board_bg)
            if not kept:
                raise FriendlyError("I couldn't find any board or slide pages in this video. "
                                    "It works best on blackboard, whiteboard or slide lectures.")
            imgs = self._export(video, kept, W, H, s)
            pdf = self._make_pdf(info, kept, imgs)
            return {"pdf": pdf, "pages": len(imgs), "title": info.get("title") or "",
                    "seconds": round(time.time() - self._t0), "thumb": _thumb(imgs[0][0]) if imgs else None}
        finally:
            # frames.npy is memory-mapped; Windows won't delete it until every view of it is released
            frames = valid = pages = masks = kept = None  # noqa: F841
            _remove_dir(self.work)

    # ---- stages
    def _ydl_opts(self, **extra):
        opts = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
                "ffmpeg_location": FFMPEG, "logger": _QuietLogger()}
        opts.update(extra)
        return opts

    def _lookup(self):
        import yt_dlp
        self._progress("lookup", 0.1, "")
        if not re.match(r"https?://", self.url):
            raise FriendlyError("That doesn't look like a link. Paste the full YouTube URL.")
        try:
            with yt_dlp.YoutubeDL(self._ydl_opts()) as y:
                info = y.extract_info(self.url, download=False)
        except Exception as e:
            raise FriendlyError(_explain_ytdlp(e))
        if info.get("_type") == "playlist":
            raise FriendlyError("That's a playlist link. Paste the link of a single video.")
        if info.get("is_live"):
            raise FriendlyError("This video is live right now. Try again once the stream has ended.")
        self._progress("lookup", 1, info.get("title") or "")
        return info

    def _download(self, info):
        import yt_dlp
        total_hint = info.get("filesize") or info.get("filesize_approx") or 0
        free = shutil.disk_usage(self.work).free
        if total_hint and free < total_hint * 1.3 + 3e9:
            raise FriendlyError(f"Not enough free disk space. This lecture needs about "
                                f"{(total_hint * 1.3 + 3e9) / 1e9:.0f} GB free while it's being processed.")

        def hook(d):
            if self._cancel.is_set():
                raise Cancelled()
            if d.get("status") == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                got = d.get("downloaded_bytes") or 0
                frac = got / tot if tot else 0
                sp = d.get("speed") or 0
                det = f"{got / 2**20:.0f} / {tot / 2**20:.0f} MB" if tot else f"{got / 2**20:.0f} MB"
                if sp:
                    det += f"  ·  {sp / 2**20:.1f} MB/s"
                self._progress("download", frac, det)

        opts = self._ydl_opts(format=VIDEO_FORMAT, outtmpl=os.path.join(self.work, "video.%(ext)s"),
                              progress_hooks=[hook], retries=10, fragment_retries=10)
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([self.url])
        except Cancelled:
            raise
        except Exception as e:
            if self._cancel.is_set():
                raise Cancelled()
            raise FriendlyError(_explain_ytdlp(e))
        vids = [os.path.join(self.work, f) for f in os.listdir(self.work)
                if f.startswith("video.") and not f.endswith((".part", ".ytdl"))]
        if not vids:
            raise FriendlyError("The download didn't finish. Check your internet and try again.")
        self._progress("download", 1, "")
        if self.test_seconds:  # dev only: keep just the start of the lecture
            cut = os.path.join(self.work, "cut" + os.path.splitext(vids[0])[1])
            subprocess.run([FFMPEG, "-v", "error", "-i", vids[0], "-t", str(self.test_seconds), "-c", "copy", cut],
                           creationflags=_FLAGS, check=True)
            return cut
        return vids[0]

    def _decode(self, video, dur):
        n_est = int(dur) + 2
        vf = f"fps=1,scale={SMALL_W}:{SMALL_H}:flags=area,format=gray"
        fs = SMALL_W * SMALL_H
        path = os.path.join(self.work, "frames.npy")
        for hw in (["-hwaccel", "auto"], []):
            buf = np.lib.format.open_memmap(path, mode="w+", dtype=np.uint8, shape=(n_est, SMALL_H, SMALL_W))
            cmd = [FFMPEG, "-v", "error", *hw, "-i", video, "-an", "-vf", vf,
                   "-f", "rawvideo", "-pix_fmt", "gray", "-"]
            self._proc = p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              creationflags=_FLAGS)
            n = 0
            while True:
                b = p.stdout.read(fs)
                if len(b) < fs:
                    break
                if n < n_est:
                    buf[n] = np.frombuffer(b, np.uint8).reshape(SMALL_H, SMALL_W)
                n += 1
                if n % 30 == 0:
                    self._progress("decode", n / n_est, f"{mmss(n)} of {mmss(dur)}")
            p.wait()
            self._proc = None
            self._check()
            if p.returncode == 0 and n >= 0.97 * dur - 3:
                self._progress("decode", 1, "")
                return buf[:min(n, n_est)]
            del buf  # hardware decoding failed part-way: retry on the CPU
        raise FriendlyError("Couldn't read the downloaded video.")

    def _auto_config(self, frames):
        """Board polarity, the board's background level, and a mask of static UI chrome."""
        n = len(frames)
        idx = np.linspace(0, n - 1, min(240, n)).astype(int)
        meds = np.array([np.median(frames[i]) for i in idx])
        board_bg = float(np.median(meds))
        light = board_bg < 128
        if light:
            s = self.s or Settings()
        else:  # white boards: the instructor's dark clothes read as ink, so be stricter
            s = self.s or Settings(light_on_dark=False, window=9, spacing=5, sustain=8,
                                   change_ratio=0.65, gain_ratio=0.75, contain=0.75)
        freq = np.zeros((SMALL_H, SMALL_W), np.float32)
        for i in idx:
            freq += ink_mask(np.ascontiguousarray(frames[i]), s.light_on_dark, s.block, s.c)
        freq /= len(idx)
        static = cv2.dilate((freq > 0.85).astype(np.uint8), np.ones((5, 5), np.uint8))
        valid = 1 - static
        valid[:2, :] = valid[-2:, :] = 0
        valid[:, :2] = valid[:, -2:] = 0
        return s, valid.astype(np.uint8), board_bg

    def _detect(self, frames, valid, s):
        n = len(frames)
        nvalid = max(int(valid.sum()), 1)
        kern = np.ones((3, 3), np.uint8)
        raw_ink = np.empty(n, np.float32)
        comp_ink = np.empty(n, np.float32)
        packed = np.empty((n, SMALL_H, (SMALL_W + 7) // 8), np.uint8)
        masks = Masks(packed, SMALL_W)
        for t in range(n):
            f = np.ascontiguousarray(frames[t])
            raw_ink[t] = (ink_mask(f, s.light_on_dark, s.block, s.c) & valid).sum() / nvalid
            idx = window_idx(t, s.window, s.spacing)
            comp = np.median(frames[idx], axis=0).astype(np.uint8) if len(idx) > 1 else f
            m = ink_mask(comp, s.light_on_dark, s.block, s.c) & valid
            packed[t] = np.packbits(m, axis=1)
            comp_ink[t] = m.sum() / nvalid
            if t % 120 == 0:
                self._progress("detect", 0.85 * t / n)

        # Compare each composite with one built from entirely different frames (lag = window span + 1):
        # writing only ever adds ink, an erase / slide change removes most of it, a new slide adds lots.
        span = (s.window - 1) * s.spacing
        lag = span + 1
        lost = np.zeros(n, np.float32)
        gained = np.zeros(n, np.float32)
        for t in range(lag, n):
            prev, cur = masks[t - lag], masks[t]
            ps, cs = prev.sum(), cur.sum()
            if ps > s.min_ink * nvalid:
                lost[t] = (prev & (1 - cv2.dilate(cur, kern))).sum() / ps
            if cs > s.min_ink * nvalid:
                gained[t] = (cur & (1 - cv2.dilate(prev, kern))).sum() / cs
        self._progress("detect", 0.95)

        cuts = []
        start, peak = 0, comp_ink[0]
        t = 1
        while t < n:
            hold = slice(t, min(n, t + s.sustain))
            changed = bool(np.all(lost[hold] > s.change_ratio)) or bool(np.all(gained[hold] > s.gain_ratio))
            drop = peak > s.min_ink and bool(np.all(comp_ink[hold] < (1 - s.drop_ratio) * peak))
            if (changed or drop) and t - start >= s.min_page:
                cuts.append((start, t))
                start = t
                t += lag
                peak = comp_ink[min(t, n - 1)]
                continue
            peak = max(peak, comp_ink[t])
            t += 1
        cuts.append((start, n))

        pages = []
        for (st, d) in cuts:
            if d >= n:
                best = st + int(np.argmax(comp_ink[st:d]))
            else:  # the composite flips ~span/2 s after the real clear: find it in the raw series
                lo = max(st + 1, d - span - 3)
                best_T, best_score = d, -1e9
                for T in range(lo, d + 1):
                    sc = np.median(raw_ink[max(st, T - 3):T]) - np.median(raw_ink[T:min(n, T + 3)])
                    if sc > best_score:
                        best_score, best_T = sc, T
                best = max(st, best_T - 1)
                m_i = st + int(np.argmax(comp_ink[st:best + 1]))
                if comp_ink[m_i] > comp_ink[best] * 1.15:
                    best = m_i
            pages.append(dict(start=int(st), end=int(d), t=int(best), ink=float(comp_ink[best])))
        self._progress("detect", 1)
        return pages, masks

    def _dedupe(self, pages, frames, masks, valid, s, board_bg):
        kern = np.ones((5, 5), np.uint8)
        kept = []
        for p in pages:
            if p["ink"] < s.min_ink:
                continue
            p["comp"] = np.median(frames[window_idx(p["t"], s.window, s.spacing)], axis=0).astype(np.uint8)
            if abs(float(np.median(p["comp"][valid > 0])) - board_bg) > s.bg_tolerance:
                continue  # title card / promo / break screen, not the board
            if kept:
                q = kept[-1]
                mp, mq = masks[p["t"]], masks[q["t"]]
                sim = ssim(p["comp"], q["comp"])
                q_in_p = (mq & cv2.dilate(mp, kern)).sum() / max(mq.sum(), 1)
                p_in_q = (mp & cv2.dilate(mq, kern)).sum() / max(mp.sum(), 1)
                if sim > s.ssim_dup or (q_in_p > s.contain and p_in_q > s.contain):
                    if p["ink"] > q["ink"]:
                        kept[-1] = p
                    continue
                if q_in_p > s.contain:
                    kept[-1] = p
                    continue
                if p_in_q > s.contain:
                    continue
            kept.append(p)
        return kept

    def _grab_clip(self, video, t0, n, spacing, w, h):
        for hw in (["-hwaccel", "auto"], []):
            cmd = [FFMPEG, "-v", "error", *hw, "-ss", f"{max(t0, 0)}", "-i", video,
                   "-t", f"{(n - 1) * spacing + 0.5}", "-an", "-vf", f"fps=1/{spacing}",
                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
            self._proc = p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              creationflags=_FLAGS)
            b = p.stdout.read()
            p.wait()
            self._proc = None
            self._check()
            k = len(b) // (w * h * 3)
            if k:
                return np.frombuffer(b[:k * w * h * 3], np.uint8).reshape(k, h, w, 3)
        return np.zeros((0, h, w, 3), np.uint8)

    def _export(self, video, kept, W, H, s):
        model = resource_path("models", MODEL_NAME)
        if not os.path.exists(model):
            model = os.path.join(os.path.expanduser("~"), ".cache", "lecture-pdf", MODEL_NAME)
            if not os.path.exists(model):
                os.makedirs(os.path.dirname(model), exist_ok=True)
                urllib.request.urlretrieve(MODEL_URL, model)
        masker = PersonMasker(model, s.mask_dilate, s.mask_thresh)
        span = (s.window - 1) * s.spacing
        out = []
        try:
            for i, p in enumerate(kept):
                self._progress("export", i / len(kept), f"page {i + 1} of {len(kept)}", done=len(out), total=len(kept))
                lo = max(0, p["start"] - span // 2)
                n = max(1, min(s.mask_frames, (p["t"] - lo) // s.mask_spacing + 1))
                fr = self._grab_clip(video, p["t"] - (n - 1) * s.mask_spacing, n, s.mask_spacing, W, H)
                if len(fr) == 0:
                    continue
                ms = np.stack([masker(f) for f in fr])
                img = unoccluded_composite(fr, ms, s.mask_latest)
                path = os.path.join(self.work, f"page_{i + 1:03d}.jpg")
                cv2.imwrite(path, img, [cv2.IMWRITE_JPEG_QUALITY, 92])
                out.append((path, p))
                self._progress("export", (i + 1) / len(kept), f"page {min(i + 2, len(kept))} of {len(kept)}",
                               done=len(out), total=len(kept))
        finally:
            masker.close()
        self._progress("export", 1, "")
        return out

    def _make_pdf(self, info, kept, imgs):
        self._progress("pdf", 0.1)
        title = info.get("title") or "Lecture notes"
        url = info.get("webpage_url") or self.url
        pages = []
        for k, (path, p) in enumerate(imgs, 1):
            im = Image.open(path).convert("RGB")
            _stamp(im, f"{k}  ·  {mmss(p['t'])}")
            pages.append((im, p))
        covers = _cover_pages(title, url, [(k, p["t"]) for k, (_, p) in enumerate(pages, 1)],
                              pages[0][0].size if pages else (1280, 720))
        blobs = []
        for im in covers + [im for im, _ in pages]:
            path = os.path.join(self.work, f"pdf_{len(blobs):04d}.jpg")
            im.save(path, quality=90)
            blobs.append(path)
        os.makedirs(self.out_dir, exist_ok=True)
        base = os.path.join(self.out_dir, safe_filename(self.name or title))
        dst, k = base + ".pdf", 2
        while os.path.exists(dst):
            dst, k = f"{base} ({k}).pdf", k + 1
        with open(dst, "wb") as f:
            f.write(img2pdf.convert(blobs, title=title, author="Lecture PDF Maker"))
        self._progress("pdf", 1, "")
        return dst


def _thumb(path, width=360):
    """Small JPEG data-URL of a page, for the preview on the done screen."""
    import base64
    import io
    im = Image.open(path).convert("RGB")
    im.thumbnail((width, width))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _stamp(im, text):
    """Small 'page · timestamp' pill in the bottom-right corner."""
    d = ImageDraw.Draw(im, "RGBA")
    f = _font(max(14, im.width // 70), bold=True)
    w = d.textlength(text, font=f)
    x1, y1 = im.width - 14, im.height - 12
    x0, y0 = x1 - w - 26, y1 - f.size - 14
    d.rounded_rectangle([x0, y0, x1, y1], radius=(y1 - y0) // 2, fill=(234, 245, 255, 215))
    d.text((x0 + 13, y0 + 5), text, font=f, fill=(45, 91, 136, 255))


def _cover_pages(title, url, index, size):
    """Cover with title, link and a page -> timestamp index (continues on more pages if long)."""
    W, H = size
    bg, ink, soft = (234, 245, 255), (45, 91, 136), (110, 145, 180)
    ft, fm, fi, fs = _font(W // 26, bold=True), _font(W // 60), _font(W // 66, bold=True), _font(W // 80)
    per_col_y0 = int(H * 0.40)
    row_h = int(fi.size * 1.75)
    rows = max(1, (H - per_col_y0 - 50) // row_h)
    cols = 6
    per_page = rows * cols
    chunks = [index[i:i + per_page] for i in range(0, len(index), per_page)] or [[]]
    pages = []
    for ci, chunk in enumerate(chunks):
        im = Image.new("RGB", (W, H), bg)
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([30, 30, W - 30, H - 30], radius=36, fill=(255, 255, 255))
        y = 70
        if ci == 0:
            words, line, lines = title.split(), "", []
            for wd in words:
                if d.textlength(line + " " + wd, font=ft) > W - 160 and line:
                    lines.append(line)
                    line = wd
                else:
                    line = (line + " " + wd).strip()
            lines.append(line)
            for ln in lines[:3]:
                d.text((80, y), ln, font=ft, fill=ink)
                y += int(ft.size * 1.25)
            d.text((80, y + 6), f"{len(index)} pages  ·  {url}", font=fm, fill=soft)
        else:
            d.text((80, y), "Page index (continued)", font=ft, fill=ink)
        y0 = per_col_y0 if ci == 0 else int(H * 0.22)
        d.text((80, y0 - row_h - 4), "page  →  time in the video", font=fs, fill=soft)
        colw = (W - 160) // cols
        for j, (k, t) in enumerate(chunk):
            cx, cy = 80 + (j // rows) * colw, y0 + (j % rows) * row_h
            d.text((cx, cy), f"{k:>3}", font=fi, fill=ink)
            d.text((cx + int(fi.size * 2.6), cy + 2), mmss(t), font=fs, fill=soft)
        d.text((W - 80, H - 62), "made with Lecture PDF Maker", font=fs, fill=soft, anchor="ra")
        pages.append(im)
    return pages


def _remove_dir(path):
    import gc
    for attempt in range(6):
        gc.collect()
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.5)


def _lower_priority():
    """Run the heavy work below normal priority so the laptop stays usable (Windows only)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
        except Exception:
            pass


# ---------------------------------------------------------------- playlists
def is_playlist_url(url):
    """A playlist's own page (youtube.com/playlist?list=...). A watch link that merely carries
    &list= is treated as that one video, which is what people usually mean."""
    return bool(re.match(r"https?://(www\.|m\.|music\.)?youtube\.com/playlist\?", url.strip(), re.I)
                and "list=" in url)


class Batch:
    """A whole playlist, one video after another (never in parallel, to go easy on the CPU).
    PDFs go into a folder named after the playlist, numbered in playlist order. Videos that
    already have a PDF there are skipped, so a cancelled batch picks up where it stopped."""

    def __init__(self, url, out_dir, on_progress=None):
        self.url = url.strip()
        self.out_dir = out_dir
        self.on_progress = on_progress or (lambda d: None)
        self._cancel = threading.Event()
        self.job = None

    def cancel(self):
        self._cancel.set()
        if self.job:
            self.job.cancel()

    def _list(self):
        import yt_dlp
        self.on_progress({"pct": 0, "stage": "Reading the playlist", "detail": "", "eta": None})
        opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "logger": _QuietLogger()}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info(self.url, download=False)
        except Exception as e:
            raise FriendlyError(_explain_ytdlp(e).replace("this video", "this playlist").replace("This video", "This playlist"))
        vids = []
        for e in info.get("entries") or []:
            if not e or e.get("title") in ("[Private video]", "[Deleted video]") or e.get("live_status") == "is_upcoming":
                continue
            u = e.get("url") or ""
            if not u.startswith("http"):
                u = "https://www.youtube.com/watch?v=" + (e.get("id") or u)
            vids.append({"url": u, "title": e.get("title") or "Lecture", "dur": e.get("duration") or 0})
        if not vids:
            raise FriendlyError("This playlist has no videos I can open (they may be private or deleted).")
        return info.get("title") or "Playlist", vids

    def run(self):
        t0 = time.time()
        title, vids = self._list()
        folder = os.path.join(self.out_dir, safe_filename(title))
        os.makedirs(folder, exist_ok=True)
        n, width = len(vids), max(2, len(str(len(vids))))
        avg = sum(v["dur"] for v in vids) / max(1, sum(1 for v in vids if v["dur"])) or 3600
        weight = [v["dur"] or avg for v in vids]
        made, skipped, failed, pages, thumb, last_pdf = 0, 0, [], 0, None, None
        todo = []
        for i, v in enumerate(vids):
            v["name"] = f"{i + 1:0{width}d} - {v['title']}"
            if os.path.exists(os.path.join(folder, safe_filename(v["name"]) + ".pdf")):
                skipped += 1
            else:
                todo.append(i)
        total_w = sum(weight[i] for i in todo) or 1
        done_w, work_t0 = 0.0, time.time()
        for k, i in enumerate(todo):
            if self._cancel.is_set():
                raise Cancelled()
            v = vids[i]
            info = {"i": i + 1, "n": n, "k": k + 1, "todo": len(todo), "title": v["title"],
                    "made": made, "failed": len(failed), "skipped": skipped}

            def relay(d, v=v, i=i, info=info):
                frac = (done_w + weight[i] * d.get("pct", 0) / 100) / total_w
                el = time.time() - work_t0
                d = dict(d, batch=dict(info, pct=round(frac * 100, 2)),
                         eta=el * (1 - frac) / frac if frac > .02 and el > 30 else None)
                self.on_progress(d)

            self.job = Job(v["url"], folder, relay, name=v["name"])
            try:
                r = self.job.run()
                made += 1
                pages += r["pages"]
                thumb, last_pdf = r.get("thumb") or thumb, r["pdf"]
            except Cancelled:
                raise
            except FriendlyError as e:
                failed.append({"title": v["title"], "error": str(e)})
            except Exception as e:
                failed.append({"title": v["title"], "error": f"Something went wrong ({type(e).__name__})."})
            done_w += weight[i]
        if not made and failed:
            if len(failed) == 1:
                raise FriendlyError(failed[0]["error"])
            raise FriendlyError(f"None of the {len(failed)} videos worked. The first one said: {failed[0]['error']}")
        return {"batch": True, "folder": folder, "pdf": last_pdf, "title": title, "videos": n, "made": made,
                "skipped": skipped, "failed": failed, "pages": pages, "thumb": thumb,
                "seconds": round(time.time() - t0)}


class _QuietLogger:
    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def _explain_ytdlp(e):
    m = str(e).lower()
    if "private" in m:
        return "This video is private, so it can't be downloaded."
    if "sign in" in m or "age" in m and "confirm" in m:
        return "YouTube wants a sign-in for this video (age-restricted or members-only), so it can't be downloaded."
    if "unavailable" in m or "removed" in m or "does not exist" in m:
        return "This video is unavailable. Check the link."
    if "unsupported url" in m:
        return "That link isn't a video I can open. Paste a YouTube video link."
    if "getaddrinfo" in m or "timed out" in m or "connection" in m or "network" in m:
        return "Couldn't reach YouTube. Check your internet connection and try again."
    return "Couldn't get this video from YouTube. Check the link and try again."
