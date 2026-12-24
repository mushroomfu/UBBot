# SPDX-License-Identifier: MulanPSL-2.0
"""Estimate when a bounded source session should finish reading.

This policy estimates context demand. The independent admission ledger
still reserves the actual encoded request and maximum output on every call.
"""


def finish_reading(*, balance, last_input, turns, reads, role_pending, written):
    if written or role_pending or reads < 1 or turns < 1:
        return False
    if not all(type(v) is int and v >= 0 for v in (balance, last_input, turns, reads)):
        raise ValueError("Counters must be nonnegative integers.")
    if last_input == 0:
        return False
    # Allow space for a substantive delivery, a receipt and request framing.
    # Keep the tool available on a short history, even after many small reads.
    reply_room = 24000
    confirmation = 32000
    next_window = 12000
    return balance < last_input * 6 + reply_room + confirmation + next_window
