# Brings a newer suite's settings into files people may have changed since, as a three way merge against the copy
# the suite placed last: a setting only changes where the file still holds what the suite gave it
import xml.etree.ElementTree as ET


def _ini_entries(text):
    entries, section = {}, None
    for line in text.splitlines():
        s = line.strip()
        if _header(s):
            section = s
        elif "=" in s and not s.startswith(("#", ";")):
            key, value = s.split("=", 1)
            entries[(section, key.strip())] = (value.strip(), line)
    return entries


def _value(entries, k):
    return entries[k][0] if k in entries else None


def _header(s):
    return s.startswith("[") and s.endswith("]")


# Finds the key's line as (index, True), or where a new key of that section goes as (index, False)
def _ini_place(lines, section, key):
    current, start, end = None, 0 if section is None else None, None
    for i, line in enumerate(lines):
        s = line.strip()
        if _header(s):
            if current == section and start is not None and end is None:
                end = i
            current = s
            if s == section and start is None:
                start = i + 1
        elif current == section and "=" in s and not s.startswith(("#", ";")) and s.split("=", 1)[0].strip() == key:
            return i, True
    if start is None:
        return None, False
    end = len(lines) if end is None else end
    # after the section's last setting rather than among the blank lines before the next section
    while end > start and not lines[end - 1].strip():
        end -= 1
    return end, False


def merge_ini(base, new, live):
    b, n, l = _ini_entries(base), _ini_entries(new), _ini_entries(live)
    lines = live.splitlines()
    for k in sorted(set(b) | set(n), key=lambda k: (k[0] or "", k[1])):
        if _value(b, k) == _value(n, k) or _value(l, k) != _value(b, k):
            continue
        section, key = k
        i, found = _ini_place(lines, section, key)
        if k not in n:
            if found:
                del lines[i]
        elif found:
            lines[i] = n[k][1]
        elif i is not None:
            lines.insert(i, n[k][1])
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines += [section, n[k][1]]
    return "\n".join(lines) + "\n"


# Every leaf as a path of tags, where a repeated tag counts its place among same named siblings
def _leaves(node, path=()):
    seen = {}
    children = list(node)
    if not children:
        yield path, node
    for child in children:
        i = seen[child.tag] = seen.get(child.tag, -1) + 1
        yield from _leaves(child, path + ((child.tag, i),))


def _text(node):
    return (node.text or "").strip() if node is not None else None


def _find(root, path, create=False):
    node = root
    for tag, i in path:
        same = [c for c in node if c.tag == tag]
        if i < len(same):
            node = same[i]
        elif create and i == len(same):
            node = ET.SubElement(node, tag)
        else:
            return None
    return node


def merge_xml(base, new, live):
    b, n = (dict((p, _text(e)) for p, e in _leaves(ET.fromstring(t))) for t in (base, new))
    root = ET.fromstring(live)
    for path in sorted(set(b) | set(n)):
        if b.get(path) == n.get(path) or _text(_find(root, path)) != b.get(path):
            continue
        if path in n:
            node = _find(root, path, create=True)
            if node is not None:
                node.text = n[path]
        else:
            node, parent = _find(root, path), _find(root, path[:-1])
            if node is not None and parent is not None and not list(node):
                parent.remove(node)
    ET.indent(root, space="\t")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def merge(name, base, new, live):
    return (merge_xml if name.endswith(".xml") else merge_ini)(base, new, live)
