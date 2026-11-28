"""
VoiceMate Laptop Agent - Search Helper Module.
Opens Google, YouTube, and web destinations in default laptop browser (Chrome-first).
Includes real-time YouTube video resolver, multi-title search extractor,
and title/ordinal matching helpers for interactive YouTube workflows.
"""
import json
import re
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional, Tuple

from src.helpers.workflow_utils import select_ranked_item


class SearchHelper:
    _YOUTUBE_HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    @staticmethod
    def search_in_google(query: str) -> str:
        """Searches Google for the given query."""
        try:
            encoded_query = urllib.parse.quote_plus(query.strip())
            url = f"https://www.google.com/search?q={encoded_query}"
            if not webbrowser.open(url):
                return "ডিফল্ট ব্রাউজার Google সার্চ খুলতে পারেনি"
            return f"গুগলে {query} সার্চ করা হচ্ছে"
        except Exception:
            return "গুগল সার্চ করতে ব্যর্থ হয়েছে"

    @staticmethod
    def search_in_youtube(query: str) -> str:
        """Searches YouTube for the given query."""
        try:
            encoded_query = urllib.parse.quote_plus(query.strip())
            url = f"https://www.youtube.com/results?search_query={encoded_query}"
            if not webbrowser.open(url):
                return "ডিফল্ট ব্রাউজার YouTube সার্চ খুলতে পারেনি"
            return f"ইউটিউবে {query} সার্চ করা হচ্ছে"
        except Exception:
            return "ইউটিউব সার্চ করতে ব্যর্থ হয়েছে"

    @classmethod
    def open_youtube_in_chrome(cls, url: str = "https://www.youtube.com") -> bool:
        """Opens YouTube (or a direct YouTube video/search URL) in the browser."""
        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False

    @staticmethod
    def _clean_youtube_query(query: str) -> str:
        """Strips leading action verbs from a YouTube query string."""
        clean_q = (query or "").strip()
        for pfx in ["ওপেন ", "open ", "প্লে ", "play ", "চালাও ", "বাজাও ", "শোনাও "]:
            if clean_q.lower().startswith(pfx):
                clean_q = clean_q[len(pfx):].strip()
        return clean_q

    @classmethod
    def _extract_yt_text(cls, value: Any) -> str:
        """Extracts plain text from YouTube JSON title/label objects."""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, dict):
            if isinstance(value.get("simpleText"), str):
                return value["simpleText"].strip()
            runs = value.get("runs")
            if isinstance(runs, list):
                parts = [str(r.get("text", "")) for r in runs if isinstance(r, dict) and r.get("text")]
                return "".join(parts).strip()
        return ""

    @classmethod
    def _iter_video_renderers(cls, node: Any):
        """Yields videoRenderer dicts recursively from parsed ytInitialData."""
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                renderer = current.get("videoRenderer")
                if isinstance(renderer, dict) and renderer.get("videoId"):
                    yield renderer
                # Push values in reverse to preserve document top-to-bottom order
                for val in reversed(list(current.values())):
                    if isinstance(val, (dict, list)):
                        stack.append(val)
            elif isinstance(current, list):
                for item in reversed(current):
                    if isinstance(item, (dict, list)):
                        stack.append(item)

    @classmethod
    def _extract_youtube_videos_from_html(
        cls, html: str, limit: int = 8, fallback_title: str = ""
    ) -> List[Dict[str, str]]:
        """Parses ranked YouTube video entries (video_id, title, channel, duration, url) from search HTML."""
        results: List[Dict[str, str]] = []
        seen_ids = set()

        # 1. Structured ytInitialData JSON parse for accurate paired titles and channels
        data_match = re.search(
            r"(?:var\s+ytInitialData\s*=|ytInitialData\s*=)\s*(\{.*?\});\s*</script>",
            html,
            flags=re.DOTALL,
        )
        if data_match:
            try:
                data = json.loads(data_match.group(1))
                for renderer in cls._iter_video_renderers(data):
                    vid = str(renderer.get("videoId", "")).strip()
                    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid) or vid in seen_ids:
                        continue
                    title = cls._extract_yt_text(renderer.get("title")) or fallback_title or vid
                    channel = (
                        cls._extract_yt_text(renderer.get("longBylineText"))
                        or cls._extract_yt_text(renderer.get("ownerText"))
                        or cls._extract_yt_text(renderer.get("shortBylineText"))
                    )
                    duration = cls._extract_yt_text(renderer.get("lengthText"))
                    seen_ids.add(vid)
                    results.append({
                        "index": str(len(results) + 1),
                        "video_id": vid,
                        "title": title,
                        "channel": channel,
                        "duration": duration,
                        "url": f"https://www.youtube.com/watch?v={vid}&autoplay=1",
                    })
                    if len(results) >= limit:
                        return results
            except Exception:
                pass

        # 2. Regex fallback (supports minimal HTML fixtures or layout changes)
        for match in re.finditer(r'"videoId":"([a-zA-Z0-9_-]{11})"', html):
            vid = match.group(1)
            if vid in seen_ids:
                continue
            window = html[match.end():match.end() + 1800]
            title_match = re.search(r'"title":\{"runs":\[\{"text":"([^"]+)"\}', window)
            if not title_match:
                title_match = re.search(r'"title":\{"simpleText":"([^"]+)"', window)
            title = title_match.group(1) if title_match else (fallback_title or vid)
            if "\\u" in title:
                try:
                    title = json.loads(f'"{title}"')
                except Exception:
                    pass
            seen_ids.add(vid)
            results.append({
                "index": str(len(results) + 1),
                "video_id": vid,
                "title": title,
                "channel": "",
                "duration": "",
                "url": f"https://www.youtube.com/watch?v={vid}&autoplay=1",
            })
            if len(results) >= limit:
                return results

        if not results:
            for vid in re.findall(r"/watch\?v=([a-zA-Z0-9_-]{11})", html):
                if vid in seen_ids:
                    continue
                seen_ids.add(vid)
                results.append({
                    "index": str(len(results) + 1),
                    "video_id": vid,
                    "title": fallback_title or vid,
                    "channel": "",
                    "duration": "",
                    "url": f"https://www.youtube.com/watch?v={vid}&autoplay=1",
                })
                if len(results) >= limit:
                    break

        return results

    @classmethod
    def search_youtube_videos(cls, query: str, limit: int = 6) -> List[Dict[str, str]]:
        """Fetches top YouTube search results with video titles and watch URLs."""
        clean_q = cls._clean_youtube_query(query)
        if not clean_q:
            return []
        encoded = urllib.parse.quote_plus(clean_q)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"
        try:
            req = urllib.request.Request(search_url, headers=cls._YOUTUBE_HEADERS)
            with urllib.request.urlopen(req, timeout=5) as response:
                html = response.read().decode("utf-8", errors="ignore")
            return cls._extract_youtube_videos_from_html(
                html, limit=limit, fallback_title=clean_q
            )
        except Exception:
            return []

    @classmethod
    def select_youtube_video(
        cls, videos: List[Dict[str, str]], selector: str
    ) -> Optional[Dict[str, str]]:
        """
        Matches a video from search results by ordinal index (1st, ২ নম্বর, প্রথম)
        or intelligent title keyword/fuzzy matching.
        """
        return select_ranked_item(videos, selector, label_keys=("title",))

    @classmethod
    def resolve_youtube_watch_url(cls, query: str) -> Tuple[str, str]:
        """
        Resolves the first direct playable watch URL (watch?v=...) and video title for a query.
        Falls back to search results URL if resolution times out.
        """
        clean_q = cls._clean_youtube_query(query)
        encoded = urllib.parse.quote_plus(clean_q)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"

        videos = cls.search_youtube_videos(clean_q, limit=1)
        if videos:
            return videos[0]["url"], videos[0]["title"]

        return search_url, clean_q

    @classmethod
    def play_youtube_song(cls, query: str) -> Tuple[bool, str, str, str]:
        """
        Opens a YouTube video/search URL as a browser-only fallback.
        Browser navigation alone is not treated as verified playback.
        Returns: (success, video_title, message, watch_url)
        """
        try:
            watch_url, title = cls.resolve_youtube_watch_url(query)
            opened = webbrowser.open(watch_url)
            if not opened:
                return False, title, "ডিফল্ট ব্রাউজার YouTube URL খোলেনি।", watch_url
            if "watch?v=" not in watch_url:
                return (
                    False,
                    title,
                    "YouTube search results খোলা হয়েছে, কিন্তু নির্দিষ্ট ভিডিও পাওয়া যায়নি।",
                    watch_url,
                )
            return (
                False,
                title,
                "ভিডিওর পেজ খোলা হয়েছে, কিন্তু browser-only mode-এ playback যাচাই করা যায়নি।",
                watch_url,
            )
        except Exception as e:
            fallback_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
            try:
                opened = webbrowser.open(fallback_url)
            except Exception as fallback_error:
                return (
                    False,
                    query,
                    f"YouTube playback শুরু করা যায়নি; browser fallback-ও ব্যর্থ হয়েছে: {fallback_error}",
                    fallback_url,
                )
            detail = "search page খোলা হয়েছে" if opened else "browser URL খুলতে পারেনি"
            return False, query, f"YouTube playback শুরু করা যায়নি; {detail}: {e}", fallback_url

    @staticmethod
    def open_website(url: str) -> str:
        """Opens a website in the default browser."""
        try:
            target_url = url.strip()
            if not (target_url.startswith("http://") or target_url.startswith("https://")):
                target_url = f"https://{target_url}"
            if not webbrowser.open(target_url):
                return "ডিফল্ট ব্রাউজার ওয়েবসাইটটি খুলতে পারেনি"
            return "ওয়েবসাইট ওপেন করা হচ্ছে"
        except Exception:
            return "ওয়েবসাইট ওপেন করতে ব্যর্থ হয়েছে"
