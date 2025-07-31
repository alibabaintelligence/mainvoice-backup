from typing import List

def apply_removal_to_description(current_desc: str, removal_req: str) -> str:
    """
    Intelligently remove parts of an item's description.

    Example: remove "ketchup" from "extra cheese, extra ketchup, no onions"
    """
    # Simple implementation - can be enhanced with more sophisticated NLP
    desc_parts = [part.strip() for part in current_desc.split(",")]
    removal_words = removal_req.lower().split()

    filtered_parts: List[str] = []
    for part in desc_parts:
        part_words = part.lower().split()
        if not any(word in part_words for word in removal_words):
            filtered_parts.append(part)

    return ", ".join(filtered_parts) if filtered_parts else "sin peticiones especiales" 