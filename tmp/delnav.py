import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\static\console.html"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''        <a class="nav__link" href="#/simulation" data-nav="simulation">'''
new = '''        <a class="nav__link" href="#/deliveries" data-nav="deliveries">
          <svg class="nav__icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
            <path d="M2.5 6.5h9v8h-9v-8Z"/><path d="M11.5 9h3.2l2.8 2.8v2.7h-6"/><circle cx="6" cy="15.5" r="1.6"/><circle cx="14" cy="15.5" r="1.6"/>
          </svg>
          Deliveries
        </a>
        <a class="nav__link" href="#/simulation" data-nav="simulation">'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
