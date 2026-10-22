import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\db.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    pickup_note: Mapped[str | None] = mapped_column(Text)
    dropoff_note: Mapped[str | None] = mapped_column(Text)
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)'''
new = '''    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    stops: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    pickup_note: Mapped[str | None] = mapped_column(Text)
    dropoff_note: Mapped[str | None] = mapped_column(Text)
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)

p2 = r"C:\Users\HP\Desktop\Bolt\migrations\versions\f7c2e4a8b1d5_make_the_delivery_surface_real.py"
with io.open(p2, encoding="utf-8") as f:
    t2 = f.read()
old2 = '''    op.add_column("deliveries", sa.Column("stops", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))'''
new2 = '''    op.add_column("deliveries", sa.Column("stops", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column("delivery_quotes", sa.Column("stops", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))'''
assert old2 in t2
t2 = t2.replace(old2, new2)
t2 = t2.replace('''    op.drop_column("deliveries", "stops")''', '''    op.drop_column("deliveries", "stops")
    op.drop_column("delivery_quotes", "stops")''')
with io.open(p2, "w", encoding="utf-8", newline="") as f:
    f.write(t2)
print("ok")
