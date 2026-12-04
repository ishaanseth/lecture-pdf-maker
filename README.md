<p align="center">
  <img src="assets/banner.png" alt="Lecture PDF Maker: paste a YouTube lecture, get every board as a clean notes PDF" width="100%">
</p>

<p align="center">
  <a href="https://github.com/ishaanseth/lecture-pdf-maker/releases/latest"><img src="https://img.shields.io/github/v/release/ishaanseth/lecture-pdf-maker?style=for-the-badge&color=8cc2f5&label=download&logo=windows&logoColor=white" alt="Download"></a>
  <a href="https://github.com/ishaanseth/lecture-pdf-maker/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/ishaanseth/lecture-pdf-maker/ci.yml?style=for-the-badge&label=CI&logo=githubactions&logoColor=white" alt="CI"></a>
  <img src="https://img.shields.io/badge/no_terminal-needed-b49ff2?style=for-the-badge" alt="No terminal needed">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-f59e0b?style=for-the-badge" alt="MIT license"></a>
  <a href="https://github.com/ishaanseth/lecture-pdf-maker/stargazers"><img src="https://img.shields.io/github/stars/ishaanseth/lecture-pdf-maker?style=for-the-badge&color=ec4899&logo=github" alt="Stars"></a>
</p>

<p align="center">
  <b>Paste a YouTube link. Press one button. Get the board as a PDF.</b><br>
  A tiny desktop app that watches a blackboard / pen-tablet / slide lecture for you, saves every board<br>
  <i>right before it gets erased</i>, erases the teacher standing in front of it, and hands you a clean notes PDF.
</p>

<table align="center">
<tr>
<td><img src="assets/app-light.png" alt="The app in light mode, with pages stacking up while it works" width="300"></td>
<td><img src="assets/app-dark.png" alt="The app in dark mode, with the finished PDF and its first page" width="300"></td>
</tr>
<tr>
<td align="center"><sub>Light mode: pages stack up as it works</sub></td>
<td align="center"><sub>Dark mode: done, with a peek at page one</sub></td>
</tr>
</table>

<p align="center">
  <img src="assets/demo.gif" alt="Video frame fading into the clean page" width="620">
</p>

## 🚀 Get it

1. Download **`Lecture-PDF-Maker-Windows.zip`** from the [latest release](https://github.com/ishaanseth/lecture-pdf-maker/releases/latest).
2. Unzip it anywhere and double-click **`Lecture PDF Maker.exe`**.
3. Paste a lecture link and hit **Make PDF**.

That's all. The progress bar walks you through each step, and the PDF lands in **Documents › Lecture Notes**.

**Got a whole course?** Paste the playlist link (`youtube.com/playlist?list=…`) instead. It does the videos one at a time, so a laptop without a graphics card doesn't get overloaded, and puts the numbered PDFs in a folder named after the playlist. If a video fails it's skipped and the rest carry on. Run the same playlist again and it only does the ones still missing. Nothing to install, no terminal, and no settings to tune.

> Windows may show a SmartScreen warning the first time because the app isn't code-signed. Click **More info → Run anyway**.

## ✨ What you get

<table>
<tr>
<td width="33%" valign="top">

### 🎯 Every board, once
It catches erases, slide changes and new slides dropped on top, and ignores small partial rubs. Each page is the fullest version of a board, taken just before it was cleared.

</td>
<td width="33%" valign="top">

### 👻 No teacher in the way
Person segmentation and time-aware compositing rebuild the board from the moments nobody was standing in front of it.

</td>
<td width="33%" valign="top">

### 🕒 Timestamps for every page
Each page has a little `page · mm:ss` tag, and the cover page lists where every page starts in the video.

</td>
</tr>
<tr>
<td valign="top">

### 🪄 Zero settings
It works out by itself whether the board is dark or white, which parts of the screen are toolbars or logos, and which pages are just title or break screens.

</td>
<td valign="top">

### ⚡ Light on your laptop
Detection runs on tiny 1 fps grayscale frames, and only the final pages are processed at full resolution. It uses the GPU for decoding when it can, and runs at low priority so your laptop stays usable.

</td>
<td valign="top">

### 🧹 Leaves no mess
The downloaded video and every temporary file are deleted once the PDF is ready, even if you cancel halfway.

</td>
</tr>
<tr>
<td valign="top">

### 🌗 Light and dark
A pastel-blue light mode and a dark-violet dark mode. It follows your Windows setting and remembers your pick. The title bar and taskbar icon switch with it.

</td>
<td valign="top">

### 📒 Feels like a notebook
Dot-paper background with faint maths doodles, a highlighter under the title, and pages that stack up while it works. Then the PDF gets a "DONE ✓" stamp.

</td>
<td valign="top">

### 📴 Works offline after download
Fonts, icons and the person-segmentation model are all bundled. The only thing it fetches is the lecture itself.

</td>
</tr>
</table>

## 📸 Before → after

<p align="center">
  <img src="assets/before_after.jpg" alt="YouTube frames with the instructor vs. the clean pages in the PDF" width="100%">
</p>

<p align="center"><sub>Left: the video at that moment. Right: the page in the PDF, with the teacher gone and everything written so far kept.</sub></p>

A full 3h 24m lecture comes out as 35 pages:

<p align="center">
  <img src="assets/contact_sheet.jpg" alt="Contact sheet of all pages" width="100%">
</p>

The page cuts line up with the lecture's own chapter markers:

<p align="center">
  <img src="assets/timeline.png" alt="Ink on the board over time, with detected snapshots" width="100%">
</p>

## 🧠 How it works

```mermaid
flowchart LR
    A(["🔗 Paste link"]):::src --> B["📥 Download<br/>720p, video only"]:::io
    B --> C["🎞️ Watch at 1 fps<br/>tiny gray frames"]:::io
    C --> D["🪄 Auto-setup<br/>board colour, UI chrome"]:::cv
    D --> E["✍️ Track the ink<br/>median over time"]:::cv
    E --> F{"✂️ Board cleared?"}:::logic
    F --> G["🧹 Drop duplicates<br/>and non-board pages"]:::logic
    G --> H["🧍 Find the teacher<br/>person mask"]:::ml
    H --> I["🧩 Rebuild the board<br/>from clear views"]:::ml
    I --> J(["📄 Your PDF"]):::out

    classDef src fill:#fde68a,stroke:#d97706,color:#111
    classDef io fill:#bfdbfe,stroke:#2563eb,color:#111
    classDef cv fill:#ddd6fe,stroke:#7c3aed,color:#111
    classDef logic fill:#fbcfe8,stroke:#db2777,color:#111
    classDef ml fill:#a7f3d0,stroke:#059669,color:#111
    classDef out fill:#fecaca,stroke:#dc2626,color:#111
```

1. **Ink, not pixels.** Each second becomes a per-pixel *median* of several frames spread over time, so a moving teacher mostly vanishes. An adaptive threshold then turns that into an "ink" map.
2. **Auto-setup.** The median brightness decides whether it's a dark board or a white one. Pixels that are "ink" almost all the time (toolbars, logos, page counters) are ignored.
3. **Page cuts that ignore noise.** A page ends only when, for several seconds straight, most of the old ink is gone, most of the current ink is new, or total ink drops sharply. Writing only *adds* ink, so it never triggers a cut.
4. **Snapshot at the right moment.** The exact clear time is found, and the page is built only from frames before it.
5. **Dedupe.** Empty pages, near-identical pages, pages fully contained in the next one, and pages that don't look like the board (intro cards, break screens) are dropped.
6. **Teacher removal.** For each page it looks at the ~40 s before the snapshot at full resolution and masks the person with MediaPipe's selfie segmenter. Each pixel is the median of its 3 most recent views with nobody in front, which gives the latest writing with no ghosts.

## ⏱️ How long does it take?

Roughly a quarter to a third of the lecture's length on a normal laptop. A 25-minute test clip took about 7 minutes from paste to PDF, download included. The ETA in the app updates as it goes.

## ❓ FAQ

<details>
<summary><b>Does it work on whiteboards, PowerPoint or iPad-style lectures?</b></summary>

Yes. It detects white boards and dark boards by itself. Slide decks work especially well, because each slide change is a clean cut.
</details>

<details>
<summary><b>Can it do a whole playlist?</b></summary>

Yes. Paste the playlist's own link (`youtube.com/playlist?list=…`). A link to one video that happens to be in a playlist (`watch?v=…&list=…`) makes a PDF of just that video.
</details>

<details>
<summary><b>The teacher is still visible on some page.</b></summary>

If someone stands in the same spot for the whole life of a short board, the board behind them is never visible, so it can't be recovered.
</details>

<details>
<summary><b>What if the board scrolls instead of being erased?</b></summary>

Scrolling boards aren't split into pages yet. PRs welcome!
</details>

<details>
<summary><b>Mac / Linux?</b></summary>

The release is Windows-only for now, but the app is plain Python and runs from source on any OS (see below).
</details>

<details>
<summary><b>Is it legal to use on any video?</b></summary>

It's meant for personal study notes from lectures you have access to. Respect the creator's terms, and don't redistribute their material.
</details>

## 🛠️ Run from source / build it yourself

```bash
git clone https://github.com/ishaanseth/lecture-pdf-maker.git
cd lecture-pdf-maker
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # macOS/Linux: .venv/bin/pip
.venv/Scripts/python app.py                       # opens the app
```

To build the Windows app yourself, run `pip install pyinstaller` and then `python build.py`. The output goes to `dist/Lecture PDF Maker/`, plus a ready-to-share zip.

| File | What it is |
|---|---|
| `app.py` | the window, and the bridge between the UI and the engine |
| `engine.py` | download → detect → erase teacher → PDF |
| `ui/index.html` | the whole interface (HTML/CSS/JS) |
| `ui/fonts/`, `ui/icon*` | bundled fonts and the app icon (light + dark) |
| `build.py` | one-step PyInstaller build |

## 🗺️ Roadmap

- [ ] Scrolling-board support (stitch vertical pans)
- [ ] OCR layer so the PDF is searchable
- [ ] Clickable timestamp links on each page

## 🤝 Contributing

Issues and PRs are very welcome, especially lectures where detection gets it wrong (with timestamps). Please run `python -m pyflakes engine.py app.py` before opening a PR.

## 💖 Support

If this saved you an evening of screenshotting, **drop a ⭐**. It helps other students find it.

[![Star History Chart](https://api.star-history.com/svg?repos=ishaanseth/lecture-pdf-maker&type=Date)](https://star-history.com/#ishaanseth/lecture-pdf-maker&Date)

## 📜 License

[MIT](LICENSE) © Ishaan Seth

The bundled fonts ([Fraunces](https://github.com/undercasetype/Fraunces), [DM Sans](https://github.com/googlefonts/dm-fonts) and [Caveat](https://github.com/googlefonts/caveat)) are under the SIL Open Font License, see [`ui/fonts/OFL.txt`](ui/fonts/OFL.txt).

<sub>Demo images: "Permutation and Combination in 1 Shot (Part 2)" by Physics Wallah, used here only to illustrate the app's output. All rights to the lecture content belong to its creators.</sub>
