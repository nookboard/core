# Plugins may ask for a minimum version of the core, so raise this when they get something new to use.
__version__ = "0.12.0"


def numbers(version: str) -> list[int]:
    """For comparing versions: 0.10.0 is newer than 0.9.0."""
    return [int(part) for part in version.split(".")]
