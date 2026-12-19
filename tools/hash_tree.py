"""Writes a sorted SHA256 and relative path line for every file under a folder, hashed on 16 threads.
Usage is hash_tree.py <folder> <output file>"""

import hashlib
import os
import sys
from concurrent.futures import ThreadPoolExecutor


def hash_file(root, path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while block := handle.read(1 << 20):
                digest.update(block)
    except OSError:
        return "UNREADABLE\t" + os.path.relpath(path, root)
    return digest.hexdigest().upper() + "\t" + os.path.relpath(path, root)


def main(root, out):
    paths = [os.path.join(folder, name) for folder, _, names in os.walk(root) for name in names]
    with ThreadPoolExecutor(16) as pool:
        rows = sorted(pool.map(lambda path: hash_file(root, path), paths))
    with open(out, "w", encoding="utf-8") as handle:
        handle.writelines(row + "\n" for row in rows)
    unreadable = sum(row.startswith("UNREADABLE") for row in rows)
    print(f"{len(rows) - unreadable} files hashed, {unreadable} unreadable")


if __name__ == "__main__":
    main(*sys.argv[1:3])
