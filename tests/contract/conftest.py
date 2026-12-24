"""Tests of a running server, over HTTP, that do not care what it is written in. See harness.py."""

import pytest
from harness import Board, add_plugin


@pytest.fixture
def board(tmp_path):
    """A server that is not started yet, with one plugin that never says anything."""
    board = Board(tmp_path)
    add_plugin(board.plugins, "demo", "import sys; sys.stdin.read()")
    yield board
    board.stop()


@pytest.fixture
def started(board):
    return board.start()


@pytest.fixture
def phone(started):
    return started.phone()
