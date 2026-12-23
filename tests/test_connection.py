import asyncio

import pytest
from conftest import FakeDevice
from test_backends import SAY, add_backend, live, pytestmark, until  # noqa: F401

from nookboard import connection
from nookboard.connection import CHECK, Connection
from nookboard.device import DeviceError, Link


class World:
    """A connection that is checked every 30 seconds of a made-up clock."""

    def __init__(self, monkeypatch):
        self.now, self.internet, self.fetched = 0, True, 0
        self.device = FakeDevice()
        monkeypatch.setattr(connection.time, "monotonic", lambda: self.now)
        self.connection = Connection(self.device, self.online, self.fetch)

    async def online(self):
        return self.internet

    def fetch(self):
        self.fetched += 1

    def check(self, times=1):
        """The times at which it tried to connect again."""
        tried = []
        for _ in range(times):
            self.now += CHECK
            before = len(self.device.calls)
            asyncio.run(self.connection.check())
            tried += [self.now] * (len(self.device.calls) - before)
        return tried

    def refuse(self):
        async def reconnect():
            self.device.calls.append(("reconnect",))
            raise DeviceError("no")
        self.device.reconnect = reconnect


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


@pytest.mark.parametrize("state", [Link.LOST, Link.DEAD])
def test_reconnects_after_three_misses_and_fetches_once(world, state):
    world.device.state = state
    assert world.check(3) == [90]
    assert world.fetched == 0
    assert world.check(3) == []
    assert world.fetched == 1


def test_tries_less_and_less_often(world):
    world.device.state = Link.DEAD
    world.refuse()
    assert world.check(30) == [90, 150, 270, 570, 870]
    world.device.state = Link.FINE
    world.check()
    world.device.state = Link.DEAD
    assert world.check(3) == [world.now]


def test_does_nothing_while_all_is_well_or_someone_is_connecting(world):
    assert world.check(5) == []
    world.device.state = Link.BUSY
    assert world.check(5) == []
    assert world.fetched == 0


def test_waits_for_the_internet_before_dropping_old_data(world):
    world.device.state, world.internet = Link.DEAD, False
    world.check(6)
    assert world.fetched == 0
    world.internet = True
    world.check(2)
    assert world.fetched == 1


def test_a_refresh_reconnects_first(world):
    asyncio.run(world.connection.refresh())
    assert (world.device.calls, world.fetched) == ([], 1)
    world.device.state = Link.DEAD
    asyncio.run(world.connection.refresh())
    assert (world.device.calls, world.fetched) == ([("reconnect",)], 2)


def test_a_failed_refresh_keeps_the_data(world):
    world.internet = False
    with pytest.raises(DeviceError, match="인터넷"):
        asyncio.run(world.connection.refresh())
    world.device.state = Link.LOST
    world.refuse()
    with pytest.raises(DeviceError, match="와이파이"):
        asyncio.run(world.connection.refresh())
    assert world.fetched == 0


def test_refresh_restarts_only_backends_with_network(live, monkeypatch):  # noqa: F811
    code = SAY + "say(pid=os.getpid())\nsys.stdin.read()\n"
    add_backend(live.board.plugins, "live", code, network=True)
    add_backend(live.board.plugins, "local", code)
    internet = False

    async def reachable(host):
        return internet

    monkeypatch.setattr("nookboard.app.reachable", reachable)

    class Store:
        def as_uri(self):
            return "https://store.example/plugins.zip"

    live.board.store = Store()
    with live:
        live.running()
        live.running("local")
        tasks = {name: live.backend(name).task for name in ("live", "local")}
        views = live.backend().views
        failed = live.board.display.post("/api/device/refresh")
        assert (failed.status_code, live.backend().task) == (503, tasks["live"])
        internet = True
        assert live.board.display.post("/api/device/refresh").status_code == 204
        assert live.backend().views is views and views
        assert live.backend().task is not tasks["live"]
        assert live.backend("local").task is tasks["local"]
        until(lambda: live.backend().status == "running")
        assert live.count() == 2


def test_stays_disconnected_when_someone_wants_that(world):
    asyncio.run(world.connection.disconnect())
    assert world.device.calls == [("disconnect",)]
    assert world.check(20) == []
    with pytest.raises(DeviceError, match="끊어 두었습니다"):
        asyncio.run(world.connection.refresh())
    world.device.state = Link.FINE  # Someone joined a network on the desktop.
    world.check()
    world.device.state = Link.DEAD
    assert len(world.check(3)) == 1


def test_joining_again_brings_new_data_and_the_watching_back(world):
    asyncio.run(world.connection.disconnect())
    asyncio.run(world.connection.reconnect())
    assert (world.device.calls[-1], world.fetched) == (("reconnect",), 1)
    world.device.state = Link.LOST
    assert len(world.check(3)) == 1


def test_a_failed_reconnect_keeps_trying(world):
    asyncio.run(world.connection.disconnect())
    world.refuse()
    with pytest.raises(DeviceError):
        asyncio.run(world.connection.reconnect())
    assert len(world.check(3)) == 1
