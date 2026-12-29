def euro(value: int) -> str:
    return f"€{value:,}".replace(",", ".")


def change(value: int) -> str:
    if value == 0:
        return "不变"
    return ("增加 " if value > 0 else "减少 ") + euro(abs(value))


def field(
    key: str,
    label: str,
    kind: str,
    value: str,
    *,
    required: bool = False,
    options: list[dict] | None = None,
) -> dict:
    result = {"key": key, "label": label, "type": kind, "value": value, "required": required}
    if options is not None:
        result["options"] = options
    return result
