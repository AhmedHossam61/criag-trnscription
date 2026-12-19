"""The suite's own guard (conftest.nothing_leaves_this_computer): a test can't reach the internet."""

import socket

import pytest


def test_a_test_cannot_reach_an_ai_off_this_computer():
    with pytest.raises(RuntimeError, match="stand-in"):
        socket.create_connection(("142.250.0.1", 443), timeout=1)          # an address of Google's


def test_this_computer_is_still_reachable():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    with socket.create_connection(server.getsockname(), timeout=1):
        pass
    server.close()
