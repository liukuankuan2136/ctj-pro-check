"""Merge production bytecode from a freshly compiled, isolated Maven reactor."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def merge(root, jar):
    modules, classes = {}, {}
    for folder in sorted(root.rglob("target/classes")):
        if not folder.is_dir() or not (folder.parent.parent / "pom.xml").is_file():
            continue
        module = folder.parent.parent.relative_to(root).as_posix()
        for path in sorted(folder.rglob("*.class")):
            name = path.relative_to(folder).as_posix()
            if name in classes:
                raise ValueError(f"duplicate class {name}: {classes[name]} and {path}")
            classes[name] = path
            modules[module] = modules.get(module, 0) + 1
    if not classes:
        raise ValueError("no Maven bytecode found")
    with ZipFile(jar, "x") as out:
        for name, path in sorted(classes.items()):
            out.writestr(ZipInfo(name), path.read_bytes(), compress_type=ZIP_DEFLATED)
    return {"modules": modules, "classes": len(classes), "sha256": hashlib.sha256(jar.read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("jar", type=Path)
    args = parser.parse_args()
    print(json.dumps(merge(args.root, args.jar), sort_keys=True))
