"""Deterministic BM25 over a checksummed, fixed HotpotQA document subset."""

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path


def tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def sha256_json(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SearchCorpus:
    def __init__(self, documents):
        self.documents = sorted(documents, key=lambda d: (d["title"], d["text"]))
        self.digest = sha256_json(self.documents)
        self.counts = [Counter(tokens(d["title"] + " " + d["text"])) for d in self.documents]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = sum(self.lengths) / max(1, len(self.lengths))
        df = Counter(term for c in self.counts for term in c)
        self.idf = {
            t: math.log(1 + (len(self.documents) - n + 0.5) / (n + 0.5)) for t, n in df.items()
        }
        self.title_tokens = [set(tokens(d["title"])) for d in self.documents]

    @classmethod
    def load(cls, path: Path):
        data = json.loads(path.read_text())
        if data.get("version") != 1:
            raise ValueError("Unsupported corpus version")
        corpus = cls(data["documents"])
        if corpus.digest != data["sha256"]:
            raise ValueError("Corpus checksum mismatch")
        return corpus

    def save(self, path: Path):
        path.write_text(
            json.dumps(
                {"version": 1, "sha256": self.digest, "documents": self.documents},
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )

    def search(self, query, limit=5):
        if (
            not isinstance(query, str)
            or not query.strip()
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 20
        ):
            raise ValueError("Search requires a nonempty query and limit 1..20")
        query_terms = set(tokens(query))
        ranked = []
        for index, (counts, length) in enumerate(zip(self.counts, self.lengths)):
            norm = 1.2 * (0.25 + 0.75 * length / max(1, self.average))
            score = sum(
                self.idf.get(t, 0) * counts[t] * 2.2 / (counts[t] + norm)
                for t in sorted(query_terms)
                if counts[t]
            )
            score += 2 * len(query_terms & self.title_tokens[index])
            if score > 0:
                ranked.append((-score, self.documents[index]["title"], index))
        ranked.sort()
        return [{**self.documents[i], "score": round(-score, 8)} for score, _, i in ranked[:limit]]


def candidate_query(question, results, step):
    """One cheap observed-state proposal. Never consumes answers/support labels."""
    if step == 0:
        return question
    return results[0]["title"] if results else None


QA_CANDIDATE_GENERATORS = ("legacy", "ranked", "entity", "menu")

PROPER_NAME = re.compile(r"\b[A-Z][\w’'-]*(?:(?:\s+|\s+(?:of|the|and)\s+)[A-Z][\w’'-]*)*")
QUESTION_START = re.compile(
    r"^(?:who|what|where|which|when|why|how|is|are|was|were|did|does|do)\s+",
    re.IGNORECASE,
)
QUERY_STOP_WORDS = frozenset(
    "a an and are as at be by did do does for from has have how in is it of on or that the "
    "their this to was were what when where which who whose why will with".split()
)


def first_entity_query(question):
    # The title or name is copied directly from the question.
    quoted = re.findall(r'["“]([^"”]+)["”]', question)
    spans = [span for span in quoted if tokens(span)] or PROPER_NAME.findall(
        QUESTION_START.sub("", question.strip())
    )
    if spans:
        return max(spans, key=lambda span: len(tokens(span))).strip()
    return None


def query_menu(question, history):
    """Rank a small set of distinct queries using only already observed text."""
    question_query = question.strip().rstrip("?.! ").strip()
    keywords = " ".join(word for word in tokens(question) if word not in QUERY_STOP_WORDS)
    entity = first_entity_query(question)
    question_terms = set(tokens(question))
    titles = (result["title"].strip() for result in history[-1]["results"]) if history else ()

    def relevance(title):
        terms = set(tokens(title))
        return len(terms & question_terms) / max(1, len(terms))

    ranked_titles = sorted(titles, key=relevance, reverse=True)
    ranked = (
        [*ranked_titles, entity, keywords, question_query]
        if history
        else [entity, keywords, question_query]
    )
    seen = {frozenset(tokens(item["query"])) for item in history}
    choices = []
    for query in ranked:
        if not query or len(query) > 256:
            continue
        terms = frozenset(tokens(query))
        if terms and terms not in seen:
            choices.append(query)
            seen.add(terms)
        if len(choices) == 5:
            break
    return tuple(choices)


def qa_candidate_query(question, history, generator):
    """Choose one concrete query from evidence already visible to the QA agent."""
    if generator == "legacy":
        return candidate_query(question, history[-1]["results"] if history else [], len(history))
    if generator not in QA_CANDIDATE_GENERATORS:
        raise ValueError(f"Unknown QA candidate generator: {generator}")
    if generator == "menu":
        choices = query_menu(question, history)
        full_question = question.strip().rstrip("?.! ").strip()
        # The development pilot most often selected the full question on the first turn.
        if not history and full_question in choices:
            return full_question
        return next(iter(choices), None)

    if not history:
        if generator == "entity":
            return first_entity_query(question)
        query = question.strip().rstrip("?.! ").strip()
        return query if tokens(query) else None

    question_phrase = " " + " ".join(tokens(question)) + " "
    question_terms = set(question_phrase.split())
    searched = {frozenset(tokens(item["query"])) for item in history}
    ranked = []
    for rank, item in enumerate(history[-1]["results"]):
        title = item["title"].strip()
        phrase = tokens(title)
        terms = frozenset(phrase)
        if not terms or terms in searched:
            continue
        mentioned = (" " + " ".join(phrase) + " ") in question_phrase
        overlap = len(terms & question_terms)
        # A returned title with little connection to the question is weak evidence.
        if mentioned or overlap >= 2:
            ranked.append((mentioned, overlap / len(terms), -rank, title))
    return max(ranked)[-1] if ranked else None


def required_query(question, results, previous_queries, step):
    """Scripted retrieval agent: question, mentioned title, then unseen result title."""
    if step == 0:
        return question
    for result in results:
        title = result["title"]
        if title.lower() in question.lower() and title not in previous_queries:
            return title
    return next((r["title"] for r in results if r["title"] not in previous_queries), question)
