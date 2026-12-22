"""Provision-aware local search. Only the public library is shared across sessions."""
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

LIBRARY = Path(__file__).resolve().parent / "data" / "library.jsonl"
STOP = set("""a an the is are was were will would could should can be being been do does did
i me my we our you your this that these those it its and or of to in on by from for as at with
what which who how why when where tell give explain says say about under indian india constitution
bns bharatiya nyaya sanhita bharat nyay samhitha section article legal law laws please does mean
means defined define according provisions provision protect protects if someone into come
today date could would happens happen happened get got covering cover covers compare""".split())
ALIASES = {"stole": "theft", "stolen": "theft", "stealing": "theft", "thief": "theft",
           "arrested": "arrest", "schooling": "education", "scammed": "cheating",
           "scam": "cheating", "kidnapped": "kidnapping", "threatened": "intimidation",
           "punished": "punishment", "penalty": "punishment", "penalties": "punishment"}
REFERENCE = re.compile(r"(?<!\w)(articles?|arts?\.?|sections?|secs?\.?|bns|§)\s*[-.:]?\s*(\d+[a-z]*)\b", re.I)
OTHER_ACT = re.compile(r"\b(ipc|crpc|bnss|bsa|indian penal code|code of criminal procedure|"
                       r"nagarik suraksha|sakshya adhiniyam|evidence act|income tax act)\b", re.I)


@dataclass(frozen=True)
class Passage:
    collection: str
    number: str
    title: str
    url: str
    text: str

    @property
    def label(self):
        if self.collection == "BNS":
            return f"BNS § {self.number} · {self.title}"
        if self.collection == "Constitution" and self.number and self.number != "Preamble":
            return f"Article {self.number} · {self.title}"
        return self.title


def chunks(passage, size=185, overlap=30):
    if passage.collection == "Constitution" and "[PDF page notes]" in passage.text:
        body, notes = passage.text.split("[PDF page notes]", 1)
        yield from chunks(replace(passage, text=body), size, overlap)
        yield from chunks(replace(passage, title=f"Editorial notes · PDF page {passage.url.split('=')[-1]}",
                                  number="", text=notes), size, overlap)
        return
    words = passage.text.split()
    for start in range(0, len(words), size - overlap):
        yield replace(passage, text=" ".join(words[start:start + size]))
        if start + size >= len(words):
            break


def load_library():
    with LIBRARY.open(encoding="utf-8") as stream:
        return [chunk for line in stream for chunk in chunks(Passage(*json.loads(line)))]


def read_upload(data, name):
    if len(data) > 12 * 1024**2:
        raise ValueError("Choose a PDF smaller than 12 MB.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Choose an unlocked PDF.")
        if len(reader.pages) > 500:
            raise ValueError("Choose a PDF with at most 500 pages.")
        passages = []
        characters = 0
        for n, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            characters += len(text)
            if characters > 3_000_000:
                raise ValueError("The extracted text is too large. Upload a shorter document.")
            passages.extend(chunks(Passage("Upload", "", f"{name} · PDF page {n}", "", text)))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("This PDF could not be read. Try a text-based, unlocked PDF.") from exc
    if not passages:
        raise ValueError("No selectable text was found. Run OCR before uploading this PDF.")
    return passages


def tokens(text):
    text = re.sub(r"\b(?:come|came|comes) into force\b", "commencement", text, flags=re.I)
    return [ALIASES.get(word, word) for word in re.findall(r"[a-z]{2,}", text.lower()) if word not in STOP]


def references(question):
    refs = []
    for match in REFERENCE.finditer(question):
        collection = "Constitution" if match[1].lower().startswith("art") else "BNS"
        numbers = [match[2]]
        # Handle lists such as "Articles 14 and 21" without treating years as references.
        if match[1].lower().rstrip(".").endswith("s"):
            tail = re.match(r"(?:(?:\s*,\s*|\s+and\s+)\d+[A-Za-z]*\b)+", question[match.end():], re.I)
            if tail:
                numbers.extend(re.findall(r"\d+[a-z]*", tail[0], re.I))
        refs.extend((collection, n.upper()) for n in numbers)
    return list(dict.fromkeys(refs))


class SearchIndex:
    def __init__(self, passages, encoder=None):
        self.passages = tuple(passages)
        self.encoder = encoder
        self.postings = defaultdict(list)
        self.by_ref = defaultdict(list)
        lengths = []
        titles = []
        for i, p in enumerate(self.passages):
            terms = Counter(tokens(p.text))
            titles.append(set(tokens(p.title)))
            lengths.append(sum(terms.values()))
            for term, count in terms.items():
                self.postings[term].append((i, count))
            self.by_ref[p.collection, p.number].append(i)
        self.titles = titles
        average = sum(lengths) / max(len(lengths), 1) or 1
        self.norms = [1.2 * (0.25 + 0.75 * length / average) for length in lengths]
        if encoder is not None:
            self.vectors = encoder.encode([p.label + "\n" + p.text for p in self.passages],
                                          normalize_embeddings=True, show_progress_bar=False)

    def search(self, question, scope="All", limit=5):
        if not question.strip() or (scope != "Upload" and OTHER_ACT.search(question)):
            return []
        refs = references(question) if scope != "Upload" else []
        if re.search(r"\b(?:to|through)\s+\d|(?<=\d)\s*[-–]\s*\d", question, re.I) and refs:
            return []  # Avoid interpreting a range as just its first provision.
        if refs and (len(refs) > limit or any(not self.by_ref.get(ref) or
                                               scope not in ("All", ref[0]) for ref in refs)):
            return []
        terms = set(tokens(question))
        scores = Counter()
        count = len(self.passages)
        for term in terms:
            postings = self.postings.get(term, ())
            idf = math.log1p((count - len(postings) + 0.5) / (len(postings) + 0.5))
            for i, freq in postings:
                scores[i] += idf * 2.2 * freq / (freq + self.norms[i])
        topical = terms - {"punishment"}
        for i, title in enumerate(self.titles):
            hits = topical & title
            if hits:
                scores[i] += 5 * len(hits) + 10 * len(hits) / len(title)
                p = self.passages[i]
                if self.by_ref[p.collection, p.number][0] == i:
                    scores[i] += 2
            if "punishment" in terms and "shall be punished" in self.passages[i].text.lower():
                scores[i] += 2 if hits else 0
        if refs:
            groups = [self.by_ref[ref] for ref in refs]
            # Keep an opening excerpt for each requested provision as well as relevant clauses.
            chosen = [group[0] for group in groups]
            rest = [i for group in groups for i in group if i not in chosen]
            clause = re.search(r"\d+[a-z]*\s*(\(\d+\))", question, re.I)
            if clause:
                for i in rest:
                    if clause[1] in self.passages[i].text:
                        scores[i] += 15
            chosen += sorted(rest, key=lambda i: -scores[i])[:limit-len(chosen)]
        else:
            if scope == "All":
                if re.search(r"\b(bns|nyaya sanhita)\b", question, re.I):
                    scope = "BNS"
                elif re.search(r"\bconstitution(?:al)?\b", question, re.I):
                    scope = "Constitution"
            allowed = [i for i, p in enumerate(self.passages) if scope in ("All", p.collection)
                       or (scope == "BNS" and p.collection == "Notification")]
            # BM25's inverse document frequency is much lower in a one-page upload.
            threshold = 0 if scope == "Upload" else 4.0
            lexical = sorted((i for i in allowed if scores[i] > threshold), key=lambda i: -scores[i])
            if lexical:
                lexical = [i for i in lexical if scores[i] >= scores[lexical[0]] * 0.48]
            ranking = {i: 1 / (30 + rank) for rank, i in enumerate(lexical, 1)}
            if self.encoder is not None and terms:
                vector = self.encoder.encode([question], normalize_embeddings=True, show_progress_bar=False)[0]
                similarities = self.vectors @ vector
                semantic = sorted((i for i in allowed if similarities[i] >= 0.48),
                                  key=lambda i: -similarities[i])
                for rank, i in enumerate(semantic, 1):
                    ranking[i] = ranking.get(i, 0) + 1 / (30 + rank)
            chosen = sorted(ranking, key=ranking.get, reverse=True)[:limit]
        result = [self.passages[i] for i in chosen]
        if result and any(p.collection == "BNS" and p.number in {"1", "106"} for p in result):
            notice = self.by_ref.get(("Notification", ""))
            if notice and self.passages[notice[0]] not in result:
                result.append(self.passages[notice[0]])
        return result
