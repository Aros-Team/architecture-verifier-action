"""Catalog service.

The catalog module lives in the domain layer and intentionally imports the
billing module (application layer) to trigger EXAMPLE-ARCH-003.
"""

from billing.invoices import build_invoice


def describe_product(sku: str) -> str:
    build_invoice(sku)
    return sku
