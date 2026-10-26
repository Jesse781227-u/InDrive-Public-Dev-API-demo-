/* inDrive Open API Nigeria console.
 *
 * A small hash-routed client over the ride operations API. It talks to the
 * same public API a third party would, with a short-lived console
 * credential, and it labels every simulated thing as simulated.
 */
(function () {
  "use strict";

  var config = window.RIDEOPS || {};
  var API = config.apiBase || "/api/ride-ops/v1";
  var SESSION_URL = config.sessionUrl || "/console/session";
  var TOKEN = "";
  var ACCESS_TOKEN = "";

  /* The console opens a short-lived session. The page itself carries no
   * credential; the session endpoint mints one for the browser to use. */
  function openSession() {
    var stored = null;
    try {
      stored = sessionStorage.getItem("rideops.console.token");
    } catch (error) {
      stored = null;
    }
    if (stored) ACCESS_TOKEN = stored;
    return fetch(SESSION_URL, {
      headers: ACCESS_TOKEN ? { "X-Console-Token": ACCESS_TOKEN } : {}
    }).then(function (response) {
      if (response.status === 401) {
        return { locked: true };
      }
      if (!response.ok) {
        throw new Error("The console could not open a session.");
      }
      return response.json().then(function (payload) {
        TOKEN = payload.data.token;
        return { locked: false };
      });
    });
  }

  function unlockForm(onUnlocked) {
    var input = document.createElement("input");
    input.className = "input";
    input.type = "password";
    input.placeholder = "Console access token";
    input.setAttribute("aria-label", "Console access token");
    var button = document.createElement("button");
    button.className = "btn";
    button.type = "submit";
    button.textContent = "Unlock";
    var form = document.createElement("form");
    form.className = "card";
    form.innerHTML =
      '<div class="card__body stack stack--tight">' +
      '<p class="eyebrow">Console locked</p>' +
      '<p class="muted">This deployment requires a console access token.</p>' +
      "</div>";
    var body = form.querySelector(".card__body");
    body.appendChild(input);
    body.appendChild(button);
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      ACCESS_TOKEN = input.value.trim();
      sessionStorage.setItem("rideops.console.token", ACCESS_TOKEN);
      openSession().then(function (result) {
        if (result.locked) {
          body.appendChild(notice("That token was not accepted.", "error"));
          return;
        }
        onUnlocked();
      }).catch(function (error) {
        body.appendChild(notice(error.message, "error"));
      });
    });
    return form;
  }

  var view = document.getElementById("view");
  var title = document.getElementById("view-title");
  var nav = document.querySelectorAll("[data-nav]");

  // ---------------------------------------------------------------- helpers

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (key === "class") node.className = attrs[key];
        else if (key === "text") node.textContent = attrs[key];
        else if (key === "html") node.innerHTML = attrs[key];
        else if (key.slice(0, 2) === "on") node.addEventListener(key.slice(2), attrs[key]);
        else if (attrs[key] !== null && attrs[key] !== undefined) node.setAttribute(key, attrs[key]);
      });
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    });
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  // Sample routes in the cities inDrive serves in Nigeria: [lat, lng, address].
  var ROUTES = [
    { label: "Lagos - Ikeja to Victoria Island",
      pickup: [6.6142, 3.3581, "Ikeja City Mall, Obafemi Awolowo Way, Ikeja"],
      dropoff: [6.4253, 3.4268, "Eko Hotel, Adetokunbo Ademola Street, Victoria Island"] },
    { label: "Lagos - Lekki Phase 1 to Yaba",
      pickup: [6.4474, 3.4723, "Admiralty Way, Lekki Phase 1"],
      dropoff: [6.5158, 3.3896, "University of Lagos, Akoka, Yaba"] },
    { label: "Abuja - Wuse 2 to the airport",
      pickup: [9.0765, 7.4795, "Aminu Kano Crescent, Wuse 2"],
      dropoff: [9.0068, 7.2632, "Nnamdi Azikiwe International Airport"] },
    { label: "Port Harcourt - GRA to Trans Amadi",
      pickup: [4.8156, 7.0087, "Tombia Street, GRA Phase 2"],
      dropoff: [4.8125, 7.0450, "Trans Amadi Industrial Layout"] }
  ];

  function money(minor, currency) {
    if (minor === null || minor === undefined) return "—";
    // Prices are in minor units: kobo for the naira. Whole-naira prices are
    // shown without the kobo, the way a Nigerian rider reads a fare.
    var major = minor / 100;
    var digits = minor % 100 === 0 ? 0 : 2;
    var value = Math.abs(major).toLocaleString("en-NG", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    var sign = major < 0 ? "-" : "";
    return currency === "NGN" ? sign + "₦" + value : sign + value + " " + (currency || "");
  }

  function when(value) {
    if (!value) return "—";
    var date = new Date(value);
    if (isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit"
    });
  }

  function api(method, path, body) {
    var headers = {
      Authorization: "Bearer " + TOKEN,
      "Content-Type": "application/json",
      "X-Request-Id": "console-" + Math.random().toString(36).slice(2, 10)
    };
    if (method !== "GET" && method !== "HEAD") {
      headers["Idempotency-Key"] = uuid();
    }
    var options = { method: method, headers: headers };
    if (body !== undefined) options.body = JSON.stringify(body);
    return fetch(API + path, options).then(function (response) {
      return response.text().then(function (text) {
        var payload = null;
        try {
          payload = text ? JSON.parse(text) : null;
        } catch (error) {
          payload = null;
        }
        if (!response.ok) {
          var reason = payload && payload.meta ? payload.meta.reason : "request_failed";
          var message = payload && payload.meta ? payload.meta.message : response.statusText;
          var failure = new Error(message || reason);
          failure.reason = reason;
          failure.meta = payload && payload.meta;
          throw failure;
        }
        return payload;
      });
    });
  }

  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
  }

  // Ride states, grouped the way an operator thinks about them.
  var AWAITING = [
    "REQUESTED",
    "SEARCHING",
    "OFFERED",
    "COUNTERED",
    "SCHEDULED",
    "FLEXIBLE_BOOKING_OPEN",
    "FLEXIBLE_TIME_SELECTED"
  ];
  var ACTIVE = [
    "DRIVER_ASSIGNED",
    "DRIVER_ARRIVING",
    "DRIVER_ARRIVED",
    "TRIP_STARTED"
  ];
  var DONE = ["COMPLETED", "CANCELLED", "EXPIRED", "NO_DRIVERS_AVAILABLE", "FAILED"];

  function bucket(status) {
    if (AWAITING.indexOf(status) !== -1) return "awaiting";
    if (ACTIVE.indexOf(status) !== -1) return "active";
    return "done";
  }

  function statusChip(status) {
    var kind =
      status === "OFFERED" || status === "REQUESTED" || status === "SEARCHING"
        ? "offered"
        : status === "COUNTERED"
        ? "countered"
        : ACTIVE.indexOf(status) !== -1
        ? "active"
        : status === "COMPLETED"
        ? ""
        : "danger";
    return el("span", { class: "chip" + (kind ? " chip--" + kind : ""), text: status.replace(/_/g, " ") });
  }

  function notice(text, kind) {
    return el("p", { class: "notice" + (kind ? " notice--" + kind : ""), text: text });
  }

  // ------------------------------------------------------------------ views

  function setTitle(text) {
    title.textContent = text;
    document.title = text + " · inDrive Open API Nigeria";
  }

  /* The console refreshes itself, so a screen reader is told what changed
   * rather than being left to notice it. */
  function announce(message) {
    var region = document.getElementById("announcer");
    if (region) region.textContent = message;
  }

  function markNav(name) {
    Array.prototype.forEach.call(nav, function (link) {
      if (link.getAttribute("data-nav") === name) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  }

  function renderDashboard() {
    setTitle("Rides");
    markNav("rides");
    clear(view);
    view.appendChild(el("div", { class: "skeleton", style: "height: 90px" }));
    view.appendChild(el("div", { class: "skeleton", style: "height: 240px" }));

    api("GET", "/rides?limit=100").then(function (payload) {
      var rides = (payload && payload.rides) || [];
      clear(view);
      view.appendChild(dashboard(rides));
      announce(
        rides.length + " ride" + (rides.length === 1 ? "" : "s") + " loaded."
      );
    }).catch(function (error) {
      clear(view);
      view.appendChild(notice(error.message, "error"));
    });
  }

  var AWAITING_GUEST = ["FLEXIBLE_BOOKING_OPEN"];

  function dashboard(rides) {
    var groups = [
      { key: "guest", label: "Awaiting a guest", items: rides.filter(function (r) { return AWAITING_GUEST.indexOf(r.status) !== -1; }) },
      { key: "awaiting", label: "Awaiting an offer", items: rides.filter(function (r) { return bucket(r.status) === "awaiting" && AWAITING_GUEST.indexOf(r.status) === -1; }) },
      { key: "active", label: "Active", items: rides.filter(function (r) { return bucket(r.status) === "active"; }) },
      { key: "done", label: "Completed", items: rides.filter(function (r) { return bucket(r.status) === "done"; }) }
    ];

    var tiles = el("div", { class: "grid grid--cards" }, [
      tile("Awaiting a guest", groups[0].items.length, "The guest has to pick a time."),
      tile("Awaiting offer", groups[1].items.length, "The fare is on the table."),
      tile("Active", groups[2].items.length, "A driver is on the way."),
      tile("Completed", groups[3].items.length, "Finished, cancelled, or lapsed.")
    ]);

    var sections = groups.map(function (group) {
      if (!group.items.length) return null;
      return el("section", { class: "stack stack--tight" }, [
        el("h3", { class: "eyebrow", text: group.label + " · " + group.items.length }),
        el("div", { class: "grid grid--cards" }, group.items.map(rideCard))
      ]);
    }).filter(Boolean);

    var body = [tiles];
    if (!sections.length) {
      body.push(
        el("div", { class: "card" }, [
          el("div", { class: "empty" }, [
            el("p", { class: "empty__title", text: "No rides yet" }),
            el("p", { text: "Create one and the simulation will put the fare offer on the table." })
          ])
        ])
      );
    }
    sections.forEach(function (section) { body.push(section); });

    return el("div", { class: "stack" }, body);
  }

  function tile(label, count, note) {
    return el("div", { class: "card" }, [
      el("div", { class: "card__body stack stack--tight" }, [
        el("p", { class: "eyebrow", text: label }),
        el("p", { class: "display", style: "font-size: 2rem;", text: String(count) }),
        el("p", { class: "faint", style: "font-size: var(--text-xs);", text: note })
      ])
    ]);
  }

  function rideCard(ride) {
    var fare = ride.fare || {};
    var agreed = fare.agreed !== null && fare.agreed !== undefined ? fare.agreed : fare.offered;
    return el("a", { class: "ride-card", href: "#/rides/" + ride.id }, [
      el("div", { class: "row" }, [
        statusChip(ride.status),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: (ride.booking_mode || "").replace(/_/g, " ") }),
        el("span", { class: "ride-card__fare" }, [
          document.createTextNode(money(agreed, fare.currency)),
          el("br"),
          el("small", { text: fare.agreed ? "agreed" : "offered" })
        ])
      ]),
      el("div", { class: "ride-card__title", text: ride.passenger && ride.passenger.name ? ride.passenger.name : ride.id }),
      el("div", { class: "ride-card__meta" }, [
        el("span", { text: routeLabel(ride) }),
        el("span", { class: "faint", text: "Created " + when(ride.created_at) })
      ])
    ]);
  }

  function routeLabel(ride) {
    var pickup = ride.pickup && (ride.pickup.address || coordinate(ride.pickup));
    var dropoff = ride.dropoff && (ride.dropoff.address || coordinate(ride.dropoff));
    return (pickup || "Pickup") + " → " + (dropoff || "Drop-off");
  }

  function coordinate(point) {
    if (!point) return "";
    return Number(point.latitude).toFixed(4) + ", " + Number(point.longitude).toFixed(4);
  }

  // -------------------------------------------------------------- new ride

  function renderNewRide() {
    setTitle("New ride");
    markNav("new");
    clear(view);

    var form = el("form", { class: "stack", novalidate: true });
    var estimate = null;

    var productSelect = el("select", { class: "select", id: "product" });
    var modeSelect = el("select", { class: "select", id: "mode" });
    [
      { value: "on_demand", label: "Immediate - the rider is riding now" },
      { value: "scheduled", label: "Scheduled - a fixed pickup time" },
      { value: "flexible_date", label: "Flexible - the guest chooses the time" }
    ].forEach(function (option) {
      modeSelect.appendChild(el("option", { value: option.value, text: option.label }));
    });
    var scheduleInput = el("input", { class: "input", type: "datetime-local", id: "pickup-at" });
    var dateInput = el("input", { class: "input", type: "date", id: "booked-date" });
    var zoneInput = el("input", { class: "input", id: "timezone", value: "Africa/Lagos" });
    var scheduleField = el("div", { class: "field" }, [
      el("label", { class: "field__label", for: "pickup-at", text: "Pickup time" }), scheduleInput,
      el("p", { class: "field__hint", text: "The pickup time, in the ride's time zone." })
    ]);
    var dateField = el("div", { class: "field" }, [
      el("label", { class: "field__label", for: "booked-date", text: "Booked date" }), dateInput,
      el("p", { class: "field__hint", text: "The guest picks a time on this date." })
    ]);
    var zoneField = el("div", { class: "field" }, [
      el("label", { class: "field__label", for: "timezone", text: "Time zone" }), zoneInput
    ]);
    scheduleField.style.display = "none";
    dateField.style.display = "none";
    zoneField.style.display = "none";
    modeSelect.addEventListener("change", function () {
      var mode = modeSelect.value;
      scheduleField.style.display = mode === "scheduled" ? "" : "none";
      dateField.style.display = mode === "flexible_date" ? "" : "none";
      zoneField.style.display = mode === "on_demand" ? "none" : "";
    });
    var first = ROUTES[0];
    var routeSelect = el("select", { class: "select", id: "route" });
    ROUTES.forEach(function (route, index) {
      routeSelect.appendChild(el("option", { value: String(index), text: route.label }));
    });
    var pickupLat = input("pickup-lat", "Latitude", "6.6142", String(first.pickup[0]));
    var pickupLng = input("pickup-lng", "Longitude", "3.3581", String(first.pickup[1]));
    var pickupAddress = input("pickup-address", "Pickup address", "Ikeja City Mall, Lagos", first.pickup[2]);
    var dropoffLat = input("dropoff-lat", "Latitude", "6.4253", String(first.dropoff[0]));
    var dropoffLng = input("dropoff-lng", "Longitude", "3.4268", String(first.dropoff[1]));
    var dropoffAddress = input("dropoff-address", "Drop-off address", "Eko Hotel, Victoria Island", first.dropoff[2]);
    routeSelect.addEventListener("change", function () {
      var route = ROUTES[Number(routeSelect.value)];
      pickupLat.value = route.pickup[0]; pickupLng.value = route.pickup[1]; pickupAddress.value = route.pickup[2];
      dropoffLat.value = route.dropoff[0]; dropoffLng.value = route.dropoff[1]; dropoffAddress.value = route.dropoff[2];
    });
    var passengerName = input("passenger-name", "Passenger name", "Adaeze Okafor", "Adaeze Okafor");
    var passengerPhone = input("passenger-phone", "Passenger phone", "0803 123 4567", "+2348031234567");
    var requesterName = input("requester-name", "Requester name", "Business contact", "Front desk");
    var requesterRef = input("requester-ref", "Cost centre or reference", "visit-42", "cost-centre-4711");
    var driverNote = input("driver-note", "Note for the driver", "Meet at the sample entrance", "Meet at the main entrance");
    var expenseNote = input("expense-note", "Expense note", "Client visit", "Client visit - cost centre 4711");
    var offerInput = input("offer", "Your offer", "0");
    var fareBox = el("div", { class: "fare" }, [
      el("div", {}, [
        el("p", { class: "fare__label", text: "Recommended minimum" }),
        el("p", { class: "fare__amount", id: "recommended-amount", text: "—" })
      ]),
      el("p", { class: "field__hint", style: "flex: 1;", text: "Get the recommended fare for this route, then offer the amount you want to pay. Drivers may accept it, counter it, or decline." })
    ]);

    function readPoint(lat, lng, address) {
      return {
        latitude: parseFloat(lat.value),
        longitude: parseFloat(lng.value),
        address: address.value.trim() || null
      };
    }

    function estimateBody() {
      var body = {
        idempotency_key: uuid(),
        product_id: productSelect.value,
        booking_mode: modeSelect.value,
        pickup: readPoint(pickupLat, pickupLng, pickupAddress),
        dropoff: readPoint(dropoffLat, dropoffLng, dropoffAddress),
        stops: []
      };
      if (modeSelect.value === "scheduled") {
        body.timezone = zoneInput.value.trim();
        body.pickup_at = new Date(scheduleInput.value).toISOString();
      } else if (modeSelect.value === "flexible_date") {
        body.timezone = zoneInput.value.trim();
        body.booked_local_date = dateInput.value;
      }
      return body;
    }

    function applyEstimate() {
      return api("POST", "/ride-estimates", estimateBody()).then(function (payload) {
        estimate = payload;
        var fare = payload.fare || {};
        document.getElementById("recommended-amount").textContent = money(fare.recommended, fare.currency);
        offerInput.value = String(fare.recommended);
        offerInput.min = String(fare.recommended);
        return payload;
      });
    }

    var estimateButton = el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Get recommended fare" });
    estimateButton.addEventListener("click", function () {
      estimateButton.disabled = true;
      applyEstimate()
        .catch(function (error) {
          form.appendChild(notice(error.message, "error"));
        })
        .finally(function () {
          estimateButton.disabled = false;
        });
    });

    var submit = el("button", { class: "btn", type: "submit", text: "Create ride" });

    form.appendChild(
      el("div", { class: "card" }, [
        el("div", { class: "card__header" }, [el("h2", { class: "display", style: "font-size: var(--text-md);", text: "Route" })]),
        el("div", { class: "card__body stack" }, [
          el("div", { class: "field" }, [
            el("label", { class: "field__label", for: "product", text: "Ride type" }),
            productSelect,
            el("p", { class: "field__hint", text: "The vehicle classes that would be offered in this city. Simulated locally." })
          ]),
          el("div", { class: "field" }, [
            el("label", { class: "field__label", for: "mode", text: "Booking mode" }),
            modeSelect,
            el("p", { class: "field__hint", text: "Immediate, a fixed time, or a flexible date where the guest chooses." })
          ]),
          scheduleField,
          dateField,
          zoneField,
          el("div", { class: "field" }, [
            el("label", { class: "field__label", for: "route", text: "Sample route" }),
            routeSelect,
            el("p", { class: "field__hint", text: "Fills in a real route in Lagos, Abuja, or Port Harcourt. Edit the points to try your own." })
          ]),
          el("div", { class: "field-grid field-grid--pair" }, [
            el("div", { class: "field" }, [el("span", { class: "field__label", text: "Pickup" }), pickupLat, pickupLng, pickupAddress]),
            el("div", { class: "field" }, [el("span", { class: "field__label", text: "Drop-off" }), dropoffLat, dropoffLng, dropoffAddress])
          ]),
          el("div", { class: "row" }, [estimateButton])
        ])
      ])
    );

    form.appendChild(
      el("div", { class: "card" }, [
        el("div", { class: "card__header" }, [el("h2", { class: "display", style: "font-size: var(--text-md);", text: "Who is riding" })]),
        el("div", { class: "card__body stack" }, [
          el("div", { class: "field-grid field-grid--pair" }, [
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "passenger-name", text: "Passenger name" }), passengerName]),
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "passenger-phone", text: "Passenger phone" }), passengerPhone])
          ]),
          el("div", { class: "field-grid field-grid--pair" }, [
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "requester-name", text: "Requester name" }), requesterName]),
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "requester-ref", text: "Requester reference" }), requesterRef])
          ]),
          el("div", { class: "field-grid field-grid--pair" }, [
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "driver-note", text: "Note for the driver" }), driverNote]),
            el("div", { class: "field" }, [el("label", { class: "field__label", for: "expense-note", text: "Expense note" }), expenseNote])
          ])
        ])
      ])
    );

    form.appendChild(
      el("div", { class: "card" }, [
        el("div", { class: "card__header" }, [el("h2", { class: "display", style: "font-size: var(--text-md);", text: "Your offer" })]),
        el("div", { class: "card__body stack" }, [
          fareBox,
          el("div", { class: "field" }, [
            el("label", { class: "field__label", for: "offer", text: "Offer (minor units)" }),
            offerInput,
            el("p", { class: "field__hint", text: "The recommended amount is pre-filled. Offer it or more; you may not offer less. Drivers can counter." })
          ]),
          el("div", { class: "row" }, [submit])
        ])
      ])
    );

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      submit.disabled = true;
      var body = {
        idempotency_key: uuid(),
        estimate_id: estimate ? estimate.id : null,
        product_id: productSelect.value,
        requester: { name: requesterName.value.trim(), reference: requesterRef.value.trim() || null },
        passenger: { name: passengerName.value.trim(), phone: passengerPhone.value.trim() },
        driver_note: driverNote.value.trim() || null,
        expense_note: expenseNote.value.trim() || null,
        offered_fare: parseInt(offerInput.value, 10)
      };
      var prepare = estimate
        ? Promise.resolve(estimate)
        : applyEstimate().then(function (payload) {
            body.estimate_id = payload.id;
            body.offered_fare = parseInt(offerInput.value, 10);
            return payload;
          });
      prepare
        .then(function () {
          return api("POST", "/rides", body);
        })
        .then(function (created) {
          location.hash = "#/rides/" + created.id;
        })
        .catch(function (error) {
          form.appendChild(notice(error.message, "error"));
        })
        .finally(function () {
          submit.disabled = false;
        });
    });

    view.appendChild(form);

    api("GET", "/products?service_type=ride").then(function (payload) {
      var products = (payload && payload.products) || [];
      products.forEach(function (product) {
        productSelect.appendChild(
          el("option", { value: product.id, text: product.display_name + " (" + product.id + ")" })
        );
      });
      if (!products.length) {
        productSelect.appendChild(el("option", { value: "", text: "No ride types configured" }));
      }
    }).catch(function (error) {
      form.appendChild(notice(error.message, "error"));
    });
  }

  function input(id, label, placeholder, value) {
    var field = el("input", {
      class: "input",
      id: id,
      type: "text",
      placeholder: placeholder,
      value: value === undefined ? "" : value,
      autocomplete: "off"
    });
    field._label = label;
    return field;
  }


  var SETTING_FIELDS = [
    { key: "dispatch_delay_seconds", label: "Dispatch delay", unit: "seconds", hint: "How long before the offer goes live." },
    { key: "offer_window_seconds", label: "Offer window", unit: "seconds", hint: "How long the offer stays open for the drivers' responses." },
    { key: "progress_delay_seconds", label: "Progress step", unit: "seconds", hint: "How long each step of the ride takes once a driver is assigned." },
    { key: "driver_response_count", label: "Driver responses", unit: "drivers", hint: "How many drivers respond to an offer." }
  ];

  function renderSimulation() {
    setTitle("Simulation");
    markNav("simulation");
    clear(view);
    view.appendChild(el("div", { class: "skeleton", style: "height: 200px" }));
    api("GET", "/simulation").then(function (payload) {
      var settings = (payload && payload.simulation) || {};
      clear(view);
      view.appendChild(simulationCard(settings));
    }).catch(function (error) {
      clear(view);
      view.appendChild(notice(error.message, "error"));
    });
  }

  function simulationCard(settings) {
    var inputs = {};
    var body = el("div", { class: "card__body stack" }, [
      notice("The simulation is what puts offers on the table and moves rides along. Changing these settings takes effect on the next step - a ride already in flight keeps the pace it was given.")
    ]);

    var grid = el("div", { class: "field-grid field-grid--pair" });
    SETTING_FIELDS.forEach(function (field) {
      var input = el("input", {
        class: "input",
        type: "number",
        min: field.key === "driver_response_count" ? "1" : "0",
        value: String(settings[field.key] === undefined ? 0 : settings[field.key])
      });
      inputs[field.key] = input;
      grid.appendChild(
        el("div", { class: "field" }, [
          el("span", { class: "field__label", text: field.label + " (" + field.unit + ")" }),
          input,
          el("p", { class: "field__hint", text: field.hint })
        ])
      );
    });
    body.appendChild(grid);

    var save = el("button", { class: "btn", type: "button", text: "Save" });
    save.addEventListener("click", function () {
      save.disabled = true;
      var payload = {};
      SETTING_FIELDS.forEach(function (field) {
        payload[field.key] = parseInt(inputs[field.key].value, 10);
      });
      api("PATCH", "/simulation", Object.assign({ idempotency_key: uuid() }, payload))
        .then(function () {
          renderSimulation();
        })
        .catch(function (error) {
          body.appendChild(notice(error.message, "error"));
        })
        .finally(function () {
          save.disabled = false;
        });
    });
    body.appendChild(el("div", { class: "row" }, [save]));

    return el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [
        el("h2", { class: "display", style: "font-size: var(--text-md);", text: "Simulation" }),
        el("span", { class: "chip chip--simulated", text: "local" })
      ]),
      body
    ]);
  }

  // ------------------------------------------------------------ ride detail

  function renderRideDetail(rideId) {
    setTitle("Ride");
    markNav("rides");
    clear(view);
    view.appendChild(el("div", { class: "skeleton", style: "height: 240px" }));

    Promise.all([
      api("GET", "/rides/" + encodeURIComponent(rideId)),
      api("GET", "/rides/" + encodeURIComponent(rideId) + "/offers").catch(function () { return { offers: [] }; }),
      api("GET", "/events?resource_type=ride&limit=50").catch(function () { return { events: [] }; })
    ])
      .then(function (results) {
        var ride = results[0];
        var offers = results[1].offers || [];
        var events = (results[2].events || []).filter(function (event) {
          return event.resource_id === ride.id;
        });
        clear(view);
        view.appendChild(rideDetail(ride, offers, events));
        announce(
          "Ride " + ride.status.toLowerCase().replace(/_/g, " ") + ", " + offers.length + " driver responses."
        );
      })
      .catch(function (error) {
        clear(view);
        view.appendChild(notice(error.message, "error"));
      });
  }

  function rideDetail(ride, offers, events) {
    var fare = ride.fare || {};
    var dispatch = ride.dispatch || {};

    var head = el("div", { class: "row row--between" }, [
      el("div", { class: "stack stack--tight" }, [
        el("div", { class: "row" }, [
          statusChip(ride.status),
          el("span", { class: "chip chip--simulated", text: "simulated dispatch" }),
          el("span", { class: "mono faint", text: ride.id })
        ]),
        el("h2", { class: "display", style: "font-size: var(--text-xl);", text: routeLabel(ride) })
      ]),
      el("div", { class: "row" }, [
        el("a", { class: "btn btn--ghost btn--sm", href: "#/rides", text: "All rides" })
      ])
    ]);

    var fareCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Fare" })]),
      el("div", { class: "card__body stack" }, [
        el("div", { class: "grid grid--cards" }, [
          fareStat("Recommended", fare.recommended, fare.currency),
          fareStat("Offered", fare.offered, fare.currency),
          fareStat("Agreed", fare.agreed, fare.currency)
        ]),
        el("p", { class: "field__hint", text: "The fare cannot change once a driver is assigned." })
      ])
    ]);

    var tripCard = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Trip" })]),
      el("div", { class: "card__body" }, [
        el("dl", { class: "pairs" }, [
          el("dt", { text: "Passenger" }), el("dd", { text: (ride.passenger && ride.passenger.name) || "—" }),
          el("dt", { text: "Requester" }), el("dd", { text: (ride.requester && ride.requester.name) || "—" }),
          el("dt", { text: "Booking mode" }), el("dd", { text: (ride.booking_mode || "").replace(/_/g, " ") }),
          el("dt", { text: "Booked date" }), el("dd", { text: ride.booked_local_date || "—" }),
          el("dt", { text: "Driver note" }), el("dd", { text: ride.driver_note || "—" }),
          el("dt", { text: "Expense note" }), el("dd", { text: ride.expense_note || "—" }),
          el("dt", { text: "Dispatch" }), el("dd", { text: (dispatch.mode || "simulated") + " · " + (dispatch.state || "pending") + (dispatch.order_id ? " · " + dispatch.order_id : "") })
        ])
      ])
    ]);

    var offersCard = offersCardFor(ride, offers);
    var historyCard = historyCardFor(events);
    var actionsCard = actionsCardFor(ride);
    var guest = ride.booking_mode === "flexible_date" ? guestPanel(ride) : null;

    return el("div", { class: "stack" }, [
      head,
      el("div", { class: "grid grid--split" }, [
        el("div", { class: "stack" }, [guest, offersCard, actionsCard].filter(Boolean)),
        el("div", { class: "stack" }, [fareCard, tripCard, historyCard])
      ])
    ]);
  }

  function fareStat(label, minor, currency) {
    return el("div", { class: "fare" }, [
      el("div", {}, [
        el("p", { class: "fare__label", text: label }),
        el("p", { class: "fare__amount", text: money(minor, currency) })
      ])
    ]);
  }

  function offersCardFor(ride, offers) {
    var fare = ride.fare || {};
    var body = el("div", { class: "card__body stack" });

    if (!offers.length) {
      body.appendChild(
        el("div", { class: "empty" }, [
          el("p", { class: "empty__title", text: "No driver responses yet" }),
          el("p", { text: "The simulation puts the offer on the table; responses appear here." })
        ])
      );
    } else {
      body.appendChild(
        el("div", { class: "stack stack--tight" }, offers.map(function (offer) { return offerRow(ride, offer, fare); }))
      );
    }

    return el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [
        el("h3", { class: "eyebrow", text: "Driver responses" }),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: offers.length + " received" })
      ]),
      body
    ]);
  }

  function offerRow(ride, offer, fare) {
    var delta = (offer.offered_fare || 0) - (fare.offered || 0);
    var deltaClass = delta > 0 ? "offer__delta--up" : delta < 0 ? "offer__delta--down" : "offer__delta--same";
    var deltaText =
      delta > 0
        ? "+" + money(delta, offer.currency)
        : delta < 0
        ? money(delta, offer.currency)
        : "accepts your fare";
    var vehicle = (offer.vehicle && (offer.vehicle.description || offer.vehicle.vehicle_class)) || "vehicle not stated";
    var accept = el("button", { class: "btn btn--sm", type: "button", text: "Accept" });
    accept.addEventListener("click", function () {
      accept.disabled = true;
      api("PATCH", "/rides/" + encodeURIComponent(ride.id), {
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
        el("span", { class: "offer__avatar", text: (offer.driver_label || "?").slice(0, 1) }),
        el("div", {}, [
          el("div", { class: "offer__name", text: offer.driver_label || "Driver" }),
          el("div", { class: "offer__detail", text: vehicle + " · ★ " + (offer.driver_rating || "—") + (offer.arrival_estimate_seconds ? " · " + Math.round(offer.arrival_estimate_seconds / 60) + " min away" : "") })
        ])
      ]),
      el("div", { class: "offer__fare" }, [
        el("div", { class: "offer__amount", text: money(offer.offered_fare, offer.currency) }),
        el("div", { class: "offer__delta " + deltaClass, text: deltaText })
      ]),
      accept
    ]);
  }

  function actionsCardFor(ride) {
    var card = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [el("h3", { class: "eyebrow", text: "Actions" })]),
      el("div", { class: "card__body stack" }, [
        notice("This ride is simulated. Accepting a counter-offer, re-offering, and cancelling all act on the local simulation only.")
      ])
    ]);

    var body = card.querySelector(".card__body");

    if (ride.status === "OFFERED" || ride.status === "COUNTERED") {
      var offerInput = el("input", { class: "input", type: "number", min: String((ride.fare && ride.fare.recommended) || 0), value: String((ride.fare && ride.fare.offered) || 0) });
      var reoffer = el("button", { class: "btn btn--lime", type: "button", text: "Make a new offer" });
      reoffer.addEventListener("click", function () {
        reoffer.disabled = true;
        api("PATCH", "/rides/" + encodeURIComponent(ride.id), {
          idempotency_key: uuid(),
          offered_fare: parseInt(offerInput.value, 10)
        })
          .then(function () { route(); })
          .catch(function (error) {
            reoffer.disabled = false;
            window.alert(error.message);
          });
      });
      body.appendChild(
        el("div", { class: "field" }, [
          el("span", { class: "field__label", text: "New offer" }),
          el("div", { class: "row" }, [offerInput, reoffer]),
          el("p", { class: "field__hint", text: "Not below the recommended minimum. Previous responses close when you re-offer." })
        ])
      );
    }

    if (["REQUESTED", "SEARCHING", "OFFERED", "COUNTERED", "SCHEDULED", "DRIVER_ASSIGNED"].indexOf(ride.status) !== -1) {
      var cancel = el("button", { class: "btn btn--ghost", type: "button", text: "Cancel ride" });
      cancel.addEventListener("click", function () {
        cancel.disabled = true;
        api("PATCH", "/rides/" + encodeURIComponent(ride.id), {
          idempotency_key: uuid(),
          status: "cancelled"
        })
          .then(function () { route(); })
          .catch(function (error) {
            cancel.disabled = false;
            window.alert(error.message);
          });
      });
      body.appendChild(el("div", { class: "row" }, [cancel]));
    }

    return card;
  }


  /* A guest capability can be retrieved once. The console keeps it for the
   * session so that a refresh does not lose it - the server will not give it
   * out a second time. */
  var guestCapabilities = {};

  function guestPanel(ride) {
    var card = el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [
        el("h3", { class: "eyebrow", text: "Guest invitation" }),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: "waiting for the guest" })
      ])
    ]);
    var body = el("div", { class: "card__body stack" });

    if (!ride.guest_notification_id) {
      body.appendChild(notice("This ride is not waiting on a guest."));
      card.appendChild(body);
      return card;
    }

    var known = guestCapabilities[ride.guest_notification_id];
    var link = el("code", {
      class: "mono",
      style: "word-break: break-all;",
      text: known || "not opened yet"
    });
    var tokenBox = el("div", { class: "field" }, [
      el("span", { class: "field__label", text: "One-time guest capability" }),
      link,
      el("p", { class: "field__hint", text: "The guest redeems this once to choose a time. It is retrieved once and never shown again." })
    ]);
    body.appendChild(tokenBox);

    var open = el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Open the invitation" });
    open.addEventListener("click", function () {
      open.disabled = true;
      api("POST", "/test/guest-notifications/" + encodeURIComponent(ride.guest_notification_id) + "/retrieve", {
        idempotency_key: uuid()
      })
        .then(function (payload) {
          var token = payload.guest_action_token || "";
          guestCapabilities[ride.guest_notification_id] = token;
          link.textContent = token;
          open.disabled = true;
          open.textContent = "Opened";
        })
        .catch(function (error) {
          body.appendChild(notice(error.message, "error"));
        })
        .finally(function () {
          open.disabled = false;
        });
    });
    if (known) {
      open.disabled = true;
      open.textContent = "Opened";
    }
    body.appendChild(el("div", { class: "row" }, [open]));

    var dateInput = el("input", {
      class: "input",
      type: "date",
      id: "guest-date",
      value: ride.booked_local_date || ""
    });
    var timeInput = el("input", { class: "input", type: "time", id: "guest-time", value: "14:30" });
    var choose = el("button", { class: "btn", type: "button", text: "The guest chooses a time" });
    choose.addEventListener("click", function () {
      var token = link.textContent.trim();
      if (!token || token === "—") {
        body.appendChild(notice("Open the invitation first to get the guest capability.", "error"));
        return;
      }
      choose.disabled = true;
      var payload = {
        idempotency_key: uuid(),
        local_date: dateInput.value,
        local_time: timeInput.value + ":00",
        timezone: ride.timezone || "Africa/Lagos"
      };
      fetch(API + "/guest-bookings/select-time", {
        method: "POST",
        headers: {
          Authorization: "GuestAction " + token,
          "Content-Type": "application/json",
          "Idempotency-Key": uuid()
        },
        body: JSON.stringify(payload)
      })
        .then(function (response) {
          return response.json().then(function (parsed) {
            if (!response.ok) {
              throw new Error((parsed.meta && parsed.meta.message) || "The guest could not choose a time.");
            }
            route();
          });
        })
        .catch(function (error) {
          body.appendChild(notice(error.message, "error"));
        })
        .finally(function () {
          choose.disabled = false;
        });
    });
    body.appendChild(
      el("div", { class: "field" }, [
        el("span", { class: "field__label", text: "Guest time" }),
        el("div", { class: "row" }, [dateInput, timeInput, choose]),
        el("p", { class: "field__hint", text: "The guest picks a time on the booked date. This is what the guest's SMS link does." })
      ])
    );

    card.appendChild(body);
    return card;
  }

  function historyCardFor(events) {
    var items = events.map(function (event) {
      return el("li", { class: "timeline__item" }, [
        el("span", { class: "timeline__dot" }),
        el("div", { class: "timeline__body" }, [
          el("p", { class: "timeline__title", text: event.type }),
          el("p", { class: "timeline__meta", text: when(event.created_at) + " · sequence " + event.sequence })
        ])
      ]);
    });
    if (!items.length) {
      items = [
        el("li", { class: "timeline__item" }, [
          el("span", { class: "timeline__dot" }),
          el("div", { class: "timeline__body" }, [el("p", { class: "timeline__meta", text: "No events recorded yet." })])
        ])
      ];
    }
    return el("div", { class: "card" }, [
      el("div", { class: "card__header" }, [
        el("h3", { class: "eyebrow", text: "History" }),
        el("span", { class: "faint", style: "font-size: var(--text-xs);", text: events.length + " events" })
      ]),
      el("div", { class: "card__body" }, [el("ul", { class: "timeline" }, items)])
    ]);
  }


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

  // --------------------------------------------------------------- routing

  function route() {
    var hash = location.hash.replace(/^#/, "") || "/rides";
    var parts = hash.split("/").filter(Boolean);
    if (parts[0] === "rides" && parts[1] === "new") renderNewRide();
    else if (parts[0] === "rides" && parts[1]) renderRideDetail(parts[1]);
    else if (parts[0] === "deliveries" && parts[1]) renderDeliveryDetail(parts[1]);
    else if (parts[0] === "deliveries") renderDeliveries();
    else if (parts[0] === "simulation") renderSimulation();
    else renderDashboard();
    if (document.activeElement === document.body) {
      document.getElementById("main").focus({ preventScroll: true });
    }
  }

  document.getElementById("refresh").addEventListener("click", function () {
    route();
  });

  window.addEventListener("hashchange", route);

  /* An operations console that only shows what was true when it loaded is
   * not much of a console. The simulation moves on its own, so the view
   * refreshes itself - unless the operator is typing. */
  var refreshTimer = null;
  function scheduleRefresh() {
    if (refreshTimer) clearTimeout(refreshTimer);
    refreshTimer = setTimeout(function () {
      var typing = document.activeElement && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
      var onForm = /^#\/rides\/new/.test(location.hash);
      if (!typing && !document.hidden && !onForm) route();
      scheduleRefresh();
    }, 4000);
  }

  function start() {
    openSession().then(function (result) {
      if (result.locked) {
        clear(view);
        view.appendChild(unlockForm(start));
        return;
      }
      route();
      scheduleRefresh();
    }).catch(function (error) {
      clear(view);
      view.appendChild(notice(error.message, "error"));
    });
  }

  start();
})();
