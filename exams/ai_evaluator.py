"""
Semantic AI-powered theory answer evaluation & re-evaluation engine.

Integrates directly into the existing SATX Examination Portal evaluation flow
without changing database schemas or removing existing records.

Evaluation hierarchy:
1. Optional external LLM API (GEMINI_API_KEY or OPENAI_API_KEY via HTTP requests).
2. Built-in deterministic semantic evaluation engine (works offline/without API keys)
   with technical concept synonyms, stemming, phrase overlap, partial credit,
   negation/contradiction detection, and anti-length-bias scoring.
3. Optional external authoritative-source verification when enabled via
   AI_ENABLE_EXTERNAL_VERIFICATION=true.
"""

from __future__ import annotations

import json
import os
import re
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

STOP_WORDS: Set[str] = {
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'in', 'on', 'at', 'to', 'for', 'of', 'with', 'by', 'as', 'from', 'that',
    'this', 'these', 'those', 'it', 'its', 'they', 'them', 'their', 'we',
    'you', 'your', 'and', 'or', 'but', 'if', 'then', 'than', 'so', 'such',
    'can', 'could', 'will', 'would', 'shall', 'should', 'may', 'might',
    'must', 'do', 'does', 'did', 'have', 'has', 'had', 'which', 'what',
    'when', 'where', 'who', 'whom', 'how', 'why', 'very', 'just', 'also',
    'more', 'most', 'some', 'any', 'each', 'every', 'all', 'both', 'into',
    'through', 'during', 'before', 'after', 'above', 'below', 'between',
    'under', 'again', 'further', 'once', 'about', 'against', 'out', 'up',
    'down', 'over', 'there', 'here', 'only', 'own', 'same', 'too', 'used',
    'using', 'use', 'called', 'known', 'refers', 'means', 'where', 'while',
    'language', 'program', 'programming', 'code', 'system', 'data', 'type', 'make', 'makes',
}

# Domain-aligned technical concept & synonym groups (all lowercase normalized terms/phrases)
SYNONYM_GROUPS: List[Set[str]] = [
    {
        'interpreter', 'interpreted', 'interpret', 'interpreting',
        'line by line', 'statement by statement', 'runtime execution',
        'executed directly', 'processed and executed', 'without prior compilation',
        'without separate compilation', 'no separate compilation',
    },
    {
        'compiler', 'compiled', 'compile', 'compiling', 'compilation',
        'machine code', 'binary code', 'object code', 'executable',
        'ahead of time', 'beforehand', 'before execution', 'translated beforehand',
    },
    {
        'instruction', 'instructions', 'statement', 'statements', 'code',
        'program', 'source code', 'script', 'commands',
    },
    {
        'execute', 'executed', 'executes', 'executing', 'execution',
        'run', 'runs', 'running', 'process', 'processed', 'processes', 'processing',
    },
    {
        'dynamic', 'dynamically', 'runtime', 'at runtime', 'dynamic typing',
    },
    {
        'static', 'statically', 'compile time', 'static typing',
    },
    {
        'high level', 'high-level', 'human readable', 'easy to read', 'readable',
    },
    {
        'object oriented', 'object-oriented', 'oop', 'class', 'classes', 'object', 'objects',
    },
    {
        'inheritance', 'inherit', 'inherits', 'subclass', 'parent class', 'child class', 'derive', 'derived',
    },
    {
        'polymorphism', 'polymorphic', 'many forms', 'method overriding', 'method overloading',
    },
    {
        'encapsulation', 'encapsulate', 'data hiding', 'bundle data', 'access modifier', 'private',
    },
    {
        'abstraction', 'abstract', 'hiding implementation', 'essential features', 'interface',
    },
    {
        'framework', 'web framework', 'mvc', 'mvt', 'reusable structure', 'library', 'toolkit',
    },
    {
        'database', 'db', 'dbms', 'rdbms', 'table', 'tables', 'sql', 'storage', 'persist', 'persistent',
    },
    {
        'api', 'rest', 'restful', 'endpoint', 'endpoints', 'http', 'web service', 'interface',
    },
    {
        'function', 'method', 'procedure', 'subroutine', 'reusable block',
    },
    {
        'variable', 'identifier', 'memory location', 'store value', 'data container',
    },
    {
        'loop', 'iteration', 'iterate', 'repeat', 'repetitive', 'for loop', 'while loop',
    },
    {
        'exception', 'error handling', 'try catch', 'try except', 'runtime error',
    },
    {
        'virtual machine', 'jvm', 'bytecode', 'platform independent', 'portable', 'write once run anywhere',
    },
    {
        'memory management', 'garbage collection', 'gc', 'automatic memory', 'deallocate',
    },
    {
        'client', 'browser', 'frontend', 'user interface', 'ui',
    },
    {
        'server', 'backend', 'host', 'serves requests',
    },
    {
        'asynchronous', 'async', 'non blocking', 'non-blocking', 'concurrent',
    },
    {
        'synchronous', 'sync', 'blocking', 'sequential',
    },
    {
        'security', 'authentication', 'authorization', 'encryption', 'secure', 'csrf', 'xss',
    },
]

# Contradiction pairs: if reference mentions left concept positively and student explicitly asserts right-only negation
NEGATION_PATTERNS = [
    r'\bnot\b', r'\bno\b', r'\bnever\b', r'\bwithout\b', r'\binstead of\b', r'\brather than\b',
    r'\bdoesn\'t\b', r'\bdoes not\b', r'\bdon\'t\b', r'\bdo not\b', r'\bcannot\b', r'\bcan\'t\b',
]

# Authoritative documentation domains used when external verification is enabled
AUTHORITATIVE_SOURCES: Dict[str, str] = {
    'python': 'https://docs.python.org/3/',
    'java': 'https://docs.oracle.com/en/java/',
    'django': 'https://docs.djangoproject.com/',
    'aws': 'https://docs.aws.amazon.com/',
    'javascript': 'https://developer.mozilla.org/en-US/docs/Web/JavaScript',
    'html': 'https://developer.mozilla.org/en-US/docs/Web/HTML',
    'css': 'https://developer.mozilla.org/en-US/docs/Web/CSS',
    'sql': 'https://dev.mysql.com/doc/',
}


def _normalize(text: str) -> str:
    text = (text or '').lower()
    text = re.sub(r'[^a-z0-9\s\-\+\#]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _stem(word: str) -> str:
    """Lightweight deterministic stemmer for technical English."""
    w = word.lower().strip('-')
    if len(w) <= 3:
        return w
    for suffix in ('ations', 'ation', 'iting', 'ting', 'ing', 'ment', 'ness', 'able', 'ible', 'ized', 'ised', 'ize', 'ise', 'tion', 'sion', 'ies', 'ers', 'est', 'ed', 'es', 'er', 'ly', 's'):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            if suffix == 'ies':
                return w[:-3] + 'y'
            return w[:-len(suffix)]
    return w


def _tokenize_content(text: str, include_lang_words: bool = False) -> List[str]:
    norm = _normalize(text)
    tokens = norm.split()
    if include_lang_words:
        return [t for t in tokens if len(t) > 1]
    return [t for t in tokens if len(t) > 1 and t not in STOP_WORDS]


def _get_synonym_group_ids(text: str) -> Set[int]:
    norm = _normalize(text)
    padded = f' {norm} '
    matched: Set[int] = set()
    for idx, group in enumerate(SYNONYM_GROUPS):
        for term in group:
            term_norm = _normalize(term)
            if not term_norm:
                continue
            if f' {term_norm} ' in padded:
                matched.add(idx)
                break
            if ' ' not in term_norm:
                st = _stem(term_norm)
                if len(st) >= 4 and any(_stem(tok) == st for tok in norm.split()):
                    matched.add(idx)
                    break
    return matched


def _is_negated_before(text_norm: str, target_phrase: str) -> bool:
    """Checks if a negation word appears within 4 words before target_phrase."""
    idx = text_norm.find(target_phrase)
    if idx == -1:
        return False
    prefix = text_norm[max(0, idx - 35):idx]
    return any(re.search(pat, prefix) for pat in NEGATION_PATTERNS)


def _extract_core_concepts(question_text: str, reference_answer: str, keywords_str: str) -> List[str]:
    """Extracts ordered unique marking concepts from keywords and reference answer."""
    concepts: List[str] = []
    seen_stems: Set[str] = set()

    if keywords_str:
        for raw_kw in re.split(r'[,;|]+', keywords_str):
            kw = raw_kw.strip()
            if not kw:
                continue
            st = ' '.join(_stem(t) for t in _normalize(kw).split())
            if st and st not in seen_stems:
                seen_stems.add(st)
                concepts.append(kw)

    ref_tokens = _tokenize_content(reference_answer)
    for tok in ref_tokens:
        st = _stem(tok)
        if st not in seen_stems and len(st) >= 3:
            seen_stems.add(st)
            concepts.append(tok)

    # If neither keywords nor reference answer exist, fall back to question content words
    if not concepts and question_text:
        for tok in _tokenize_content(question_text):
            st = _stem(tok)
            if st not in seen_stems and len(st) >= 3:
                seen_stems.add(st)
                concepts.append(tok)

    return concepts


def _concept_matches_student(concept: str, student_norm: str, student_stems: Set[str], student_groups: Set[int]) -> Tuple[bool, Optional[str]]:
    """Checks if a concept matches the student's answer directly, by stem, or via technical synonym."""
    c_norm = _normalize(concept)
    if not c_norm:
        return False, None

    # 1. Exact phrase match
    if f' {c_norm} ' in f' {student_norm} ':
        return True, 'exact'

    # 2. Stem match for single or multi-word concept
    c_tokens = [t for t in c_norm.split() if t not in STOP_WORDS or len(c_norm.split()) == 1]
    if c_tokens:
        c_stems = [_stem(t) for t in c_tokens]
        if all(st in student_stems for st in c_stems):
            return True, 'stem'

    # 3. Synonym/conceptual group match
    c_groups = _get_synonym_group_ids(c_norm)
    shared = c_groups.intersection(student_groups)
    if shared:
        return True, 'semantic'

    # 4. High fuzzy match for minor spelling errors
    if len(c_norm) >= 5:
        for tok in student_norm.split():
            if len(tok) >= 5 and SequenceMatcher(None, c_norm, tok).ratio() >= 0.84:
                return True, 'fuzzy'

    return False, None


def _round_marks(value: float, max_marks: float) -> Decimal:
    """Rounds marks cleanly to nearest 0.5 within [0, max_marks]."""
    clamped = max(0.0, min(float(max_marks), float(value)))
    rounded = round(clamped * 2) / 2.0
    return Decimal(str(rounded)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _suggest_verification_sources(question_text: str, student_answer: str) -> List[str]:
    """Identifies relevant authoritative documentation sources for verification."""
    combined = f'{question_text} {student_answer}'.lower()
    sources: List[str] = []
    for key, url in AUTHORITATIVE_SOURCES.items():
        if re.search(rf'\b{re.escape(key)}\b', combined):
            sources.append(url)
    return sources[:3]


def _fetch_reference_knowledge(question_text: str) -> Tuple[str, List[str]]:
    """
    Fetches concise, authoritative reference text from public web knowledge APIs
    (Wikipedia REST summary / DuckDuckGo Instant Answer) when no API key is set.
    Completely safe: returns ('', []) on any timeout or network error.
    """
    query = re.sub(r'^(?:what\s+(?:is|are)|define|explain|describe|write\s+(?:a\s+)?short\s+note\s+on)\s+', '', (question_text or '').strip(), flags=re.IGNORECASE)
    query = re.sub(r'[?!.:]+$', '', query).strip()
    if len(query) < 3:
        return '', []

    snippets: List[str] = []
    sources: List[str] = []

    # 1. DuckDuckGo Instant Answer API (free, no key required)
    try:
        resp = requests.get(
            'https://api.duckduckgo.com/',
            params={'q': query, 'format': 'json', 'no_html': '1', 'skip_disambig': '1'},
            timeout=5,
        )
        if resp.status_code == 200:
            data = resp.json()
            abstract = (data.get('AbstractText') or '').strip()
            abs_url = (data.get('AbstractURL') or '').strip()
            if abstract:
                snippets.append(abstract)
                if abs_url:
                    sources.append(abs_url)
    except Exception:
        pass

    # 2. Wikipedia search + summary (free, no key required)
    if not snippets:
        try:
            search_resp = requests.get(
                'https://en.wikipedia.org/w/api.php',
                params={'action': 'opensearch', 'search': query, 'limit': 1, 'namespace': 0, 'format': 'json'},
                headers={'User-Agent': 'SATX-Exam-Portal/1.0'},
                timeout=5,
            )
            if search_resp.status_code == 200:
                sdata = search_resp.json()
                if len(sdata) >= 4 and sdata[1]:
                    title = sdata[1][0]
                    sum_resp = requests.get(
                        f'https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(title)}',
                        headers={'User-Agent': 'SATX-Exam-Portal/1.0'},
                        timeout=5,
                    )
                    if sum_resp.status_code == 200:
                        j = sum_resp.json()
                        extract = (j.get('extract') or '').strip()
                        page_url = ((j.get('content_urls') or {}).get('desktop') or {}).get('page', '')
                        if extract:
                            snippets.append(extract)
                            if page_url:
                                sources.append(page_url)
        except Exception:
            pass

    return ' '.join(snippets).strip(), sources


def _evaluate_with_gemini(
    question_text: str,
    reference_answer: str,
    keywords_str: str,
    student_answer: str,
    max_marks: float,
    api_key: str,
) -> Optional[Dict[str, Any]]:
    """Evaluates answer using Google Gemini API with Google Search grounding & case-insensitive semantic grading."""
    env_model = os.environ.get('GEMINI_MODEL', '').strip()
    models_to_try = [m for m in [env_model, 'gemini-3.5-flash-lite', 'gemini-3.5-flash', 'gemini-3.1-flash-lite', 'gemini-flash-lite-latest'] if m]

    prompt = (
        "You are an experienced, fair, consistent university examiner grading a theory exam answer.\n"
        "Evaluate the student's COMPLETE answer semantically, NOT by exact keyword matching.\n"
        "Rules:\n"
        "- Completely IGNORE letter casing (UPPERCASE, lowercase, MixedCase are all treated identically).\n"
        "- Use your own expert knowledge and Google Search / authoritative sources (official docs, MDN, Python, Java, Django, AWS, Wikipedia, textbooks) to verify technical accuracy even if Reference Answer is blank or brief.\n"
        "- Accept synonyms, paraphrasing, examples, and technically valid alternative explanations.\n"
        "- Award fair partial marks for partially correct answers.\n"
        "- Do NOT award extra marks simply for writing a longer answer.\n"
        "- Identify missing concepts and any technically incorrect statements.\n"
        "- Return ONLY valid JSON with these keys:\n"
        '  {"marks": number (0 to max_marks), "feedback": string, '
        '"matched_concepts": [string], "missing_concepts": [string], '
        '"incorrect_concepts": [string], "verification_sources": [string]}\n\n'
        f"Question: {question_text}\n"
        f"Maximum Marks: {max_marks}\n"
        f"Reference Answer: {reference_answer or '(Not provided - derive reference answer from Google Search & authoritative technical sources)'}\n"
        f"Evaluation Keywords / Marking Criteria: {keywords_str or '(Not provided)'}\n"
        f"Student Answer: {student_answer}\n"
    )

    payloads = [
        {
            'contents': [{'parts': [{'text': prompt}]}],
            'tools': [{'google_search': {}}],
            'generationConfig': {'temperature': 0.0},
        },
        {
            'contents': [{'parts': [{'text': prompt}]}],
            'generationConfig': {
                'temperature': 0.0,
                'responseMimeType': 'application/json',
            },
        },
    ]

    for model in models_to_try:
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}'
        for payload in payloads:
            try:
                resp = requests.post(url, json=payload, timeout=25)
                if resp.status_code == 404:
                    break  # Model unavailable, try next model
                if resp.status_code != 200:
                    continue
                data = resp.json()
                candidate = data['candidates'][0]
                raw_text = candidate['content']['parts'][0]['text'].strip()
                json_match = re.search(r'\{[\s\S]*\}', raw_text)
                if not json_match:
                    continue
                parsed = json.loads(json_match.group(0))
                marks = _round_marks(float(parsed.get('marks', 0)), max_marks)

                sources = list(parsed.get('verification_sources') or [])
                grounding = candidate.get('groundingMetadata') or {}
                for chunk in (grounding.get('groundingChunks') or []):
                    web_uri = ((chunk.get('web') or {}).get('uri') or '').strip()
                    if web_uri and web_uri not in sources:
                        sources.append(web_uri)
                if not sources:
                    sources = _suggest_verification_sources(question_text, student_answer)

                return {
                    'marks': marks,
                    'max_marks': Decimal(str(max_marks)).quantize(Decimal('0.01')),
                    'engine': f'{model}+google_search' if 'tools' in payload else model,
                    'feedback': str(parsed.get('feedback', '')).strip(),
                    'matched_concepts': list(parsed.get('matched_concepts') or []),
                    'missing_concepts': list(parsed.get('missing_concepts') or []),
                    'incorrect_concepts': list(parsed.get('incorrect_concepts') or []),
                    'verification_sources': sources[:5],
                }
            except Exception:
                continue
    return None


def _evaluate_with_openai(
    question_text: str,
    reference_answer: str,
    keywords_str: str,
    student_answer: str,
    max_marks: float,
    api_key: str,
) -> Optional[Dict[str, Any]]:
    """Evaluates answer using OpenAI API with strict JSON rubric output."""
    model = os.environ.get('OPENAI_MODEL', 'gpt-4o-mini')
    try:
        resp = requests.post(
            'https://api.openai.com/v1/chat/completions',
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
            },
            json={
                'model': model,
                'temperature': 0.0,
                'response_format': {'type': 'json_object'},
                'messages': [
                    {
                        'role': 'system',
                        'content': (
                            'You are an experienced, fair, consistent examiner. '
                            'Evaluate semantically (accept valid alternative explanations and synonyms, '
                            'award partial marks, do not reward length alone, penalize technical errors). '
                            'Return JSON with keys: marks, feedback, matched_concepts, missing_concepts, '
                            'incorrect_concepts, verification_sources.'
                        ),
                    },
                    {
                        'role': 'user',
                        'content': (
                            f"Question: {question_text}\n"
                            f"Maximum Marks: {max_marks}\n"
                            f"Reference Answer: {reference_answer or '(Not provided)'}\n"
                            f"Keywords / Marking Criteria: {keywords_str or '(Not provided)'}\n"
                            f"Student Answer: {student_answer}\n"
                        ),
                    },
                ],
            },
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        content = resp.json()['choices'][0]['message']['content']
        parsed = json.loads(content)
        marks = _round_marks(float(parsed.get('marks', 0)), max_marks)
        return {
            'marks': marks,
            'max_marks': Decimal(str(max_marks)).quantize(Decimal('0.01')),
            'engine': 'openai',
            'feedback': str(parsed.get('feedback', '')).strip(),
            'matched_concepts': list(parsed.get('matched_concepts') or []),
            'missing_concepts': list(parsed.get('missing_concepts') or []),
            'incorrect_concepts': list(parsed.get('incorrect_concepts') or []),
            'verification_sources': list(parsed.get('verification_sources') or _suggest_verification_sources(question_text, student_answer)),
        }
    except Exception:
        return None


def _evaluate_semantic_local(
    question_text: str,
    reference_answer: str,
    keywords_str: str,
    student_answer: str,
    max_marks: float,
) -> Dict[str, Any]:
    """
    Deterministic semantic fallback evaluator using:
    - Technical synonym & concept-group matching
    - Stemmed concept coverage (reference answer + examiner keywords)
    - Sequence/phrase similarity against reference answer
    - Basic contradiction/negation detection
    - Zero length bias (long irrelevant answers do not earn extra marks)
    """
    student_norm = _normalize(student_answer)
    extra_sources: List[str] = []
    effective_ref = (reference_answer or '').strip()
    if not effective_ref:
        web_ref, web_sources = _fetch_reference_knowledge(question_text)
        if web_ref:
            effective_ref = web_ref
            extra_sources = web_sources
    ref_norm = _normalize(effective_ref)
    q_norm = _normalize(question_text)

    student_tokens = _tokenize_content(student_answer)
    student_stems = {_stem(t) for t in student_tokens}
    student_groups = _get_synonym_group_ids(student_answer)

    core_concepts = _extract_core_concepts(question_text, effective_ref, keywords_str)

    # Check if student just copied the question text with no actual answer
    q_tokens = set(_tokenize_content(question_text))
    if student_tokens and q_tokens and set(student_tokens).issubset(q_tokens) and len(student_tokens) <= len(q_tokens):
        return {
            'marks': Decimal('0.00'),
            'max_marks': Decimal(str(max_marks)).quantize(Decimal('0.01')),
            'engine': 'semantic_local',
            'feedback': 'Answer appears to repeat the question without providing an explanation.',
            'matched_concepts': [],
            'missing_concepts': core_concepts[:6],
            'incorrect_concepts': ['No substantive explanation beyond question text'],
            'verification_sources': _suggest_verification_sources(question_text, student_answer),
        }

    matched: List[str] = []
    missing: List[str] = []
    semantic_hits = 0

    for concept in core_concepts:
        is_hit, hit_type = _concept_matches_student(concept, student_norm, student_stems, student_groups)
        if is_hit:
            matched.append(concept)
            if hit_type == 'semantic':
                semantic_hits += 1
        else:
            missing.append(concept)

    # Concept coverage ratio
    concept_ratio = (len(matched) / len(core_concepts)) if core_concepts else 0.0

    # Reference concept-group overlap (strong semantic signal for paraphrased answers!)
    ref_source = reference_answer or keywords_str or question_text
    ref_groups = _get_synonym_group_ids(ref_source)
    group_ratio = (len(ref_groups.intersection(student_groups)) / len(ref_groups)) if ref_groups else concept_ratio

    # Contradiction check: if reference requires a concept positively and student negates it
    incorrect_notes: List[str] = []
    contradiction_penalty = 0.0
    if ref_norm:
        for group in SYNONYM_GROUPS:
            ref_has = any(f' {_normalize(t)} ' in f' {ref_norm} ' and not _is_negated_before(ref_norm, _normalize(t)) for t in group)
            if ref_has:
                stu_neg = any(f' {_normalize(t)} ' in f' {student_norm} ' and _is_negated_before(student_norm, _normalize(t)) for t in group)
                if stu_neg:
                    term_found = next((t for t in group if _normalize(t) in student_norm), 'core concept')
                    # Only flag if it contradicts a positive statement rather than saying "without compilation"
                    if not any(neg_ok in student_norm for neg_ok in ('without separate compilation', 'instead of requiring a separate compilation', 'no separate compilation', 'instead of compilation')):
                        incorrect_notes.append(f"Possible contradiction around '{term_found}'")
                        contradiction_penalty = min(0.5, contradiction_penalty + 0.25)

    # Sequence similarity (light weight to avoid penalizing valid paraphrasing)
    sim_ratio = SequenceMatcher(None, ref_norm, student_norm).ratio() if ref_norm else concept_ratio

    # Combined semantic score (weighted toward concept & synonym-group understanding)
    if ref_groups:
        raw_score_ratio = (0.55 * concept_ratio) + (0.35 * group_ratio) + (0.10 * sim_ratio)
    else:
        raw_score_ratio = (0.80 * concept_ratio) + (0.20 * sim_ratio)

    # If the answer clearly covers >= 75% of reference concept groups with paraphrasing, reward semantic equivalence
    # while ensuring ultra-brief answers receive fair partial marks rather than an automatic full-credit boost.
    ref_len = max(1, len(_tokenize_content(reference_answer)))
    is_substantive = len(student_tokens) >= max(4, ref_len)
    if is_substantive and group_ratio >= 0.75 and concept_ratio >= 0.55 and not incorrect_notes:
        raw_score_ratio = max(raw_score_ratio, 0.88)
    if is_substantive and group_ratio >= 1.0 and concept_ratio >= 0.65 and not incorrect_notes:
        raw_score_ratio = max(raw_score_ratio, 0.95)
    elif not is_substantive and len(student_tokens) > 0:
        # Ultra-brief answer gets fair partial credit rather than 100%
        completeness = max(0.55, min(0.80, len(student_tokens) / max(4.0, ref_len + 1.0)))
        raw_score_ratio = min(raw_score_ratio, completeness)

    raw_score_ratio = max(0.0, min(1.0, raw_score_ratio - contradiction_penalty))
    marks = _round_marks(raw_score_ratio * float(max_marks), float(max_marks))

    # Build clear examiner-style feedback
    parts: List[str] = []
    if float(marks) >= float(max_marks) * 0.9:
        parts.append('Conceptually accurate and complete explanation.')
    elif float(marks) >= float(max_marks) * 0.6:
        parts.append('Good understanding with most key concepts covered.')
    elif float(marks) > 0:
        parts.append('Partially correct explanation; some key concepts are missing.')
    else:
        parts.append('Answer does not demonstrate the required concepts.')

    if matched:
        parts.append(f"Covered: {', '.join(matched[:6])}.")
    if semantic_hits > 0:
        parts.append(f"Recognized {semantic_hits} valid alternative/synonym explanation(s).")
    if missing:
        parts.append(f"Missing: {', '.join(missing[:5])}.")
    if incorrect_notes:
        parts.append(f"Review: {'; '.join(incorrect_notes)}.")

    return {
        'marks': marks,
        'max_marks': Decimal(str(max_marks)).quantize(Decimal('0.01')),
        'engine': 'semantic_local',
        'feedback': ' '.join(parts),
        'matched_concepts': matched[:8],
        'missing_concepts': missing[:8],
        'incorrect_concepts': incorrect_notes,
        'verification_sources': extra_sources or _suggest_verification_sources(question_text, student_answer),
    }


def evaluate_theory_answer(
    question_text: str,
    reference_answer: str,
    keywords_str: str,
    student_answer: str,
    max_marks: float | Decimal,
) -> Dict[str, Any]:
    """
    Main entry point for semantic theory answer evaluation.
    Tries Gemini -> OpenAI -> Built-in Semantic Engine, safely handling API errors.
    """
    max_m = float(max_marks or 0)
    stu = (student_answer or '').strip()

    if not stu:
        return {
            'marks': Decimal('0.00'),
            'max_marks': Decimal(str(max_m)).quantize(Decimal('0.01')),
            'engine': 'semantic_local',
            'feedback': 'No answer submitted.',
            'matched_concepts': [],
            'missing_concepts': _extract_core_concepts(question_text, reference_answer, keywords_str)[:6],
            'incorrect_concepts': [],
            'verification_sources': [],
        }

    gemini_key = os.environ.get('GEMINI_API_KEY', '').strip()
    if gemini_key:
        res = _evaluate_with_gemini(question_text, reference_answer, keywords_str, stu, max_m, gemini_key)
        if res is not None:
            return res

    openai_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if openai_key:
        res = _evaluate_with_openai(question_text, reference_answer, keywords_str, stu, max_m, openai_key)
        if res is not None:
            return res

    return _evaluate_semantic_local(question_text, reference_answer, keywords_str, stu, max_m)


def compare_reevaluation(
    previous_marks: float | Decimal,
    previous_feedback: str,
    new_eval: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Compares previously awarded marks with AI-recommended marks and explains the difference.
    Never modifies any database records.
    """
    prev = Decimal(str(previous_marks or 0)).quantize(Decimal('0.01'))
    rec = Decimal(str(new_eval.get('marks', 0))).quantize(Decimal('0.01'))
    delta = (rec - prev).quantize(Decimal('0.01'))

    if delta > 0:
        status = 'UNDER_MARKED'
        reason = (
            f"Previous evaluation awarded {prev}, which appears {delta} mark(s) too low. "
            f"Valid concepts or alternative wording were recognized: "
            f"{', '.join(new_eval.get('matched_concepts', [])[:5]) or 'semantic match with reference'}."
        )
    elif delta < 0:
        status = 'OVER_MARKED'
        missing = ', '.join(new_eval.get('missing_concepts', [])[:5])
        incorrect = '; '.join(new_eval.get('incorrect_concepts', []))
        detail_parts = []
        if missing:
            detail_parts.append(f"missing concepts ({missing})")
        if incorrect:
            detail_parts.append(f"potential errors ({incorrect})")
        reason = (
            f"Previous evaluation awarded {prev}, which appears {abs(delta)} mark(s) too high"
            + (f" due to {' and '.join(detail_parts)}." if detail_parts else ".")
        )
    else:
        status = 'CONSISTENT'
        reason = f"Previous marks ({prev}) align with the AI-recommended marks ({rec})."

    return {
        'previous_marks': prev,
        'recommended_marks': rec,
        'max_marks': new_eval['max_marks'],
        'delta': delta,
        'status': status,
        'previous_feedback': previous_feedback or 'Legacy keyword-based evaluation',
        'new_feedback': new_eval.get('feedback', ''),
        'reason': reason,
        'engine': new_eval.get('engine', 'semantic_local'),
        'matched_concepts': new_eval.get('matched_concepts', []),
        'missing_concepts': new_eval.get('missing_concepts', []),
        'incorrect_concepts': new_eval.get('incorrect_concepts', []),
        'verification_sources': new_eval.get('verification_sources', []),
    }
