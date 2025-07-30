import logging
from typing import Dict, Any, Optional, Tuple, List
from unidecode import unidecode
from rapidfuzz import process

from ..models.order import OrderItem
from ..baml_client.async_client import b
from ..baml_client.types import Menu

logger = logging.getLogger(__name__)


class MenuMatcher:
    """Handles fuzzy matching and menu item resolution."""
    
    def __init__(self, menu_data: Menu):
        self.menu_data = menu_data
        
    def fuzzy_match_menu_item(self, spoken: str) -> Optional[Tuple[str, str, float]]:
        """
        Find the best fuzzy match for a spoken item name in the menu.

        Uses token-based matching with weighted importance:
        - Important words (food items, flavors) get higher weight
        - Common words (articles, prepositions) get lower weight

        Returns:
            Tuple of (item_id, item_name, price) if found, None otherwise
        """
        # Common words that are less important for matching
        stop_words = {
            "de", "la", "el", "las", "los", "una", "un", "unas", "unos", "con", "para", "por",
            "y", "o", "a", "en", "que", "es", "empanada", "empanadas", "quiero", "dame", "ponme",
            "quiere", "quisiera", "me", "te", "le", "dar", "poner", "traer", "favor", "porfa",
            "porfavor", "gracias", "dos", "tres", "cuatro",
        }

        # Build item list with metadata
        all_items: List[Dict[str, Any]] = []
        for category in self.menu_data.categories:
            for item in category.items:
                all_items.append({
                    "name": item.name,
                    "id": item.id,
                    "price": item.price,
                    "tokens": set(item.name.lower().split()),
                })

        if not all_items:
            return None

        # Tokenize spoken input
        spoken_tokens = set(spoken.lower().split())

        # Extract meaningful keywords (not stop words)
        keywords = spoken_tokens - stop_words

        # If no keywords found, use all tokens
        if not keywords:
            keywords = spoken_tokens

        # Score each menu item
        best_match = None
        best_score = 0

        for item in all_items:
            score = 0
            item_tokens = item["tokens"]

            # Calculate token overlap
            common_tokens = keywords & item_tokens

            if common_tokens:
                # Base score: percentage of keywords found
                score = len(common_tokens) / len(keywords) * 100

                # Bonus: if important words match (non-stop words from item)
                important_item_words = item_tokens - stop_words
                important_matches = common_tokens & important_item_words
                if important_matches:
                    score += len(important_matches) * 30

                # Special case: if all keywords match, don't penalize for extra words in item
                if len(common_tokens) == len(keywords):
                    # Perfect keyword match, slight penalty for extra words
                    extra_words = len(item_tokens) - len(common_tokens)
                    score = score - (extra_words * 5)  # Small penalty per extra word
                else:
                    # Partial match, apply coverage penalty
                    coverage = len(common_tokens) / len(item_tokens)
                    score *= coverage

                logger.info(
                    f"[FUZZY MATCH DEBUG] Item: {item['name']}, Keywords: {keywords}, Common: {common_tokens}, Score: {score}"
                )

            if score > best_score:
                best_score = score
                best_match = item

        # Only accept if score is good enough
        if best_match and best_score >= 30:
            logger.info(
                f"[FUZZY MATCH] 🗣️  Spoken: '{spoken}', Matched: {best_match['name']} (score: {best_score:.1f})"
            )
            return (best_match["id"], best_match["name"], best_match["price"])

        # Fallback to rapidfuzz
        spoken_normalized = unidecode(spoken.lower())
        item_names_normalized = [unidecode(item["name"].lower()) for item in all_items]
        result = process.extractOne(spoken_normalized, item_names_normalized, score_cutoff=70)

        logger.info(f"[FUZZY MATCH] 🗣️  Spoken: '{spoken}', Fallback match: {result}")

        if result:
            matched_name, confidence_score, index = result
            item = all_items[index]
            return (item["id"], item["name"], item["price"])

        return None

    def find_best_match(self, description: str, items: List[OrderItem]) -> Optional[OrderItem]:
        """
        Encuentra el mejor OrderItem coincidente utilizando un enfoque híbrido y priorizado.
        1. Busca objetivos explícitos por posición ("primer combo") o contenido ("el de carne").
        2. Busca el combo PENDIENTE más reciente.
        3. Utiliza un fuzzy match general como último recurso.
        """
        if not items:
            return None

        description_lower = description.lower()

        # --- Prioridad #1: Búsqueda Explícita por Posición de Combo ---
        # Esto resuelve el caso: "el primer item es una empanada, no un combo".
        combos_in_order = [item for item in items if item.is_combo]
        if "combo" in description_lower:
            if "primer" in description_lower and len(combos_in_order) > 0:
                logger.info(
                    "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'primer combo'."
                )
                return combos_in_order[0]
            if "segundo" in description_lower and len(combos_in_order) > 1:
                logger.info(
                    "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'segundo combo'."
                )
                return combos_in_order[1]
            if "último" in description_lower and len(combos_in_order) > 0:
                logger.info(
                    "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'último combo'."
                )
                return combos_in_order[-1]

        # --- Prioridad #2: Búsqueda Explícita por Componentes de Combo ---
        # Esto resuelve el caso: "¿pudiera ver los componentes?".
        completed_combos = [
            item for item in combos_in_order if "PENDIENTE" not in item.description
        ]
        if completed_combos:
            # Creamos una lista de textos de componentes para buscar, ej: "carne picante jamon con queso sprite"
            component_texts = [
                " ".join([comp.name for comp in item.combo_components]).lower()
                for item in completed_combos
            ]

            # Usamos rapidfuzz para encontrar el mejor match entre la descripción del usuario y los componentes
            result = process.extractOne(description_lower, component_texts, score_cutoff=75)
            if result:
                _, _, index = result
                matched_combo = completed_combos[index]
                logger.info(
                    f"[HYBRID MATCH - P2] Coincidencia explícita por componentes con el combo: {matched_combo.name} ({matched_combo.description})"
                )
                return matched_combo

        # --- Prioridad #3: Búsqueda Implícita del Combo "Activo" (PENDIENTE) ---
        # Este es el caso más común durante la toma de orden.
        for item in reversed(items):
            if "PENDIENTE" in item.description:
                logger.info(
                    f"[HYBRID MATCH - P3] Coincidencia implícita con el último item PENDIENTE: {item.name}"
                )
                return item

        # --- Prioridad #4: Búsqueda General (Tu Lógica Original) ---
        # Si todo lo demás falla, es probable que sea una modificación a un item simple.
        logger.info(
            "[HYBRID MATCH - P4] Ninguna coincidencia explícita o pendiente. Usando fuzzy match general."
        )
        item_names = [item.name for item in items]
        result = process.extractOne(
            description_lower, [name.lower() for name in item_names], score_cutoff=70
        )
        if result:
            _, confidence_score, index = result
            matched_item = items[index]
            logger.info(
                f"[FUZZY MATCH] 🗣️  Descripción: '{description}', Coincidencia general: {matched_item.name} (score: {confidence_score})"
            )
            return matched_item

        logger.warning(
            f"[FUZZY MATCH] 🗣️  No se encontró ninguna coincidencia para la descripción: '{description}'"
        )
        return None

    def suggest_similar_items(self, spoken: str) -> List[str]:
        """Suggest similar menu items if an exact match isn't found."""
        all_items = []
        for category in self.menu_data.categories:
            for item in category.items:
                all_items.append(item.name)

        results = process.extract(spoken.lower(), all_items, limit=3, score_cutoff=40)
        return [result[0] for result in results] 