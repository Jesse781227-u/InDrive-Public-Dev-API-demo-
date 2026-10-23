import io, re
p = r"C:\Users\HP\Desktop\Bolt\README.md"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
# Repair the mangled em dash.
t = t.replace("simulated \ufffd?", "simulated —")
t = re.sub(r"simulated \u2014\?", "simulated \u2014", t)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
bad = [(i+1, l) for i, l in enumerate(t.splitlines()) if "\ufffd" in l]
print("remaining replacement chars:", bad[:5])
