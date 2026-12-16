# restore_with_gemini

## TL;DR

Batch-restore old photos (remove dust, scratches, grain and color casts, fix exposure, colorize B&W) with Gemini image generation, using the **Gemini Batch API** for ~50% lower cost.

```bash
pip install -r requirements.txt
cp .env.example .env          # then put your GEMINI_API_KEY in .env
python batch_restore.py "C:\path\to\photos"   # or drag folders onto batch_restore.bat
```

Restored images land next to the originals as `<name>_restored.png`.

---

## What it does

1. Scans each folder you pass in for `.jpg`, `.jpeg`, `.png` and `.webp` files.
2. Downscales each image to at most 2048 px, encodes it as JPEG and writes one request per image into a JSONL manifest.
3. Uploads the manifest and submits **one batch job per folder** to Gemini.
4. Polls every 30 seconds until all jobs finish.
5. Saves each result as `<name>_restored.png` in the same folder.
6. If an image fails, is blocked, or returns no image, the original is copied as `<name>_not_restored.<ext>` so you can spot it.
7. Prints a per-folder and grand-total summary with token counts and estimated cost in USD.

## Requirements

- Python 3.10+
- A Gemini API key with access to the Batch API and the image model set in `MODEL_ID`
- Packages: `google-genai`, `pillow`, `python-dotenv`

## Setup

```bash
git clone https://github.com/jpfranca-br/restore_with_gemini.git
cd restore_with_gemini
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:

```
GEMINI_API_KEY=your-key-here
```

The `.env` file is read from the script's own folder, so you can run the script from anywhere.

## Usage

**Windows (drag and drop):** drag one or more photo folders onto `batch_restore.bat`. The window stays open at the end so you can read the summary.

**Command line:**

```bash
python batch_restore.py "D:\Photos\1985" "D:\Photos\1992"
```

**No arguments:** the script uses (and creates, if needed) an `original/` folder next to the script.

### Resuming

Batch jobs can take a while. Each folder gets a `batch_temp/active_batch.json` file holding the job ID. If you close the window, just run the script again on the same folder: it reattaches to the existing job instead of uploading again. Images that already have a `_restored` or `_not_restored` output are skipped, so reruns only process what is missing.

After a job finishes, the script deletes the uploaded file on Gemini, the local manifest and `batch_temp/`.

## Configuration

Edit the constants at the top of `batch_restore.py`:

| Setting | Default | Purpose |
|---|---|---|
| `MODEL_ID` | `gemini-nano-banana-3` | Gemini image model used for restoration |
| `POLL_INTERVAL_SECONDS` | `30` | How often to check job status |
| `PROMPT` | restore + colorize | Instructions sent with every photo |
| `BATCH_PRICE_*_PER_M` | 0.75 / 3.75 / 15.00 | USD per 1M tokens (input / thinking / image output), used only for the cost estimate |

Request settings (in `build_jsonl_manifest`): output size `1K`, thinking level `minimal`, and safety filters set to `BLOCK_NONE` so ordinary family photos are less likely to be refused.

## Output files

| File | Meaning |
|---|---|
| `photo_restored.png` | Restored image |
| `photo_not_restored.jpg` | Copy of the original; restoration failed or was blocked (reason shown in the console) |
| `batch_temp/` | Temporary job state; removed when the job completes |

## Notes

- Cost figures are estimates from the token counts Gemini reports and the prices in the script; check current Gemini pricing.
- Never commit your `.env`; it is listed in `.gitignore`.
