// Only static icon names become SVG references. All user and catalogue text stays plain text.
export const $ = (id) => document.getElementById(id);
export function el(tag, text = "", cls = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  return node;
}
export function icon(name, cls = "") {
  const ns = "http://www.w3.org/2000/svg",
    svg = document.createElementNS(ns, "svg"),
    use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "ico " + cls);
  use.setAttribute("href", "/assets/icons.svg#" + name);
  svg.append(use);
  return svg;
}
export function button(label, fn, cls = "", glyph) {
  const b = el("button", label, cls);
  b.type = "button";
  if (glyph) b.prepend(icon(glyph));
  b.onclick = fn;
  return b;
}
export function row(...items) {
  const n = el("div", "", "row");
  n.append(...items.map((i) => (typeof i === "string" ? el("span", i) : i)));
  return n;
}
export function money(n) {
  return "₹" + n.toLocaleString("en-IN");
}
export function dietName(diet) {
  return { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "All dishes" }[diet];
}
export function nice(text) {
  return text
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/^./, (c) => c.toUpperCase());
}
export function describe(profile) {
  $("place").textContent = profile.city;
  const show = (glyph, title, text) => row(icon(glyph), el("span", title, "muted"), el("b", text));
  $("prefs").replaceChildren(
    show("Leaf", "Diet", dietName(profile.diet)),
    show("Wallet", "Budget", money(profile.budget)),
    show("ShieldCheck", "Exclude", profile.allergens.map(nice).join(", ") || "None"),
  );
}
export function dishCard(d, send, quantity = 1) {
  const box = el("article", "", "dish"),
    info = el("div"),
    title = el("h3", d.name),
    end = el("div", "", "end");
  title.prepend(el("span", "", "dot " + d.veg_type));
  info.append(
    button(
      d.restaurant + "  ›",
      () => send("menu " + d.restaurant_id, "Show the menu at " + d.restaurant),
      "kitchen",
    ),
    title,
  );
  info.append(
    el(
      "div",
      d.eta_minutes +
        " min  ·  ★ " +
        d.rating +
        "  ·  " +
        nice(d.veg_type) +
        "  ·  Spice " +
        d.spice_level +
        "/5",
      "meta",
    ),
  );
  if (d.allergens.length)
    info.append(el("div", "Contains " + d.allergens.map(nice).join(", "), "meta"));
  const add = button(
    "Add" + (quantity > 1 ? " ×" + quantity : ""),
    () => send("add " + d.id + " " + quantity, "Add " + quantity + " × " + d.name),
    "soft",
    "Plus",
  );
  add.setAttribute("aria-label", "Add " + d.name);
  end.append(el("strong", money(d.price * quantity)));
  if (quantity > 1) end.append(el("small", money(d.price) + " each", "muted"));
  end.append(add);
  box.append(info, end);
  return box;
}
export function renderCart(cart, send) {
  const total = cart.items.reduce((n, d) => n + d.quantity, 0);
  $("count").textContent = $("badge").textContent = total;
  $("clear").hidden = !total;
  const box = $("cart");
  box.replaceChildren();
  if (!total) {
    if (!$("tracking").hidden) return;
    const empty = el("div", "", "empty"),
      img = el("img");
    img.src = "/assets/bag.svg";
    img.alt = "";
    empty.append(
      img,
      el("b", "Your cart is empty"),
      el("p", "Tell Genie what you’re craving to start your order."),
    );
    box.append(empty);
    return;
  }
  for (const line of cart.items) {
    const { quantity: q, dish_id: id, name, unit_price: price } = line;
    const card = el("div", "", "cartLine"),
      step = el("div", "", "step");
    function control(glyph, n) {
      const label = n ? "Set " + name + " quantity to " + n : "Remove " + name;
      const b = button("", () => send(n ? "set " + id + " " + n : "remove " + id, label), "", glyph);
      b.setAttribute("aria-label", label);
      return b;
    }
    step.append(control(q > 1 ? "Minus" : "Trash2", q - 1), el("b", q), control("Plus", q + 1));
    card.append(
      row(el("strong", name), el("b", money(q * price))),
      row(el("small", money(price) + " each", "muted"), step),
    );
    box.append(card);
  }
  const summary = row("Total", money(cart.total));
  summary.classList.add("total");
  box.append(
    summary,
    el("small", money(cart.budget - cart.total) + " left in profile budget"),
    button("Review order", () => send("review order", "Review my order"), "primary", "ClipboardList"),
  );
}
export function reviewCard(p, send) {
  const box = el("div", "", "preview");
  box.append(el("h3", p.second ? "Confirm high-value order" : "Review your order"));
  for (const l of p.items)
    box.append(row(l.quantity + " × " + l.name, money(l.quantity * l.unit_price)));
  const total = row("Total", money(p.total));
  total.classList.add("total");
  const limits = p.limits || {};
  const checks = ["Profile diet, listed allergens and budget checked"];
  if (limits.jain || limits.veg) checks.push(limits.jain ? "Jain" : "Veg");
  if (limits.avoid?.length) checks.push("Excluding " + limits.avoid.map(nice).join(", "));
  if (limits.budget) checks.push("≤ " + money(limits.budget));
  if (limits.minutes) checks.push("≤ " + limits.minutes + " min");
  const safe = el("div", checks.join(" · "), "safe");
  safe.prepend(icon("ShieldCheck"));
  const actions = el("div", "", "actions");
  const yes = button(
    "Yes, " + (p.second ? "confirm again" : "place order"),
    () => send("yes"),
    "primary",
    "Check",
  );
  const no = button("Keep editing", () => send("no"), "soft");
  actions.append(yes, no);
  box.append(
    total,
    el(
      "span",
      (p.delivery_label || "City centre") + " · " + p.city + " · " + p.eta_minutes + " min",
      "muted",
    ),
    safe,
    el(
      "small",
      "Simulated order · Preview expires " +
        new Date(p.expires_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      "muted",
    ),
    actions,
  );
  return box;
}
export function renderOrder(order, send) {
  const stages = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
  const step = stages.indexOf(order.status),
    box = $("tracking");
  box.hidden = false;
  box.replaceChildren(
    el("small", "Order #" + order.order_id.slice(0, 8) + " · " + money(order.total), "muted"),
    row(el("h3", nice(order.status)), icon(step === 3 ? "Bike" : "Package")),
  );
  if (step >= 0) {
    const meter = el("div", "", "progress");
    stages.forEach((_, i) => meter.append(el("span", "", i <= step ? "passed" : "")));
    box.append(meter);
  }
  if (step >= 0 && step < 3)
    box.append(button("Cancel order", () => send("cancel order"), "soft", "X"));
}
export function traceLine(trace, data) {
  const item = el("details"),
    head = el("summary");
  head.append(
    icon("LoaderCircle", "spin"),
    el("span", data.name),
    el("span", "Running", "duration"),
    icon("ChevronRight", "chev"),
  );
  item.append(
    head,
    el(
      "pre",
      Object.keys(data.args).length ? JSON.stringify(data.args, null, 2) : "No public arguments",
    ),
  );
  trace.append(item);
  return (result) => {
    head.firstChild.replaceWith(
      icon(result.ok ? "CircleCheck" : "CircleAlert", result.ok ? "safe" : ""),
    );
    head.querySelector(".duration").textContent = (result.ok ? "" : "Blocked · ") + result.ms + " ms";
  };
}
