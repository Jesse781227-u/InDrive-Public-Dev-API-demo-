import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''    def delivery_quote(self):
        body = {
            "product_id": self.delivery_product_id,
            "pickup": {"latitude": 52.52, "longitude": 13.405},
            "dropoff": {"latitude": 52.51, "longitude": 13.39},
            "package": {
                "description": "Sample envelope",
                "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                "weight_grams": 300,
            },
        }'''
new = '''    def delivery_quote(self, stops=None):
        body = {
            "product_id": self.delivery_product_id,
            "stops": stops
            if stops is not None
            else [
                {"latitude": 52.52, "longitude": 13.405, "address": "Sample warehouse"},
                {"latitude": 52.51, "longitude": 13.39, "address": "Sample shop"},
            ],
            "package": {
                "description": "Sample envelope",
                "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                "weight_grams": 300,
            },
        }'''
if old in t:
    t = t.replace(old, new)
    print("patched delivery_quote")
else:
    import re
    m = re.search(r"    def delivery_quote\(self\):.*?(?=\n    def )", t, re.S)
    print("PATTERN:", (m.group(0)[:700] if m else "not found"))
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
