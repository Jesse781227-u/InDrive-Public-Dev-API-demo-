import io
p = r"C:\Users\HP\Desktop\Bolt\tmp\seedconsole.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace('"console-secret-value"', '"console-secret-value-that-is-long-enough-123456"')
t = t.replace('''    else:
        s.add(ApplicationEnvironment''', '''    else:
        s.add(ApplicationEnvironment''')
# Always re-point the credential at the known secret.
t = t.replace('''    engine = app.extensions["database_engine"]''', '''    engine = app.extensions["database_engine"]''')
t += '''
# Make sure the console credential has the secret the demo script uses.
with Session(engine) as s, s.begin():
    cred = s.scalar(select(ApiCredential).where(ApiCredential.public_id == "consolekey1"))
    if cred is not None:
        cred.secret_hash = credential_digest(
            "console-secret-value-that-is-long-enough-123456",
            "console-demo-pepper-value-000000",
        )
        print("credential refreshed")
'''
with io.open(p, "w", encoding="utf-8") as f:
    f.write(t)

p2 = r"C:\Users\HP\Desktop\Bolt\tmp\mkdelivery.py"
with io.open(p2, encoding="utf-8") as f:
    t2 = f.read()
t2 = t2.replace("sk_test_consolekey1.console-secret-value", "sk_test_consolekey1.console-secret-value-that-is-long-enough-123456")
with io.open(p2, "w", encoding="utf-8") as f:
    f.write(t2)
print("ok")
