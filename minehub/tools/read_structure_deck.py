"""Pull every text box out of the deck with its position, so the layout
itself can tell us the hierarchy. A .pptx is a zip of XML."""
import zipfile, re, json
from xml.etree import ElementTree as ET

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
EMU = 914400

z = zipfile.ZipFile("deck/Organisation Structure-Mines dtd 08.12.2026.pptx")
slides = sorted((n for n in z.namelist()
                 if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda n: int(re.search(r"\d+", n.split("/")[-1]).group()))

def num(el, key):
    if el is None: return None
    v = el.get(key)
    return int(v) / EMU if v is not None else None

out = []
for i, name in enumerate(slides, 1):
    root = ET.fromstring(z.read(name))
    boxes = []
    for sp in root.iter(f"{P}sp"):
        txt = " ".join(t.text or "" for t in sp.iter(f"{A}t")).strip()
        txt = re.sub(r"\s+", " ", txt)
        if not txt: continue
        xfrm = sp.find(f".//{A}xfrm")
        off = xfrm.find(f"{A}off") if xfrm is not None else None
        ext = xfrm.find(f"{A}ext") if xfrm is not None else None
        boxes.append({"t": txt,
                      "x": num(off, "x"), "y": num(off, "y"),
                      "w": num(ext, "cx"), "h": num(ext, "cy")})
    boxes.sort(key=lambda b: (b["y"] is None, b["y"] or 0, b["x"] or 0))
    out.append({"slide": i, "boxes": boxes})

json.dump(out, open("deck.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
print(f"{len(out)} slides, {sum(len(s['boxes']) for s in out)} text boxes\n")
for s in out[:3]:
    print(f"--- slide {s['slide']} ---")
    for b in s["boxes"][:14]:
        y = f"{b['y']:.2f}" if b["y"] is not None else "  -  "
        x = f"{b['x']:.2f}" if b["x"] is not None else "  -  "
        print(f"   y={y} x={x}  {b['t'][:72]}")
    print()
