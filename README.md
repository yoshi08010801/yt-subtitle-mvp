# YT Subtitle MVP

Simple desktop tool to fetch subtitles from YouTube videos  
and export them as SRT / TXT files.

## Features

- Download subtitles (SRT / VTT, etc.) with `yt-dlp`
- Support multiple languages (ja, en, …)
- View subtitle body text on the screen
- Download original subtitle file or body-only TXT
- Delete selected / all subtitle files from the app

## How to run (dev)

```bash
pip install -r requirements.txt
streamlit run app.py
