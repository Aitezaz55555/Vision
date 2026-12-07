"""
VISION AI - YouTube Intelligence & Playback Control
Distinguishes channels from individual videos, resolves verified YouTube URLs
from search results, opens the exact target, and supports Windows media playback controls.
"""

import ctypes
import json
import re
import sys
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional, Tuple

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _extract_yt_initial_data(html_text: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"var\s+ytInitialData\s*=\s*(\{.*?\});\s*</script>", html_text, re.DOTALL)
    if not m:
        m = re.search(r"ytInitialData\s*=\s*(\{.*?\});", html_text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def _walk_yt_results(node: Any, channels: List[Dict[str, str]], videos: List[Dict[str, str]]):
    if isinstance(node, dict):
        if "channelRenderer" in node:
            ch = node["channelRenderer"]
            ch_id = ch.get("channelId", "")
            title = "".join(r.get("text", "") for r in ch.get("title", {}).get("runs", [])) or ch.get("title", {}).get("simpleText", "")
            nav_url = ch.get("navigationEndpoint", {}).get("commandMetadata", {}).get("webCommandMetadata", {}).get("url", "")
            url = f"https://www.youtube.com{nav_url}" if nav_url.startswith("/") else (f"https://www.youtube.com/channel/{ch_id}" if ch_id else "")
            if url and title:
                channels.append({"type": "channel", "title": title.strip(), "url": url})
        elif "videoRenderer" in node:
            vid = node["videoRenderer"]
            vid_id = vid.get("videoId", "")
            title = "".join(r.get("text", "") for r in vid.get("title", {}).get("runs", [])) or vid.get("title", {}).get("simpleText", "")
            if vid_id and title:
                videos.append({"type": "video", "title": title.strip(), "url": f"https://www.youtube.com/watch?v={vid_id}"})
        else:
            for v in node.values():
                _walk_yt_results(v, channels, videos)
    elif isinstance(node, list):
        for item in node:
            _walk_yt_results(item, channels, videos)


def search_youtube(query: str, target_type: str = "auto", timeout: float = 8.0) -> Dict[str, Any]:
    """
    Search YouTube and distinguish channel results from individual video results.
    target_type: 'channel' | 'video' | 'auto'
    """
    q = (query or "").strip()
    if not q:
        return {"ok": False, "status": "empty_query", "channels": [], "videos": [], "error": "Empty query."}

    encoded = urllib.parse.quote_plus(q)
    sp = "&sp=EgIQAg%253D%253D" if target_type == "channel" else ("&sp=EgIQAQ%253D%253D" if target_type == "video" else "")
    url = f"https://www.youtube.com/results?search_query={encoded}{sp}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) >= 400:
                return {"ok": False, "status": "http_error", "channels": [], "videos": [], "error": f"HTTP {resp.status}"}
            html_text = resp.read(1_500_000).decode("utf-8", errors="ignore")
    except Exception as e:
        return {"ok": False, "status": "network_error", "channels": [], "videos": [], "error": str(e)}

    data = _extract_yt_initial_data(html_text)
    channels: List[Dict[str, str]] = []
    videos: List[Dict[str, str]] = []
    if data:
        _walk_yt_results(data, channels, videos)

    return {
        "ok": bool(channels or videos),
        "status": "ok" if (channels or videos) else "no_results",
        "search_url": url,
        "channels": channels[:5],
        "videos": videos[:5],
        "error": "" if (channels or videos) else "No matching YouTube channels or videos found.",
    }


def open_youtube_target(query: str, prefer_channel: Optional[bool] = None, timeout: float = 8.0) -> Tuple[bool, str, Optional[Dict[str, str]]]:
    """
    Resolve and open the best matching YouTube channel or video.
    Never claims a channel/video was opened unless it was actually resolved from YouTube.
    """
    q = (query or "").strip()
    if not q:
        return False, "What should I open on YouTube, Sir?", None

    t_type = "channel" if prefer_channel is True else ("video" if prefer_channel is False else "auto")
    res = search_youtube(q, target_type=t_type, timeout=timeout)

    if not res.get("ok"):
        if res.get("status") == "network_error":
            return False, f"I could not reach YouTube to search for {q} ({res.get('error', 'network error')}).", None
        # Fallback to search results page honestly
        search_url = res.get("search_url") or f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
        webbrowser.open(search_url)
        return True, f"Could not resolve an exact match, so I opened YouTube search results for {q}.", {"type": "search", "title": q, "url": search_url}

    channels = res.get("channels", [])
    videos = res.get("videos", [])

    chosen: Optional[Dict[str, str]] = None
    if prefer_channel is True and channels:
        chosen = channels[0]
    elif prefer_channel is False and videos:
        chosen = videos[0]
    else:
        # Auto: if query closely matches a channel name, prefer channel; otherwise video
        q_low = q.lower()
        for ch in channels:
            if q_low in ch["title"].lower() or ch["title"].lower() in q_low:
                chosen = ch
                break
        if chosen is None:
            chosen = videos[0] if videos else (channels[0] if channels else None)

    if not chosen:
        return False, f"No verified YouTube result found for {q}.", None

    webbrowser.open(chosen["url"])
    kind_label = "YouTube channel" if chosen["type"] == "channel" else "YouTube video"
    return True, f"Opening {kind_label}: {chosen['title']}.", chosen


def control_media_playback(action: str) -> Tuple[bool, str]:
    """
    Control active media playback (YouTube/Spotify/browser) using Windows virtual media keys.
    action: 'play_pause' | 'next' | 'previous' | 'stop'
    """
    if not sys.platform.startswith("win"):
        return False, "Media playback keys are only supported on Windows."

    vk_map = {
        "play_pause": (0xB3, "Toggled play/pause."),
        "pause": (0xB3, "Paused playback."),
        "play": (0xB3, "Resumed playback."),
        "next": (0xB0, "Skipped to next track/video."),
        "previous": (0xB1, "Returned to previous track/video."),
        "stop": (0xB2, "Stopped media playback."),
    }
    act = (action or "").lower().strip()
    if act not in vk_map:
        return False, f"Unsupported media action: {action}"

    vk_code, msg = vk_map[act]
    try:
        KEYEVENTF_EXTENDEDKEY = 0x0001
        KEYEVENTF_KEYUP = 0x0002
        ctypes.windll.user32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY, 0)
        ctypes.windll.user32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        return True, msg
    except Exception as e:
        return False, f"Media control error: {e}"
