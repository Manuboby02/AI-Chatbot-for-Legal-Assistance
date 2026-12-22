import hashlib
import os

import streamlit as st

from answers import answer, api_key, contextual_question, ollama_model
from retrieval import SearchIndex, load_library, read_upload

st.set_page_config(page_title="Indian Law Desk", page_icon="§", layout="centered")

SCOPES = {"Legal library": "All", "Constitution of India": "Constitution",
          "Bharatiya Nyaya Sanhita": "BNS", "Uploaded PDF": "Upload"}


@st.cache_resource
def local_encoder(model):
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(model, local_files_only=True, trust_remote_code=False)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


@st.cache_resource
def public_index(model):
    return SearchIndex(load_library(), local_encoder(model) if model else None)


def render_reply(reply):
    st.markdown(f"**{reply.message}**")
    for claim in reply.claims:
        st.text(f"{claim.statement} [{claim.source}]")
        with st.expander(f"Supporting quotation [{claim.source}]"):
            st.text(claim.quotation)
    for i, p in enumerate(reply.sources, 1):
        with st.expander(f"[{i}] {p.label}", expanded=(i == 1 and not reply.claims)):
            st.text(p.text)
            if p.url:
                page = p.url.partition("#page=")[2]
                label = f"Official PDF · page {page}" if page else "Open government source"
                st.link_button(label, p.url)


with st.sidebar:
    st.header("Sources")
    scope = SCOPES[st.selectbox("Search in", list(SCOPES))]
    upload = None
    if scope == "Upload":
        upload = st.file_uploader("Choose a searchable PDF", type=["pdf"], max_upload_size=12)
        st.caption("Your document is searchable in this session only.")
    else:
        st.caption("Constitution edition of 1 May 2026 · BNS 2023, NCRB reference snapshot · February 2024 commencement notification.")
    modes = ["Ollama (local)", "Source excerpts"]
    if api_key():
        modes.append("Gemini")
    mode = st.radio("Answer mode", modes)
    if mode == "Ollama (local)":
        st.caption(f"Uses {ollama_model()} on the computer running this app.")
    elif mode == "Gemini":
        st.caption("Your question and retrieved text will be sent to Google.")
    if st.button("Clear conversation", width="stretch"):
        st.session_state.turns = []

st.title("Indian Law Desk")
st.write("Explore the Constitution of India and the Bharatiya Nyaya Sanhita with citations to the underlying text.")
st.caption("General legal information. For advice about your circumstances, consult a qualified advocate. Check amendments and commencement notices for the date of the incident.")

model = os.getenv("LEGAL_EMBEDDING_MODEL", "").strip()
if model and local_encoder(model) is None:
    st.warning("The local embedding model is unavailable. Keyword and provision search are active.")
digest = hashlib.sha256(upload.getbuffer()).hexdigest() if upload else None
context_id = (scope, digest, upload.name if upload else None, model)
if st.session_state.get("context_id") != context_id:
    st.session_state.context_id = context_id
    st.session_state.turns = []
    st.session_state.pop("upload_index", None)

index = None
if scope == "Upload" and upload is None:
    st.info("Choose a PDF in Sources to start asking questions about it.")
else:
    try:
        if scope == "Upload":
            if "upload_index" not in st.session_state:
                passages = read_upload(upload.getvalue(), upload.name)
                st.session_state.upload_index = SearchIndex(passages, local_encoder(model) if model else None)
            index = st.session_state.upload_index
        else:
            index = public_index(model)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        if scope == "Upload":
            st.warning(str(error) if isinstance(error, ValueError) else "The PDF could not be indexed.")
        else:
            st.error("The legal library could not be loaded. Check data/library.jsonl.")

turns = st.session_state.turns
for question, reply in turns:
    with st.chat_message("user"):
        st.text(question)
    with st.chat_message("assistant"):
        render_reply(reply)

sample = None
if not turns and scope != "Upload":
    st.subheader("Try a question")
    examples = ["What does Article 21 protect?", "How does BNS section 303 define theft?"]
    for example, target in zip(examples, ("Constitution", "BNS")):
        if scope in ("All", target) and st.button(example):
            sample = example

question = st.chat_input("Ask a legal question in English", max_chars=1500, disabled=index is None) or sample
if question and question.strip() and index is not None:
    previous_question, previous_reply = turns[-1] if turns else ("", None)
    query = contextual_question(question, previous_question, previous_reply.sources if previous_reply else ())
    with st.spinner("Finding supporting passages…"):
        reply = answer(index, query, scope, api_key() if mode == "Gemini" else None,
                       use_ollama=(mode == "Ollama (local)"))
    st.session_state.turns = [*turns[-19:], (question, reply)]
    st.rerun()
