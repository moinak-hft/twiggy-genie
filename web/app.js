"use strict";
const $ = id => document.getElementById(id);
let cities, mode, profile, preview, second, orderId, timer, busy = false;

function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function action(text, handler, style = "") {
  const button = element("button", text, style);
  button.type = "button";
  button.onclick = () => run(handler);
  return button;
}

async function run(handler) {
  if (busy) return;
  busy = true;
  $("message").hidden = true;
  try {
    await handler();
  } catch (err) {
    $("message").textContent = err.message;
    $("message").hidden = false;
  } finally {
    busy = false;
  }
}

async function api(path, method = "GET", data) {
  const response = await fetch("/api/" + path, {
    method, headers: {"X-Twiggy-Client":"web","Content-Type":"application/json"},
    body: data ? JSON.stringify(data) : undefined, cache:"no-store"
  });
  const value = await response.json();
  if (!response.ok) {
    if (response.status === 401 && profile) forget();
    const detail = value.detail;
    throw Error(Array.isArray(detail) ? detail.map(x => x.loc.at(-1) + " — " + x.msg).join(". ")
      : (detail || "Request failed").replaceAll("_"," "));
  }
  return value;
}

function pinLabel() {
  const [lat,lng] = cities[$("city").value];
  $("pin").textContent = Number($("lat").value) === lat && Number($("lng").value) === lng
    ? "City centre" : "Custom coordinates";
}

function resetPin() {
  [$("lat").value,$("lng").value] = cities[$("city").value];
  pinLabel();
}

function form(next) {
  mode = next;
  const editing = mode === "edit", login = mode === "login";
  $("kitchen").hidden = true;
  $("welcome").hidden = false;
  $("edit").hidden = true;
  $("logout").hidden = !editing;
  $("heading").textContent = editing ? "Delivery profile" : login ? "Welcome back" : "Create your account";
  $("intro").hidden = editing;
  $("credentials").hidden = editing;
  $("email").disabled = $("password").disabled = editing;
  $("password").autocomplete = login ? "current-password" : "new-password";
  $("preferences").disabled = $("preferences").hidden = login;
  $("switch").textContent = editing ? "Back to menu" : login ? "Create an account" : "Already registered? Sign in";
  $("submit").textContent = editing ? "Save profile" : login ? "Sign in →" : "Create account →";
  if (editing) {
    for (const key of ["city","diet","budget"]) $(key).value = profile[key];
    for (const key of ["lat","lng","label"]) $(key).value = profile.address[key];
    for (const box of $("allergens").querySelectorAll("input")) box.checked = profile.allergens.includes(box.value);
    pinLabel();
  }
}

function forget() {
  clearTimeout(timer);
  profile = preview = second = orderId = null;
  $("identity").reset();
  $("filters").reset();
  $("order").replaceChildren();
  $("matches").replaceChildren();
  $("cart").replaceChildren();
  resetPin();
  form("login");
}

async function save() {
  const payload = {email:$("email").value.trim(), password:$("password").value};
  if (mode !== "login") {
    payload.profile = {
      city:$("city").value, diet:$("diet").value, budget:+$("budget").value,
      address:{label:$("label").value,lat:+$("lat").value,lng:+$("lng").value},
      allergens:Array.from($("allergens").querySelectorAll("input:checked"), x=>x.value)
    };
  }
  if (mode === "edit") await api("profile","PUT",payload.profile);
  else await api("auth/"+mode,"POST",payload);
  $("password").value = "";
  await enter();
}

async function enter() {
  profile = await api("profile");
  $("welcome").hidden = true;
  $("kitchen").hidden = $("edit").hidden = $("logout").hidden = false;
  $("location").textContent = profile.city + " · " + profile.address.label + " · " + profile.diet;
  await refresh();
}

async function search() {
  const params = new URLSearchParams();
  for (const [field,key] of [["cuisine","cuisine"],["price","max_price"],["eta","max_eta_minutes"]]) {
    if ($(field).value) params.set(key,$(field).value);
  }
  if ($("spice").checked) params.set("min_spice",4);
  const {matches} = await api("restaurants?"+params);
  const host = $("matches");
  host.replaceChildren();
  if (!matches.length) host.append(element("p","No more matches. Check your filters, remaining budget or active restaurant.","muted"));
  for (const {restaurant:r,dishes} of matches) {
    const d = dishes[0], card = element("div","","item"), info = element("div","");
    info.append(element("h3",d.name),element("p",r.name+" · "+r.rating+" ★ · "+d.eta_minutes+" min","muted"),
      element("p",d.veg_type+" · Spice "+d.spice_level+"/5 · "+(d.allergens.join(", ") || "No listed allergens"),"muted"));
    card.append(info,action("Add ₹"+d.price,async()=>{
      await api("cart","POST",{dish_id:d.id});
      await refresh();
    }));
    host.append(card);
  }
}

async function refresh() {
  preview = second = null;
  const cart = await api("cart");
  const host = $("cart");
  host.replaceChildren();
  for (const line of cart.items) {
    const row = element("div","","row");
    row.append(element("span",line.quantity+" × "+line.name),element("b","₹"+line.unit_price*line.quantity));
    host.append(row);
  }
  host.append(element("p","₹"+cart.total+" of ₹"+cart.budget+" budget","muted"));
  if (cart.items.length) {
    const controls = element("div","","actions");
    controls.append(action("Review order",review,"primary"),action("Clear",async()=>{
      await api("cart","DELETE");
      await refresh();
    }));
    host.append(controls);
  }
  await search();
}

async function review() {
  preview = await api("orders/preview","POST");
  second = null;
  showPreview();
}

function showPreview() {
  const box = $("cart");
  box.replaceChildren(element("h3",second ? "Confirm high-value order again" : "Review your delivery"));
  for (const line of preview.items) box.append(element("p",line.quantity+" × "+line.name));
  box.append(element("p",preview.delivery_label+" · "+preview.city+" · "+preview.eta_minutes+" min","muted"));
  if (preview.requires_second_confirmation) box.append(element("p","Over ₹2,000 · Two approvals required","muted"));
  const controls = element("div","","actions");
  controls.append(action((second?"Confirm again ₹":"Confirm ₹")+preview.total,approve,"primary"),action("Back",refresh));
  box.append(controls);
}

async function approve() {
  const result = await api("orders","POST",{confirmation_id:preview.confirmation_id,second_confirmation_id:second});
  if (result.status === "REQUIRES_SECOND_CONFIRMATION") {
    second = result.second_confirmation_id;
    showPreview();
    return;
  }
  if (result.status !== "PLACED") throw Error("Please review your order again.");
  orderId = result.order_id;
  await track();
  await refresh();
}

async function track() {
  clearTimeout(timer);
  const id = orderId;
  const receipt = await api("orders/"+id);
  if (!orderId || id !== orderId) return;
  $("order").replaceChildren(element("small","LATEST ORDER"),element("h3",receipt.status.replaceAll("_"," ")),
    element("p","₹"+receipt.total+" · "+receipt.delivery_label,"muted"));
  if (["PLACED","ACCEPTED","PREPARING"].includes(receipt.status)) {
    $("order").append(action("Cancel order",async()=>{
      await api("orders/"+id+"/cancel","POST");
      await track();
    },"link"));
  }
  if (!["CANCELLED","DELIVERED"].includes(receipt.status)) {
    timer = setTimeout(()=>track().catch(()=>{ $("order").append(action("Refresh order",track)); }),3000);
  }
}

async function start() {
  cities = await api("cities");
  for (const city of Object.keys(cities)) $("city").add(new Option(city,city));
  for (const name of ["Biryani","Chinese","Desserts","Healthy","North Indian","Seafood","South Indian","Street Food"])
    $("cuisine").add(new Option(name,name));
  for (const name of ["Dairy","Egg","Gluten","Peanut","Shellfish","Soy","Tree nut"]) {
    const label = element("label",name), field = document.createElement("input");
    field.type = "checkbox";
    field.value = name.toLowerCase().replace(" ","_");
    label.prepend(field);
    $("allergens").append(label);
  }
  $("city").onchange = $("resetPin").onclick = resetPin;
  $("locate").onclick = () => {
    if (!navigator.geolocation) {
      $("message").textContent = "Location unavailable. Enter coordinates manually.";
      $("message").hidden = false;
      return;
    }
    $("locate").disabled = true;
    navigator.geolocation.getCurrentPosition(({coords}) => {
      $("lat").value = coords.latitude.toFixed(5);
      $("lng").value = coords.longitude.toFixed(5);
      $("locate").disabled = false;
      $("message").hidden = true;
      pinLabel();
    }, () => {
      $("locate").disabled = false;
      $("message").textContent = "Location unavailable. Enter coordinates or choose the city centre.";
      $("message").hidden = false;
    }, {timeout:10000});
  };
  $("lng").oninput = $("lat").oninput = pinLabel;
  $("identity").onsubmit = e => { e.preventDefault(); run(save); };
  $("filters").onsubmit = e => {e.preventDefault(); run(search);};
  $("edit").onclick = () => form("edit");
  $("switch").onclick = () => mode==="edit" ? run(enter) : form(mode==="login"?"signup":"login");
  $("logout").onclick = () => run(async()=>{await api("auth/logout","POST"); forget();});
  resetPin();
  form("signup");
  const res = await fetch("/api/profile",{headers:{"X-Twiggy-Client":"web"},cache:"no-store"});
  if (res.ok) await enter();
}
run(start);
