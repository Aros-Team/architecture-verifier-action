"""Catalog domain logic with no forbidden dependencies."""


def list_price(sku: str) -> int:
    return len(sku) * 100
