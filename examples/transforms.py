# Map your source payloads to table rows (pure functions).

def widget_row(src: dict) -> dict:
    return {
        "id": src["id"],
        "value": src.get("value"),
        "updated_at": src.get("updated_at"),  # ISO8601 string is fine
    }
