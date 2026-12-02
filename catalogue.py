"""Sample "PVT Product Search" data for the TEST bot.

This stands in for the real Google Sheet, which gets connected later.
Every link here is a PLACEHOLDER (example.com) - none of them are real catalogue pages.
"""

SAMPLE_CATALOGUE = [
    {
        "category": "Immunity & Daily Wellness",
        "formats": ["capsule", "tablet", "powder", "syrup"],
        "supports": ["immunity", "daily wellness", "energy", "stamina", "stress"],
        "keywords": ["immunity", "immune", "wellness", "energy", "stamina", "stress",
                     "ashwagandha", "giloy", "tulsi", "chyawanprash", "amla", "vitality"],
        "catalogue_url": "https://example.com/pvt-catalogue/immunity-wellness",
    },
    {
        "category": "Digestive Care",
        "formats": ["powder", "tablet", "syrup"],
        "supports": ["digestion", "acidity", "gas", "bloating", "constipation"],
        "keywords": ["digestion", "digestive", "acidity", "gas", "bloating", "constipation",
                     "triphala", "stomach", "gut", "liver", "churna"],
        "catalogue_url": "https://example.com/pvt-catalogue/digestive-care",
    },
    {
        "category": "Hair & Skin Care",
        "formats": ["oil", "capsule", "powder"],
        "supports": ["hair fall", "hair growth", "dandruff", "skin glow", "acne"],
        "keywords": ["hair", "hairfall", "dandruff", "skin", "glow", "acne", "pimple",
                     "bhringraj", "neem", "aloe", "beauty"],
        "catalogue_url": "https://example.com/pvt-catalogue/hair-skin-care",
    },
    {
        "category": "Joint & Bone Care",
        "formats": ["tablet", "capsule", "oil"],
        "supports": ["joint pain", "joint mobility", "bone strength", "back pain"],
        "keywords": ["joint", "joints", "knee", "arthritis", "bone", "bones", "back pain",
                     "shallaki", "guggul", "mobility", "muscle"],
        "catalogue_url": "https://example.com/pvt-catalogue/joint-bone-care",
    },
]

FORMATS = {"powder", "tablet", "capsule", "syrup", "oil"}


def search_products(query: str, product_format: str | None = None) -> dict:
    """Return the sample categories that match the query (and the format, if given)."""
    text = (query or "").lower()
    wanted_format = (product_format or "").lower().strip() or None
    if wanted_format and wanted_format.endswith("s"):
        wanted_format = wanted_format[:-1]  # "tablets" -> "tablet"

    scored = []
    for item in SAMPLE_CATALOGUE:
        score = sum(1 for kw in item["keywords"] if kw in text)
        score += sum(1 for word in item["category"].lower().split() if len(word) > 3 and word in text)
        if score:
            scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)

    results = []
    for _, item in scored:
        format_ok = wanted_format is None or wanted_format in item["formats"]
        results.append({
            "category": item["category"],
            "available_formats": item["formats"],
            "supports": item["supports"],
            "requested_format_available": format_ok,
            "catalogue_url": item["catalogue_url"],
        })

    if not results:
        return {
            "results": [],
            "note": "No category in the catalogue matches this request. Do not share any link.",
        }
    return {"results": results}
