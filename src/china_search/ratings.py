"""Order places, books and films by rating, with small samples pulled towards the usual score.

Five stars from three people say less than 4.6 from three thousand.
"""
from __future__ import annotations

from statistics import median

from .ranking import Entry, Preferences, Query, arrange, clamp, present, relevance, standing


def order(items, query, limit, prefs: Preferences, *, usual, floor=0.0):
    """`usual` is the site's ordinary score out of ten, used when few candidates are rated.

    `floor` is the least relevance to assume where the site also matches things we cannot see.
    """
    facts = [item.get("facts") or {} for item in items]
    scores = [float(row["rating"]["raw"]) * 10 / float(row["rating"]["scale_raw"]) if row.get("rating") else None for row in facts]
    votes = [((row.get("rating") or {}).get("review_count") or {}).get("value") for row in facts]
    prices = [(row.get("price_per_person") or {}).get("value") for row in facts]
    rated, counted = [score for score in scores if score is not None], [vote for vote in votes if vote]
    middle = median(rated) if len(rated) >= 5 else usual
    weight = clamp(median(counted) / 4, 20, 400) if counted else 50
    matches = relevance(Query.parse(query), [((item["title"], 1.0), (item.get("snippet"), 0.8), (" ".join(str(row.get(key) or "") for key in ("servesCuisine", "district", "address")), 0.8))
                                             for item, row in zip(items, facts)])
    crowds, entries = standing(votes), []
    for index, item in enumerate(items):
        entry = Entry(item, index + 1, max(matches[index], floor), keys={"popular": votes[index], "price_asc": prices[index], "price_desc": prices[index]})
        entry.add("site", 0.9 * (1 - 2 * index / max(10, len(items))))
        if scores[index] is None:
            entry.add("rating", -0.3, caution="暂无评分")
        else:
            crowd = votes[index] or 0
            fair = (crowd * scores[index] + weight * middle) / (crowd + weight)
            entry.facts["adjusted_rating"] = round(fair * float(facts[index]["rating"]["scale_raw"]) / 10, 2)
            entry.add("rating", 0.9 * (fair - middle), low=-1.5, high=1.5, reason=f"评分 {facts[index]['rating']['raw']}，{crowd} 人评价" if fair - middle > 0.15 else None,
                      caution=f"只有 {crowd} 人评价，评分参考价值有限" if crowd < 20 else "评分低于同批结果" if fair - middle < -0.6 else None)
        if crowds[index] is not None:
            entry.add("reception", 0.5 * crowds[index])
        entries.append(entry)
    return present(arrange(entries, prefs.sort), limit, prefs, candidates=len(items))
