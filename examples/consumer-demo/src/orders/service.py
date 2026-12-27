"""Orders service (deliberately violates EXAMPLE-ARCH-001 in this demo)."""

from notifications.sender import send_order_confirmation


def place_order(order_id: str) -> None:
    send_order_confirmation(order_id)
