import re
import pymupdf as fitz

def extract_questions_from_pdf(pdf_path):
    """
    Extracts MCQ questions, options (A-D), and answer keys from a PDF question paper
    using PyMuPDF with regex pattern matching.
    """
    extracted_questions = []
    full_text = ""

    try:
        doc = fitz.open(pdf_path)
        for page_num in range(len(doc)):
            page = doc[page_num]
            full_text += page.get_text() + "\n"
        doc.close()
    except Exception as e:
        return [], f"PyMuPDF failed to read PDF: {str(e)}"

    if not full_text.strip():
        return [], "No readable text found in PDF. Scanned document might require OCR."

    # Preserve leading indentation for multi-line / "find the output" code snippets
    raw_lines = [line.rstrip() for line in full_text.splitlines() if line.strip()]

    # Pattern to match questions like:
    # 1. Question text here? / Q1. ... / Q.1 ... / Question 1: ... / 1) ...
    q_pattern = re.compile(r'^(?:Q(?:uestion)?\.?\s*)?(\d+)[\.\)\:]\s*(.*)', re.IGNORECASE)
    # Option must use explicit delimiter punctuation: A) / (A) / A. / A: / A- (so "A database..." doesn't match)
    opt_pattern = re.compile(r'^(?:\(([A-Da-d])\)|([A-Da-d])[\.\)\:\-])\s*(.*)')
    # Inline options split pattern on a single line (e.g. "A) <h1>   B) <h6>   C) <p>   D) <br>")
    inline_opt_split = re.compile(r'(?:(?<=\s)|^)(?:\(([A-Da-d])\)|([A-Da-d])[\.\)\:])\s+')
    # Answer key pattern: Answer: A / Ans: (B) / Correct Answer: Option C / Key: D
    ans_pattern = re.compile(
        r'^(?:Ans(?:wer)?|Correct\s*(?:Option|Answer)|Key)[\s:\-\.]*(?:Option\s*)?\(?([A-Da-d])\)?\b\s*$',
        re.IGNORECASE
    )
    # Theory keywords & marks patterns
    kw_pattern = re.compile(r'^(?:Key\s*words?|Keywords?)[\s:\-]+(.*)', re.IGNORECASE)
    theory_ans_pattern = re.compile(r'^(?:Ans(?:wer)?|Model\s*Answer|Explanation)[\s:\-]+(.+)', re.IGNORECASE)
    marks_pattern = re.compile(r'\((\d+)\s*marks?\)|\bmarks?\s*[:\-]\s*(\d+)', re.IGNORECASE)

    STOP_WORDS = {
        'what', 'is', 'are', 'the', 'a', 'an', 'of', 'in', 'to', 'for', 'and', 'or', 'on', 'with',
        'by', 'as', 'at', 'from', 'that', 'this', 'these', 'those', 'it', 'its', 'be', 'can', 'will',
        'explain', 'define', 'describe', 'write', 'short', 'note', 'notes', 'about', 'how', 'why',
        'which', 'when', 'where', 'who', 'between', 'difference', 'advantages', 'disadvantages',
        'give', 'example', 'examples', 'briefly', 'detail', 'details', 'used', 'using', 'use'
    }

    def _auto_keywords(text_source):
        words = re.findall(r'[A-Za-z][A-Za-z0-9_\-]{2,}', text_source or '')
        seen = []
        for w in words:
            wl = w.lower()
            if wl not in STOP_WORDS and wl not in seen:
                seen.append(wl)
            if len(seen) >= 6:
                break
        return ', '.join(seen)

    def _finalize_question(q_obj):
        if not q_obj or not q_obj.get('text'):
            return None
        if q_obj.get('options'):
            q_obj['question_type'] = 'MCQ_SINGLE'
            q_obj['marks'] = q_obj.get('marks') or 1
        else:
            q_obj['question_type'] = 'THEORY'
            q_obj['marks'] = q_obj.get('marks') or 5
            if not q_obj.get('keywords'):
                src = f"{q_obj.get('text', '')} {q_obj.get('theory_answer', '')}".strip()
                q_obj['keywords'] = _auto_keywords(src)
        return q_obj

    current_q = None

    for raw_line in raw_lines:
        line = raw_line.lstrip()
        kw_match = kw_pattern.match(line)
        ans_match = ans_pattern.match(line)
        theory_ans_match = theory_ans_pattern.match(line)
        opt_match = opt_pattern.match(line)
        q_match = q_pattern.match(line)

        if kw_match and current_q:
            raw_kw = kw_match.group(1).strip()
            current_q['keywords'] = ', '.join([k.strip() for k in re.split(r'[,;|]+', raw_kw) if k.strip()])
            continue

        if ans_match and current_q and current_q.get('options'):
            current_q['correct_answer'] = ans_match.group(1).upper()
            continue

        if q_match and not opt_match:
            # New question detected
            finalized = _finalize_question(current_q)
            if finalized:
                extracted_questions.append(finalized)
            q_num = q_match.group(1)
            q_text = q_match.group(2).strip()
            m_match = marks_pattern.search(q_text)
            q_marks = int(m_match.group(1) or m_match.group(2)) if m_match else None
            current_q = {
                'number': q_num,
                'text': q_text,
                'options': {},
                'correct_answer': None,
                'keywords': '',
                'theory_answer': '',
                'marks': q_marks
            }
        elif opt_match and current_q:
            # Check if multiple options appear on this single line (e.g. "A) foo  B) bar  C) baz  D) qux")
            splits = list(inline_opt_split.finditer(line))
            if len(splits) > 1:
                for i, m in enumerate(splits):
                    letter = (m.group(1) or m.group(2)).upper()
                    start_pos = m.end()
                    end_pos = splits[i + 1].start() if i + 1 < len(splits) else len(line)
                    val = line[start_pos:end_pos].strip()
                    inline_ans = re.search(
                        r'\s+(?:Ans(?:wer)?|Correct\s*(?:Option|Answer))[\s:\-]+(?:Option\s*)?\(?([A-Da-d])\)?\s*$',
                        val, re.IGNORECASE
                    )
                    if inline_ans:
                        current_q['correct_answer'] = inline_ans.group(1).upper()
                        val = val[:inline_ans.start()].strip()
                    current_q['options'][letter] = val
            else:
                opt_letter = (opt_match.group(1) or opt_match.group(2)).upper()
                opt_text = opt_match.group(3).strip()
                current_q['options'][opt_letter] = opt_text
        elif theory_ans_match and current_q and not current_q.get('options'):
            current_q['theory_answer'] = (current_q.get('theory_answer', '') + ' ' + theory_ans_match.group(1).strip()).strip()
        elif current_q:
            # Check for marks on standalone line
            m_match = marks_pattern.search(line)
            if m_match and not current_q.get('marks'):
                current_q['marks'] = int(m_match.group(1) or m_match.group(2))
            # Continuation line
            if not current_q['options']:
                if current_q.get('theory_answer'):
                    current_q['theory_answer'] = (current_q['theory_answer'] + " " + line).strip()
                else:
                    current_q['text'] = (current_q['text'] + "\n" + raw_line).rstrip()
            else:
                last_opt = sorted(current_q['options'].keys())[-1]
                current_q['options'][last_opt] = (current_q['options'][last_opt] + " " + line).strip()

    finalized = _finalize_question(current_q)
    if finalized:
        extracted_questions.append(finalized)

    # Sort questions by extracted number to strictly preserve PDF question order
    try:
        extracted_questions.sort(
            key=lambda x: int(x.get('number', 0)) if str(x.get('number', '')).isdigit() else 999999
        )
    except Exception:
        pass

    return extracted_questions, None
