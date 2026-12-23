"""Match the kiosk and the admin screen even when GTK and Wayland list outputs in different orders."""

from collections.abc import Iterable


def spi_output(connectors: Iterable[str | None]) -> str | None:
    return min((name for name in connectors if name and name.startswith("SPI-")), default=None)
