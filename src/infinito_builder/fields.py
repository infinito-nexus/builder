def applies(field, kind):
    """
    Args:
        field: one entry of the core skeleton schema.
        kind: the chosen manifest kind, or None while none is chosen or the
            core schema has no kinds.
    """
    return kind is None or kind in field.get("kinds", [kind])


def refused(schema, detail):
    """
    Args:
        schema: the core skeleton schema.
        detail: the error text, with a line that starts with "<field>:" for each refused field.

    Returns:
        the schema entries of the refused fields, in schema order.
    """
    lines = detail.splitlines()
    return [f for f in schema if any(line.startswith(f"{f['name']}:") for line in lines)]


def coerce(field, raw):
    """Turn the raw text a user typed for one schema field into its value.

    Args:
        field: one entry of the core skeleton schema.
        raw: the text the user typed; for a multiple field a comma list or a list.

    Returns:
        The field's default for empty input, else a list, an int or the string.
    """
    if isinstance(raw, list):
        parts = [part.strip() for part in raw if part.strip()]
        return parts if parts or not field.get("multiple") else field.get("default")
    raw = (raw or "").strip()
    if not raw:
        return field.get("default")
    if field.get("multiple"):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if field.get("type") == "integer":
        return int(raw)
    return raw
