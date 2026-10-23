(function () {
  "use strict";

  var API = "/api/indrive/v1";
  var byId = function (id) { return document.getElementById(id); };
  var signupPending = null;
  try {
    signupPending = JSON.parse(sessionStorage.getItem("indrive.signup.pending") || "null");
  } catch (_error) {
    signupPending = null;
  }

  function showMessage(target, message, isError) {
    target.textContent = message;
    target.className = isError ? "dev-notice dev-notice--error" : "dev-notice";
  }

  function api(path, key, method, body) {
    var headers = { Authorization: "Bearer " + key, Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (["POST", "PATCH", "PUT", "DELETE"].indexOf((method || "GET").toUpperCase()) !== -1) {
      headers["Idempotency-Key"] = (body && body.idempotency_key) || uuid();
    }
    var options = { method: method || "GET", headers: headers };
    if (body !== undefined) options.body = JSON.stringify(body);
    return fetch(API + path, options).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (payload) {
        if (!response.ok) {
          throw new Error((payload.meta && payload.meta.message) || "Request failed (" + response.status + ").");
        }
        return payload;
      });
    });
  }

  function uuid() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = Math.random() * 16 | 0;
      return (c === "x" ? r : (r & 3 | 8)).toString(16);
    });
  }

  byId("signup").addEventListener("submit", function (event) {
    event.preventDefault();
    var button = event.currentTarget.querySelector("button[type=submit]");
    var message = byId("signup-message");
    var name = new FormData(event.currentTarget).get("name");
    var selectedScopes = Array.prototype.map.call(
      event.currentTarget.querySelectorAll('input[name="scopes"]:checked'),
      function (input) { return input.value; }
    );
    var signupInput = JSON.stringify({ name: name, scopes: selectedScopes.slice().sort() });
    if (!signupPending || signupPending.input !== signupInput) {
      signupPending = { input: signupInput, key: uuid() };
      sessionStorage.setItem("indrive.signup.pending", JSON.stringify(signupPending));
    }
    button.disabled = true;
    fetch("/developers/api/apps", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ name: name, scopes: selectedScopes, idempotency_key: signupPending.key })
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (payload) {
        if (!response.ok) throw new Error((payload.meta && payload.meta.message) || "Could not create the sandbox app.");
        return payload.data;
      });
    }).then(function (data) {
      signupPending = null;
      sessionStorage.removeItem("indrive.signup.pending");
      byId("created").classList.remove("dev-hidden");
      byId("new-key").value = data.api_key;
      byId("app-id").textContent = data.application_id;
      byId("manage-key").value = data.api_key;
      byId("quickstart").textContent = [
        "# List products",
        "curl -H 'Authorization: Bearer " + data.api_key + "' \\",
        "  'http://localhost:5055/api/indrive/v1/products?service_type=ride'",
        "",
        "# Read per-app usage",
        "curl -H 'Authorization: Bearer " + data.api_key + "' \\",
        "  'http://localhost:5055/api/indrive/v1/usage?days=7'"
      ].join("\n");
      showMessage(message, "Sandbox application created. Your first key is visible below.", false);
      byId("usage").classList.remove("dev-hidden");
      loadToolbox();
    }).catch(function (error) {
      showMessage(message, error.message, true);
    }).finally(function () { button.disabled = false; });
  });

  byId("copy-key").addEventListener("click", function () {
    navigator.clipboard.writeText(byId("new-key").value).then(function () {
      showMessage(byId("signup-message"), "Key copied to clipboard.", false);
    }).catch(function () { byId("new-key").select(); });
  });

  function renderKeys(keys, activeKey) {
    var root = byId("keys");
    root.textContent = "";
    keys.forEach(function (key) {
      var row = document.createElement("div");
      row.className = "dev-row";
      var summary = document.createElement("div");
      var title = document.createElement("strong");
      title.textContent = key.name + " · " + key.status;
      var detail = document.createElement("div");
      detail.className = "dev-muted dev-small";
      detail.textContent = key.id + " · " + key.scopes.length + " scopes · " + new Date(key.created_at).toLocaleString();
      summary.appendChild(title);
      summary.appendChild(detail);
      row.appendChild(summary);
      if (key.status === "active" && key.id !== activeKey) {
        var revoke = document.createElement("button");
        revoke.type = "button";
        revoke.textContent = "Revoke";
        revoke.addEventListener("click", function () {
          if (!window.confirm("Revoke " + key.name + "? This cannot be undone.")) return;
          api("/keys/" + encodeURIComponent(key.id), byId("manage-key").value.trim(), "DELETE")
            .then(loadToolbox).catch(function (error) { showMessage(byId("toolbox-message"), error.message, true); });
        });
        row.appendChild(revoke);
      }
      root.appendChild(row);
    });
  }

  function loadToolbox() {
    var key = byId("manage-key").value.trim();
    if (!key) return;
    var message = byId("toolbox-message");
    Promise.all([api("/usage?days=7", key), api("/keys", key)]).then(function (results) {
      var usage = results[0].data;
      byId("usage").classList.remove("dev-hidden");
      byId("usage-requests").textContent = usage.requests.toLocaleString();
      byId("usage-errors").textContent = usage.errors.toLocaleString();
      byId("usage-limit").textContent = usage.rate_limit_per_minute.toLocaleString();
      var match = /^sk_(?:test|live)_([A-Za-z0-9_-]+)\./.exec(key);
      renderKeys(results[1].keys || [], match ? match[1] : "");
      showMessage(message, "Usage for " + usage.application_id + " · " + usage.environment + " environment · last 7 days.", false);
    }).catch(function (error) { showMessage(message, error.message, true); });
  }

  byId("load-toolbox").addEventListener("click", loadToolbox);
  byId("new-managed-key").addEventListener("click", function () {
    var enteredKey = byId("manage-key").value.trim();
    var name = window.prompt("Name this API key", "Website integration");
    if (!name) return;
    api("/keys", enteredKey).then(function (listing) {
      var match = /^sk_(?:test|live)_([A-Za-z0-9_-]+)\./.exec(enteredKey);
      var current = (listing.keys || []).find(function (item) { return match && item.id === match[1]; });
      var defaultScopes = current ? current.scopes.join(",") : "";
      var rawScopes = window.prompt("Scopes for the new key (comma-separated; must be a subset of this key's scopes)", defaultScopes);
      if (rawScopes === null) return null;
      var scopes = rawScopes.split(",").map(function (value) { return value.trim(); }).filter(Boolean);
      return api("/keys", enteredKey, "POST", { name: name, scopes: scopes, idempotency_key: uuid() });
    }).then(function (payload) {
      if (!payload) return;
        byId("managed-key-result").classList.remove("dev-hidden");
        byId("managed-key-value").value = payload.data.api_key;
        loadToolbox();
    }).catch(function (error) { showMessage(byId("toolbox-message"), error.message, true); });
  });
  byId("copy-managed-key").addEventListener("click", function () {
    navigator.clipboard.writeText(byId("managed-key-value").value).then(function () {
      showMessage(byId("toolbox-message"), "New key copied. Use it in your app before revoking older keys.", false);
    }).catch(function () { byId("managed-key-value").select(); });
  });
}());
