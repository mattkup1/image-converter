# Image Converter

A small, fast Mac app that converts images between formats. Drop in photos or whole folders, pick a format, press Convert. Everything happens on your Mac and nothing is uploaded.

![Image Converter icon](build/AppIcon-preview.png)

## What it does

- **Converts between 11 formats:** JPG, PNG, WebP, HEIC, AVIF, GIF, TIFF, BMP, ICO, JP2 and PDF. It reads all of these as well.
- **Drop files or folders** onto the window or the Dock icon, or right-click an image in Finder and choose *Open With > Image Converter*. Folders are searched for images, including sub-folders.
- **Asks before it converts.** Chosen files are listed first, with thumbnails (HEIC included), so you can remove or rename any of them. Nothing is written until you press Convert.
- **Shows the result.** Click a finished file for a before-and-after preview with the size saved.
- **Remembers your setup**: the last format, quality, advanced options and the folder you save to.

## Advanced options

Hidden under **Advanced** so the main screen stays simple:

| Option | What it does |
| --- | --- |
| Presets | Save a combination of settings under a name and reuse it |
| Resize | Limit the longest side, scale by percentage, or fit inside a box. Never enlarges |
| Rotate and flip | 90, 180, 270 degrees and mirror |
| File names | Pattern with `{name}`, `{date}`, `{n}`, `{width}`, `{height}` |
| Where to save | The chosen folder, or next to each original |
| Photo info | Keep or drop camera and date info, and remove GPS location |
| File size | Keep each file under a size, such as 500 KB |
| Transparent areas | The colour used when converting to a format without transparency |
| Combine into one PDF | Put several images into a single PDF |
| Move originals to the Trash | After a successful conversion. Off every time the app opens |

## Install

1. Download `ImageConverter-*-macos-arm64.dmg` from the [latest release](../../releases/latest) and open it.
2. Drag **Image Converter** onto the **Applications** folder.
3. Open it from Applications.

The app is not signed with an Apple developer certificate, so the first time macOS says it can't verify it. Click **Done**, open **System Settings > Privacy & Security**, scroll down and click **Open Anyway**. On macOS 14 and earlier you can instead right-click the app and choose **Open**. Or run this once in Terminal:

```sh
xattr -dr com.apple.quarantine "/Applications/Image Converter.app"
```

Requires macOS 11 or later on an Apple silicon Mac (M1 or newer).

## Build from source

You need macOS with the Xcode command line tools (`xcode-select --install`) and Python 3.

```sh
git clone <this repository>
cd image-converter
build/make_app.sh                 # developer build on your Desktop (runs from this folder)
build/make_app.sh --standalone    # self-contained app, as used for releases
build/make_app.sh --out ~/Apps    # choose where the app is placed
build/make_dmg.sh                 # disk image for sharing (build/release/)
```

You can also run only the engine with `python app.py` (after `pip install -r requirements.txt`). It opens the interface in Chrome.

## How it works

The app is a native window (`build/main.swift`) around a local web interface (`ui/index.html`) served by a small Python engine (`app.py`) built on [Pillow](https://python-pillow.org) and [pillow-heif](https://github.com/bigcat88/pillow_heif). The engine listens only on `127.0.0.1`, and every request needs a per-launch token, so web pages in your browser can't use it.

## Privacy

Images are read from and written to your own disk. The app makes no network connections other than to itself.

## Licence

MIT. See [LICENSE](LICENSE). Pillow and pillow-heif keep their own licences.
