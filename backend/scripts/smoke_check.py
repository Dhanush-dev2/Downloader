"""Live smoke check for a running MediaFetch API.

Unlike the unit tests, this script talks to a real server and performs a real
download, so it is the fastest way to confirm the whole chain works on your
machine.

Usage (with the backend already running)::

    python scripts/smoke_check.py
    python scripts/smoke_check.py --base http://127.0.0.1:8000
    python scripts/smoke_check.py --media-url https://example.com/clip.mp4

Exit code is 0 when every check passes.
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx

# Windows consoles default to a legacy code page; keep the unicode markers safe.
for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        try:
            _reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # pragma: no cover
            pass

DEFAULT_MEDIA_URL = "https://filesamples.com/samples/audio/mp3/sample3.mp3"
POLL_INTERVAL = 0.7
POLL_TIMEOUT = 240.0

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"

results: list[tuple[str, str, str]] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append((name, status, detail))
    marker = {PASS: "\033[32m✓\033[0m", FAIL: "\033[31m✗\033[0m", SKIP: "\033[33m-\033[0m"}[status]
    print(f"  {marker} {name}{f' — {detail}' if detail else ''}")


def check_health(client: httpx.Client) -> dict:
    try:
        response = client.get("/api/health")
    except httpx.HTTPError as exc:
        record("GET /api/health", FAIL, f"{type(exc).__name__}: {exc}")
        return {}

    if response.status_code != 200:
        record("GET /api/health", FAIL, f"HTTP {response.status_code}")
        return {}

    body = response.json()
    record("GET /api/health", PASS, f"yt-dlp={body.get('yt_dlp')} ffmpeg={body.get('ffmpeg')}")

    if not body.get("yt_dlp"):
        record("yt-dlp available", FAIL, "install it with pip install -r requirements.txt")
    else:
        record("yt-dlp available", PASS, str(body.get("yt_dlp_version")))

    if not body.get("ffmpeg"):
        record("FFmpeg available", SKIP, "merge and conversion are disabled until it is installed")
    else:
        record("FFmpeg available", PASS, str(body.get("ffmpeg_version")))

    return body


def check_blocked_urls(client: httpx.Client) -> None:
    cases = [
        ("file:///etc/passwd", "INVALID_URL"),
        ("http://127.0.0.1:8000/api/health", "BLOCKED_TARGET"),
        ("http://192.168.1.5/video.mp4", "BLOCKED_TARGET"),
        ("http://169.254.169.254/latest/meta-data/", "BLOCKED_TARGET"),
    ]
    for url, expected in cases:
        response = client.post("/api/analyze", json={"url": url})
        if response.status_code == 400 and response.json().get("error_code") == expected:
            record(f"blocks {url}", PASS, expected)
        else:
            record(f"blocks {url}", FAIL, f"{response.status_code} {response.text[:120]}")


def check_unsupported_source(client: httpx.Client) -> None:
    response = client.post("/api/analyze", json={"url": "https://example.com/some/web/page"})
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}

    if response.status_code >= 400 and body.get("success") is False:
        record("unsupported page returns a clean error", PASS, str(body.get("error_code")))
    elif response.status_code == 200:
        record("unsupported page returns a clean error", SKIP, "the extractor handled this page")
    else:
        record("unsupported page returns a clean error", FAIL, f"HTTP {response.status_code}")


def check_direct_download(client: httpx.Client, media_url: str, keep_files: bool) -> None:
    analyze = client.post("/api/analyze", json={"url": media_url})
    if analyze.status_code != 200:
        record("analyze direct media URL", FAIL, f"{analyze.status_code} {analyze.text[:160]}")
        return

    info = analyze.json()
    record(
        f"analyze direct media URL ({media_url})",
        PASS,
        f"{info['source']} · {info['title']} · {len(info['formats'])} format(s)",
    )

    chosen = next((fmt for fmt in info["formats"] if fmt["kind"] == "video"), info["formats"][0])
    payload = {
        "url": media_url,
        "format_id": chosen["format_id"],
        "media_type": chosen["kind"],
        "output_format": chosen["container"] or "original",
    }

    created = client.post("/api/download", json=payload)
    if created.status_code != 202:
        record("start download", FAIL, f"{created.status_code} {created.text[:200]}")
        return

    job_id = created.json()["download_id"]
    record("start download", PASS, f"job {job_id}")

    deadline = time.monotonic() + POLL_TIMEOUT
    status: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/download/{job_id}/status")
        status = response.json()
        if status.get("status") in {"completed", "failed", "cancelled", "expired"}:
            break
        time.sleep(POLL_INTERVAL)

    state = status.get("status")
    if state != "completed":
        record("download completes", FAIL, f"status={state} error={status.get('error')}")
        return

    record(
        "download completes",
        PASS,
        f"{status.get('filename')} · {status.get('total_bytes')} bytes",
    )

    file_response = client.get(f"/api/download/{job_id}/file")
    if file_response.status_code != 200:
        record("fetch the file", FAIL, f"HTTP {file_response.status_code}")
        return

    body = file_response.content
    disposition = file_response.headers.get("content-disposition", "")
    record("fetch the file", PASS, f"{len(body)} bytes, disposition={disposition[:70]}")

    expected = status.get("total_bytes")
    if expected and len(body) != expected:
        record("file size matches status", FAIL, f"{len(body)} != {expected}")
    else:
        record("file size matches status", PASS, f"{len(body)} bytes")

    if "attachment" in disposition and "filename*=" in disposition:
        record("Content-Disposition is safe", PASS)
    else:
        record("Content-Disposition is safe", FAIL, disposition)

    # Cancelling an already-finished job is a documented conflict, not a no-op.
    cancelled = client.delete(f"/api/download/{job_id}")
    conflict = cancelled.status_code == 409 and cancelled.json().get("error_code") == "CANCELLED"
    record(
        "cancelling a finished job is rejected",
        PASS if conflict else FAIL,
        f"HTTP {cancelled.status_code} {cancelled.text[:90]}" if not conflict else "409 CANCELLED",
    )

    history = client.get("/api/downloads")
    listed = history.status_code == 200 and any(
        item["download_id"] == job_id for item in history.json().get("items", [])
    )
    record("job appears in the history", PASS if listed else FAIL)

    if not keep_files:
        cleared = client.delete("/api/history")
        record(
            "history cleanup removes the temporary file",
            PASS if cleared.status_code == 200 else FAIL,
            f"HTTP {cleared.status_code}",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="MediaFetch live smoke check")
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="API base URL")
    parser.add_argument("--media-url", default=DEFAULT_MEDIA_URL, help="public media URL to download")
    parser.add_argument("--skip-download", action="store_true", help="only run the offline checks")
    parser.add_argument("--keep-files", action="store_true", help="do not clear the temp file at the end")
    args = parser.parse_args()

    print(f"MediaFetch smoke check against {args.base}\n")
    print("Offline / validation checks")

    with httpx.Client(base_url=args.base, timeout=120.0) as client:
        health = check_health(client)
        if not health:
            print("\nThe API is not reachable. Start it with:")
            print("  uvicorn app.main:app --reload --port 8000")
            return 1

        check_blocked_urls(client)
        check_unsupported_source(client)

        if not args.skip_download:
            print("\nLive download check")
            check_direct_download(client, args.media_url, keep_files=args.keep_files)

    failed = [name for name, status, _ in results if status == FAIL]
    skipped = [name for name, status, _ in results if status == SKIP]

    print(f"\n{len(results) - len(failed) - len(skipped)} passed, {len(failed)} failed, {len(skipped)} skipped")
    if failed:
        for name in failed:
            print(f"  failed: {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
