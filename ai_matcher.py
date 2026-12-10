import math
import re
from collections import Counter
from datetime import datetime
from PIL import Image


STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "is", "was", "it", "my", "i", "lost", "found", "near"
}


def extract_image_signature(image_path):
    """
    Uses Pillow (PIL) to resize the image and extract a normalized
    RGB color & brightness signature string.
    """
    if not image_path:
        return None
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB").resize((64, 64))
            pixels = list(img.getdata())
            total_pixels = len(pixels)

            avg_r = sum(p[0] for p in pixels) / total_pixels
            avg_g = sum(p[1] for p in pixels) / total_pixels
            avg_b = sum(p[2] for p in pixels) / total_pixels

            center_crop = img.crop((16, 16, 48, 48))
            c_pixels = list(center_crop.getdata())
            c_total = len(c_pixels)
            c_r = sum(p[0] for p in c_pixels) / c_total
            c_g = sum(p[1] for p in c_pixels) / c_total
            c_b = sum(p[2] for p in c_pixels) / c_total

            return f"{avg_r:.1f},{avg_g:.1f},{avg_b:.1f},{c_r:.1f},{c_g:.1f},{c_b:.1f}"
    except Exception:
        return None


def compute_image_similarity(sig1, sig2):
    """
    Computes visual similarity (0.0 to 1.0) between two image signatures
    using Euclidean distance in 6D RGB color space.
    """
    if not sig1 or not sig2:
        return None
    try:
        v1 = [float(x) for x in sig1.split(",")]
        v2 = [float(x) for x in sig2.split(",")]
        dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(v1, v2)))
        max_dist = math.sqrt(6 * (255 ** 2))
        similarity = max(0.0, 1.0 - (dist / (max_dist * 0.55)))
        return round(similarity, 4)
    except Exception:
        return None


def tokenize(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w for w in words if w not in STOP_WORDS and len(w) > 1]


def compute_text_similarity(text1, text2):
    """
    Computes cosine similarity between two item descriptions/titles.
    """
    tokens1 = tokenize(text1)
    tokens2 = tokenize(text2)
    if not tokens1 or not tokens2:
        return 0.0

    vec1 = Counter(tokens1)
    vec2 = Counter(tokens2)
    common = set(vec1.keys()) & set(vec2.keys())

    dot_product = sum(vec1[w] * vec2[w] for w in common)
    mag1 = math.sqrt(sum(v ** 2 for v in vec1.values()))
    mag2 = math.sqrt(sum(v ** 2 for v in vec2.values()))

    if mag1 == 0 or mag2 == 0:
        return 0.0
    return round(dot_product / (mag1 * mag2), 4)


def compute_location_similarity(loc1, loc2):
    """
    Compares location strings (exact match or shared landmarks/words).
    """
    l1 = loc1.strip().lower()
    l2 = loc2.strip().lower()
    if l1 == l2:
        return 1.0
    if l1 in l2 or l2 in l1:
        return 0.85

    t1 = set(tokenize(l1))
    t2 = set(tokenize(l2))
    if not t1 or not t2:
        return 0.0
    overlap = len(t1 & t2) / len(t1 | t2)
    return round(overlap, 4)


def compute_time_similarity(lost_time_str, found_time_str):
    """
    Evaluates timestamp compatibility. Items found slightly after being lost
    score highest; items found long before being lost are penalized.
    """
    try:
        t_lost = datetime.fromisoformat(lost_time_str)
        t_found = datetime.fromisoformat(found_time_str)
        diff_hours = (t_found - t_lost).total_seconds() / 3600.0

        if diff_hours < -24:
            return 0.1
        elif -24 <= diff_hours < 0:
            return 0.75
        elif 0 <= diff_hours <= 48:
            return 1.0
        elif diff_hours <= 168:
            return 0.8
        else:
            return 0.5
    except Exception:
        return 0.5


def evaluate_match(lost_item, found_item):
    """
    Combines Category, Description NLP, Image Vision, Location, and Timestamp
    into a weighted percentage match score and human-readable reasons.
    """
    reasons = []

    cat_match = 1.0 if lost_item["category"].lower() == found_item["category"].lower() else 0.0
    if cat_match == 1.0:
        reasons.append(f"Same category ({lost_item['category']})")

    lost_text = f"{lost_item['title']} {lost_item['description']}"
    found_text = f"{found_item['title']} {found_item['description']}"
    text_sim = compute_text_similarity(lost_text, found_text)
    if text_sim >= 0.35:
        reasons.append(f"Description match ({int(text_sim * 100)}%)")

    loc_sim = compute_location_similarity(lost_item["location"], found_item["location"])
    if loc_sim >= 0.5:
        reasons.append(f"Location match ({int(loc_sim * 100)}%)")

    time_sim = compute_time_similarity(lost_item["event_time"], found_item["event_time"])
    if time_sim >= 0.75:
        reasons.append("Timeline aligns")

    img_sim = compute_image_similarity(
        lost_item["ai_color_signature"],
        found_item["ai_color_signature"]
    )

    if img_sim is not None:
        if img_sim >= 0.65:
            reasons.append(f"Visual image similarity ({int(img_sim * 100)}%)")
        final_score = (
            (cat_match * 0.15)
            + (text_sim * 0.35)
            + (img_sim * 0.25)
            + (loc_sim * 0.15)
            + (time_sim * 0.10)
        )
    else:
        final_score = (
            (cat_match * 0.20)
            + (text_sim * 0.45)
            + (loc_sim * 0.20)
            + (time_sim * 0.15)
        )

    score_percent = round(final_score * 100, 1)
    if not reasons:
        reasons.append("Partial attribute overlap")

    return score_percent, " • ".join(reasons)