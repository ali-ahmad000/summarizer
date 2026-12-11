import os
import re

import streamlit as st
from groq import Groq
from youtube_transcript_api import YouTubeTranscriptApi

# ---------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------
st.set_page_config(page_title="YouTube Video Summarizer", page_icon="🎬", layout="wide")
st.title("🎬 YouTube Video Summarizer")
st.caption("Paste a YouTube link (or a transcript), get a clean summary, then ask follow-up questions.")

# ---------------------------------------------------------------
# Sidebar: configuration (API key goes here, not in the code)
# ---------------------------------------------------------------
with st.sidebar:
    st.header("⚙️ Configuration")
    api_key = st.text_input(
        "Enter your Groq API key",
        type="password",
        value=os.environ.get("GROQ_API_KEY", ""),
        help="Get a free key at https://console.groq.com/keys",
    )
    model = st.selectbox(
        "Groq model",
        ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        help="If a model is ever retired, check https://console.groq.com/docs/models for a current one.",
    )
    if st.button("🗑️ Clear everything"):
        for k in ["transcript", "summary", "chat"]:
            st.session_state.pop(k, None)
        st.rerun()

# ---------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------
MAX_CHARS_PER_CHUNK = 9000  # keeps each request small enough for free-tier limits


def extract_video_id(url: str):
    """Pull the 11-character video ID out of most YouTube URL formats."""
    patterns = [
        r"(?:v=)([A-Za-z0-9_-]{11})",
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"youtube\.com/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None


def fetch_transcript(video_id: str) -> str:
    """Get the transcript text (works with old and new versions of the library)."""
    try:
        api = YouTubeTranscriptApi()
        fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB"])
        return " ".join(s.text for s in fetched)
    except AttributeError:
        # Older library versions
        data = YouTubeTranscriptApi.get_transcript(video_id, languages=["en", "en-US", "en-GB"])
        return " ".join(d["text"] for d in data)


def ask_groq(client: Groq, messages, temperature=0.3, max_tokens=1500) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content


def split_text(text: str, size: int):
    return [text[i : i + size] for i in range(0, len(text), size)]


def condense(client: Groq, transcript: str) -> str:
    """For long videos: summarize chunks first, so everything fits in the model."""
    if len(transcript) <= MAX_CHARS_PER_CHUNK:
        return transcript
    notes = []
    chunks = split_text(transcript, MAX_CHARS_PER_CHUNK)
    progress = st.progress(0.0, text="Long video detected, reading it in parts...")
    for i, chunk in enumerate(chunks):
        notes.append(
            ask_groq(
                client,
                [
                    {"role": "system", "content": "You write detailed, factual notes."},
                    {"role": "user", "content": f"Write detailed bullet-point notes of this part of a video transcript:\n\n{chunk}"},
                ],
                max_tokens=800,
            )
        )
        progress.progress((i + 1) / len(chunks), text=f"Processed part {i + 1} of {len(chunks)}")
    progress.empty()
    return "\n\n".join(notes)


def make_summary(client: Groq, material: str) -> str:
    prompt = f"""Summarize the following video content for a beginner.
Use exactly this format in Markdown:

## Overview
(2-3 sentences)

## Key Points
(5-8 bullet points)

## Conclusion
(2-3 sentences)

Content:
{material}"""
    return ask_groq(
        client,
        [
            {"role": "system", "content": "You are a clear, accurate video summarizer."},
            {"role": "user", "content": prompt},
        ],
    )


# ---------------------------------------------------------------
# Input section
# ---------------------------------------------------------------
tab_link, tab_text = st.tabs(["🔗 YouTube link", "📝 Paste transcript"])

with tab_link:
    url = st.text_input("YouTube URL", placeholder="https://www.youtube.com/watch?v=...")
    go_link = st.button("Summarize video", type="primary", key="go_link")

with tab_text:
    pasted = st.text_area("Paste transcript here", height=200)
    go_text = st.button("Summarize transcript", type="primary", key="go_text")

if go_link or go_text:
    if not api_key:
        st.error("Please enter your Groq API key in the sidebar.")
        st.stop()

    transcript = None
    if go_link:
        vid = extract_video_id(url.strip()) if url else None
        if not vid:
            st.error("That doesn't look like a valid YouTube link.")
            st.stop()
        try:
            with st.spinner("Fetching transcript..."):
                transcript = fetch_transcript(vid)
        except Exception as e:
            st.error(
                "Could not get the transcript (captions may be disabled, or YouTube blocked the request). "
                "Try the 'Paste transcript' tab instead.\n\n"
                f"Details: {e}"
            )
            st.stop()
    else:
        transcript = pasted.strip()
        if not transcript:
            st.error("Please paste a transcript first.")
            st.stop()

    try:
        client = Groq(api_key=api_key)
        material = condense(client, transcript)
        with st.spinner("Writing summary..."):
            summary = make_summary(client, material)
    except Exception as e:
        st.error(f"Groq API error: {e}")
        st.stop()

    st.session_state["transcript"] = material  # condensed notes if the video was long
    st.session_state["summary"] = summary
    st.session_state["chat"] = []  # reset chat for the new video

# ---------------------------------------------------------------
# Summary + follow-up chat
# ---------------------------------------------------------------
if "summary" in st.session_state:
    st.divider()
    st.markdown(st.session_state["summary"])

    st.divider()
    st.subheader("💬 Ask follow-up questions")

    for msg in st.session_state.get("chat", []):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    question = st.chat_input("Ask something about the video...")
    if question:
        if not api_key:
            st.error("Please enter your Groq API key in the sidebar.")
            st.stop()

        st.session_state["chat"].append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)

        system = (
            "You answer questions about a YouTube video using only the transcript/notes below. "
            "If the answer isn't there, say so.\n\n"
            f"VIDEO CONTENT:\n{st.session_state['transcript'][:20000]}"
        )
        history = st.session_state["chat"][-8:]  # keep recent turns only
        try:
            client = Groq(api_key=api_key)
            with st.chat_message("assistant"):
                with st.spinner("Thinking..."):
                    answer = ask_groq(client, [{"role": "system", "content": system}] + history)
                st.markdown(answer)
            st.session_state["chat"].append({"role": "assistant", "content": answer})
        except Exception as e:
            st.error(f"Groq API error: {e}")
