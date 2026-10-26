/* inDrive Open API Nigeria developer portal (a personal concept).

   Small and dependency-free: language tabs that remember the reader's
   language, copy buttons, the base URL of this deployment written into the
   examples, the sandbox key form, and the webhook event catalogue. */
(function () {
  "use strict";

  var BASE = window.location.origin + "/api/ride-ops/v1";

  function remember(name, value) {
    try { window.localStorage.setItem("portal:" + name, value); } catch (error) { /* storage is optional */ }
  }

  function recall(name) {
    try { return window.localStorage.getItem("portal:" + name); } catch (error) { return null; }
  }

  // The examples are written against {{BASE}}, so they run as pasted
  // against whichever deployment is serving this page.
  Array.prototype.forEach.call(document.querySelectorAll("pre"), function (pre) {
    if (pre.textContent.indexOf("{{BASE}}") !== -1) {
      pre.textContent = pre.textContent.split("{{BASE}}").join(BASE);
    }
  });
  Array.prototype.forEach.call(document.querySelectorAll("[data-base-url]"), function (node) {
    node.textContent = BASE;
  });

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
      Array.prototype.forEach.call(group.querySelectorAll("pre[data-lang]"), function (pre) {
        pre.hidden = pre.dataset.lang !== chosen;
      });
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
  Array.prototype.forEach.call(document.querySelectorAll("[data-copy]"), function (button) {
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

  // The sandbox key form.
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

  // The webhook event catalogue, as the API enforces it.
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
})();
