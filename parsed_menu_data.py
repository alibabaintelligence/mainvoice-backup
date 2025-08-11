# This file contains the parsed menu data from BAML
# You can use this directly instead of parsing menu_data.json every time

from app.baml_client.types import Menu, Category, Item, Combo, Component, Modifier, ModifierOption

# Parsed menu data from BAML - use this directly instead of parsing
menu_data = Menu(
    restaurant_id="todo_empanadas",
    restaurant_name="Todo Empanadas",
    categories=[
        Category(
            name="Ensaladas",
            id="ensaladas",
            items=[
                Item(id="ensalada_gaucha_chica", name="Ensalada Gaucha Chica", price=69.0),
                Item(id="ensalada_gaucha_mediana", name="Ensalada Gaucha Mediana", price=139.0),
                Item(id="ensalada_gaucha_grande", name="Ensalada Gaucha Grande", price=215.0),
            ],
        ),
        Category(
            name="Acompañamientos",
            id="acompanamientos",
            items=[
                Item(id="papas_gauchas", name="Papas Gauchas", price=60.0),
            ],
        ),
        Category(
            name="Empanadas individuales",
            id="empanada",
            items=[
                Item(id="acelga_con_queso", name="Acelga con Queso", price=54.0),
                Item(id="atun_con_queso", name="Atún con Queso", price=54.0),
                Item(id="carne_con_queso", name="Carne con Queso", price=54.0),
                Item(id="carne_dulce", name="Carne Dulce", price=54.0),
                Item(id="carne_picante", name="Carne Picante", price=54.0),
                Item(id="carne_tradicional", name="Carne Tradicional", price=54.0),
                Item(id="champiñones_con_queso", name="Champiñones con Queso", price=54.0),
                Item(id="chistorra_con_queso", name="Chistorra con Queso", price=54.0),
                Item(id="chorizo_argentino_con_queso", name="Chorizo Argentino con Queso", price=54.0),
                Item(id="empanada_gobernador", name="Empanada Gobernador", price=54.0),
                Item(id="empanada_quesolovers", name="Empanada Quesolovers", price=54.0, comment="Elegir al pedir empanada de queso"),
                Item(id="empapizza", name="Empapizza", price=54.0),
                Item(id="humita", name="Humita", price=54.0),
                Item(id="jamon_con_queso", name="Jamón con Queso", price=54.0),
                Item(id="pepperonni_con_queso", name="Pepperonni con Queso", price=54.0),
                Item(id="rajas_con_queso", name="Rajas con Queso", price=54.0),
            ],
        ),
        Category(
            name="Postres",
            id="postres",
            items=[
                Item(id="alfajores", name="Alfajores", price=35.0),
                Item(id="cheesecake_de_membrillo", name="Cheesecake de Membrillo", price=45.0),
                Item(id="tiramisu", name="Tiramisú", price=59.0),
                Item(id="empanada_eugenio", name="Empanada Eugenio", price=30.0),
            ],
        ),
        Category(
            name="Lasaña",
            id="lasana",
            items=[
                Item(id="lasana", name="Lasaña", price=145.0),
            ],
        ),
        Category(
            name="Empanada Keto",
            id="empanada_keto",
            items=[
                Item(id="empanada_keto", name="Empanada Keto", price=85.0),
            ],
        ),
    ],
    combos=[
        Combo(
            id="combo_con_todo",
            name="Combo Con Todo (2 empanadas + papas + refresco)",
            price=139.0,
            description="Incluye 2 empanadas a elegir, papas gauchas y refresco",
            available_modifiers=['soda'],
            required_components=[
                Component(id="empanada", quantity=2),
            ],
        ),
        Combo(
            id="combo_goleador",
            name="Combo Goleador (2 empanadas + ensalada chica + refresco)",
            price=173.0,
            description="Incluye 2 empanadas a elegir, ensalada gaucha chica y refresco",
            available_modifiers=['soda'],
            required_components=[
                Component(id="empanada", quantity=2),
                Component(id="soda", quantity=1),
            ],
        ),
    ],
    modifiers=[
        Modifier(
            id="soda",
            name="Refresco",
            options=[
                ModifierOption(id="coca_cola", name="Coca Cola"),
                ModifierOption(id="coca_cola_sin_azucar", name="Coca Cola Sin Azúcar"),
                ModifierOption(id="sprite", name="Sprite"),
                ModifierOption(id="fanta_naranja", name="Fanta Naranja"),
                ModifierOption(id="agua_mineral", name="Agua Mineral"),
                ModifierOption(id="agua_natural", name="Agua Natural"),
            ],
            comment="No tiene precio unitario, solo se puede pedir en combos",
        ),
    ],
)

# Usage example:
# from parsed_menu_data import menu_data
# print(f"Restaurant: {menu_data.restaurant_name}")
# print(f"Categories: {len(menu_data.categories)}")
# print(f"Combos: {len(menu_data.combos)}")
# print(f"Modifiers: {len(menu_data.modifiers)}")
