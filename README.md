# Photo Studio

A Mac app for sorting, editing, and exporting portrait shoots. Everything runs locally on your Mac, and your original photos are never changed.

## Download

[**Download Photo Studio.dmg**](https://github.com/JamesMDominguez/photo-studio/releases/latest) (Apple Silicon Mac, macOS 14+)

Open the `.dmg`, drag **Photo Studio** to **Applications**, and open it. Because it isn't signed with a paid Apple Developer account yet, the first time you open it macOS will block it—go to **System Settings › Privacy & Security** and click **Open Anyway**.

## What it does

- **Prepare**: Groups photos into scenes, sets starting edits for the lighting, and picks the sharpest open-eyes shots for Best Of.
- **Clean up**: Flags blurry shots, closed eyes, and duplicates so you can set them aside without deleting anything.
- **Edit**: Adjust light, color, people, and background separately. Includes masks (sky, greenery, skin, teeth, gradients) and depth-based lens blur.
- **Export**: Saves numbered full-size and web-size JPEGs (plus a zip) ready to send to the client.

## Build from source

Requires Xcode Command Line Tools (`xcode-select --install`).

```zsh
desktop/build.sh
open "Photo Studio.app"
```

To build the standalone `.dmg`:

```zsh
desktop/package.sh
```

## Guides

- [How to use Photo Studio.txt](How%20to%20use%20Photo%20Studio.txt)
- [Photo Editor/README.md](Photo%20Editor/README.md)
- [desktop/README.md](desktop/README.md)
