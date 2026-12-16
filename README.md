# restore_with_gemini

## TL;DR

Batch-restore old photos (remove dust, scratches, grain and color casts, fix exposure, colorize B&W) with Gemini image generation, using the **Gemini Batch API** for ~50% lower cost.

```bash
pip install -r requirements.txt
cp .env.example .env          # then put your GEMINI_API_KEY in .env (key must have billing enabled, see below)
python batch_restore.py "C:\path\to\photos"   # or drag folders onto batch_restore.bat
```

Restored images land next to the originals as `<name>_restored.png`.

## Before / after

Real scans of old 35 mm film, run through the script with the default prompt.

| Before | After |
|---|---|
| ![Grotto, before: strong green cast, film edge and dust](docs/examples/img084_before.jpg) | ![Grotto, after](docs/examples/img084_after.jpg) |
| ![Painting in a museum, before: blurry, faded, scratched](docs/examples/img115_before.jpg) | ![Painting in a museum, after](docs/examples/img115_after.jpg) |
| ![Venice lagoon, before: window grille, haze, scratches](docs/examples/img267_before.jpg) | ![Venice lagoon, after](docs/examples/img267_after.jpg) |
| ![Venice rooftops, before: green/yellow cast, scratches](docs/examples/img269_before.jpg) | ![Venice rooftops, after](docs/examples/img269_after.jpg) |

> **Heads-up: Gemini can invent missing content.** This is generative restoration, not a filter. When part of a photo is missing or unreadable, the model may fill it in with plausible but made-up detail. In the grotto example above, about half of the original frame is burned-out film edge; the left side of the "after" image (façade, niche, windows) was reconstructed by the model, not recovered from the negative. The same goes for faces, text and fine detail in blurry areas. Always compare against the original, and keep the originals.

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
- A Gemini API key from Google AI Studio **on a project with billing enabled** (see [Getting a Gemini API key](#getting-a-gemini-api-key-with-billing))
- Packages: `google-genai`, `pillow`, `python-dotenv`

## Getting a Gemini API key (with billing)

The script needs a Gemini API key from **Google AI Studio**, and that key's project **must be linked to a billing account**. The free tier only covers some models at low rate limits; the image model and the Batch API this script uses require the paid tier, so a key without billing will be rejected.

### 1. Create the key

1. Go to [Google AI Studio](https://aistudio.google.com) and sign in with your Google account. Accept the Terms of Service if asked.
2. Open the **API keys** page ([aistudio.google.com/apikey](https://aistudio.google.com/apikey)).
   - **First time here?** AI Studio creates a default Google Cloud project and an API key for you automatically.
   - **Already have Google Cloud projects?** AI Studio won't create a default one. Either click **Create API key** and pick/create a project in the dialog, or go to **Projects → Import projects**, select your existing Cloud project, then create the key in it.
3. Click **Create API key**, choose the project, and copy the key.

> If **Create API key** is greyed out with *"You do not have permission to create a key in this project"*, your account lacks permissions in that project (common with company/organization Google accounts). Create a new project that is not under an organization and make the key there.

### 2. Link a billing account (required)

1. On the **API keys** or **Projects** page in AI Studio, find your project. The **Billing Tier** column shows *Free* for projects without billing.
2. Click **Set up billing** next to that project.
3. Pick an existing Google Cloud billing account, or create one and add a payment method (credit card).
4. Complete the payment step. New accounts are usually put on **Prepay**: you buy credits up front (minimum about US$10) and usage is deducted from that balance. Some accounts can choose **Postpay** (billed monthly) instead.
5. Back on the Projects page, the project should now show a paid tier (e.g. *Tier 1*).

Things to know:

- On **Prepay**, when your credit balance reaches zero, **every API key linked to that billing account stops working** until you add credits. You can turn on auto-reload (with a monthly limit) on the AI Studio **Billing** page.
- Watch spend under **Dashboard → Usage** in AI Studio. The cost the script prints at the end is only an estimate.
- Treat the key like a password: anyone who has it can spend your credits. Keep it only in `.env` (which is git-ignored) and never commit it. If it leaks, delete it in AI Studio and create a new one.

### 3. Put the key in `.env`

```
GEMINI_API_KEY=your-key-here
```

Official docs: [Using Gemini API keys](https://ai.google.dev/gemini-api/docs/api-key) · [Gemini API billing](https://ai.google.dev/gemini-api/docs/billing)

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

- Results are AI-generated: areas that are missing, damaged or blurry in the original may be filled with invented detail (see [Before / after](#before--after)). Don't treat restored images as documentary records.
- Cost figures are estimates from the token counts Gemini reports and the prices in the script; check current Gemini pricing.
- Never commit your `.env`; it is listed in `.gitignore`.
