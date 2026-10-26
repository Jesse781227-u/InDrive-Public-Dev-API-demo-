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

  // ------------------------------------------------------------ motion

  var EASE = [0.22, 1, 0.36, 1];
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var motion = !reduced && window.Motion && window.Motion.animate ? window.Motion : null;

  if (!motion) return;

  var inView = motion.inView;
  var stagger = motion.stagger;
  var list = function (nodes) { return Array.prototype.slice.call(nodes); };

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

  // The phone plays a negotiation on a loop: the offer goes out, three
  // drivers answer one after another, and the rider picks one. It is driven
  // by classes and CSS transitions, so it runs the same everywhere.
  each("[data-phone]", function (phone) {
    var bids = list(phone.querySelectorAll("[data-bid]"));
    var chosen = phone.querySelector("[data-chosen]");
    var status = phone.querySelector("[data-status]");
    var steps = ["Waiting for drivers…", "3 drivers responded", "Chinedu O. is on the way · ₦2,050"];
    var timers = [];

    function later(fn, ms) { timers.push(window.setTimeout(fn, ms)); }

    function play() {
      timers.forEach(window.clearTimeout);
      timers = [];
      phone.classList.add("is-playing");
      bids.forEach(function (bid) { bid.classList.remove("is-in", "is-chosen"); });
      status.textContent = steps[0];
      bids.forEach(function (bid, index) { later(function () { bid.classList.add("is-in"); }, 900 + index * 700); });
      later(function () { status.textContent = steps[1]; }, 3000);
      later(function () {
        chosen.classList.add("is-chosen");
        status.textContent = steps[2];
      }, 4400);
    }

    inView(phone, function () {
      play();
      var loop = window.setInterval(play, 9000);
      return function () {
        window.clearInterval(loop);
        timers.forEach(window.clearTimeout);
      };
    });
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
