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

  // ------------------------------------------------------------- pages

  // /docs is the overview; /docs/<section> is one section of the API, such
  // as /docs/rides. Each is its own page, with its own address.
  var current = decodeURIComponent((window.location.pathname.split("/")[2] || "").toLowerCase());

  function title(tag) {
    return tag.charAt(0).toUpperCase() + tag.slice(1);
  }

  function groupByTag(spec) {
    var order = (spec.tags || []).map(function (tag) { return tag.name; });
    var byTag = {};
    Object.keys(spec.paths || {}).forEach(function (path) {
      var item = spec.paths[path];
      METHODS.forEach(function (method) {
        if (!item[method]) return;
        var operation = item[method];
        var tag = (operation.tags && operation.tags[0]) || "other";
        if (!byTag[tag]) byTag[tag] = [];
        if (order.indexOf(tag) === -1) order.push(tag);
        byTag[tag].push({ path: path, method: method, operation: operation, tag: tag });
      });
    });
    return {
      order: order.filter(function (tag) { return byTag[tag]; }),
      byTag: byTag,
      describe: function (tag) {
        var found = (spec.tags || []).filter(function (entry) { return entry.name === tag; })[0];
        return (found && found.description) || "";
      }
    };
  }

  function navigation(groups) {
    clear(toc);
    toc.appendChild(el("a", {
      class: "nav__link", href: "/docs", text: "Overview",
      "aria-current": current ? null : "page"
    }));
    groups.order.forEach(function (tag) {
      toc.appendChild(el("a", {
        class: "nav__link",
        href: "/docs/" + encodeURIComponent(tag),
        "aria-current": tag === current ? "page" : null
      }, [
        title(tag),
        el("span", { class: "ref__count", text: String(groups.byTag[tag].length) })
      ]));
    });
  }

  function methodChips(entries) {
    var methods = [];
    entries.forEach(function (entry) { if (methods.indexOf(entry.method) === -1) methods.push(entry.method); });
    return el("div", { class: "ref__chips" }, methods.map(function (method) {
      return el("span", { class: "ref__method ref__method--" + method, text: method });
    }));
  }

  function renderOverview(spec, groups) {
    var info = spec.info || {};
    document.getElementById("view-title").textContent = "API reference";
    document.title = "API reference · " + (info.title || "API");
    var lead = el("div", { class: "ref__lead" }, [
      el("p", { class: "eyebrow", text: "Version " + (info.version || "") }),
      el("h1", { text: info.title || "API" }),
      info.summary ? el("p", { style: "font-weight: 700;", text: info.summary }) : null,
      info.description ? el("p", { style: "margin-top: .6rem; white-space: pre-line;", text: info.description.replace(/\*\*/g, "") }) : null
    ]);
    if (spec.servers && spec.servers.length) {
      lead.appendChild(el("div", { class: "ref__servers" }, spec.servers.map(function (server) {
        return el("span", { class: "ref__server", text: server.url });
      })));
    }
    root.appendChild(lead);
    root.appendChild(el("h2", { class: "ref__heading", text: "Sections" }));
    root.appendChild(el("div", { class: "ref__cards" }, groups.order.map(function (tag) {
      var entries = groups.byTag[tag];
      return el("a", { class: "ref__card", href: "/docs/" + encodeURIComponent(tag) }, [
        el("div", { class: "row row--between" }, [
          el("h3", { text: title(tag) }),
          el("span", { class: "ref__count", text: entries.length + (entries.length === 1 ? " operation" : " operations") })
        ]),
        el("p", { text: groups.describe(tag) }),
        methodChips(entries),
        el("span", { class: "ref__card-link", text: "Open " + title(tag) + " →" })
      ]);
    })));
    root.appendChild(el("div", { class: "ref__results", id: "results", hidden: "" }));
  }

  function renderTag(spec, groups, tag) {
    var entries = groups.byTag[tag];
    var index = groups.order.indexOf(tag);
    document.getElementById("view-title").textContent = title(tag);
    document.title = title(tag) + " · API reference · " + ((spec.info && spec.info.title) || "API");

    root.appendChild(el("nav", { class: "ref__crumbs", "aria-label": "Breadcrumb" }, [
      el("a", { href: "/docs", text: "API reference" }), " / ", el("span", { text: title(tag) })
    ]));
    root.appendChild(el("div", { class: "ref__lead" }, [
      el("h1", { text: title(tag) }),
      el("p", { text: groups.describe(tag) }),
      el("ul", { class: "ref__index" }, entries.map(function (entry) {
        return el("li", {}, [
          el("a", { href: "#" + entry.operation.operationId }, [
            el("span", { class: "ref__method ref__method--" + entry.method, text: entry.method }),
            el("span", { class: "ref__path", text: entry.path }),
            el("span", { class: "faint", text: entry.operation.summary || "" })
          ])
        ]);
      }))
    ]));
    var section = el("section", { class: "ref__tag", "data-tag": tag });
    entries.forEach(function (entry) {
      section.appendChild(operationBlock(spec, entry.path, entry.method, entry.operation));
    });
    root.appendChild(section);

    var previous = groups.order[index - 1];
    var next = groups.order[index + 1];
    root.appendChild(el("nav", { class: "ref__pager", "aria-label": "Sections" }, [
      previous ? el("a", { class: "ref__pager-link", href: "/docs/" + previous }, [el("small", { text: "Previous" }), title(previous)]) : el("span"),
      next ? el("a", { class: "ref__pager-link ref__pager-link--next", href: "/docs/" + next }, [el("small", { text: "Next" }), title(next)]) : el("span")
    ]));

    if (window.location.hash) {
      var target = document.getElementById(window.location.hash.slice(1));
      if (target) target.scrollIntoView();
    }
  }

  function renderMissing(groups) {
    document.getElementById("view-title").textContent = "Not found";
    root.appendChild(el("div", { class: "ref__lead" }, [
      el("h1", { text: "There is no section called “" + current + "”" }),
      el("p", { text: "The API reference has these sections:" }),
      el("div", { class: "ref__codes", style: "margin-top: var(--space-3);" }, groups.order.map(function (tag) {
        return el("a", { class: "ref__code", href: "/docs/" + tag, text: title(tag) });
      }))
    ]));
  }

  var groups = null;

  function render(spec) {
    clear(root);
    groups = groupByTag(spec);
    navigation(groups);
    if (!current) renderOverview(spec, groups);
    else if (groups.byTag[current]) renderTag(spec, groups, current);
    else renderMissing(groups);
  }

  // On a section page, search narrows that page. On the overview, it lists
  // the matching operations from every section, each linking to its page.
  function filter(term) {
    var needle = (term || "").trim().toLowerCase();
    if (!groups) return;
    if (current) {
      Array.prototype.forEach.call(root.querySelectorAll(".ref__op"), function (block) {
        block.hidden = needle !== "" && block.textContent.toLowerCase().indexOf(needle) === -1;
      });
      return;
    }
    var results = document.getElementById("results");
    var cards = root.querySelector(".ref__cards");
    if (!results || !cards) return;
    clear(results);
    results.hidden = needle === "";
    cards.hidden = needle !== "";
    if (!needle) return;
    var matches = [];
    groups.order.forEach(function (tag) {
      groups.byTag[tag].forEach(function (entry) {
        var text = [entry.method, entry.path, entry.operation.summary, entry.operation.operationId, tag].join(" ").toLowerCase();
        if (text.indexOf(needle) !== -1) matches.push(entry);
      });
    });
    results.appendChild(el("h2", { class: "ref__heading", text: matches.length + (matches.length === 1 ? " match" : " matches") }));
    results.appendChild(el("ul", { class: "ref__index" }, matches.map(function (entry) {
      return el("li", {}, [
        el("a", { href: "/docs/" + entry.tag + "#" + entry.operation.operationId }, [
          el("span", { class: "ref__method ref__method--" + entry.method, text: entry.method }),
          el("span", { class: "ref__path", text: entry.path }),
          el("span", { class: "faint", text: title(entry.tag) + " · " + (entry.operation.summary || "") })
        ])
      ]);
    })));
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
