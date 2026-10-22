import io, re
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\db.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
start = t.index("class SyntheticCourier(Base):")
end = t.index("class DeliveryCourierAssignment(Base):")
removed = t[start:end]
t = t[:start] + t[end:]
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("removed", len(removed), "chars")
