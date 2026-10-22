import io
for name in ("console.js", "console.css", "console.html", "reference.js", "reference.html"):
    p = r"C:\Users\HP\Desktop\Bolt\src\rideops\static" + "\\" + name
    try:
        with io.open(p, encoding="utf-8") as f:
            t = f.read()
    except OSError:
        continue
    bad = []
    for i, line in enumerate(t.splitlines(), 1):
        if "\ufffd" in line:
            bad.append((i, line.strip()[:120]))
    print(name, "->", len(bad), "lines with a replacement character")
    for b in bad[:12]:
        print("   ", b[0], b[1])
