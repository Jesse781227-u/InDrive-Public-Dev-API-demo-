import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_integrations.py"
with io.open(p, encoding="utf-8", newline="") as f:
    t = f.read()

helper = '''    def _accept_cheapest(self, delivery):
        """The sender accepts the cheapest courier's response."""
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            ).all()
            chosen = min(offers, key=lambda offer: offer.offered_fare_minor)
            chosen_id = chosen.public_id
        response = self.client.patch(
            f"/api/ride-ops/v1/deliveries/{delivery['id']}",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "accepted_offer_id": chosen_id,
            },
            headers=self.headers(key="accept"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

'''
marker = "    def test_a_quote_publishes_the_recommended_fare(self):"
assert marker in t
t = t.replace(marker, helper + marker, 1)

old = '''    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step(12)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "DELIVERED")
            self.assertIsNotNone(row.terminal_at)
            self.assertEqual(row.agreed_fare_minor, row.offered_fare_minor)'''
new = '''    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step()
        self._accept_cheapest(delivery)
        self._step(12)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "DELIVERED")
            self.assertIsNotNone(row.terminal_at)
            self.assertIsNotNone(row.agreed_fare_minor)'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
