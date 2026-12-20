#!/usr/bin/env python3
"""Run retryable image-to-image batch jobs from a JSON config."""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import io
import os
import platform
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
import gemini_image as gemini
from gemini_image import ImageResponseError
from PIL import Image, UnidentifiedImageError


DEFAULT_BASE_URL = "https://api.qijixing.fun/v1"
DEFAULT_MODEL = "gpt-image-2.5-sunburst"
DEFAULT_SIZE = "auto"
DEFAULT_QUALITY = "auto"
DEFAULT_FORMAT = "png"
CONFIG_ENV_VAR = "QIJIXING_IMAGE_CONFIG"
API_KEY_ENV_VAR = "QIJIXING_IMAGE_API_KEY"
BASE_URL_ENV_VAR = "QIJIXING_IMAGE_BASE_URL"
SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


@dataclass(frozen=True)
class RuntimeConfig:
    api_key: str
    base_url: str
    model: str
    quality: str
    output_format: str
    explicit_format: bool = True


@dataclass(frozen=True)
class JobConfig:
    input_dir: Path
    output_dir: Path
    prompts: List[str]
    size: str
    quality: str
    output_format: str
    model: str
    request_timeout: int
    max_retries: int
    max_rounds: int
    request_interval: float
    recursive: bool
    image_size: Optional[str] = None
    aspect_ratio: Optional[str] = None


Task = Tuple[Path, str, int, Path]
Failure = Dict[str, str]


def decode_image_response(response: requests.Response) -> bytes:
    """Return image bytes only; never return or download remote image URLs."""
    try:
        encoded = response.json()["data"][0]["b64_json"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ImageResponseError(
            "Image API response does not contain data[0].b64_json; URL responses are not accepted"
        ) from None
    if not isinstance(encoded, str) or not encoded:
        raise ImageResponseError(
            "Image API returned empty base64 image data; URL responses are not accepted"
        )
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ImageResponseError("Image API returned invalid base64 image data") from None


def safe_request_error(exc: Exception) -> str:
    """Keep diagnostic categories without exposing remote URLs or raw bodies."""
    if isinstance(exc, ImageResponseError):
        return str(exc)
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        return f"Image API returned HTTP {status}" if isinstance(status, int) else "Image API returned an HTTP error"
    if isinstance(exc, requests.Timeout):
        return "Image API request timed out"
    if isinstance(exc, requests.ConnectionError):
        return "Image API connection failed"
    return "Image API request failed"


def report_image_size(image: bytes, requested_size: str, log) -> None:
    """Report raster dimensions without altering the generated image."""
    try:
        with Image.open(io.BytesIO(image)) as opened:
            width, height = opened.size
    except (UnidentifiedImageError, OSError):
        if requested_size != "auto":
            log("[warning] Could not verify actual dimensions; inspect the output file.")
        return
    actual_size = f"{width}x{height}"
    log(f"[image] actual_size={actual_size}")
    if requested_size != "auto" and requested_size != actual_size:
        log(f"[warning] Requested size {requested_size}, received {actual_size}. The saved image does not meet the requested dimensions; no resizing was applied.")


def check_output_format(image: bytes, expected: str) -> None:
    """Reject mismatched responses rather than saving them under a misleading suffix."""
    if expected == "svg":
        import xml.etree.ElementTree as ET
        try:
            root = ET.fromstring(image)
        except ET.ParseError:
            raise ImageResponseError("Image API returned invalid SVG data") from None
        if root.tag != "{http://www.w3.org/2000/svg}svg":
            raise ImageResponseError("Image API returned invalid SVG data")
        return
    try:
        with Image.open(io.BytesIO(image)) as opened:
            actual = (opened.format or "").lower()
    except (UnidentifiedImageError, OSError):
        raise ImageResponseError("Image API returned unrecognized image data") from None
    if actual != expected:
        raise ImageResponseError(f"Image API returned {actual}, but {expected} was requested")


def non_retryable(exc: Exception) -> bool:
    if isinstance(exc, ImageResponseError):
        return True
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        return isinstance(status, int) and 400 <= status < 500 and status != 429
    return False


def describe_config(user_config: Dict[str, Any], model: str) -> str:
    group = user_config.get("group_name") or "未命名配置"
    warning = "；按量付费、价格较高，请确认费用" if model.endswith("-t") or user_config.get("billing") == "token" else ""
    return f"配置标签: {group}{warning}"


def user_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV_VAR)
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override)))
    if platform.system().lower().startswith("win"):
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "qijixing-image" / "config.json"
        return Path.home() / "AppData" / "Roaming" / "qijixing-image" / "config.json"
    return Path.home() / ".config" / "qijixing-image" / "config.json"


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return data


def load_user_config(path: Optional[Path]) -> Dict[str, Any]:
    config_path = path or user_config_path()
    if not config_path.exists():
        return {}
    return load_json(config_path)


def check_profile(args, config, model):
    if not gemini.is_gemini(model):
        return
    if not (args.api_key or os.environ.get(API_KEY_ENV_VAR) or str(config.get("api_key") or "").strip()):
        if args.plan_only:
            return
        path = args.user_config or user_config_path().with_name("gemini-image.json")
        raise ValueError(f"Missing gemini-image API key. Configure api_key in {path} and select it with --user-config.")
    # Do not silently reuse the default GPT credential when only --model changes.
    if not (args.api_key or os.environ.get(API_KEY_ENV_VAR) or
            config.get("group_name") == "gemini-image" or
            gemini.is_gemini(str(config.get("default_model", "")))):
        raise ValueError("Select a dedicated gemini-image profile with --user-config "
                         "(~/.config/qijixing-image/gemini-image.json)")


def resolve_runtime_config(args: argparse.Namespace, user_config: Dict[str, Any]) -> RuntimeConfig:
    api_key = (
        args.api_key
        or os.environ.get(API_KEY_ENV_VAR)
        or user_config.get("api_key")
        or ""
    )
    base_url = (
        args.base_url
        or os.environ.get(BASE_URL_ENV_VAR)
        or user_config.get("base_url")
        or DEFAULT_BASE_URL
    )
    model = args.model or user_config.get("default_model") or DEFAULT_MODEL
    quality = args.quality or user_config.get("default_quality") or DEFAULT_QUALITY
    default_format = "auto" if gemini.is_gemini(model) else DEFAULT_FORMAT
    output_format = args.output_format or user_config.get("default_format") or default_format

    return RuntimeConfig(
        api_key=str(api_key),
        base_url=str(base_url).rstrip("/"),
        model=str(model),
        quality=str(quality),
        output_format=str(output_format),
        explicit_format=bool(args.output_format or user_config.get("default_format")),
    )


def resolve_path(value: str, base_dir: Path) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        path = base_dir / path
    return path


def load_job_config(
    path: Path,
    runtime: RuntimeConfig,
    smoke_test: bool,
    overrides: Optional[argparse.Namespace] = None,
) -> JobConfig:
    raw = load_json(path)
    base_dir = path.parent

    prompts = raw.get("prompts")
    if not isinstance(prompts, list) or not all(isinstance(p, str) and p.strip() for p in prompts):
        raise ValueError("job.prompts must be a non-empty list of strings")

    input_dir_raw = raw.get("input_dir")
    output_dir_raw = raw.get("output_dir")
    if not isinstance(input_dir_raw, str) or not input_dir_raw.strip():
        raise ValueError("job.input_dir must be a non-empty string")
    if not isinstance(output_dir_raw, str) or not output_dir_raw.strip():
        raise ValueError("job.output_dir must be a non-empty string")

    model = str(getattr(overrides, "model", None) or raw.get("model") or runtime.model)
    fallback_format = runtime.output_format if runtime.explicit_format else ("auto" if gemini.is_gemini(model) else DEFAULT_FORMAT)
    job = JobConfig(
        input_dir=resolve_path(input_dir_raw, base_dir),
        output_dir=resolve_path(output_dir_raw, base_dir),
        prompts=[p.strip() for p in prompts],
        size=str(raw.get("size") or DEFAULT_SIZE),
        quality=str(getattr(overrides, "quality", None) or raw.get("quality") or runtime.quality),
        output_format=str(getattr(overrides, "output_format", None) or raw.get("output_format") or fallback_format),
        model=model,
        request_timeout=int(raw.get("request_timeout") or 300),
        max_retries=int(raw.get("max_retries") or 2),
        max_rounds=int(raw.get("max_rounds") or 5),
        request_interval=float(raw.get("request_interval") or 1),
        recursive=bool(raw.get("recursive") or False),
        image_size=getattr(overrides, "image_size", None) or raw.get("image_size"),
        aspect_ratio=getattr(overrides, "aspect_ratio", None) or raw.get("aspect_ratio"),
    )

    if smoke_test:
        return JobConfig(
            input_dir=job.input_dir,
            output_dir=job.output_dir,
            prompts=job.prompts[:1],
            size=job.size,
            quality=job.quality,
            output_format=job.output_format,
            model=job.model,
            request_timeout=job.request_timeout,
            max_retries=job.max_retries,
            max_rounds=1,
            request_interval=job.request_interval,
            recursive=job.recursive,
            image_size=job.image_size,
            aspect_ratio=job.aspect_ratio,
        )
    return job


def make_logger(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "run.log"

    def log(msg: str) -> None:
        print(msg, flush=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(msg + "\n")

    return log, log_path


def collect_images(directory: Path, recursive: bool) -> List[Path]:
    if recursive:
        candidates: Iterable[Path] = directory.rglob("*")
    else:
        candidates = directory.iterdir()
    return sorted(p for p in candidates if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)


def output_subdir_name(input_dir: Path, image_path: Path, recursive: bool) -> str:
    if not recursive:
        return image_path.stem
    rel = image_path.relative_to(input_dir).with_suffix("")
    return "__".join(rel.parts)


def build_all_tasks(job: JobConfig, image_paths: List[Path]) -> List[Task]:
    tasks: List[Task] = []
    for img_path in image_paths:
        img_out_dir = job.output_dir / output_subdir_name(job.input_dir, img_path, job.recursive)
        img_out_dir.mkdir(parents=True, exist_ok=True)
        for p_idx, prompt in enumerate(job.prompts, start=1):
            out_path = img_out_dir / f"prompt_{p_idx:02d}.{job.output_format}"
            tasks.append((img_path, prompt, p_idx, out_path))
    return tasks


def filter_pending(tasks: List[Task]) -> List[Task]:
    return [task for task in tasks if not gemini.output_path(task[3]).exists()]


def mime_for_path(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    return "image/jpeg"


def classify_failure(message: str) -> str:
    text = message.lower()
    if "401" in text or "unauthorized" in text or "invalid api key" in text:
        return "api_key"
    if any(f"HTTP {code}" in message for code in (400, 403, 404, 422)):
        return "request"
    if "429" in text or "rate limit" in text or "too many requests" in text:
        return "rate_limit"
    if "timeout" in text or "timed out" in text or "read timed out" in text:
        return "timeout"
    if "500" in text or "502" in text or "503" in text or "504" in text:
        return "service"
    if "no supported images" in text or "input directory" in text:
        return "input_path"
    if "connection" in text or "network" in text or "dns" in text:
        return "network"
    return "unknown"


def human_advice(category: str) -> str:
    advice = {
        "api_key": f"Image API key looks invalid or missing. Check the dedicated config file or {API_KEY_ENV_VAR}.",
        "request": "The API rejected the request. Check the selected group, model, parameters, and permissions.",
        "rate_limit": "The image API is rate-limiting requests. Increase request_interval or retry later.",
        "timeout": "The request timed out. Increase request_timeout and rerun the same job.",
        "service": "The image API returned a server error. Rerun the same job; existing outputs will be skipped.",
        "input_path": "The input path or image files look wrong. Check the input directory and supported extensions.",
        "network": "The machine may not be able to reach the API service. Check network connectivity or base_url.",
        "unknown": "The failure needs log inspection. Review the raw error lines near failed requests.",
    }
    return advice.get(category, advice["unknown"])


def edit_image(
    image_path: Path,
    prompt: str,
    runtime: RuntimeConfig,
    job: JobConfig,
    log,
    failures: List[Failure],
) -> Optional[bytes]:
    headers = {"Authorization": f"Bearer {runtime.api_key}"}
    for attempt in range(1, job.max_retries + 1):
        try:
            log(f"    [request] timeout={job.request_timeout}s")
            if gemini.is_gemini(job.model):
                return gemini.request_image(
                    base_url=runtime.base_url, api_key=runtime.api_key, model=job.model,
                    prompt=prompt, source=image_path, timeout=job.request_timeout,
                    config=gemini.image_config(job.size, job.quality, job.output_format,
                                               tier=job.image_size, ratio=job.aspect_ratio),
                )
            with image_path.open("rb") as img_file:
                response = requests.post(
                    f"{runtime.base_url}/images/edits",
                    headers=headers,
                    files={"image[]": (image_path.name, img_file, mime_for_path(image_path))},
                    data={
                        "model": job.model,
                        "prompt": prompt,
                        "size": job.size,
                        "quality": job.quality,
                        "output_format": job.output_format,
                        "response_format": "b64_json",
                    },
                    timeout=job.request_timeout,
                )
            log(f"    [response] HTTP {response.status_code}")
            response.raise_for_status()
            return decode_image_response(response)
        except Exception as exc:
            message = safe_request_error(exc)
            category = classify_failure(message)
            failures.append(
                {
                    "image": str(image_path),
                    "category": category,
                    "error": message[:500],
                }
            )
            wait = 2 ** (attempt - 1)
            log(f"    [failed {attempt}/{job.max_retries}] {message}")
            log(f"    [diagnosis] {category}: {human_advice(category)}")
            if non_retryable(exc):
                raise RuntimeError(f"Non-retryable image request failure: {message}") from None
            if attempt < job.max_retries:
                log(f"    waiting {wait}s before retry")
                time.sleep(wait)
    return None


def run_tasks(
    pending: List[Task],
    round_num: int,
    runtime: RuntimeConfig,
    job: JobConfig,
    log,
    failures: List[Failure],
) -> Tuple[int, int]:
    done = 0
    failed = 0
    for i, (img_path, prompt, p_idx, out_path) in enumerate(pending, start=1):
        preview = prompt[:70] + ("..." if len(prompt) > 70 else "")
        log(f"[round {round_num}] [{i}/{len(pending)}] {img_path.name} prompt_{p_idx:02d}: {preview}")
        img_bytes = edit_image(img_path, prompt, runtime, job, log, failures)
        if img_bytes:
            out_path = gemini.output_path(out_path, img_bytes)
            if job.output_format != "auto":
                check_output_format(img_bytes, job.output_format)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(img_bytes)
            report_image_size(img_bytes, job.size, log)
            done += 1
            log(f"  [ok] saved: {out_path}")
        else:
            failed += 1
            log("  [fail] will retry in a later round if available")

        if i < len(pending):
            time.sleep(job.request_interval)
    return done, failed


def validate(runtime: RuntimeConfig, job: JobConfig, plan_only=False) -> None:
    if not runtime.api_key and not (plan_only and gemini.is_gemini(job.model)):
        raise ValueError(
            f"Missing image-generation API key. Create {user_config_path()} with an api_key field, "
            f"or set {API_KEY_ENV_VAR}. Do not use a general Codex/OpenAI chat key for this workflow."
        )
    if not job.input_dir.is_dir():
        raise ValueError(f"Input directory does not exist: {job.input_dir}")
    if not job.prompts:
        raise ValueError("No prompts configured")
    if not job.model.strip():
        raise ValueError("model must be a non-empty model ID supported by the configured image API")
    if gemini.is_gemini(job.model):
        gemini.endpoint(runtime.base_url, job.model)
        gemini.image_config(job.size, job.quality, job.output_format, tier=job.image_size, ratio=job.aspect_ratio)
        return
    if getattr(job, "image_size", None) or getattr(job, "aspect_ratio", None):
        raise ValueError("image_size and aspect_ratio require Gemini")
    if job.output_format not in {"png", "jpeg", "webp", "gif"}:
        raise ValueError("editing output_format must be one of: png, jpeg, webp, gif; SVG is generation-only")


def summarize_failures(failures: List[Failure], log) -> None:
    if not failures:
        return

    counts: Dict[str, int] = {}
    examples: Dict[str, str] = {}
    for failure in failures:
        category = failure["category"]
        counts[category] = counts.get(category, 0) + 1
        examples.setdefault(category, failure["error"])

    log("failure_summary:")
    for category, count in sorted(counts.items(), key=lambda item: item[1], reverse=True):
        log(f"  - {category}: {count} occurrence(s)")
        log(f"    likely_cause: {human_advice(category)}")
        log(f"    example_error: {examples[category]}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, type=Path, help="Path to job JSON")
    parser.add_argument("--user-config", type=Path, help="Override user config JSON path")
    parser.add_argument("--api-key", help="Override API key")
    parser.add_argument("--base-url", help="Override base URL")
    parser.add_argument("--model", help=f"Override job model (default: {DEFAULT_MODEL})")
    parser.add_argument("--quality", help="Override quality")
    parser.add_argument("--output-format", help="Override output format")
    parser.add_argument("--smoke-test", action="store_true", help="Run only the first image and first prompt")
    parser.add_argument("--plan-only", action="store_true", help="Validate config and print the task plan without API calls")
    parser.add_argument("--image-size", choices=gemini.TIERS, help="Gemini resolution tier")
    parser.add_argument("--aspect-ratio", choices=gemini.RATIOS, help="Gemini aspect ratio")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    user_config = load_user_config(args.user_config)
    runtime = resolve_runtime_config(args, user_config)
    job = load_job_config(args.job, runtime, args.smoke_test, overrides=args)
    check_profile(args, user_config, job.model)
    validate(runtime, job, args.plan_only)
    log, log_path = make_logger(job.output_dir)

    images = collect_images(job.input_dir, job.recursive)
    if args.smoke_test:
        images = images[:1]
        log("[mode] smoke-test: first image and first prompt only")
    if not images:
        raise ValueError(f"No supported images found in: {job.input_dir}")

    all_tasks = build_all_tasks(job, images)
    failures: List[Failure] = []
    total = len(all_tasks)
    completed = total - len(filter_pending(all_tasks))
    log(f"input images: {len(images)}, prompts: {len(job.prompts)}, target outputs: {total}")
    if gemini.is_gemini(job.model):
        log("endpoint: " + gemini.endpoint(runtime.base_url, job.model))
        log(f"image_size: {job.image_size or 'auto'}, aspect_ratio: {job.aspect_ratio or 'auto'}")
    else:
        log("endpoint: /images/edits")
    log(f"model: {job.model}, size: {job.size}, quality: {job.quality}")
    log(describe_config(user_config, job.model))
    log(f"output_dir: {job.output_dir}")
    log(f"log_path: {log_path}")
    if args.plan_only:
        log("[mode] plan-only: no API calls will be made")
        for img_path, _, p_idx, out_path in all_tasks[:20]:
            log(f"  - {img_path.name} prompt_{p_idx:02d} -> {out_path}")
        if len(all_tasks) > 20:
            log(f"  ... {len(all_tasks) - 20} more tasks")
        return 0
    if completed:
        log(f"resume: {completed} outputs already exist")

    for round_num in range(1, job.max_rounds + 1):
        pending = filter_pending(all_tasks)
        if not pending:
            break
        log("=" * 60)
        log(f"round {round_num}/{job.max_rounds}, pending: {len(pending)}, done: {total - len(pending)}/{total}")
        log("=" * 60)
        done, failed = run_tasks(pending, round_num, runtime, job, log, failures)
        completed = total - len(filter_pending(all_tasks))
        log(f"round finished: success {done}, failed {failed}, completed {completed}/{total}")
        if failed > 0 and round_num < job.max_rounds:
            wait = min(10 * round_num, 60)
            log(f"waiting {wait}s before next round")
            time.sleep(wait)

    missing = filter_pending(all_tasks)
    final_done = total - len(missing)
    log("=" * 60)
    log(f"finished: {final_done}/{total}")
    if missing:
        log(f"missing outputs after {job.max_rounds} rounds:")
        for img_path, prompt, p_idx, _ in missing:
            log(f"  - {img_path.name} prompt_{p_idx:02d}: {prompt[:80]}")
        summarize_failures(failures, log)
        return 1
    summarize_failures(failures, log)
    log("all outputs generated")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)
