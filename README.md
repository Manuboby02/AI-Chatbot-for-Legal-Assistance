# AI Chatbot for Legal Assistance

Ask questions in English about the Constitution of India and the Bharatiya Nyaya Sanhita (BNS). This Streamlit chatbot uses retrieval-augmented generation (RAG) to find relevant legal passages and a local model running in Ollama to explain them. Each generated claim includes a citation and a supporting quotation so you can check it against the government source. Once the model is installed, you can use the chatbot offline.

## Run locally

Use Python 3.11. From the repository root in PowerShell, run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS or Linux, use `.venv/bin/python` for the last two commands. Open the local URL Streamlit prints. Try “What does Article 21 protect?”, “Compare Articles 14 and 21”, or “What is the punishment for theft under BNS?”

## Generate answers locally with Ollama

Install and start [Ollama](https://ollama.com/download) on the computer running Streamlit. With the default model, download the weights once:

```powershell
ollama pull qwen2.5:3b
```

Start the chatbot and select **Ollama (local)** in the sidebar (the default). Ask “What does Article 21 protect?” and open **Supporting quotation [1]** to check the answer against the excerpt. No API key is required. Once the model is installed, retrieval and generation can run offline.

The app connects to the local Ollama service at `127.0.0.1:11434`. If the app cannot connect, launch Ollama or run `ollama serve`. To choose different local weights, run `ollama list`, set `$env:OLLAMA_MODEL = 'your-installed-model:tag'` before starting Streamlit, and restart the app. Use a local instruction model with structured-output support. The app displays source excerpts if generation fails or a citation fails validation. A matching quote helps you verify the model’s interpretation.

## Answer modes

- **Local source search** opens excerpts with page or section citations. Exact provision numbers take priority. Topic queries use BM25, provision headings and a small vocabulary for everyday terms such as “stolen”. You can restrict a search to either legal text.
- **Gemini explanations** use retrieval-augmented generation. Set `GEMINI_API_KEY` or the original `GOOGLE_API_KEY` in the server environment before starting the app, then select **Gemini** in the sidebar. `GEMINI_MODEL` overrides the default `gemini-flash-latest` alias. The app calls the Gemini REST API. A reply must provide an in-range citation and a quotation found in the cited passage for every claim. These checks establish quotation accuracy. The reader still needs to assess the interpretation. An unavailable provider or invalid citation leaves the excerpts accessible.
- **PDF search** indexes the selectable text of one uploaded document in memory. Citations use its filename and one-based PDF page. Changing the file or search scope starts a fresh conversation. Scanned documents require OCR before upload. The input limits are 12 MB, 500 pages and 3 million extracted characters.

The app retains the most recent 20 turns in the current Streamlit session. It does not write chats or uploaded files to disk. In Gemini mode the question and selected excerpts go to Google, including excerpts from an uploaded PDF when that source is selected. Recognised follow-up questions also include the previous question and first source label.

## Optional local semantic search

For paraphrases, install Sentence Transformers in the same environment and supply a locally available English embedding model, such as a downloaded copy of `sentence-transformers/all-MiniLM-L6-v2`.

```powershell
.\.venv\Scripts\python.exe -m pip install "sentence-transformers>=5.2,<6"
$env:LEGAL_EMBEDDING_MODEL = 'C:\models\all-MiniLM-L6-v2'
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The first search builds the public index in process memory. Semantic and keyword results are combined using reciprocal rank fusion. The model loads from local files only. The app continues with keyword retrieval if the model cannot be loaded.

## Legal sources and coverage

| Collection | Edition and coverage |
| --- | --- |
| Constitution of India | English text from the Legislative Department edition dated 1 May 2026. Includes the preamble, numbered article lookups, schedules and appendices. Citations open the physical PDF page. [Official PDF](https://www.legislative.gov.in/static/uploads/2025/07/c9fe9c9b6840524844316f74bb1c556c.pdf) |
| Bharatiya Nyaya Sanhita, 2023 | Sections 1–358 from the NCRB Sankalan reference, captured 22 December 2026. Each citation opens the numbered section. The publication includes editorial annotations. [NCRB section reference](https://www.ncrb.mha.gov.in/uploads/SankalanPortal/ChaptersBNS.html) |
| BNS commencement | A summary of S.O. 850(E), dated 23 February 2024. The notification set 1 July 2024 for commencement with an exception for section 106(2). Verify later notifications separately. [Official notification, page 2](https://www.mha.gov.in/files/whats_new_documents/BhartiyaNyayaSanhita_24022024.pdf#page=2) |

The library is a dated snapshot. Verify the original page for qualifications, amendment footnotes, omitted provisions and PDF extraction errors. Case law, later amendments, state-specific law, criminal procedure and legal advice on individual cases require additional sources or a qualified advocate.

## Update the library

`data/library.jsonl` is the shipped search corpus. To reproduce it, download the Constitution PDF and NCRB HTML linked above and run the following with the project environment active.

```console
python scripts/build_corpus.py path/to/constitution.pdf path/to/bns.html
python -m unittest discover -s tests -v
```

The builder checks the input hashes, validates expected headings and section numbers, and replaces the corpus after successful extraction. For a new edition, review the source URLs, hashes, page boundaries, article headings and notification in the builder. Update the dates in the sidebar and this README, rebuild, and restart the server to refresh the in-memory index.

## Verification

The test suite covers exact and topical retrieval, citations, out-of-scope queries, commencement, provider failure, PDF ingestion and Streamlit chat interactions. Provider responses are mocked so the tests run offline.

Original PDF chatbot by Manu Boby.
