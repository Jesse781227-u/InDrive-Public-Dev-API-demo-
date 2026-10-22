import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\static\console.js"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

screen = '''
  // ------------------------------------------------------------ deliveries

  var DELIVERY_BUCKETS = {
    awaiting: ["REQUESTED", "SEARCHING", "OFFERED", "COUNTERED"],
    active: [
      "COURIER_ASSIGNED",
      "COURIER_ARRIVING_PICKUP",
      "COURIER_ARRIVED_PICKUP",
      "AWAITING_SENDER_HANDOFF",
      "PARCEL_PICKED_UP",
      "IN_TRANSIT",
      "COURIER_ARRIVED_DROPOFF",
      "AWAITING_RECIPIENT"
    ],
    done: ["DELIVERED", "CANCELLED", "NO_COURIERS_AVAILABLE", "DELIVERY_FAILED", "FAILED"]
  };

  function deliveryBucket(status) {
    if (DELIVERY_BUCKETS.awaiting.indexOf(status) !== -1) return "awaiting";
    if (DELIVERY_BUCKETS.active.indexOf(status) !== -1) return "active";
    return "done";
  }

  function renderDeliveries() {
    setTitle("Deliveries");
    markNav("deliveries");
    clear(view);
    view.appendChild(el("div", { class: "skeleton", style: "height: 160px" }));
    api("GET", "/deliveries?limit=100").then(function (payload) {
      var deliveries = (payload && payload.deliveries) || [];
      clear(view);
      view.appendChild(deliveriesView(deliveries));
    }).catch(function (error) {
      clear(view);
      view.appendChild(notice(error.message, "error"));
    });
  }

  function deliveriesView(deliveries) {
    var groups = [
      { key: "awaiting", label: "Awaiting a courier", items: deliveries.filter(function (d) { return deliveryBucket(d.status) === "awaiting"; }) },
      { key: "active", label: "On the way", items: deliveries.filter(function (d) { return deliveryBucket(d.status) === "active"; }) },
      { key: "done", label: "Completed", items: deliveries.filter(function (d) { return deliveryBucket(d.status) === "done"; }) }
    ];

    var tiles = el("div", { class: "grid grid--cards" }, [
      tile("Awaiting a courier", groups[0].items.length, "The price is on the table."),
      tile("On the way", groups[1].items.length, "A courier is carrying it."),
      tile("Completed", groups[2].items.length, "Delivered, cancelled, or lapsed.")
    ]);

    var sections = groups.map(function (group) {
      if (!group.items.length) return null;
      return el("section", { class: "stack stack--tight" }, [
        el("h3", { class: "eyebrow", text: group.label + " · " + group.items.length }),
        el("div", { class: "grid grid--cards" }, group.items.map(deliveryCard))
      ]);
    }).filter(Boolean);

    var body = [tiles];
    if (!sections.length) {
      body.push(
        el("div", { class: "card" }, [
          el("div", { class: "empty" }, [
            el("p", { class: "empty__title", text: "No deliveries yet" }),
            el("p", { text: "Quote a parcel movement and the simulation will find couriers." })
          ])
        ])
      );
    }
    sections.forEach(function (section) { body.push(section); });
    return el("div", { class: "stack" }, body);
  }

  function deliveryCard(delivery) {
    var fare = delivery.fare || {};
    var agreed = fare.agreed !== null && fare.agreed !== undefined ? fare.agreed : fare.offered;
    var stops = (delivery.stops || []).length;
    return el("a", { class: "ride-card", href: "#/deliveries/" + delivery.id }, [
      el("div", { class: "row" }, [
        statusChip(delivery.status),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: stops + (stops === 1 ? " address" : " addresses") }),
        el("span", { class: "ride-card__fare" }, [
          document.createTextNode(money(agreed, fare.currency)),
          el("br"),
          el("small", { text: fare.agreed ? "agreed" : "offered" })
        ])
      ]),
      el("div", { class: "ride-card__title", text: (delivery.sender && delivery.sender.name) || delivery.id }),
      el("div", { class: "ride-card__meta" }, [
        el("span", { text: stops + (stops === 1 ? " address" : " addresses") + " · " + ((delivery.package && delivery.package.description) || "parcel") }),
        el("span", { class: "faint", text: "Created " + when(delivery.created_at) })
      ])
    ]);
  }

  function renderDeliveryDetail(deliveryId) {
    setTitle("Delivery");
    markNav("deliveries");
    clear(view);
    view.appendChild(el("div", { class: "skeleton", style: "height: 240px" }));
    Promise.all([
      api("GET", "/deliveries/" + encodeURIComponent(deliveryId)),
      api("GET", "/deliveries/" + encodeURIComponent(deliveryId) + "/offers").catch(function () { return { offers: [] }; })
    ])
      .then(function (results) {
        var delivery = results[0];
        var offers = results[1].offers || [];
        clear(view);
        view.appendChild(deliveryDetail(delivery, offers));
        announce("Delivery " + delivery.status.toLowerCase().replace(/_/g, " ") + ", " + offers.length + " courier responses.");
      })
      .catch(function (error) {
        clear(view);
        view.appendChild(notice(error.message, "error"));
      });
  }

  function deliveryDetail(delivery, offers) {
    var fare = delivery.fare || {};
    var dispatch = delivery.dispatch || {};
    var stops = delivery.stops || [];

    var head = el("div", { class: "row row--between" }, [
      el("div", { class: "stack stack--tight" }, [
        el("div", { class: "row" }, [
          statusChip(delivery.status),
          el("span", { class: "chip chip--simulated", text: "simulated dispatch" }),
          el("span", { class: "mono faint", text: delivery.id })
        ]),
        el("h2", { class: "display", style: "font-size: var(--text-xl);", text: (delivery.sender && delivery.sender.name) || "Delivery" })
      ]),
      el("a", { class: "btn btn--ghost btn--sm", href: "#/deliveries", text: "All deliveries" })
    ]);

    var offersCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [
        el("h3", { class: "eyebrow", text: "Courier responses" }),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: offers.length + " received" })
      ]),
      el("div", { class: "card__body stack" }, offers.length
        ? el("div", { class: "stack stack--tight" }, offers.map(function (offer) { return courierRow(delivery, offer, fare); }))
        : [notice("No courier has responded yet. The simulation puts the price on the table; responses appear here.")])
    ]);

    var fareCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Fare" })]),
      el("div", { class: "card__body stack" }, [
        el("div", { class: "grid grid--cards" }, [
          fareStat("Recommended", fare.recommended, fare.currency),
          fareStat("Offered", fare.offered, fare.currency),
          fareStat("Agreed", fare.agreed, fare.currency)
        ]),
        el("p", { class: "field__hint", text: "The price cannot change once a courier is chosen." })
      ])
    ]);

    var tripCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Parcel" })]),
      el("div", { class: "card__body" }, [
        el("dl", { class: "pairs" }, [
          el("dt", { text: "Sender" }), el("dd", { text: (delivery.sender && delivery.sender.name) || "—" }),
          el("dt", { text: "Recipient" }), el("dd", { text: (delivery.recipient && delivery.recipient.name) || "—" }),
          el("dt", { text: "Addresses" }), el("dd", { text: stops.length + (stops.length === 1 ? " address" : " addresses") }),
          el("dt", { text: "Parcel" }), el("dd", { text: (delivery.package && delivery.package.description) || "—" }),
          el("dt", { text: "Dispatch" }), el("dd", { text: (dispatch.mode || "simulated") + " · " + (dispatch.state || "pending") })
        ])
      ])
    ]);

    var addressesCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Route" })]),
      el("div", { class: "card__body stack stack--tight" }, stops.map(function (stop, index) {
        return el("div", { class: "row" }, [
          el("span", { class: "chip", text: String(index + 1) }),
          el("span", { text: stop.address || (Number(stop.latitude).toFixed(4) + ", " + Number(stop.longitude).toFixed(4)) })
        ]);
      }))
    ]);

    return el("div", { class: "stack" }, [
      head,
      el("div", { class: "grid grid--split" }, [
        el("div", { class: "stack" }, [offersCard]),
        el("div", { class: "stack" }, [fareCard, tripCard, addressesCard])
      ])
    ]);
  }

  function courierRow(delivery, offer, fare) {
    var delta = (offer.offered_fare || 0) - (fare.offered || 0);
    var deltaClass = delta > 0 ? "offer__delta--up" : delta < 0 ? "offer__delta--down" : "offer__delta--same";
    var deltaText = delta > 0 ? "+" + money(delta, offer.currency) : delta < 0 ? money(delta, offer.currency) : "accepts your price";
    var vehicle = (offer.vehicle && (offer.vehicle.description || offer.vehicle.vehicle_class)) || "vehicle not stated";
    var accept = el("button", { class: "btn btn--sm", type: "button", text: "Accept" });
    accept.addEventListener("click", function () {
      accept.disabled = true;
      api("PATCH", "/deliveries/" + encodeURIComponent(delivery.id), {
        idempotency_key: uuid(),
        accepted_offer_id: offer.id
      })
        .then(function () { route(); })
        .catch(function (error) {
          accept.disabled = false;
          window.alert(error.message);
        });
    });
    if (offer.status !== "pending") {
      accept.disabled = true;
      accept.text = offer.status === "accepted" ? "Accepted" : offer.status;
    }
    return el("div", { class: "offer" + (offer.status === "accepted" ? " offer--accepted" : offer.status !== "pending" ? " offer--declined" : "") }, [
      el("div", { class: "offer__driver" }, [
        el("span", { class: "offer__avatar", text: (offer.courier_label || "?").slice(0, 1) }),
        el("div", {}, [
          el("div", { class: "offer__name", text: offer.courier_label || "Courier" }),
          el("div", { class: "offer__detail", text: vehicle + " · ★ " + (offer.courier_rating || "—") + (offer.arrival_estimate_seconds ? " · " + Math.round(offer.arrival_estimate_seconds / 60) + " min away" : "") })
        ])
      ]),
      el("div", { class: "offer__fare" }, [
        el("div", { class: "offer__amount", text: money(offer.offered_fare, offer.currency) }),
        el("div", { class: "offer__delta " + deltaClass, text: deltaText })
      ]),
      accept
    ]);
  }

'''
marker = "  // --------------------------------------------------------------- routing"
assert marker in t
t = t.replace(marker, screen + marker, 1)

old = '''    if (parts[0] === "rides" && parts[1] === "new") renderNewRide();
    else if (parts[0] === "rides" && parts[1]) renderRideDetail(parts[1]);
    else if (parts[0] === "simulation") renderSimulation();
    else renderDashboard();'''
new = '''    if (parts[0] === "rides" && parts[1] === "new") renderNewRide();
    else if (parts[0] === "rides" && parts[1]) renderRideDetail(parts[1]);
    else if (parts[0] === "deliveries" && parts[1]) renderDeliveryDetail(parts[1]);
    else if (parts[0] === "deliveries") renderDeliveries();
    else if (parts[0] === "simulation") renderSimulation();
    else renderDashboard();'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
