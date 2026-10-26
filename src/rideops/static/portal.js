/* inDrive Open API Nigeria developer portal (a personal concept).

   Plain JavaScript with Motion (motion.dev, the engine behind Framer Motion)
   for animation. Everything works without Motion: content is visible by
   default and is only hidden for an entrance once Motion has loaded and the
   reader has not asked for reduced motion. */
(function () {
  "use strict";

  var BASE = window.location.origin + "/api/ride-ops/v1";
  var each = function (selector, fn, scope) {
    Array.prototype.forEach.call((scope || document).querySelectorAll(selector), fn);
  };
  var list = function (nodes) { return Array.prototype.slice.call(nodes); };

  function remember(name, value) {
    try { window.localStorage.setItem("portal:" + name, value); } catch (error) { /* storage is optional */ }
  }

  function recall(name) {
    try { return window.localStorage.getItem("portal:" + name); } catch (error) { return null; }
  }

  // ------------------------------------------------------------ the examples

  // The examples are written against {{BASE}}, so they run as pasted against
  // whichever deployment is serving this page. Only text nodes are touched,
  // so the code's highlighting survives.
  each("pre", function (pre) {
    var walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
    var node;
    while ((node = walker.nextNode())) {
      if (node.nodeValue.indexOf("{{BASE}}") !== -1) {
        node.nodeValue = node.nodeValue.split("{{BASE}}").join(BASE);
      }
    }
  });
  each("[data-base-url]", function (node) { node.textContent = BASE; });

  // Language tabs. Choosing a language anywhere chooses it everywhere.
  var groups = document.querySelectorAll("[data-tabs]");

  function selectLanguage(language) {
    Array.prototype.forEach.call(groups, function (group) {
      var tabs = group.querySelectorAll("[role=tab]");
      var available = Array.prototype.some.call(tabs, function (tab) { return tab.dataset.lang === language; });
      var chosen = available ? language : tabs[0].dataset.lang;
      Array.prototype.forEach.call(tabs, function (tab) {
        var on = tab.dataset.lang === chosen;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
      });
      each("pre[data-lang]", function (pre) { pre.hidden = pre.dataset.lang !== chosen; }, group);
    });
  }

  Array.prototype.forEach.call(groups, function (group) {
    var tabs = Array.prototype.slice.call(group.querySelectorAll("[role=tab]"));
    tabs.forEach(function (tab, index) {
      tab.addEventListener("click", function () {
        remember("language", tab.dataset.lang);
        selectLanguage(tab.dataset.lang);
      });
      tab.addEventListener("keydown", function (event) {
        var step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
        if (!step) return;
        var next = tabs[(index + step + tabs.length) % tabs.length];
        next.focus();
        next.click();
      });
    });
  });
  if (groups.length) selectLanguage(recall("language") || "curl");

  // Copy buttons copy the visible block of their code panel.
  each("[data-copy]", function (button) {
    button.addEventListener("click", function () {
      var target = document.getElementById(button.dataset.copy);
      var pre = target && (target.matches("pre") ? target : target.querySelector("pre:not([hidden])"));
      var text = pre ? pre.textContent : target ? target.textContent : "";
      if (!navigator.clipboard) return;
      navigator.clipboard.writeText(text).then(function () {
        var label = button.textContent;
        button.textContent = "Copied";
        window.setTimeout(function () { button.textContent = label; }, 1600);
      });
    });
  });

  // ------------------------------------------------------------ the header

  var header = document.getElementById("site-header");
  var toggle = document.querySelector(".menu-toggle");
  var nav = document.getElementById("site-nav");
  if (toggle && nav) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.textContent = open ? "Close" : "Menu";
    });
  }
  if (header) {
    var onScroll = function () { header.classList.toggle("is-scrolled", window.scrollY > 8); };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  // ------------------------------------------------------------ the sandbox key form

  var form = document.getElementById("key-form");
  if (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var result = document.getElementById("key-result");
      var error = document.getElementById("key-error");
      var submit = form.querySelector("button[type=submit]");
      error.hidden = true;
      submit.disabled = true;
      fetch("/developers/sandbox-keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          app_name: form.elements["app-name"].value,
          acknowledge_concept: form.elements["acknowledge"].checked
        })
      })
        .then(function (response) {
          return response.json().then(function (body) { return { ok: response.ok, body: body }; });
        })
        .then(function (outcome) {
          if (!outcome.ok) {
            error.textContent = (outcome.body.meta && outcome.body.meta.message) || "The key could not be created.";
            error.hidden = false;
            return;
          }
          var data = outcome.body.data;
          document.getElementById("key-value").textContent = data.api_key;
          document.getElementById("key-app").textContent = data.application_id;
          document.getElementById("key-expires").textContent = data.expires_at
            ? new Date(data.expires_at).toLocaleDateString("en-NG", { dateStyle: "long" })
            : "Never";
          document.getElementById("key-export").textContent =
            'export INDRIVE_SANDBOX_KEY="' + data.api_key + '"';
          form.hidden = true;
          result.hidden = false;
          result.focus();
          if (motion) motion.animate(result, { opacity: [0, 1], y: [16, 0] }, { duration: 0.45, ease: EASE });
        })
        .catch(function () {
          error.textContent = "The key could not be created. Check your connection and try again.";
          error.hidden = false;
        })
        .finally(function () {
          submit.disabled = false;
        });
    });
  }

  // ------------------------------------------------------------ the event catalogue

  var events = document.getElementById("event-rows");
  if (events) {
    fetch("/developers/event-types")
      .then(function (response) { return response.json(); })
      .then(function (body) {
        events.textContent = "";
        body.event_types.forEach(function (item) {
          var row = document.createElement("tr");
          var name = document.createElement("td");
          var code = document.createElement("code");
          code.textContent = item.type;
          name.appendChild(code);
          var description = document.createElement("td");
          description.textContent = item.description;
          row.appendChild(name);
          row.appendChild(description);
          events.appendChild(row);
        });
      })
      .catch(function () {
        events.innerHTML = '<tr><td colspan="2">The catalogue could not be loaded. It is also served at <a href="/developers/event-types">/developers/event-types</a>.</td></tr>';
      });
  }

  // ------------------------------------------------------------ the hotel-app demo

  // A hotel's own app books an airport pickup through the API. Each step
  // shows what the front desk sees, and the call or webhook behind it.
  var prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  each("[data-demo]", function (demo) {
    var screens = list(demo.querySelectorAll("[data-screen]"));
    var dots = list(demo.querySelectorAll("[data-demo-steps] button"));
    var call = demo.querySelector("[data-demo-call]");
    var hook = demo.querySelector("[data-demo-hook]");
    var chip = demo.querySelector("[data-demo-event]");
    var caption = demo.querySelector("[data-demo-caption]");
    var toggle = demo.querySelector("[data-demo-toggle]");
    var offers = list(demo.querySelectorAll("[data-offer]"));
    var chosen = demo.querySelector("[data-chosen]");
    var car = demo.querySelector("[data-car]");
    var trip = demo.querySelector("[data-trip]");
    var eta = demo.querySelector("[data-eta]");
    var clock = demo.querySelector("[data-clock]");

    var STEPS = [
      { call: "POST /rides", time: "6:42", hook: "→ ride.requested", ms: 4200,
        caption: "1 of 6 · The front desk books an airport pickup and offers ₦14,000." },
      { call: "GET /rides/{id}/offers", time: "6:44", hook: "→ ride.countered", ms: 5600,
        caption: "2 of 6 · One driver accepts ₦14,000. Two make counter-offers." },
      { call: "PATCH /rides/{id}", time: "6:47", hook: "→ ride.driver_assigned", ms: 3800,
        caption: "3 of 6 · The front desk chooses Ngozi. The fare is fixed at ₦14,000." },
      { call: "GET /rides/{id}/driver", time: "6:58", hook: "→ ride.driver_arrived", ms: 3400,
        caption: "4 of 6 · Ngozi is waiting at Arrivals for the guest." },
      { call: "GET /rides/{id}/location", time: "7:05", hook: "→ ride.trip_started", ms: 5000,
        caption: "5 of 6 · The guest is in the car, on the way to the hotel." },
      { call: "GET /rides/{id}", time: "7:39", hook: "→ ride.completed", ms: 4600,
        caption: "6 of 6 · The guest arrives. ₦14,000 is billed to Room 214." }
    ];

    var current = 0;
    var playing = false;
    var timers = [];
    var frame = null;

    function later(fn, ms) { timers.push(window.setTimeout(fn, ms)); }

    function stop() {
      timers.forEach(window.clearTimeout);
      timers = [];
      if (frame) window.cancelAnimationFrame(frame);
      frame = null;
    }

    function press(screen) {
      var button = screen.querySelector("[data-press]");
      if (!button) return;
      button.classList.add("is-pressed");
      later(function () { button.classList.remove("is-pressed"); }, 260);
    }

    function driveCar(duration) {
      if (!car || !trip) return;
      var length = trip.getTotalLength();
      var started = null;
      function step(now) {
        if (started === null) started = now;
        var t = Math.min(1, (now - started) / duration);
        var eased = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
        var point = trip.getPointAtLength(eased * length);
        car.setAttribute("transform", "translate(" + point.x + " " + point.y + ")");
        if (eta) eta.textContent = t >= 1 ? "Arriving now" : "Arriving in " + Math.max(1, Math.round(34 * (1 - eased))) + " min";
        if (t < 1) frame = window.requestAnimationFrame(step);
      }
      frame = window.requestAnimationFrame(step);
    }

    function show(index) {
      stop();
      current = (index + STEPS.length) % STEPS.length;
      var step = STEPS[current];
      screens.forEach(function (screen, i) { screen.classList.toggle("is-active", i === current); });
      dots.forEach(function (dot, i) {
        if (i === current) dot.setAttribute("aria-current", "step");
        else dot.removeAttribute("aria-current");
      });
      call.textContent = step.call;
      if (clock) clock.textContent = step.time;
      hook.textContent = step.hook;
      caption.textContent = step.caption;
      chip.classList.add("is-bump");
      later(function () { chip.classList.remove("is-bump"); }, 300);

      var screen = screens[current];
      if (current === 0) {
        later(function () { press(screen); }, 2900);
      }
      if (current === 1) {
        offers.forEach(function (offer) { offer.classList.remove("is-in", "is-chosen"); });
        offers.forEach(function (offer, i) { later(function () { offer.classList.add("is-in"); }, 500 + i * 800); });
        later(function () { chosen.classList.add("is-chosen"); }, 3400);
        later(function () { press(screen); }, 4500);
      }
      if (current === 4) {
        if (car && trip) {
          var start = trip.getPointAtLength(0);
          car.setAttribute("transform", "translate(" + start.x + " " + start.y + ")");
        }
        later(function () { driveCar(step.ms - 900); }, 300);
      }
      if (playing) later(function () { show(current + 1); }, step.ms);
    }

    function setPlaying(value) {
      playing = value;
      toggle.textContent = playing ? "Pause" : "Play";
      toggle.setAttribute("aria-pressed", playing ? "false" : "true");
      show(current);
    }

    dots.forEach(function (dot, i) {
      dot.addEventListener("click", function () { show(i); });
    });
    toggle.hidden = false;
    toggle.addEventListener("click", function () { setPlaying(!playing); });

    if (prefersReduced) {
      // Everything is shown at once, and the reader steps through by hand.
      offers.forEach(function (offer) { offer.classList.add("is-in"); });
      setPlaying(false);
      return;
    }

    demo.classList.add("is-live");
    // The demo plays while it can be seen, and waits while it can't.
    var started = false;
    var visible = false;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        var now = entry.isIntersecting;
        if (now === visible) return;
        visible = now;
        if (visible && !started) {
          started = true;
          setPlaying(true);
        } else if (!visible && playing) {
          stop();
        } else if (visible && playing) {
          show(current);
        }
      });
    }, { threshold: 0.35 });
    observer.observe(demo);
  });

  // ------------------------------------------------------------ horizontal panels

  // As the page scrolls down, the row moves sideways. While it moves, it is
  // held in the vertical middle of the screen, never at the top. If the panel
  // is taller than the screen, or the reader prefers reduced motion, it stays
  // an ordinary row to swipe or scroll sideways.
  each("[data-hscroll]", function (section) {
    var pin = section.querySelector(".hscroll__pin");
    var viewport = section.querySelector(".hscroll__viewport");
    var track = section.querySelector(".hscroll__track");
    var bar = section.querySelector(".hscroll__progress span");
    var distance = 0;
    var top = 0;
    var ticking = false;

    function measure() {
      section.classList.remove("is-pinned");
      section.style.height = "";
      pin.style.top = "";
      track.style.transform = "";
      if (prefersReduced) return;
      // The panel is centred in the space below the sticky site header.
      var header = document.getElementById("site-header");
      var headerHeight = header ? header.offsetHeight : 0;
      var pinHeight = pin.offsetHeight;
      var room = window.innerHeight - headerHeight;
      distance = track.scrollWidth - viewport.clientWidth;
      if (distance < 40 || pinHeight > room) return;
      viewport.scrollLeft = 0;
      top = headerHeight + (room - pinHeight) / 2;
      section.classList.add("is-pinned");
      pin.style.top = top + "px";
      section.style.height = pinHeight + distance + "px";
      update();
    }

    function update() {
      ticking = false;
      if (!section.classList.contains("is-pinned")) return;
      var rect = section.getBoundingClientRect();
      var progress = Math.min(1, Math.max(0, (top - rect.top) / distance));
      track.style.transform = "translate3d(" + (-progress * distance) + "px, 0, 0)";
      if (bar) bar.style.transform = "scaleX(" + progress + ")";
    }

    window.addEventListener("scroll", function () {
      if (!ticking) {
        ticking = true;
        window.requestAnimationFrame(update);
      }
    }, { passive: true });
    window.addEventListener("resize", measure);
    window.addEventListener("load", measure);

    // Tabbing to a panel that is off to the side scrolls the page to it.
    track.addEventListener("focusin", function (event) {
      if (!section.classList.contains("is-pinned")) return;
      var card = event.target.closest(".hscroll__track > *");
      if (!card) return;
      var wanted = Math.min(1, Math.max(0, (card.offsetLeft - viewport.clientWidth / 2 + card.offsetWidth / 2) / distance));
      var sectionTop = section.getBoundingClientRect().top + window.scrollY;
      window.scrollTo({ top: sectionTop - top + wanted * distance, behavior: "auto" });
    });

    measure();
  });

  // ------------------------------------------------------------ motion

  var EASE = [0.22, 1, 0.36, 1];
  var motion = !prefersReduced && window.Motion && window.Motion.animate ? window.Motion : null;

  if (!motion) return;

  var inView = motion.inView;
  var stagger = motion.stagger;

  // Motion takes elements, arrays, or a NodeList. Whatever happens to an
  // animation, its elements end up visible: a failed animation must never
  // leave content hidden.
  function animate(target, keyframes, options) {
    var nodes = target && target.nodeType ? [target] : target && typeof target.length === "number" ? list(target) : null;
    var reveal = function () {
      if (nodes) nodes.forEach(function (node) { if (node.style && node.style.opacity === "0") node.style.opacity = ""; });
    };
    try {
      var controls = motion.animate(nodes || target, keyframes, options);
      if (nodes && keyframes && keyframes.opacity) {
        var total = ((options && options.duration) || 0.3) + 2.5;
        window.setTimeout(reveal, total * 1000);
      }
      return controls;
    } catch (error) {
      reveal();
      return null;
    }
  }

  // The hero arrives line by line.
  var heroBits = document.querySelectorAll("[data-hero]");
  if (heroBits.length) {
    animate(heroBits, { opacity: [0, 1], y: [28, 0] }, { duration: 0.8, delay: stagger(0.08), ease: EASE });
  }
  each("[data-hero-visual]", function (visual) {
    animate(visual, { opacity: [0, 1], scale: [0.96, 1] }, { duration: 1, delay: 0.25, ease: EASE });
  });
  each("[data-chip]", function (chip, index) {
    animate(chip, { opacity: [0, 1], y: [12, 0] }, { duration: 0.6, delay: 1.1 + index * 0.25, ease: EASE });
    animate(chip, { y: [0, -6, 0] }, { duration: 4 + index, repeat: Infinity, delay: 2 + index, ease: "easeInOut" });
  });

  // The route draws itself from pickup to drop-off.
  each("[data-route]", function (path) {
    var length = path.getTotalLength();
    path.style.strokeDasharray = length;
    path.style.strokeDashoffset = length;
    path.getBoundingClientRect();
    path.style.transition = "stroke-dashoffset 1.8s cubic-bezier(0.22, 1, 0.36, 1) 0.6s";
    path.style.strokeDashoffset = 0;
  });

  // Sections rise into view as they are reached; groups arrive in sequence.
  each("[data-reveal]", function (node) {
    node.style.opacity = 0;
    inView(node, function () {
      animate(node, { opacity: [0, 1], y: [32, 0] }, { duration: 0.8, ease: EASE });
    }, { margin: "0px 0px -12% 0px" });
  });
  each("[data-stagger]", function (group) {
    var children = list(group.children);
    children.forEach(function (child) { child.style.opacity = 0; });
    inView(group, function () {
      animate(children, { opacity: [0, 1], y: [36, 0] }, { duration: 0.7, delay: stagger(0.1), ease: EASE });
    }, { margin: "0px 0px -10% 0px" });
  });

  // The numbers count up when they come into view.
  each("[data-count]", function (node) {
    var target = Number(node.dataset.count) || 0;
    if (!target) return;
    node.textContent = "0";
    inView(node, function () {
      animate(0, target, {
        duration: 1.4,
        ease: EASE,
        onUpdate: function (value) { node.textContent = String(Math.round(value)); }
      });
    });
  });

  // The hero photograph drifts slower than the page.
  each("[data-parallax]", function (image) {
    if (!motion.scroll) return;
    motion.scroll(motion.animate(image, { y: ["-6%", "6%"] }, { ease: "linear" }), {
      target: image.parentElement,
      offset: ["start end", "end start"]
    });
  });
})();
