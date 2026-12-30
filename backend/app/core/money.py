def format_rupees(paise: int) -> str:
    """Whole paise to rupees with Indian digit grouping: 123456750 -> ₹12,34,567.50"""
    rupees, remainder = divmod(paise, 100)
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    groups = [tail]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"₹{','.join(groups)}" + (f".{remainder:02d}" if remainder else "")
