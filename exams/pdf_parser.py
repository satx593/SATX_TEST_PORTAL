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

    # Normalize lines
    lines = [line.strip() for line in full_text.splitlines() if line.strip()]

    # Pattern to match questions like:
    # 1. Question text here? / Q1. ... / Q.1 ... / Question 1: ... / 1) ...
    q_pattern = re.compile(r'^(?:Q(?:uestion)?\.?\s*)?(\d+)[\.\)\:]\s*(.*)', re.IGNORECASE)
    # Option must use explicit delimiter punctuation: A) / (A) / A. / A: / A- (so "A database..." doesn't match)
    opt_pattern = re.compile(r'^(?:\(([A-Da-d])\)|([A-Da-d])[\.\)\:\-])\s*(.*)')
    # Inline options split pattern on a single line (e.g. "A) <h1>   B) <h6>   C) <p>   D) <br>")
    inline_opt_split = re.compile(r'(?:(?<=\s)|^)(?:\(([A-Da-d])\)|([A-Da-d])[\.\)\:])\s+')
    # Answer key pattern: Answer: A / Ans: (B) / Correct Answer: Option C / Key: D
    ans_pattern = re.compile(
        r'^(?:Ans(?:wer)?|Correct\s*(?:Option|Answer)|Key)[\s:\-\.]*(?:Option\s*)?\(?([A-Da-d])\)?\b.*',
        re.IGNORECASE
    )

    current_q = None

    for line in lines:
        ans_match = ans_pattern.match(line)
        opt_match = opt_pattern.match(line)
        q_match = q_pattern.match(line)

        if ans_match and current_q:
            current_q['correct_answer'] = ans_match.group(1).upper()
            continue

        if q_match and not opt_match:
            # New question detected
            if current_q and current_q.get('text') and current_q.get('options'):
                extracted_questions.append(current_q)
            q_num = q_match.group(1)
            q_text = q_match.group(2).strip()
            current_q = {
                'number': q_num,
                'text': q_text,
                'options': {},
                'correct_answer': None,
                'marks': 1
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
                    # Check for trailing answer inside last inline segment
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
        elif current_q:
            # Continuation line
            if not current_q['options']:
                current_q['text'] = (current_q['text'] + " " + line).strip()
            else:
                last_opt = sorted(current_q['options'].keys())[-1]
                current_q['options'][last_opt] = (current_q['options'][last_opt] + " " + line).strip()

    if current_q and current_q.get('text') and current_q.get('options'):
        extracted_questions.append(current_q)

    # Sort questions by extracted number to strictly preserve PDF question order
    try:
        extracted_questions.sort(
            key=lambda x: int(x.get('number', 0)) if str(x.get('number', '')).isdigit() else 999999
        )
    except Exception:
        pass

    return extracted_questions, None
