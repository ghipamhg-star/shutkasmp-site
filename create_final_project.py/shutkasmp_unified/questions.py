
import json
import os
import re

from difflib import SequenceMatcher

FAQ_FILE = "faq.json"


def load_faq():
    if not os.path.exists(FAQ_FILE):
        return []

    try:
        with open(FAQ_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            return []

        valid_items = []

        for item in data:
            if not isinstance(item, dict):
                continue

            keywords = item.get("keywords")
            answer = item.get("answer")

            if not isinstance(keywords, list):
                continue

            if not isinstance(answer, str) or not answer.strip():
                continue

            clean_keywords = [
                str(keyword).strip()
                for keyword in keywords
                if isinstance(keyword, str) and keyword.strip()
            ]

            if not clean_keywords:
                continue

            valid_items.append({
                "keywords": clean_keywords,
                "answer": answer
            })

        return valid_items

    except (json.JSONDecodeError, OSError):
        return []


def normalize(text):
    text = str(text).lower().strip()
    text = text.replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def find_answer(user_text, threshold=0.55):
    user_norm = normalize(user_text)

    if not user_norm:
        return None

    try:
        threshold = float(threshold)
    except (ValueError, TypeError):
        threshold = 0.55

    threshold = max(0.0, min(1.0, threshold))

    user_words = set(user_norm.split())

    best_score = 0
    best_answer = None

    faq = load_faq()

    for item in faq:
        answer = item["answer"]

        for keyword in item["keywords"]:
            keyword_norm = normalize(keyword)

            if not keyword_norm:
                continue

            keyword_words = set(keyword_norm.split())

            # Полное совпадение.
            if keyword_norm == user_norm:
                return answer

            # Фраза целиком присутствует в запросе.
            if keyword_norm in user_norm:
                score = 0.95

            else:
                # Совпадение слов.
                common_words = user_words & keyword_words

                if common_words:
                    score = len(common_words) / max(
                        len(keyword_words),
                        1
                    ) * 0.8
                else:
                    score = 0

                # Нечёткое совпадение целых фраз.
                ratio = SequenceMatcher(
                    None,
                    user_norm,
                    keyword_norm
                ).ratio()

                score = max(score, ratio)

            if score > best_score:
                best_score = score
                best_answer = answer

    if best_score >= threshold:
        return best_answer

    return None
