import { api, stream } from "./api.js";
import { setupVoice, silence, listen } from "./voice.js";
import {
  $,
  el,
  icon,
  button,
  row,
  describe,
  dishCard,
  renderCart,
  reviewCard,
  renderOrder,
  traceLine,
  nice,
} from "./ui.js";

let cities,
  profile,
  session,
  cart,
  mode,
  review,
  timer,
  watcher,
  toastTimer,
  busy = false,
  orderId,
  lastStage,
  sequence = 0;
const emptyCart = () => ({ items: [], total: 0 });
const defaultProfile = () => ({
  city: "Bengaluru",
  address: { label: "City centre", lat: cities.Bengaluru[0], lng: cities.Bengaluru[1] },
  diet: "veg",
  allergens: ["peanut"],
  budget: 500,
});
function toast(message) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => ($("toast").hidden = true), 5000);
}
function drawer(open) {
  document.body.classList.toggle("drawer", open);
  $("shade").hidden = !open;
  if (open) $("closeCart").focus();
}
function home(show = true) {
  $("genie").hidden = !show;
  $("explore").hidden = show;
  for (const id of ["ask", "browse"]) {
    if ((id === "ask") === show) $(id).setAttribute("aria-current", "page");
    else $(id).removeAttribute("aria-current");
  }
}
function resetThread() {
  silence();
  $("voiceNote").hidden = true;
  review = null;
  $("prompt").value = "";
  $("turns").replaceChildren();
  $("thread").hidden = true;
  $("hero").hidden = $("inspire").hidden = false;
  $("matches").replaceChildren();
  $("filters").reset();
  shortcuts();
  home();
}
async function reset() {
  if (session) await api("chat", "DELETE");
  resetThread();
  window.scrollTo(0, 0);
}
function showCart(c) {
  cart = c;
  renderCart(c, send);
}
let memoryVersion = 0;
async function memory() {
  const version = ++memoryVersion;
  $("usual").hidden = true;
  $("usualDish").textContent = $("usualReason").textContent = "";
  if (!session || cart.items.length) return;
  try {
    const { usual } = await api("memory");
    if (!usual || version !== memoryVersion || cart.items.length) return;
    $("usualDish").textContent = usual.name + " · ₹" + usual.price;
    $("usualReason").textContent =
      usual.restaurant +
      " · " +
      usual.frequency +
      (usual.frequency === 1 ? " delivery" : " deliveries") +
      " in recent orders";
    $("usual").hidden = false;
  } catch {
    // Personalisation is optional. Cart and chat work independently.
  }
}
function update() {
  describe(profile);
  $("login").querySelector("span").textContent = session && !session.guest ? "Account" : "Sign in";
  $("login").setAttribute("aria-label", $("login").textContent);
  showCart(cart);
}
function clearOrder() {
  clearTimeout(timer);
  watcher?.abort();
  orderId = lastStage = null;
  $("tracking").hidden = true;
  $("tracking").replaceChildren();
}
function forget() {
  clearOrder();
  session = null;
  memory();
  profile = defaultProfile();
  cart = emptyCart();
  $("identity").reset();
  resetThread();
  update();
  drawer(false);
  $("modal").close();
}
async function enter() {
  clearOrder();
  const who = await api("session");
  if (!who.authenticated) {
    forget();
    return;
  }
  const [p, c] = await Promise.all([api("profile"), api("cart")]);
  session = who;
  profile = p;
  cart = c;
  resetThread();
  update();
  if (who.order_id) await track(await api("orders/" + who.order_id));
  if (lastStage !== "DELIVERED") memory();
}
async function ensure() {
  if (!session) {
    await api("auth/guest", "POST", profile);
    session = { guest: true };
    update();
  }
}
async function run(fn) {
  if (busy) {
    toast("Please wait for the current request to finish.");
    return;
  }
  busy = true;
  $("error").hidden = $("toast").hidden = true;
  $("send").disabled = $("save").disabled = true;
  try {
    await fn();
  } catch (e) {
    if (e.status === 401 && session && mode !== "login") forget();
    if ($("modal").open) {
      $("error").textContent = e.message;
      $("error").hidden = false;
    } else toast(e.message);
  } finally {
    busy = false;
    $("send").disabled = $("save").disabled = false;
  }
}
function pin() {
  const [lat, lng] = cities[$("city").value];
  $("pin").textContent =
    +$("lat").value === lat && +$("lng").value === lng ? "City centre" : "Custom coordinates";
}
function centre() {
  [$("lat").value, $("lng").value] = cities[$("city").value];
  pin();
}
function form(next) {
  mode = next;
  drawer(false);
  const edit = mode === "edit",
    login = mode === "login";
  $("heading").textContent = edit
    ? "Taste & delivery"
    : login
      ? "Welcome back"
      : "Create your account";
  $("credentials").hidden = $("credentials").disabled = edit;
  $("preferences").hidden = $("preferences").disabled = login;
  $("password").autocomplete = login ? "current-password" : "new-password";
  $("error").hidden = true;
  $("coords").open = false;
  $("switch").hidden = edit && session && !session.guest;
  $("logout").hidden = !edit || !session;
  $("forgetProfile").hidden = !edit || !session;
  $("switch").textContent = login ? "Create an account" : "Already registered? Sign in";
  $("logout").textContent = session?.guest ? "End guest session" : "Sign out";
  $("save").textContent = edit ? "Save preferences" : login ? "Sign in" : "Create account";
  $("accountNote").textContent = edit
    ? "Allergen labels come from the simulation dataset. ETA uses the pin, not the address text."
    : session?.guest
      ? "Signing in or registering starts a separate cart. Your guest cart won’t transfer."
      : "Simulated orders only. Use sample details.";
  if (!login) {
    for (const id of ["city", "diet", "budget"]) $(id).value = profile[id];
    for (const id of ["lat", "lng", "label"]) $(id).value = profile.address[id];
    for (const b of $("allergens").querySelectorAll("input"))
      b.checked = profile.allergens.includes(b.value);
    pin();
  }
  $("modal").showModal();
}
async function save() {
  const p = {
    city: $("city").value,
    diet: $("diet").value,
    budget: +$("budget").value,
    address: { label: $("label").value, lat: +$("lat").value, lng: +$("lng").value },
    allergens: Array.from($("allergens").querySelectorAll(":checked"), (b) => b.value),
  };
  if (mode === "edit") {
    if (session) {
      await api("profile", "PUT", p);
      await api("chat", "DELETE");
    } else {
      profile = p;
      await ensure();
    }
  } else {
    const body = { email: $("email").value.trim(), password: $("password").value };
    if (mode === "signup") body.profile = p;
    await api("auth/" + mode, "POST", body);
  }
  $("password").value = "";
  $("modal").close();
  mode = null;
  await enter();
}
function shortcuts() {
  const box = $("shortcuts");
  box.replaceChildren();
  for (const [label, glyph, part] of [
    ["Under ₹300", "Wallet", "under ₹300"],
    ["Veg only", "Leaf", "vegetarian"],
    ["30 min", "Clock3", "within 30 minutes"],
  ]) {
    const b = button(
      label,
      () => {
        const text = $("prompt").value;
        $("prompt").value = (text.includes(part) ? text.replace(part, "") : text + " " + part).trim();
        $("prompt").dispatchEvent(new Event("input"));
        $("prompt").focus();
      },
      "pill",
      glyph,
    );
    b.dataset.phrase = part;
    box.append(b);
  }
}
const ideas = [
  [
    ["Street eats\nunder ₹200", "Show me street food under ₹200"],
    ["Something\nspicy", "Show me something spicy under ₹300"],
    ["A sweet\nfinish", "Find me a dessert"],
  ],
  [
    ["Quick\nsnacks", "Find the fastest street food"],
    ["Chinese\nclassics", "Show me Chinese food"],
    ["Dessert\nunder ₹150", "Find desserts under ₹150"],
  ],
  [
    ["Budget\nbites", "Show me the cheapest dishes"],
    ["Noodle\ncravings", "Find noodles"],
    ["Gulab\njamun", "Show me gulab jamun"],
  ],
];
function inspire() {
  const box = $("starters");
  box.replaceChildren();
  ideas[sequence % ideas.length].forEach(([title, prompt], i) => {
    const b = button("", () => send(prompt), "starter " + ["snacks", "noodles", "sweets"][i]);
    const arrow = el("span", "", "circle");
    arrow.append(icon("ArrowUpRight"));
    b.append(el("strong", title), el("div", "", "food"), arrow);
    box.append(b);
  });
}
async function search() {
  await ensure();
  home(false);
  drawer(false);
  const params = new URLSearchParams();
  for (const [id, key] of [
    ["cuisine", "cuisine"],
    ["price", "max_price"],
    ["eta", "max_eta_minutes"],
  ]) {
    if ($(id).value) params.set(key, $(id).value);
  }
  if ($("spice").checked) params.set("min_spice", "4");
  const data = await api("restaurants?" + params);
  $("matches").replaceChildren();
  for (const m of data.matches) {
    const card = dishCard({ ...m.dishes[0], restaurant: m.restaurant.name }, send);
    $("matches").append(card);
  }
  if (!data.matches.length)
    $("matches").append(
      el(
        "p",
        "No eligible dishes. Try wider filters or check the kitchen and remaining budget in your cart.",
        "panel",
      ),
    );
}
function track(order, pushed = false) {
  const id = order.order_id;
  clearTimeout(timer);
  if (lastStage && orderId === id && lastStage !== order.status && !$("thread").hidden) {
    $("turns").append(el("div", "Order update · " + nice(order.status), "safe"));
  }
  orderId = id;
  lastStage = order.status;
  if (lastStage === "DELIVERED") memory();
  renderOrder(order, send);
  showCart(cart);
  if (pushed) return;
  watcher?.abort();
  if (["DELIVERED", "CANCELLED"].includes(order.status)) return;
  watcher = new AbortController();
  const { signal } = watcher;
  const watch = () =>
    stream(
      null,
      (kind, value) => {
        if (!signal.aborted && kind === "order" && value.status !== lastStage) track(value, true);
      },
      { id, signal },
    ).catch((e) => {
      if (signal.aborted) return;
      if (e.status === 401) {
        forget();
        return;
      }
      timer = setTimeout(watch, 5000);
    });
  watch();
}
function reply(label) {
  const question = el("div", label, "question");
  const box = el("div", "", "reply"),
    logo = el("img");
  logo.src = "/assets/mark.svg";
  logo.alt = "";
  const body = el("div", "", "replyBody"),
    meta = el("span", "Connecting…", "model");
  const header = row(el("b", "Genie"), meta);
  let language = "en",
    spoken = "";
  const trace = el("div", "", "trace");
  trace.hidden = true;
  trace.append(el("small", "MCP TOOL CALLS"));
  const answer = el("p", "", "answer");
  body.append(header, trace, answer);
  box.append(logo, body);
  $("turns").append(question, box);
  const spin = () => meta.prepend(icon("LoaderCircle", "spin"));
  spin();
  let finishCall,
    quantity = 1,
    model = "",
    shouldFollow = true;
  function follow() {
    if (!shouldFollow) return;
    const bottom = box.getBoundingClientRect().bottom - $("compose").getBoundingClientRect().top;
    if (bottom > 0) window.scrollBy(0, bottom + 20);
  }
  const pause = (ev) => {
    if (ev.deltaY < 0) shouldFollow = false;
  };
  window.addEventListener("wheel", pause);
  requestAnimationFrame(() => question.scrollIntoView({ block: "start" }));
  return {
    event(kind, data) {
      if (kind === "language") language = data;
      if (kind === "model") {
        model = data;
        meta.textContent = data;
        spin();
      }
      if (kind === "limits") {
        quantity = data.quantity;
        const limits = el("div", "", "tags");
        for (const label of [
          data.jain ? "Jain" : data.veg ? "Vegetarian" : "",
          data.cuisine,
          data.heat !== "any" && nice(data.heat),
          data.minutes && data.minutes + " min",
          data.budget && "Up to ₹" + data.budget,
          ...data.avoid.map((a) => "No " + nice(a).toLowerCase()),
        ]) {
          if (label) limits.append(el("span", label, "tag"));
        }
        if (limits.childElementCount) trace.before(limits);
      }
      if (kind === "tool") {
        trace.hidden = false;
        finishCall = traceLine(trace, data);
        meta.textContent = model || "Using tools";
        spin();
      }
      if (kind === "result") finishCall(data);
      if (kind === "cart") showCart(data);
      if (kind === "order") track(data);
      if (kind === "alternative")
        body.append(el("b", language === "hi" ? "Doosre options" : "Alternatives", "muted"));
      if (kind === "choices") {
        spoken = data
          .slice(0, 3)
          .map((d) => quantity + " × " + d.name + " ₹" + d.price * quantity)
          .join(". ");
        const list = el("div", "", "choices");
        data.forEach((d) => list.append(dishCard(d, send, quantity)));
        body.append(list);
        shouldFollow = false;
      }
      if (kind === "text") answer.textContent += data;
      if (kind === "preview") {
        spoken =
          data.items.map((i) => i.quantity + " " + i.name).join(", ") +
          ". " +
          data.eta_minutes +
          " minutes.";
        review = data.review;
        body.append(reviewCard(data, send));
      }
      if (kind === "notice" || kind === "error") {
        body.append(el("p", data, "muted"));
        spoken += " " + data;
      }
      if (kind === "error") {
        review = null;
        body.querySelector(".preview .actions")?.remove();
      }
      if (kind !== "choices") follow();
    },
    finish() {
      window.removeEventListener("wheel", pause);
      meta.textContent = model || "MCP";
      if (!answer.textContent) answer.hidden = true;
      if ((answer.textContent || spoken) && window.speechSynthesis)
        header.append(listen(spoken + " " + answer.textContent, language, toast));
      follow();
    },
  };
}
function send(message, label = message) {
  if (!message.trim()) return;
  return run(async () => {
    silence();
    $("voiceNote").hidden = true;
    await ensure();
    drawer(false);
    home();
    $("hero").hidden = $("inspire").hidden = true;
    $("thread").hidden = false;
    $("prompt").value = "";
    shortcuts();
    for (const node of document.querySelectorAll(".preview .actions")) node.remove();
    const body = { message, review, language: $("language").value };
    const version = cart.version;
    review = null;
    const turn = reply(label);
    $("send").replaceChildren(icon("LoaderCircle", "spin"));
    try {
      await stream(body, turn.event);
    } catch (e) {
      review = null;
      turn.event("error", "Connection interrupted. Please check your cart before trying again.");
      if (e.status !== 401) await enter();
      throw e;
    } finally {
      turn.finish();
      if (cart.version !== version) memory();
      $("send").replaceChildren(icon("ArrowUp"));
    }
  });
}
function theme(dark) {
  document.documentElement.toggleAttribute("data-dark", dark);
  $("theme").replaceChildren(icon(dark ? "Sun" : "Moon"));
}
async function boot() {
  for (const node of document.querySelectorAll("[data-i]")) node.replaceWith(icon(node.dataset.i));
  theme(localStorage.getItem("theme") === "dark");
  $("theme").onclick = () => {
    const dark = !document.documentElement.hasAttribute("data-dark");
    theme(dark);
    localStorage.setItem("theme", dark ? "dark" : "light");
  };
  cities = await api("cities");
  setupVoice(run, ensure);
  $("showUsual").onclick = () => send("Show my usual");
  $("forgetUsual").onclick = $("forgetProfile").onclick = () =>
    run(async () => {
      if (
        !window.confirm(
          "Forget all past orders for suggestions? Receipts stay in your order history. New deliveries can count again.",
        )
      )
        return;
      await api("memory", "DELETE");
      await memory();
      $("forgetProfile").hidden = true;
      toast("Past orders excluded from suggestions.");
    });
  for (const city of Object.keys(cities)) $("city").add(new Option(city, city));
  for (const c of [
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
  ])
    $("cuisine").add(new Option(c, c));
  for (const a of ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]) {
    const label = el("label", nice(a)),
      box = el("input");
    box.type = "checkbox";
    box.value = a;
    label.prepend(box);
    $("allergens").append(label);
  }
  inspire();
  forget();
  try {
    await enter();
  } catch (e) {
    if (e.status !== 401) throw e;
  }
  $("city").onchange = $("resetPin").onclick = centre;
  $("lat").oninput = $("lng").oninput = pin;
  $("locate").onclick = () =>
    navigator.geolocation.getCurrentPosition(
      (p) => {
        $("lat").value = p.coords.latitude;
        $("lng").value = p.coords.longitude;
        pin();
      },
      () => {
        $("error").textContent = "Location unavailable. Enter coordinates or use the city centre.";
        $("error").hidden = false;
      },
      { timeout: 8000 },
    );
  $("close").onclick = () => $("modal").close();
  $("modal").onclose = () => {
    $("password").value = "";
    mode = null;
  };
  $("switch").onclick = () => form(mode === "login" ? "signup" : "login");
  $("identity").onsubmit = (e) => {
    e.preventDefault();
    run(save);
  };
  $("login").onclick = () => {
    if (!busy) form(!session || session.guest ? "login" : "edit");
  };
  $("edit").onclick = $("address").onclick = () => {
    if (!busy) form("edit");
  };
  $("logout").onclick = () =>
    run(async () => {
      await api("auth/logout", "POST");
      forget();
    });
  $("new").onclick = $("brand").onclick = () => run(reset);
  $("clear").onclick = () =>
    run(async () => {
      showCart(await api("cart", "DELETE"));
      memory();
      await reset();
    });
  $("openCart").onclick = () => drawer(true);
  $("closeCart").onclick = $("shade").onclick = () => drawer(false);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") drawer(false);
  });
  $("ask").onclick = $("back").onclick = () => {
    home();
    $("prompt").focus();
  };
  $("browse").onclick = () => run(search);
  $("filters").onsubmit = (e) => {
    e.preventDefault();
    run(search);
  };
  $("shuffle").onclick = () => {
    sequence++;
    inspire();
  };
  $("prompt").oninput = () => {
    for (const b of $("shortcuts").children)
      b.setAttribute("aria-pressed", $("prompt").value.includes(b.dataset.phrase));
  };
  $("compose").onsubmit = (e) => {
    e.preventDefault();
    send($("prompt").value.trim());
  };
  $("prompt").onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("compose").requestSubmit();
    }
  };
  window.addEventListener("focus", async () => {
    if (busy || !session || $("modal").open) return;
    try {
      const fresh = await api("cart");
      if (!busy && fresh.version !== cart.version) {
        review = null;
        document.querySelector(".preview .actions")?.remove();
        showCart(fresh);
        memory();
        toast("Cart refreshed. Review it again before checkout.");
      }
    } catch (e) {
      if (e.status === 401) forget();
    }
  });
}
boot().catch((e) => toast(e.message + " · Please reload."));
