/* inDrive Open API Nigeria API reference.
 *
 * Renders the OpenAPI document the service already serves, using the
 * product's own design system. Writing it here rather than embedding a
 * third-party renderer keeps the reference on-brand, keeps it working
 * without a content delivery network, and means there is no external
 * script in the product's pages at all.
 */
(function () {
  "use strict";

  var METHODS = ["get", "post", "put", "patch", "delete"];

  var root = document.getElementById("reference");
  var toc = document.getElementById("toc");
  var search = document.getElementById("search");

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

  // ------------------------------------------------------------- schema

  function resolve(spec, schema) {
    var seen = 0;
    while (schema && schema.$ref && seen < 10) {
      var name = schema.$ref.split("/").pop();
      schema = (spec.components && spec.components.schemas && spec.components.schemas[name]) || {};
      seen += 1;
    }
    return schema || {};
  }

  function typeOf(schema) {
    if (!schema) return "";
    if (schema.type === "array") return "array";
    if (schema.type) return schema.type;
    if (schema.$ref) return schema.$ref.split("/").pop();
    if (schema.properties) return "object";
    if (schema.oneOf || schema.anyOf) return "one of";
    return "any";
  }

  function propertyRow(spec, name, schema, required) {
    var resolved = resolve(spec, schema);
    var row = el("li", {}, [
      el("div", { class: "row", style: "gap: .5rem;" }, [
        el("span", { class: "ref__schema-name", text: name }),
        required ? el("span", { class: "ref__req", text: "required" }) : null,
        el("span", { class: "ref__type", text: typeOf(schema) })
      ])
    ]);
    if (resolved.description) {
      row.appendChild(el("div", { class: "ref__desc", text: resolved.description }));
    }
    if (resolved.enum) {
      row.appendChild(
        el("div", { class: "ref__enum", text: "one of " + resolved.enum.join(" · ") })
      );
    }
    if (schema.$ref) {
      row.appendChild(
        el("div", { class: "ref__enum", text: "see " + schema.$ref.split("/").pop() })
      );
    }
    if (resolved.type === "array" && resolved.items) {
      row.appendChild(el("ul", {}, [propertyRow(spec, "items", resolved.items, false)]));
    }
    if (resolved.properties) {
      var requiredNames = resolved.required || [];
      var children = Object.keys(resolved.properties).map(function (key) {
        return propertyRow(spec, key, resolved.properties[key], requiredNames.indexOf(key) !== -1);
      });
      row.appendChild(el("ul", {}, children));
    }
    return row;
  }

  function schemaList(spec, schema) {
    var resolved = resolve(spec, schema);
    if (!resolved.properties) {
      return el("p", { class: "ref__type", text: typeOf(schema) });
    }
    var requiredNames = resolved.required || [];
    return el(
      "ul",
      { class: "ref__schema" },
      Object.keys(resolved.properties).map(function (key) {
        return propertyRow(spec, key, resolved.properties[key], requiredNames.indexOf(key) !== -1);
      })
    );
  }

  // --------------------------------------------------------- operations

  function parameterRows(spec, parameters) {
    if (!parameters || !parameters.length) return null;
    return parameters.map(function (parameter) {
      var meta = [];
      if (parameter.required) meta.push("required");
      if (parameter.in) meta.push(parameter.in);
      return el("div", { class: "ref__param" }, [
        el("div", {}, [
          el("span", { class: "ref__param-name", text: parameter.name }),
          parameter.required ? el("span", { class: "ref__req", text: "required" }) : null
        ]),
        el("div", {}, [
          el("div", { class: "ref__param-meta", text: meta.join(" · ") }),
          parameter.description ? el("div", { class: "ref__desc", text: parameter.description }) : null,
          parameter.schema ? el("div", { class: "ref__type", text: typeOf(parameter.schema) }) : null
        ])
      ]);
    });
  }

  function responseRows(spec, responses) {
    return Object.keys(responses).map(function (status) {
      var response = responses[status] || {};
      var family = status.charAt(0);
      return el("div", { class: "ref__status" }, [
        el("span", { class: "ref__status-code ref__status-code--" + family, text: status }),
        el("div", {}, [
          el("div", { text: response.description || "" }),
          response.content && response.content["application/json"]
            ? el("div", { class: "ref__type", style: "margin-top: .35rem;", text: typeOf(response.content["application/json"].schema) })
            : null
        ])
      ]);
    });
  }

  function operationBlock(spec, path, method, operation) {
    var block = el("section", { class: "ref__op", id: operation.operationId }, [
      el("header", { class: "ref__op-head" }, [
        el("span", { class: "ref__method ref__method--" + method, text: method }),
        el("span", { class: "ref__path", text: path }),
        el("span", { class: "faint", style: "font-size: var(--text-xs); margin-left: auto;", text: operation.operationId })
      ]),
      el("div", { class: "ref__op-summary" }, [
        el("p", { style: "font-weight: 700; color: var(--charcoal);", text: operation.summary || "" }),
        operation.description ? el("p", { style: "margin-top: .4rem;", text: operation.description }) : null
      ])
    ]);

    var parameters = parameterRows(spec, operation.parameters);
    if (parameters) {
      block.appendChild(
        el("div", { class: "ref__section" }, [
          el("h3", { text: "Parameters" }),
          el("div", {}, parameters)
        ])
      );
    }

    if (operation.requestBody) {
      var body = operation.requestBody.content && operation.requestBody.content["application/json"];
      block.appendChild(
        el("div", { class: "ref__section" }, [
          el("h3", { text: "Request body" }),
          body ? schemaList(spec, body.schema) : el("p", { class: "ref__type", text: "not described" })
        ])
      );
    }

    block.appendChild(
      el("div", { class: "ref__section" }, [
        el("h3", { text: "Responses" }),
        el("div", {}, responseRows(spec, operation.responses))
      ])
    );

    var reasons = operation["x-error-reasons"] || [];
    if (reasons.length) {
      block.appendChild(
        el("div", { class: "ref__section" }, [
          el("h3", { text: "Possible errors" }),
          el("div", { class: "ref__codes" }, reasons.map(function (reason) {
            return el("span", { class: "ref__code", text: reason });
          }))
        ])
      );
    }

    return block;
  }

  // ------------------------------------------------------------- render

  function render(spec) {
    clear(root);
    clear(toc);

    var info = spec.info || {};
    var lead = el("div", { class: "ref__lead" }, [
      el("h1", { text: (info.title || "API") + " " + (info.version || "") }),
      info.summary ? el("p", { style: "font-weight: 700;", text: info.summary }) : null,
      info.description
        ? el("p", { style: "margin-top: .6rem; white-space: pre-line;", text: info.description })
        : null
    ]);
    if (spec.servers && spec.servers.length) {
      lead.appendChild(
        el("div", { class: "ref__servers" }, spec.servers.map(function (server) {
          return el("span", { class: "ref__server", text: server.url });
        }))
      );
    }
    root.appendChild(lead);

    var byTag = {};
    Object.keys(spec.paths || {}).forEach(function (path) {
      var item = spec.paths[path];
      METHODS.forEach(function (method) {
        if (!item[method]) return;
        var operation = item[method];
        var tag = (operation.tags && operation.tags[0]) || "other";
        if (!byTag[tag]) byTag[tag] = [];
        byTag[tag].push({ path: path, method: method, operation: operation });
      });
    });

    Object.keys(byTag).forEach(function (tag) {
      var section = el("section", { class: "ref__tag", "data-tag": tag }, [
        el("h2", { text: tag })
      ]);
      byTag[tag].forEach(function (entry) {
        section.appendChild(operationBlock(spec, entry.path, entry.method, entry.operation));
      });
      root.appendChild(section);
      toc.appendChild(
        el("a", { class: "nav__link", href: "#" + byTag[tag][0].operation.operationId, text: tag })
      );
    });
  }

  function filter(term) {
    var needle = (term || "").trim().toLowerCase();
    Array.prototype.forEach.call(root.querySelectorAll(".ref__op"), function (block) {
      var text = block.textContent.toLowerCase();
      block.hidden = needle !== "" && text.indexOf(needle) === -1;
    });
    Array.prototype.forEach.call(root.querySelectorAll(".ref__tag"), function (section) {
      var visible = section.querySelectorAll(".ref__op:not([hidden])").length;
      section.hidden = visible === 0;
    });
  }

  search.addEventListener("input", function () {
    filter(search.value);
  });

  fetch("/openapi.json", { headers: { Accept: "application/json" } })
    .then(function (response) {
      if (!response.ok) throw new Error("The document could not be read.");
      return response.json();
    })
    .then(render)
    .catch(function (error) {
      clear(root);
      root.appendChild(
        el("p", { class: "notice notice--error", text: error.message + " The document is at /openapi.json." })
      );
    });
})();
