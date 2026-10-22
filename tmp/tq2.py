import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''    def delivery_quote(self):
        return self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "product_id": self.delivery_product_id,
                "pickup": {"latitude": 52.52, "longitude": 13.405},
                "dropoff": {"latitude": 52.51, "longitude": 13.39},
                "package": {
                    "description": "Synthetic envelope",
                    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                    "weight_grams": 300,
                    "category": "documents",
                },
            },
            headers=self.headers(key=f"delivery-quote-{secrets.token_hex(4)}"),
        )'''
new = '''    def delivery_quote(self, stops=None):
        return self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "product_id": self.delivery_product_id,
                "stops": stops
                if stops is not None
                else [
                    {"latitude": 52.52, "longitude": 13.405, "address": "Sample warehouse"},
                    {"latitude": 52.51, "longitude": 13.39, "address": "Sample shop"},
                ],
                "package": {
                    "description": "Synthetic envelope",
                    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                    "weight_grams": 300,
                    "category": "documents",
                },
            },
            headers=self.headers(key=f"delivery-quote-{secrets.token_hex(4)}"),
        )'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
