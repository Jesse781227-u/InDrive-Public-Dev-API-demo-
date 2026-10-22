import io
p = r"C:\Users\HP\Desktop\Bolt\tmp\dbgdel.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace('"METRICS_TOKEN": "t"})', '"METRICS_TOKEN": "t", "SIMULATION_DISPATCH_DELAY_SECONDS": 0, "SIMULATION_OFFER_WINDOW_SECONDS": 3600, "SIMULATION_PROGRESS_DELAY_SECONDS": 0})')
t = t.replace('''with app.app_context():
    for i in range(3):''', '''with app.app_context():
    for i in range(4):''')
with io.open(p, "w", encoding="utf-8") as f:
    f.write(t)
