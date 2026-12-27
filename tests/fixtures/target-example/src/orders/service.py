"""Order service.

This fixture intentionally imports the notifications module to trigger the
example policy EXAMPLE-ARCH-001 (orders must not depend on notifications).
"""

from notifications.sender import send_order_confirmation


def submit_order(order_id: str) -> None:
    send_order_confirmation(order_id)
