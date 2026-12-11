# QuickCrop

QuickCrop is a desktop tool for preparing images for social media with consistent batch cropping. It lets you apply the same crop ratio across all images, with interactive controls, batch processing, and organization features.

![QuickCrop Screenshot](resources/jfJFxJAUdk.png)

## Pre-release 

QuickCrop is currently in pre-release beta. Features and behavior may change, and some issues are still being polished.

## Features

- **Batch Cropping**: Apply one consistent crop ratio across all loaded images.
- crops with preset ratios or custom ratios.
- **Preview Mode**: View the final cropped result instantly.
- **Arrange Mode**: A grid view to reorder images via drag-and-drop, review batch thumbnails, and bulk rename files.
- **Image Transformations**: Rotate and mirror images.
- **Batch Export**: Process multiple images at once to a selected output folder.
- **Downsampling**: Optionally resize images to a target resolution during export.
- **Sharp Images**: Downsampling uses Lanczos resampling to keep exports crisp and detailed.

## Usage

1. Drag one or more images into the QuickCrop window, or click **Load Images** to select them. Supported formats are JPEG, PNG, and TIFF.
2. Navigate with `Left` / `Right` (or `J` / `K`), by clicking items in the list/camera roll, or by clicking near the left/right edge of the large preview.
3. Press `Space` (or double-click inside the crop area) to switch between **Edit** and **Preview**. In Edit mode, move/resize the crop, rotate, mirror, or skip images (`Up` / `I`, **Skip**, or double-click in camera roll).
4. To make another crop of the selected image, click **Duplicate** below the image list. QuickCrop copies the crop and transforms, then selects the new entry. Each duplicate starts with the original pixels and can be inpainted independently. With the original filenames, duplicates get a numbered suffix such as `photo_2.jpg`.
5. To inpaint, choose **Polygon Inpaint** from the editing tool menu, mark an area, and close the selection. Choose **OpenCV** for small repairs or **LaMa** for larger selections. **Fast preview** defers applying the fill to the full image until export. LaMa reuses its generated preview fill when you export.
6. To extend a crop, choose **Inpaint Crop** from the editing tool menu and drag the crop beyond the image edges. **Preview** generates the fill, and export reuses that fill for the same crop. QuickCrop uses LaMa when it is available and OpenCV otherwise.
7. Set **Output Folder** (required), then export:
   - **Export** saves all non-skipped images and replaces matching files in the output folder.
   - **Export as New** keeps existing files and adds a numbered suffix when the name is taken.
   - **Arrange** lets you reorder by drag-and-drop and optionally enable **Rename** before using either export action.
   - **Open output folder** opens the destination from the completion dialog.
   - The export dialog counts finished files, lists any failures, and lets you stop the batch after the current file.

## Optional LaMa inpainting

Start QuickCrop with `uv run --extra lama python main.py` to install the local ONNX runtime. Download the [512-pixel LaMa model](https://huggingface.co/g-ronimo/lama/blob/7be723c92809c3b52f1bc11c1c403081b5243656/lama_512_int8.onnx) (62 MB) and choose it the first time you inpaint with **LaMa**. The app remembers the file. On Windows, you can also save it as `%LOCALAPPDATA%\QuickCrop\models\lama_512_int8.onnx`.

LaMa runs locally on 8-bit RGB and grayscale photos. In **Full size** mode, QuickCrop applies the generated fill to the full image immediately. The model generates the fill at a working size of 512 pixels, so a tight crop can still make the filled texture look softer.

## Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `Left` / `Right` or `J` / `K` | Navigate between images |
| `Space` | Toggle Edit/Preview mode |
| `Up` / `I` | Toggle "Skip" status (image will not be exported) |
| `L` | Reset crop to default |
| `Backspace` / `O` | Remove image from the current list |

## Download Program

If you just want to use QuickCrop (no Python setup), download the app package directly:
- Mac: [QuickCrop.zip](https://github.com/KonradJuenger/QuickCrop/releases/download/v0.0.1-beta/QuickCrop.zip)

MacOS blocks unknown binaries, run this after download in Terminal to unblock
```
cd ~/Downloads && \
[ -f QuickCrop.zip ] && xattr -d com.apple.quarantine QuickCrop.zip && unzip -oq QuickCrop.zip || true; \
xattr -dr com.apple.quarantine QuickCrop.app && open QuickCrop.app
```

- **Windows**: [QuickCrop.exe](https://github.com/KonradJuenger/QuickCrop/releases/download/v0.0.1-beta/QuickCrop.exe)

## Installation via Python 

### with [uv](https://github.com/astral-sh/uv)

```bash
uv run main.py
```

###  with pip

```bash
# Install dependencies
pip install -r requirements.txt

# Run the application
python main.py
```

## Building

To build a standalone executable:

```bash
uv run python build.py
```

Outputs are located in the `dist/` directory.

## License

- **QuickCrop** is licensed under the [MIT License](LICENSE).
- **Dependencies**: 
    - **PySide6**: Licensed under [LGPL v3](https://www.gnu.org/licenses/lgpl-3.0.html).
    - **Pillow**: Licensed under [HPND](https://github.com/python-pillow/Pillow/blob/main/LICENSE).
