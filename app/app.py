import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
MAX_CHARS = 500
EXAMPLES = {
    "Hello": "សួស្តី! ស្វាគមន៍មកកាន់កម្មវិធីបម្លែងអត្ថបទទៅជាសំឡេង។",
    "Thank you": "សូមអរគុណច្រើនសម្រាប់ការជួយរបស់អ្នក។",
    "Weather": "ថ្ងៃនេះអាកាសធាតុល្អណាស់ ព្រះអាទិត្យរះភ្លឺចែងចាំង។",
}

st.set_page_config(
    page_title="Khmer Spark TTS",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+Khmer:wght@400;600&family=Inter:wght@400;600;700&display=swap');
    html, body, [class*="css"] { font-family: 'Inter', 'Noto Sans Khmer', sans-serif; }
    textarea { font-family: 'Noto Sans Khmer', 'Inter', sans-serif !important; font-size: 1.15rem !important; line-height: 1.7 !important; }
    .block-container { padding-top: 2rem; max-width: 1100px; }
    .hero {
        padding: 1.8rem 2rem; border-radius: 18px; margin-bottom: 1.5rem; color: #fff;
        background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 55%, #db2777 100%);
        box-shadow: 0 10px 30px rgba(79, 70, 229, .25);
    }
    .hero h1 { margin: 0; font-size: 2.1rem; font-weight: 700; color: #fff; }
    .hero p { margin: .4rem 0 0; opacity: .92; font-size: 1.02rem; }
    .badge {
        display: inline-block; padding: .2rem .7rem; border-radius: 999px; font-size: .78rem;
        font-weight: 600; margin-right: .4rem; background: rgba(255,255,255,.2); color: #fff;
    }
    .pill { display: inline-block; padding: .15rem .65rem; border-radius: 999px; font-size: .8rem; font-weight: 600; }
    .pill.ok { background: #dcfce7; color: #166534; }
    .pill.warn { background: #fef9c3; color: #854d0e; }
    .pill.bad { background: #fee2e2; color: #991b1b; }
    .stButton > button { border-radius: 10px; font-weight: 600; }
    </style>
    """,
    unsafe_allow_html=True,
)


def fetch_health():
    try:
        response = requests.get(f"{API_URL}/health", timeout=5)
        response.raise_for_status()
        return response.json(), None
    except requests.RequestException as exc:
        return None, str(exc)


def pill(label, state):
    return f'<span class="pill {state}">{label}</span>'


health, health_error = fetch_health()

# Sidebar
with st.sidebar:
    st.header("⚙️ Settings")
    st.caption("Generation controls")
    temperature = st.slider("Temperature", 0.1, 1.5, 0.8, 0.05, help="Higher = more varied speech")
    top_p = st.slider("Top-p", 0.1, 1.0, 1.0, 0.05)
    top_k = st.slider("Top-k", 1, 200, 50)
    max_tokens = st.slider("Max audio tokens", 256, 4096, 2048, 128, help="Limits audio length")
    st.divider()
    st.subheader("Backend")
    if health:
        st.markdown(pill("Online", "ok"), unsafe_allow_html=True)
    else:
        st.markdown(pill("Offline", "bad"), unsafe_allow_html=True)
    st.caption(f"`{API_URL}`")
    if st.button("🔄 Refresh status", use_container_width=True):
        st.rerun()

# Hero
model_name = health["model_id"] if health else "Khmer-Spark-TTS"
st.markdown(
    f"""
    <div class="hero">
        <span class="badge">Text-to-Speech</span><span class="badge">Khmer</span><span class="badge">Spark-TTS 0.5B</span>
        <h1>🎙️ Khmer Spark TTS</h1>
        <p>Turn Khmer text into natural speech, running locally in Docker.<br>Model: {model_name}</p>
    </div>
    """,
    unsafe_allow_html=True,
)

st.session_state.setdefault("khmer_text", "សួស្តី!")

tab_tts, tab_status = st.tabs(["🗣️ Synthesize", "📊 System status"])

# Synthesize tab
with tab_tts:
    st.markdown("##### Quick examples")
    cols = st.columns(len(EXAMPLES))
    for col, (name, text) in zip(cols, EXAMPLES.items()):
        if col.button(name, use_container_width=True, key=f"ex_{name}"):
            st.session_state["khmer_text"] = text

    with st.container(border=True):
        text = st.text_area(
            "Khmer text",
            key="khmer_text",
            height=180,
            max_chars=MAX_CHARS,
            placeholder="វាយអត្ថបទខ្មែរនៅទីនេះ…",
        )
        left, right = st.columns([3, 1])
        left.caption(f"{len(text)} / {MAX_CHARS} characters")
        generate = right.button(
            "✨ Generate speech",
            type="primary",
            use_container_width=True,
            disabled=not text.strip() or health is None,
        )

    if generate:
        with st.spinner("Generating speech… the first request also loads the model, so it can take a minute."):
            try:
                resp = requests.post(
                    f"{API_URL}/tts",
                    json={
                        "text": text,
                        "temperature": temperature,
                        "top_p": top_p,
                        "top_k": top_k,
                        "max_new_tokens": max_tokens,
                    },
                    timeout=600,
                )
                if resp.ok:
                    st.session_state["audio"] = resp.content
                    st.session_state["audio_text"] = text
                    st.session_state["audio_secs"] = resp.headers.get("X-Audio-Seconds")
                else:
                    detail = resp.json().get("detail", resp.text) if resp.headers.get(
                        "content-type", "").startswith("application/json") else resp.text
                    st.error(f"Generation failed ({resp.status_code}): {detail}", icon="⚠️")
            except requests.RequestException as exc:
                st.error(f"Backend unavailable: {exc}", icon="🔌")

    with st.container(border=True):
        st.markdown("##### Output")
        if "audio" in st.session_state:
            st.audio(st.session_state["audio"], format="audio/wav")
            st.caption(f"{st.session_state.get('audio_secs', '?')} s · “{st.session_state['audio_text'][:60]}”")
            st.download_button(
                "⬇️ Download WAV",
                st.session_state["audio"],
                file_name="khmer_speech.wav",
                mime="audio/wav",
            )
        else:
            st.caption("The generated audio will appear here.")

# Status tab
with tab_status:
    if health_error:
        st.error(f"Backend unavailable: {health_error}", icon="🔌")
        st.caption("Make sure the backend container is running: `docker compose up -d`")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Backend", "Online")
        c2.metric("GPU (CUDA)", "Available" if health["cuda_available"] else "Not found")
        c3.metric("Model files", "Downloaded" if health["model_downloaded"] else "Missing")
        c4.metric("Model loaded", "Yes" if health["model_loaded"] else "No")

        if not health["model_downloaded"]:
            st.warning(
                "Model files are not downloaded yet. Run: "
                "`docker compose run --rm --no-deps backend python backend.py download`",
                icon="⬇️",
            )

        with st.container(border=True):
            st.markdown("##### Models")
            st.markdown(f"- **Khmer LLM:** `{health['model_id']}`\n- **Audio tokenizer base:** `{health['base_model_id']}`")

        with st.expander("Raw /health response"):
            st.json(health)
