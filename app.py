import re
from pathlib import Path
from typing import List

import streamlit as st
import subprocess
import sys

from youtube_transcript_api import (
    YouTubeTranscriptApi,
    NoTranscriptFound,
    TranscriptsDisabled,
)

# Folder to store subtitles
SUBS_DIR = Path("subs")
# Use the current Python executable to run yt-dlp
PYTHON_EXE = sys.executable

# Subtitle file extensions we want to handle
SUB_EXTS = [".srt", ".vtt", ".ass", ".ttml", ".srv1", ".srv2", ".srv3"]

# Supported subtitle languages (major languages + a few more)
LANG_MAP = {
    "Japanese (ja)": "ja",
    "English (en)": "en",
    "Chinese Simplified (zh-Hans)": "zh-Hans",
    "Chinese Traditional (zh-Hant)": "zh-Hant",
    "Korean (ko)": "ko",

    "Spanish (es)": "es",
    "French (fr)": "fr",
    "German (de)": "de",
    "Italian (it)": "it",
    "Portuguese (pt)": "pt",

    "Russian (ru)": "ru",
    "Hindi (hi)": "hi",
    "Arabic (ar)": "ar",

    "Thai (th)": "th",
    "Vietnamese (vi)": "vi",
    "Indonesian (id)": "id",
    "Turkish (tr)": "tr",
}

# =======================
#  Helper for transcript
# =======================

def extract_video_id(url: str) -> str:
    """
    Extract YouTube video ID from various URL formats.
    Examples:
      https://www.youtube.com/watch?v=abcd1234xyz  -> abcd1234xyz
      https://youtu.be/abcd1234xyz                 -> abcd1234xyz
      https://www.youtube.com/shorts/abcd1234xyz   -> abcd1234xyz
    """
    # watch?v=XXXX
    m = re.search(r"v=([0-9A-Za-z_\-]{11})", url)
    if m:
        return m.group(1)
    # youtu.be/XXXX
    m = re.search(r"youtu\.be/([0-9A-Za-z_\-]{11})", url)
    if m:
        return m.group(1)
    # shorts/XXXX
    m = re.search(r"shorts/([0-9A-Za-z_\-]{11})", url)
    if m:
        return m.group(1)
    # embed/XXXX
    m = re.search(r"embed/([0-9A-Za-z_\-]{11})", url)
    if m:
        return m.group(1)

    raise ValueError("Could not extract video ID from URL.")


def seconds_to_timestamp(sec: float) -> str:
    """Convert seconds (float) to SRT timestamp: HH:MM:SS,mmm"""
    if sec < 0:
        sec = 0
    hours = int(sec // 3600)
    minutes = int((sec % 3600) // 60)
    seconds = int(sec % 60)
    millis = int((sec - int(sec)) * 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def fetch_transcript_as_srt(url: str, langs: List[str], out_dir: Path) -> Path:
    """
    Fallback method:
    Use youtube-transcript-api to fetch the "transcript" and
    save it as an SRT file in subs/.
    """
    out_dir.mkdir(exist_ok=True)
    video_id = extract_video_id(url)

    # If no explicit langs, try Japanese → English as default
    lang_candidates = langs or ["ja", "en"]

    # Get transcript list (YouTube side auto-selects a supported language)
    transcript = YouTubeTranscriptApi.get_transcript(
        video_id,
        languages=lang_candidates,
    )

    lines: list[str] = []
    for idx, item in enumerate(transcript, start=1):
        start = float(item.get("start", 0.0))
        duration = float(item.get("duration", 0.0))
        end = start + duration
        text = item.get("text", "").replace("\n", " ")

        lines.append(str(idx))
        lines.append(
            f"{seconds_to_timestamp(start)} --> {seconds_to_timestamp(end)}"
        )
        lines.append(text)
        lines.append("")  # blank line

    srt_text = "\n".join(lines)

    # Use first language candidate for filename suffix
    primary_lang = lang_candidates[0]
    out_path = out_dir / f"{video_id}.{primary_lang}.transcript.srt"
    out_path.write_text(srt_text, encoding="utf-8")

    return out_path


# =========================================
# ① Download subtitles from YouTube with yt-dlp
# =========================================

def download_subtitles(url: str, langs: List[str], out_dir: Path) -> Path:
    """
    Two-step strategy:

    1. Try to download subtitle files via yt-dlp (SRT/VTT/etc.).
       - Check all subtitle extensions (SUB_EXTS).
       - Only use files that were newly created or updated by this run.
    2. If nothing new/updated for those languages, fall back to
       youtube-transcript-api and save as SRT.

    Returns the newest subtitle file Path.
    """
    out_dir.mkdir(exist_ok=True)
    lang_arg = ",".join(langs) if langs else "all"

    # 1) Before: files and their mtimes (for all subtitle extensions)
    before = {
        p: p.stat().st_mtime
        for ext in SUB_EXTS
        for p in out_dir.glob(f"*{ext}")
    }

    cmd = [
        PYTHON_EXE, "-m", "yt_dlp",
        url,
        "--skip-download",          # Do not download the video itself
        "--write-subs",             # Normal subtitles
        "--write-auto-subs",        # Allow auto-generated subtitles
        "--sub-format", "srt",      # Ask yt-dlp to convert if possible
        "--sub-langs", lang_arg,    # e.g. "en,ja"
        "-o", str(out_dir / "%(title)s.%(ext)s"),
    ]

    print("Running:", " ".join(cmd))

    # Run yt-dlp; if it totally fails, we'll still try transcript fallback
    yt_dlp_failed = False
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError:
        yt_dlp_failed = True

    # 2) After: files and their mtimes (for all subtitle extensions)
    after = {
        p: p.stat().st_mtime
        for ext in SUB_EXTS
        for p in out_dir.glob(f"*{ext}")
    }

    def is_target_lang(path: Path) -> bool:
        """
        Check if filename looks like it belongs to any of the selected languages.
        Examples:
          title.en.srt
          title.ja.vtt
          title.en.srv1
        """
        name = path.name.lower()
        for lang in langs or []:
            lang = lang.lower()
            # contains ".en." or ".ja." etc.
            if f".{lang}." in name:
                return True
            # endswith ".en.srt", ".en.vtt", ".en.ass", ...
            for ext in SUB_EXTS:
                if name.endswith(f".{lang}{ext}"):
                    return True
        return False

    # 3) Files that were newly created or updated in this run
    touched: List[Path] = []
    for p, mtime_after in after.items():
        mtime_before = before.get(p)
        # new file or overwritten file
        if (mtime_before is None) or (mtime_after != mtime_before):
            # if no langs were specified, accept everything
            if (not langs) or is_target_lang(p):
                touched.append(p)

    # 4) If yt-dlp succeeded and we got something → use newest touched file
    if touched:
        touched.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return touched[0]

    # 5) If nothing new or yt-dlp failed → fallback to transcript API
    try:
        return fetch_transcript_as_srt(url, langs, out_dir)
    except (NoTranscriptFound, TranscriptsDisabled) as e:
        # 文字起こし自体が無い・禁止されている
        raise FileNotFoundError(
            "No subtitles or transcript were available for this video.\n\n"
            f"Reason from YouTube transcript API: {e}"
        )
    except ValueError as e:
        # video ID 抽出失敗など
        raise FileNotFoundError(
            f"Failed to fetch transcript (URL issue?): {e}"
        )


# ---------- ② Convert subtitle → plain text ----------

def subtitle_to_plain_text(text: str) -> str:
    """
    Convert subtitle content into plain text:

    - Remove typical index lines (pure numbers)
    - Remove timestamp lines (contain -->)
    - Keep other lines as body
    This works for .srt and many .vtt-style subtitles.
    """
    lines = []
    for line in text.splitlines():
        line = line.strip()
        # Line with only an index number
        if re.match(r"^\d+$", line):
            continue
        # Timestamp line (contains -->)
        if "-->" in line:
            continue
        if line:
            lines.append(line)

    return "\n".join(lines)


# ---------- ③ Streamlit App ----------

def main():
    st.title("YouTube Subtitle Extractor (All Subtitle Formats + Transcript Fallback)")

    st.write(
        "1️⃣ Fetch subtitles from YouTube and save them (SRT / VTT / etc.)\n"
        "   → If no files are created, automatically fall back to YouTube transcript\n"
        "2️⃣ Show subtitle text (body only) on screen\n"
        "3️⃣ Download the original subtitle file or body-only TXT\n"
        "4️⃣ Delete selected / all subtitle files"
    )

    # --- STEP1: Fetch subtitles ---
    st.subheader("STEP 1: Fetch subtitles")

    # URL input
    url = st.text_input("Enter a YouTube URL", "")

    # Language selection (multi-select)
    lang_labels = list(LANG_MAP.keys())
    selected_labels = st.multiselect(
        "Select subtitle language(s)",
        lang_labels,
        default=["English (en)"],  # defaultを英語のみに変更
    )

    if st.button("Fetch subtitles and save to subs/"):
        if not url.strip():
            st.error("Please enter a YouTube URL.")
        elif not selected_labels:
            st.error("Please select at least one subtitle language.")
        else:
            try:
                # Convert labels to actual language codes
                langs = [LANG_MAP[label] for label in selected_labels]

                latest_sub = download_subtitles(url.strip(), langs, SUBS_DIR)
                st.success(f"Subtitle file saved as: {latest_sub.name}")
                # Remember the latest subtitle filename
                st.session_state["last_sub_name"] = latest_sub.name
            except FileNotFoundError as e:
                st.error(str(e))
            except subprocess.CalledProcessError as e:
                # （基本的には download_subtitles 内で捕まえているので来ない想定）
                st.error("yt-dlp encountered an error during execution.")
                st.code(str(e))
            except Exception as e:
                st.error(f"Unexpected error occurred: {e!r}")

    st.divider()

    # --- STEP2: View, delete & download subtitles ---
    st.subheader("STEP 2: View / delete / download subtitles")

    # Find subtitle files in subs/ (all supported extensions)
    if SUBS_DIR.exists():
        subtitle_files = []
        for ext in SUB_EXTS:
            subtitle_files.extend(SUBS_DIR.glob(f"*{ext}"))
        # remove duplicates & sort by mtime (newest first)
        subtitle_files = sorted(
            set(subtitle_files),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    else:
        subtitle_files = []

    if not subtitle_files:
        st.info("No subtitle files found in the subs/ folder yet. Please run STEP 1 first.")
        return

    file_options = [p.name for p in subtitle_files]

    # If we have a "last_sub_name", select it by default
    default_index = 0
    if "last_sub_name" in st.session_state:
        try:
            default_index = file_options.index(st.session_state["last_sub_name"])
        except ValueError:
            default_index = 0

    selected_name = st.selectbox(
        "Choose a subtitle file to view",
        file_options,
        index=default_index,
    )
    selected_path = SUBS_DIR / selected_name

    # 🔥 Delete buttons (selected / all)
    del_col1, del_col2 = st.columns(2)
    with del_col1:
        if st.button("🗑 Delete selected file"):
            try:
                selected_path.unlink()
                st.success(f"Deleted: {selected_name}")

                # Clear last_sub_name if it was this file
                if st.session_state.get("last_sub_name") == selected_name:
                    del st.session_state["last_sub_name"]

                st.rerun()
            except FileNotFoundError:
                st.warning("File was already deleted.")

    with del_col2:
        if st.button("🔥 Delete ALL subtitle files in subs/"):
            count = 0
            for p in subtitle_files:
                try:
                    p.unlink()
                    count += 1
                except FileNotFoundError:
                    pass

            if "last_sub_name" in st.session_state:
                del st.session_state["last_sub_name"]

            st.success(f"Deleted {count} subtitle file(s) from subs/.")
            st.rerun()

    # Read subtitle file → convert to plain text
    if selected_path.exists():
        raw_text = selected_path.read_text(encoding="utf-8", errors="ignore")
        plain_text = subtitle_to_plain_text(raw_text)

        st.caption("▼ Subtitle text (body only)")
        st.text_area("Subtitle text", plain_text, height=300)

        # Download buttons
        col1, col2 = st.columns(2)
        with col1:
            st.download_button(
                "Download original subtitle file",
                data=raw_text,
                file_name=selected_name,
                mime="text/plain",
            )
        with col2:
            txt_name = selected_path.with_suffix(".txt").name
            st.download_button(
                "Download TXT (body only)",
                data=plain_text,
                file_name=txt_name,
                mime="text/plain",
            )
    else:
        st.info("Selected file was deleted. Please select another file from the list.")


if __name__ == "__main__":
    main()
