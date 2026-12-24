#!/usr/bin/env python3
"""Give the same plugin folders to the Python and the Rust server, and compare what they make of them.

Usage: compare_plugins.py <core with the Python server> <nookboard program> <plugins folder> [number of folders]

The folders are the official plugins, and copies whose manifest.json has random mistakes, always the same ones.
"""

import json
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))

from compare_views import places  # noqa: E402

# Without a $ref that leads nowhere: the Python server took it, and then failed at the first setting.
VALUES = [
    None, True, False, 0, 1, 2, 1.5, "", "a", "yes", "off", "Demo", "demo", "de mo", "-a", "a-1", "1.0", "0.1.0", "0.14.0", "99.0.0",
    "1.2.3.4", "main.py", "../x.py", "x.json", "x.py", "python", "node", "string", "integer", "object", "strin", "font", "theme", "search",
    "plain", "body", "poster", "#a0b1c2", "#A0B1C2", "#fff", "가" * 60, "가" * 61, [], ["url"], ["a", "a"], {}, {"a": 1}, {"network": True},
    {"network": "yes", "system": 0}, {"title": "a"}, {"title": "a", "required": "on"}, {"type": "string", "format": "font"},
    {"type": "string", "format": "font", "default": "comic"}, {"format": "theme", "default": "wave", "title": "t"}, {"format": ["font"]},
    {"type": "string", "format": "search", "choices": "x.json"}, {"type": "string", "format": "search", "choices": "x.py", "query": True},
    {"type": "string", "format": "search", "choices": "main.py", "query": 1}, {"type": "text"}, {"minimum": "a"}, {"$ref": "#"},
    {"pattern": "("}, {"type": ["string", "null"], "enum": []}, [{"id": "a", "name": "A"}], [{"id": "a", "name": "A"}] * 2,
]
KEYS = [
    "id", "name", "version", "description", "category", "core", "api", "backend", "runtime", "entry", "permissions", "network", "system",
    "store", "headline", "color", "theme", "credit", "widgets", "settings", "properties", "required", "default", "format", "choices",
    "query", "type", "title", "secrets", "additionalProperties", "minimum", "items", "$defs", "가",
]


def spoil(manifest, chance):
    for _ in range(chance.choice([1, 1, 2])):
        # Mistakes near the top are the more interesting ones.
        spots = places(manifest, [])
        spot, value = spots[int(len(spots) * chance.random() ** 2)], json.loads(json.dumps(chance.choice(VALUES)))
        if isinstance(spot, list):
            if spot and chance.random() < 0.5:
                spot[chance.randrange(len(spot))] = value
            else:
                spot.append(value)
        elif spot and chance.random() < 0.6:
            key = chance.choice(list(spot))
            if chance.random() < 0.3:
                del spot[key]
            else:
                spot[key] = value
        else:
            spot[chance.choice(KEYS)] = value
    return manifest


def expected(folder):
    from nookboard.plugins import load

    try:
        return load(folder).model_dump(mode="json")
    except (ValueError, OSError):
        return None
    except Exception as exc:  # The Python server had no answer for these, which is not one to keep.
        return repr(exc)


def main():
    program, plugins, wanted = sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 10_000
    sources = sorted(path.parent for path in plugins.resolve().glob("*/manifest.json"))
    chance = random.Random(1)
    with tempfile.TemporaryDirectory() as tmp:
        folders = list(sources)
        while len(folders) < wanted:
            source, folder = chance.choice(sources), Path(tmp, str(len(folders)))
            folder.mkdir()
            for file in source.iterdir():
                if file.name != "manifest.json":
                    (folder / file.name).symlink_to(file)
            manifest = spoil(json.loads((source / "manifest.json").read_text()), chance)
            if manifest.get("api") is True:
                manifest["api"] = 2  # Python took true for 1.
            (folder / "manifest.json").write_text(json.dumps(manifest))
            folders.append(folder)
        done = subprocess.run([program, "check-plugin", *map(str, folders)], capture_output=True)
        answers = done.stdout.splitlines()
        with ProcessPoolExecutor() as pool:
            right = list(pool.map(expected, folders, chunksize=100))
        assert len(answers) == len(right), done.stderr.decode()[-2000:]
        crashed = sum(isinstance(answer, str) for answer in right)
        wrong = [i for i, answer in enumerate(right) if not isinstance(answer, str) and json.loads(answers[i]).get("plugin") != answer]
        good = sum(isinstance(answer, dict) for answer in right)
        print(f"{len(right)} plugins, {good} valid, {len(right) - good} refused ({crashed} by a crash), {len(wrong)} differences")
        for i in wrong[:10]:
            print("\nfolder ", folders[i].name, "\npython ", str(right[i])[:300], "\nrust   ", answers[i].decode()[:300])
            if folders[i] not in sources:
                original = json.loads(folders[i].joinpath("manifest.json").read_text())
                print("content", json.dumps(original, ensure_ascii=False)[:900])
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
