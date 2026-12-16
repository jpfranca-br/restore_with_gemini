import base64
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
import time
import traceback
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image

# Load .env from the folder where batch_restore.py lives
SCRIPT_DIR = Path(__file__).resolve().parent
load_dotenv(SCRIPT_DIR / ".env")

client = genai.Client()
MODEL_ID = "gemini-nano-banana-3"
POLL_INTERVAL_SECONDS = 30

# Batch API pricing per 1,000,000 tokens (USD) — 50% discount over standard rates
BATCH_PRICE_INPUT_PER_M = 0.75
BATCH_PRICE_THOUGHT_PER_M = 3.75
BATCH_PRICE_IMAGE_OUT_PER_M = 15.00

PROMPT = (
    "Restore and enhance this old photograph. Remove color casts, dust,"
    " scratches, and film grain. Fix exposure and white balance to look natural"
    " and sharp while strictly preserving the original faces, expressions,"
    " clothing, and background details. Colorize B&W photos if possible."
)


def encode_image_b64(img_path: Path) -> str:
  with Image.open(img_path) as img:
    rgb_img = img.convert("RGB")
    rgb_img.thumbnail((2048, 2048))
    buffer = BytesIO()
    rgb_img.save(buffer, format="JPEG", quality=92)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def copy_as_not_restored(
    img_path: Path, output_dir: Path, reason: str
) -> None:
  fallback_path = output_dir / f"{img_path.stem}_not_restored{img_path.suffix}"
  shutil.copy2(img_path, fallback_path)
  print(
      f"  Copied without restoring ({reason}) ->"
      f" {output_dir.name}/{fallback_path.name}"
  )


def calculate_item_cost(usage: dict) -> tuple[float, int, int, int]:
  in_tokens = usage.get("promptTokenCount", 0) or 0
  thought_tokens = usage.get("thoughtsTokenCount", 0) or 0
  total_out = usage.get("candidatesTokenCount", 0) or 0
  img_out_tokens = max(0, total_out - thought_tokens)

  cost_usd = (
      (in_tokens / 1_000_000) * BATCH_PRICE_INPUT_PER_M
      + (thought_tokens / 1_000_000) * BATCH_PRICE_THOUGHT_PER_M
      + (img_out_tokens / 1_000_000) * BATCH_PRICE_IMAGE_OUT_PER_M
  )
  return cost_usd, in_tokens, thought_tokens, img_out_tokens


def get_source_images(folder: Path) -> list[Path]:
  valid_exts = {".jpg", ".jpeg", ".png", ".webp"}
  source_images = []
  for p in sorted(folder.glob("*.*")):
    if not p.is_file() or p.suffix.lower() not in valid_exts:
      continue
    # Ignore already-generated output files in the same folder
    if p.stem.endswith("_restored") or p.stem.endswith("_not_restored"):
      continue
    source_images.append(p)
  return source_images


def build_jsonl_manifest(
    images: list[Path], manifest_path: Path, output_dir: Path
) -> int:
  count = 0
  with open(manifest_path, "w", encoding="utf-8") as f:
    for img_path in images:
      out_path = output_dir / f"{img_path.stem}_restored.png"
      fallback_path = (
          output_dir / f"{img_path.stem}_not_restored{img_path.suffix}"
      )
      if out_path.exists() or fallback_path.exists():
        continue

      b64_data = encode_image_b64(img_path)
      request_entry = {
          "key": img_path.name,
          "request": {
              "contents": [{
                  "role": "user",
                  "parts": [
                      {
                          "inlineData": {
                              "mimeType": "image/jpeg",
                              "data": b64_data,
                          }
                      },
                      {"text": PROMPT},
                  ],
              }],
              "generationConfig": {
                  "responseModalities": ["IMAGE"],
                  "imageConfig": {"imageSize": "1K"},
                  "thinkingConfig": {"thinkingLevel": "minimal"},
              },
              "safetySettings": [
                  {
                      "category": "HARM_CATEGORY_HARASSMENT",
                      "threshold": "BLOCK_NONE",
                  },
                  {
                      "category": "HARM_CATEGORY_HATE_SPEECH",
                      "threshold": "BLOCK_NONE",
                  },
                  {
                      "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                      "threshold": "BLOCK_NONE",
                  },
                  {
                      "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
                      "threshold": "BLOCK_NONE",
                  },
              ],
          },
      }
      f.write(json.dumps(request_entry) + "\n")
      count += 1
  return count


def get_target_folders() -> list[Path]:
  if len(sys.argv) > 1:
    folders = []
    for raw_arg in sys.argv[1:]:
      # Strip stray trailing quotes/backslashes Windows sometimes leaves on paths
      cleaned = raw_arg.strip('"').rstrip("\\/")
      p = Path(cleaned).resolve()
      if p.is_dir():
        folders.append(p)
      else:
        print(f"Skipping non-folder argument: {raw_arg}")
    return folders

  default_dir = SCRIPT_DIR / "original"
  default_dir.mkdir(exist_ok=True)
  return [default_dir]


def prepare_folder_job(target_dir: Path) -> dict | None:
  work_dir = target_dir / "batch_temp"
  state_file = work_dir / "active_batch.json"
  manifest_path = work_dir / "batch_requests.jsonl"

  images = get_source_images(target_dir)
  if not images:
    print(f"[{target_dir.name}] No source images found.")
    return None

  work_dir.mkdir(exist_ok=True)

  # Resume existing batch job if saved for this folder
  if state_file.exists():
    state_data = json.loads(state_file.read_text(encoding="utf-8"))
    print(
        f"[{target_dir.name}] Resuming existing job: {state_data['job_name']}"
        " (no files re-uploaded)"
    )
    return {
        "target_dir": target_dir,
        "images": images,
        "job_name": state_data["job_name"],
        "uploaded_file_name": state_data.get("uploaded_file_name"),
        "manifest_path": manifest_path,
        "state_file": state_file,
        "work_dir": work_dir,
    }

  print(f"[{target_dir.name}] Building JSONL batch payload...")
  queued_count = build_jsonl_manifest(
      images, manifest_path, output_dir=target_dir
  )

  if queued_count == 0:
    print(f"[{target_dir.name}] All images are already processed.")
    try:
      manifest_path.unlink(missing_ok=True)
      work_dir.rmdir()
    except Exception:
      pass
    return None

  print(f"[{target_dir.name}] Uploading {queued_count} requests...")
  uploaded_file = client.files.upload(
      file=str(manifest_path),
      config=types.UploadFileConfig(
          display_name=f"batch-{target_dir.name}", mime_type="jsonl"
      ),
  )

  print(f"[{target_dir.name}] Submitting batch job to {MODEL_ID}...")
  batch_job = client.batches.create(
      model=MODEL_ID,
      src=uploaded_file.name,
      config={"display_name": f"restore-{target_dir.name}"},
  )

  state_file.write_text(
      json.dumps(
          {
              "job_name": batch_job.name,
              "uploaded_file_name": uploaded_file.name,
              "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
          },
          indent=2,
      ),
      encoding="utf-8",
  )
  print(f"[{target_dir.name}] Batch Job Created & Saved: {batch_job.name}")

  return {
      "target_dir": target_dir,
      "images": images,
      "job_name": batch_job.name,
      "uploaded_file_name": uploaded_file.name,
      "manifest_path": manifest_path,
      "state_file": state_file,
      "work_dir": work_dir,
  }


def finalize_folder_job(job_meta: dict, batch_job) -> dict:
  target_dir: Path = job_meta["target_dir"]
  image_map = {p.name: p for p in job_meta["images"]}
  uploaded_file_name = job_meta["uploaded_file_name"]
  manifest_path: Path = job_meta["manifest_path"]
  state_file: Path = job_meta["state_file"]
  work_dir: Path = job_meta["work_dir"]

  stats = {
      "folder": target_dir.name,
      "cost": 0.0,
      "in_tokens": 0,
      "think_tokens": 0,
      "img_out_tokens": 0,
      "restored_ok": 0,
      "not_restored": 0,
  }

  if batch_job.state.name != "JOB_STATE_SUCCEEDED":
    print(f"\n[{target_dir.name}] Batch ended with state: {batch_job.state.name}")
    if getattr(batch_job, "error", None):
      print(f"[{target_dir.name}] Error details: {batch_job.error}")
    state_file.unlink(missing_ok=True)
    return stats

  result_file_name = batch_job.dest.file_name
  print(f"\n[{target_dir.name}] Downloading results from {result_file_name}...")
  raw_results = client.files.download(file=result_file_name).decode("utf-8")

  for line in raw_results.splitlines():
    if not line.strip():
      continue
    record = json.loads(line)
    filename = record.get("key")
    orig_path = image_map.get(filename)

    if "error" in record:
      err_msg = record["error"].get("message", "API item error")
      if orig_path:
        copy_as_not_restored(orig_path, target_dir, err_msg)
      stats["not_restored"] += 1
      continue

    resp = record.get("response", {})
    usage = resp.get("usageMetadata", {})
    cost, in_t, think_t, img_t = calculate_item_cost(usage)
    stats["cost"] += cost
    stats["in_tokens"] += in_t
    stats["think_tokens"] += think_t
    stats["img_out_tokens"] += img_t

    candidates = resp.get("candidates", [])
    if not candidates:
      if orig_path:
        copy_as_not_restored(orig_path, target_dir, "blocked at input")
      stats["not_restored"] += 1
      continue

    candidate = candidates[0]
    parts = candidate.get("content", {}).get("parts", [])
    saved = False

    for part in parts:
      inline = part.get("inlineData")
      if inline and inline.get("data") and orig_path:
        out_path = target_dir / f"{orig_path.stem}_restored.png"
        with open(out_path, "wb") as f:
          f.write(base64.b64decode(inline["data"]))
        print(f"  OK -> {target_dir.name}/{out_path.name} (${cost:.4f})")
        stats["restored_ok"] += 1
        saved = True
        break

    if not saved and orig_path:
      reason = candidate.get("finishReason", "no image returned")
      copy_as_not_restored(orig_path, target_dir, reason)
      stats["not_restored"] += 1

  # Clean up remote file, local manifest, and state lock
  try:
    if uploaded_file_name:
      client.files.delete(name=uploaded_file_name)
    manifest_path.unlink(missing_ok=True)
    state_file.unlink(missing_ok=True)
    work_dir.rmdir()
  except Exception:
    pass

  return stats


def main():
  folders = get_target_folders()
  if not folders:
    print("No valid folders provided.")
    return

  print(f"Folders queued: {len(folders)}")
  active_jobs = []
  for folder in folders:
    job_meta = prepare_folder_job(folder)
    if job_meta:
      active_jobs.append(job_meta)

  if not active_jobs:
    print("\nNothing to process.")
    return

  completed_states = {
      "JOB_STATE_SUCCEEDED",
      "JOB_STATE_FAILED",
      "JOB_STATE_CANCELLED",
      "JOB_STATE_EXPIRED",
  }

  pending = list(active_jobs)
  all_stats = []

  print(f"\nPolling {len(pending)} batch job(s)...")
  while pending:
    still_running = []
    for job_meta in pending:
      batch_job = client.batches.get(name=job_meta["job_name"])
      state = batch_job.state.name
      print(
          f"[{time.strftime('%H:%M:%S')}] [{job_meta['target_dir'].name}]"
          f" Status: {state}"
      )
      if state in completed_states:
        folder_stats = finalize_folder_job(job_meta, batch_job)
        all_stats.append(folder_stats)
      else:
        still_running.append(job_meta)

    pending = still_running
    if pending:
      time.sleep(POLL_INTERVAL_SECONDS)

  # Grand summary across all dropped folders
  total_restored = sum(s["restored_ok"] for s in all_stats)
  total_not_restored = sum(s["not_restored"] for s in all_stats)
  total_in = sum(s["in_tokens"] for s in all_stats)
  total_think = sum(s["think_tokens"] for s in all_stats)
  total_img_out = sum(s["img_out_tokens"] for s in all_stats)
  total_cost = sum(s["cost"] for s in all_stats)

  print("\n" + "=" * 60)
  print("MULTI-FOLDER BATCH RESTORATION & COST SUMMARY")
  print("=" * 60)
  for s in all_stats:
    print(
        f"Folder: {s['folder']} | OK: {s['restored_ok']} | Skipped:"
        f" {s['not_restored']} | Cost: ${s['cost']:.4f}"
    )
  print("-" * 60)
  print(f"Total Images Restored:        {total_restored}")
  print(f"Total Copied (_not_restored): {total_not_restored}")
  print(f"Total Input Tokens:           {total_in:,}")
  print(f"Total Thinking Tokens:        {total_think:,}")
  print(f"Total Image Output Tokens:    {total_img_out:,}")
  print(f"GRAND TOTAL COST (USD):       ${total_cost:.4f}")
  if total_restored > 0:
    print(f"Avg Cost / Restored Image:    ${(total_cost / total_restored):.4f}")
  print("=" * 60)


if __name__ == "__main__":
  try:
    main()
  except Exception:
    traceback.print_exc()
  finally:
    input("\nPress Enter to close...")