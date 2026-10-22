import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_integrations.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

block = '''

class DeliveryNegotiationTests(WebhookTestsBase):
    """A delivery negotiates its price the way a ride does."""

    def setUp(self):
        self.app = self.build_app()
        self.app.config["SIMULATION_DISPATCH_DELAY_SECONDS"] = 0
        self.app.config["SIMULATION_OFFER_WINDOW_SECONDS"] = 0
        self.app.config["SIMULATION_PROGRESS_DELAY_SECONDS"] = 0
        self.delivery_product_id = "prd_delivery_integration"
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            session.add(
                Product(
                    public_id=self.delivery_product_id,
                    environment="test",
                    service_type="delivery",
                    display_name="Parcel",
                    currency="EUR",
                    timezone_name="Europe/Berlin",
                    capabilities={
                        "package_constraints": {
                            "length": 800,
                            "width": 600,
                            "height": 500,
                            "weight_grams": 20000,
                        },
                        "fare_table": {
                            "recommended_minor": 600,
                            "source": "test_fixture",
                            "version": "2026-10-01",
                        },
                        "booking_policy": {"quote_ttl_seconds": 300},
                    },
                )
            )
        for scope in ("delivery_quotes:write", "deliveries:read", "deliveries:write"):
            with Session(engine) as session, session.begin():
                session.add(
                    ApplicationScope(
                        application_id=self.application_id,
                        environment="test",
                        scope=scope,
                    )
                )
                credential_id = session.scalar(
                    select(ApiCredential.id).where(
                        ApiCredential.public_id == self.credential_public_id
                    )
                )
                session.add(
                    CredentialScope(
                        credential_id=credential_id,
                        application_id=self.application_id,
                        environment="test",
                        scope=scope,
                    )
                )

    def _quote(self, stops=None):
        return self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "product_id": self.delivery_product_id,
                "stops": stops
                or [
                    {"latitude": 52.52, "longitude": 13.405, "address": "Warehouse"},
                    {"latitude": 52.51, "longitude": 13.39, "address": "Shop"},
                ],
                "package": {
                    "description": "Envelope",
                    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                    "weight_grams": 300,
                },
            },
            headers=self.headers(key="quote"),
        )

    def _delivery(self, offered_fare=None):
        quote = self._quote()
        self.assertEqual(quote.status_code, 201, quote.json)
        body = {
            "idempotency_key": str(uuid.uuid4()),
            "quote_id": quote.json["id"],
            "requester": {"name": "Business"},
            "sender": {"name": "Sender", "phone": "+15550102030"},
            "recipient": {"name": "Recipient", "phone": "+15550102031"},
        }
        if offered_fare is not None:
            body["offered_fare"] = offered_fare
        created = self.client.post(
            "/api/ride-ops/v1/deliveries", json=body, headers=self.headers(key="delivery")
        )
        self.assertEqual(created.status_code, 202, created.json)
        return created.json

    def _step(self):
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            for _ in range(12):
                if not process_one(engine):
                    break

    def test_a_quote_publishes_the_recommended_fare(self):
        quote = self._quote()
        self.assertEqual(quote.status_code, 201, quote.json)
        self.assertEqual(quote.json["fare"]["recommended"], 600)
        self.assertEqual(len(quote.json["stops"]), 2)

    def test_a_courier_may_carry_three_addresses(self):
        quote = self._quote(
            [
                {"latitude": 52.52, "longitude": 13.405},
                {"latitude": 52.51, "longitude": 13.39},
                {"latitude": 52.50, "longitude": 13.38},
            ]
        )
        self.assertEqual(quote.status_code, 201, quote.json)
        self.assertEqual(len(quote.json["stops"]), 3)

    def test_a_fourth_address_is_refused(self):
        quote = self._quote(
            [
                {"latitude": 52.52, "longitude": 13.405},
                {"latitude": 52.51, "longitude": 13.39},
                {"latitude": 52.50, "longitude": 13.38},
                {"latitude": 52.49, "longitude": 13.37},
            ]
        )
        self.assertEqual(quote.status_code, 422)
        self.assertEqual(quote.json["meta"]["reason"], "too_many_stops")

    def test_an_offer_below_the_recommended_fare_is_refused(self):
        created = self.client.post(
            "/api/ride-ops/v1/deliveries",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "quote_id": self._quote().json["id"],
                "requester": {"name": "Business"},
                "sender": {"name": "Sender", "phone": "+15550102030"},
                "recipient": {"name": "Recipient", "phone": "+15550102031"},
                "offered_fare": 100,
            },
            headers=self.headers(key="low"),
        )
        self.assertEqual(created.status_code, 422)
        self.assertEqual(created.json["meta"]["reason"], "offered_fare_below_recommended")

    def test_the_couriers_respond_and_the_sender_chooses_one(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "COUNTERED")
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            ).all()
            self.assertGreaterEqual(len(offers), 1)
            chosen = min(offers, key=lambda offer: offer.offered_fare_minor)
            chosen_id = chosen.public_id
            chosen_fare = chosen.offered_fare_minor

        accepted = self.client.patch(
            f"/api/ride-ops/v1/deliveries/{delivery['id']}",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "accepted_offer_id": chosen_id,
            },
            headers=self.headers(key="accept"),
        )
        self.assertEqual(accepted.status_code, 200, accepted.json)
        self.assertEqual(accepted.json["status"], "COURIER_ASSIGNED")
        self.assertEqual(accepted.json["fare"]["agreed"], chosen_fare)

    def test_the_price_cannot_change_once_a_courier_is_chosen(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            offer = session.scalar(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            )
            offer_id = offer.public_id
        self.client.patch(
            f"/api/ride-ops/v1/deliveries/{delivery['id']}",
            json={"idempotency_key": str(uuid.uuid4()), "accepted_offer_id": offer_id},
            headers=self.headers(key="accept"),
        )
        response = self.client.patch(
            f"/api/ride-ops/v1/deliveries/{delivery['id']}",
            json={"idempotency_key": str(uuid.uuid4()), "offered_fare": 999},
            headers=self.headers(key="reoffer"),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["meta"]["reason"], "delivery_offer_not_changeable")

    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "DELIVERED")
            self.assertIsNotNone(row.terminal_at)
            self.assertEqual(row.agreed_fare_minor, row.offered_fare_minor)

    def test_the_delivery_says_it_is_simulated(self):
        delivery = self._delivery()
        self._step()
        response = self.client.get(
            f"/api/ride-ops/v1/deliveries/{delivery['id']}",
            headers=self.headers(key="read"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["dispatch"]["simulated"])
        self.assertEqual(response.json["dispatch"]["mode"], "simulated")
'''
marker = '\nif __name__ == "__main__":'
assert marker in t
t = t.replace(marker, block + marker)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
