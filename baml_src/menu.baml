class Menu {
    restaurant_id string? @description("Stable identifier for the restaurant; falls back to a slug of restaurant_name if unavailable")
    restaurant_name string
    categories Category[]
    combos Combo[]?
    modifiers Modifier[]?
    @@description(#"
        Given ambiguity in decision, the comment fields clarify when to choose the item
    "#)
}

class Category {
    name string
    id string
    items Item[]
    comment string? @description("Given ambiguity in decision, the comment can clarify when to choose the item")
}

class Item {
    id string
    name string
    price float
    description string?
    comment string? @description("Given ambiguity in decision, this comment can clarify when to choose the item")
}

class Combo {
    id string
    name string
    price float
    description string?
    available_modifiers string[]? @description("ID of Modifiers that can be added to the combo")
    required_components Component[] @description("Components that are required to be added to the combo")
}

class Component {
    id string @description("Category ID of the type of items to choose")
    quantity int
}

class Modifier {
    id string
    name string
    options ModifierOption[]
    comment string?
}

class ModifierOption {
    id string
    name string
}

function GetMenu(menu: string) -> Menu {
    client GEMINI_FLASH_2_5 
    prompt #"
        Translate the input menu to this format:
        {{ ctx.output_format }}
        The input menu is:
        {{ menu }}
    "#
}

test TodoEmpanadasMenu {
    functions [GetMenu]
    args {
        menu "{\"restaurant_name\": \"Todo Empanadas\", \"combos\" : [ { \"id\": \"combo_con_todo\", \"name\": \"Combo Con Todo (2 empanadas + papas + refresco)\", \"price\": 139, \"description\": \"Incluye 2 empanadas a elegir, papas gauchas y refresco\", \"available_modifiers\": [ \"soda\" ], \"required_components\": [ { \"type\": \"empanada\", \"quantity\": 2 } ] }, { \"id\": \"combo_goleador\", \"name\": \"Combo Goleador (2 empanadas + ensalada chica + refresco)\", \"price\": 173, \"description\": \"Incluye 2 empanadas a elegir, ensalada gaucha chica y refresco\", \"available_modifiers\": [ \"soda\" ], \"required_components\": [ { \"type\": \"empanada\", \"quantity\": 2 }, { \"type\": \"soda\", \"quantity\": 1 } ] } ], \"categories\": [ { \"name\": \"Ensaladas\", \"id\": \"ensaladas\", \"items\": [ { \"id\": \"ensalada_gaucha_chica\", \"name\": \"Ensalada Gaucha Chica\", \"price\": 69 }, { \"id\": \"ensalada_gaucha_mediana\", \"name\": \"Ensalada Gaucha Mediana\", \"price\": 139 }, { \"id\": \"ensalada_gaucha_grande\", \"name\": \"Ensalada Gaucha Grande\", \"price\": 215 } ] }, { \"name\": \"Acompañamientos\", \"id\": \"acompanamientos\", \"items\": [ { \"id\": \"papas_gauchas\", \"name\": \"Papas Gauchas\", \"price\": 60 } ] }, { \"name\": \"Empanadas individuales\", \"id\": \"empanada\", \"items\": [ { \"id\": \"acelga_con_queso\", \"name\": \"Acelga con Queso\", \"price\": 54 }, { \"id\": \"atun_con_queso\", \"name\": \"Atún con Queso\", \"price\": 54 }, { \"id\": \"carne_con_queso\", \"name\": \"Carne con Queso\", \"price\": 54 }, { \"id\": \"carne_dulce\", \"name\": \"Carne Dulce\", \"price\": 54 }, { \"id\": \"carne_picante\", \"name\": \"Carne Picante\", \"price\": 54 }, { \"id\": \"carne_tradicional\", \"name\": \"Carne Tradicional\", \"price\": 54 }, { \"id\": \"champiñones_con_queso\", \"name\": \"Champiñones con Queso\", \"price\": 54 }, { \"id\": \"chistorra_con_queso\", \"name\": \"Chistorra con Queso\", \"price\": 54 }, { \"id\": \"chorizo_argentino_con_queso\", \"name\": \"Chorizo Argentino con Queso\", \"price\": 54 }, { \"id\": \"empanada_gobernador\", \"name\": \"Empanada Gobernador\", \"price\": 54 }, { \"id\": \"empanada_quesolovers\", \"name\": \"Empanada Quesolovers\", \"price\": 54, \"comment\": \"Elegir al pedir empanada de queso\" }, { \"id\": \"empapizza\", \"name\": \"Empapizza\", \"price\": 54 }, { \"id\": \"humita\", \"name\": \"Humita\", \"price\": 54 }, { \"id\": \"jamon_con_queso\", \"name\": \"Jamón con Queso\", \"price\": 54 }, { \"id\": \"pepperonni_con_queso\", \"name\": \"Pepperonni con Queso\", \"price\": 54 }, { \"id\": \"rajas_con_queso\", \"name\": \"Rajas con Queso\", \"price\": 54 } ] }, { \"name\": \"Postres\", \"id\": \"postres\", \"items\": [ { \"id\": \"alfajores\", \"name\": \"Alfajores\", \"price\": 35 }, { \"id\": \"cheesecake_de_membrillo\", \"name\": \"Cheesecake de Membrillo\", \"price\": 45 }, { \"id\": \"tiramisu\", \"name\": \"Tiramisú\", \"price\": 59 }, { \"id\": \"empanada_eugenio\", \"name\": \"Empanada Eugenio\", \"price\": 30 } ] }, { \"name\": \"Lasaña\", \"id\": \"lasana\", \"items\": [ { \"id\": \"lasana\", \"name\": \"Lasaña\", \"price\": 145 } ] }, { \"name\": \"Empanada Keto\", \"id\": \"empanada_keto\", \"items\": [ { \"id\": \"empanada_keto\", \"name\": \"Empanada Keto\", \"price\": 85 } ] } ], \"modifiers\": [ { \"name\": \"Refresco\", \"id\": \"soda\", \"options\": [ { \"id\": \"coca_cola\", \"name\": \"Coca Cola\" }, { \"id\": \"coca_cola_sin_azucar\", \"name\": \"Coca Cola Sin Azúcar\" }, { \"id\": \"sprite\", \"name\": \"Sprite\" }, { \"id\": \"fanta_naranja\", \"name\": \"Fanta Naranja\" }, { \"id\": \"agua_mineral\", \"name\": \"Agua Mineral\" }, { \"id\": \"agua_natural\", \"name\": \"Agua Natural\" } ], \"comment\": \"No tiene precio unitario, solo se puede pedir en combos\" } ] }"
    }
}