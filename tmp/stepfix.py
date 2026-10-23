import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_integrations.py"
with io.open(p, encoding="utf-8", newline="") as f:
    t = f.read()

# A precise stepper, and a window long enough to observe the negotiation.
t = t.replace('''        self.app.config["SIMULATION_OFFER_WINDOW_SECONDS"] = 0
        self.app.config["SIMULATION_PROGRESS_DELAY_SECONDS"] = 0
        self.delivery_product_id = "prd_delivery_integration"''',
'''        # Long enough that the offer window does not close under the test, so
        # the negotiation can be observed before anyone is chosen.
        self.app.config["SIMULATION_OFFER_WINDOW_SECONDS"] = 3600
        self.app.config["SIMULATION_PROGRESS_DELAY_SECONDS"] = 0
        self.delivery_product_id = "prd_delivery_integration"''')

t = t.replace('''    def _step(self):
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            for _ in range(12):
                if not process_one(engine):
                    break''',
'''    def _step(self, count=1):
        """Run exactly ``count`` units of work, so a step can be observed."""
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            for _ in range(count):
                if not process_one(engine):
                    break''')

# The journey to the recipient needs every progress step.
t = t.replace('''    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]''',
'''    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step(12)
        engine = self.app.extensions["database_engine"]''')
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
