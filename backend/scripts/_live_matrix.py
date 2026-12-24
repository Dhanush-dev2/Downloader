"""Temporary live end-to-end matrix against a running MediaFetch API."""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8127"

CASES = [
    ("YouTube single video", "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "video", None),
    ("YouTube audio", "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "audio", None),
    ("SoundCloud single track", "https://soundcloud.com/pixychu/trad-wife-9", "audio", "single"),
    (
        "SoundCloud playlist",
        "https://soundcloud.com/the-concept-band/sets/the-royal-concept-ep",
        "audio",
        "playlist",
    ),
    ("Instagram Reel", "https://www.instagram.com/reel/C8nUe1PMkQh/", "video", None),
    ("Facebook video", "https://www.facebook.com/watch/?v=10153231379946729", "video", None),
    ("Reddit video", "https://www.reddit.com/r/aww/comments/1c9nqc8/", "video", None),
    ("X / Twitter", "https://x.com/i/status/1796860818378887175", "video", None),
    (
        "Archive.org",
        "https://archive.org/details/BigBuckBunny_124",
        "video",
        None,
    ),
    (
        "Wikimedia",
        "https://commons.wikimedia.org/wiki/File:Bird_singing.ogg",
        "audio",
        None,
    ),
]


def poll(client: httpx.Client, path: str, timeout: float = 300.0) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(path)
        if response.status_code != 200:
            return {"status": f"HTTP {response.status_code}", "error": response.text[:200]}
        body = response.json()
        if body.get("status") in {"completed", "failed", "cancelled", "partial", "expired"}:
            return body
        time.sleep(1.0)
    return {"status": "timeout", "error": "poll deadline exceeded", "last": body}


def run_case(client: httpx.Client, name: str, url: str, kind: str, expect: str | None) -> str:
    analyze = client.post("/api/analyze", json={"url": url})
    if analyze.status_code != 200:
        print(f"  FAIL {name}: analyze HTTP {analyze.status_code} {analyze.text[:160]}")
        return "FAIL"

    info = analyze.json()
    media_type = info.get("type")
    print(
        f"  analyze {name}: type={media_type} source={info.get('source')} "
        f"formats={len(info.get('formats') or [])} entries={info.get('entry_count')}"
    )

    if expect and media_type != expect:
        print(f"  FAIL {name}: expected type={expect} got {media_type}")
        return "FAIL"

    if media_type == "playlist":
        entries = info.get("entries") or []
        if len(entries) < 2:
            print(f"  FAIL {name}: playlist must expose >1 entries (got {len(entries)})")
            return "FAIL"
        created = client.post(
            "/api/playlist/download",
            json={
                "url": url,
                "media_type": kind,
                "output_format": "mp3" if kind == "audio" else "mp4",
                "entry_indexes": [entries[0]["index"], entries[1]["index"]],
            },
        )
        if created.status_code != 202:
            print(f"  FAIL {name}: start selection HTTP {created.status_code} {created.text[:200]}")
            return "FAIL"
        job_id = created.json()["playlist_id"]
        body = poll(client, f"/api/playlist/{job_id}/status")
        tracks = body.get("tracks") or []
        done = [t for t in tracks if t.get("status") == "completed"]
        print(
            f"  -> {name}: parent={body.get('status')} progress={body.get('progress')}% "
            f"completed_tracks={len(done)}/{body.get('total_count')} "
            f"sizes={[t.get('downloaded_bytes') for t in done]}"
        )
        ok = body.get("status") == "completed" and len(done) == 2
        return "PASS" if ok else "FAIL"

    formats = info.get("formats") or []
    if not formats:
        print(f"  FAIL {name}: no formats returned")
        return "FAIL"
    wanted = [f for f in formats if f.get("kind") == kind] or formats
    # Keep the smoke run cheap and comparable: pick the smallest real rendition
    # of the requested kind rather than the largest "best quality" selector.
    def rank(fmt: dict):
        return (fmt.get("filesize") or 1 << 62, fmt.get("height") or 0)

    chosen = min(wanted, key=rank)
    created = client.post(
        "/api/download",
        json={
            "url": url,
            "format_id": chosen["format_id"],
            "media_type": chosen["kind"],
            # Match what the UI offers: audio is re-encoded to MP3, video is
            # remuxed into MP4 when the source container is not an option.
            "output_format": "mp3" if kind == "audio" else "mp4",
        },
    )
    if created.status_code != 202:
        print(f"  FAIL {name}: start download HTTP {created.status_code} {created.text[:200]}")
        return "FAIL"

    job_id = created.json()["download_id"]
    body = poll(client, f"/api/download/{job_id}/status")
    print(
        f"  -> {name}: status={body.get('status')} progress={body.get('progress')} "
        f"bytes={body.get('downloaded_bytes')}/{body.get('total_bytes')} file={body.get('filename')} "
        f"error={body.get('error')}"
    )
    if body.get("status") != "completed":
        return "FAIL"

    file_response = client.get(f"/api/download/{job_id}/file")
    if file_response.status_code != 200 or not file_response.content:
        print(f"  FAIL {name}: file fetch HTTP {file_response.status_code}")
        return "FAIL"
    print(f"  file: {len(file_response.content)} bytes")
    return "PASS"


def main() -> int:
    filters = [a.lower() for a in sys.argv[2:]]
    cases = [c for c in CASES if not filters or any(f in c[0].lower() for f in filters)]
    results: list[tuple[str, str]] = []
    with httpx.Client(base_url=BASE, timeout=180.0) as client:
        for name, url, kind, expect in cases:
            print(f"\n=== {name} ===")
            try:
                outcome = run_case(client, name, url, kind, expect)
            except Exception as exc:  # noqa: BLE001
                print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
                outcome = "FAIL"
            results.append((name, outcome))

    print("\n===== MATRIX SUMMARY =====")
    for name, outcome in results:
        print(f"{outcome:4}  {name}")
    failures = [n for n, o in results if o != "PASS"]
    print(f"\n{len(results) - len(failures)}/{len(results)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
