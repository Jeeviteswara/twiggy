// Genie's page. Text from the server is always set with textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

// Kept for this tab only: a refresh keeps you in, but opening the site again asks you to log in.
let token = sessionStorage.getItem("twiggy_token");
localStorage.removeItem("twiggy_token"); // earlier versions kept it here for good
let watching = null; // order id whose live updates we are following
let profile = null;
let shownCart = null; // the cart on the bill, or null while the bill shows an order
let shownOrder = null; // the order on the bill, or null while it shows a cart

// ---------- talking to the server ----------

async function request(method, path, body, timeout) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
    signal: timeout && AbortSignal.timeout(timeout),
  });
  if (response.ok) return response;
  const { error } = await response.json().catch(() => ({}));
  if (response.status === 401 && token) logOut();
  throw new Error(error?.message ?? "Twiggy didn’t respond. Try again.");
}
const api = async (...args) => (await request(...args)).json();

/** Calls onEvent for each server-sent event. (EventSource can't send our Authorization header.) */
async function listen(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const events = buffer.split("\n\n");
    buffer = events.pop();
    for (const event of events) onEvent(JSON.parse(event.slice("data: ".length)));
  }
}

// ---------- the bill ----------

let printed = ""; // what the paper shows, so it only prints out again when that changes

function printBill(what) {
  if (what === printed) return;
  printed = what;
  $("bill").classList.remove("printing");
  void $("bill").offsetWidth; // makes the browser start the animation from the beginning
  $("bill").classList.add("printing");
}

function showCart(cart, { warnings = [], address, askYes = false } = {}) {
  const bill = $("bill");
  shownCart = cart;
  shownOrder = null;
  printBill(JSON.stringify([cart.items, askYes]));
  bill.replaceChildren(make("h2", "", cart.restaurant_name ?? "Your cart"));
  if (!cart.items.length) {
    bill.append(make("p", "", "Nothing here yet. Ask Genie for a dish and it will show up on this bill."));
    return;
  }
  bill.append(itemsTable(cart.items, cart.total));
  const from = profile && !profile.exact_location ? `, measured from the centre of ${profile.city}` : "";
  bill.append(make("p", "", `Arrives in about ${cart.eta_minutes} minutes${from}`));
  if (address) bill.append(make("p", "", `To ${address}`));
  for (const warning of warnings) bill.append(make("p", "warning", warning));
  bill.append(askYes ? sayButton("Yes, place the order", "Yes") : sayButton("Review and order", "Review my order"));
  const empty = make("button", "link", "Empty cart");
  empty.addEventListener("click", async () => {
    try { showCart(await api("DELETE", "/api/cart")); } catch (error) { showError(error); }
  });
  bill.append(empty);
}

function itemsTable(items, total) {
  const table = make("table");
  for (const item of items) {
    const row = table.insertRow();
    row.insertCell().textContent = `${item.quantity} × ${item.name}`;
    row.insertCell().textContent = `₹${item.line_total}`;
  }
  const last = table.insertRow();
  last.className = "total";
  last.insertCell().textContent = "Total";
  last.insertCell().textContent = `₹${total}`;
  return table;
}

/** A button that says something to Genie, so it goes through the same checks as typing it. */
function sayButton(label, message) {
  const button = make("button", "btn primary", label);
  button.addEventListener("click", () => send(message));
  return button;
}

const STAGES = { PLACED: "Order placed", ACCEPTED: "Accepted", PREPARING: "Being cooked", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };
const NEWS = {
  ACCEPTED: (place) => `${place} has accepted your order.`,
  PREPARING: (place) => `${place} is cooking your food now.`,
  OUT_FOR_DELIVERY: (place) => `Your food has left ${place} and is on its way.`,
  DELIVERED: () => "Your order has been delivered. Please confirm on the bill once you have it.",
};

function showOrder(order) {
  const bill = $("bill");
  shownCart = null;
  shownOrder = order;
  printBill(order.order_id);
  bill.replaceChildren(make("h2", "", order.restaurant_name));
  if (order.status === "CANCELLED") bill.append(make("p", "warning", "Cancelled"));
  else {
    const stages = make("ol", "stages");
    const reached = Object.keys(STAGES).indexOf(order.status);
    Object.values(STAGES).forEach((label, i) =>
      stages.append(make("li", i === reached ? "reached current" : i < reached ? "reached" : "", label)));
    bill.append(stages);
  }
  bill.append(itemsTable(order.items, order.total), make("p", "", `To ${order.address}`));
  if (order.received) bill.append(make("p", "warning", "You confirmed that you received this order."));
  else if (order.status === "DELIVERED") {
    bill.append(receivedButton(order, (confirmed) => {
      showOrder(confirmed);
      addMessage("genie", "Thanks for confirming. Enjoy your meal!");
    }, showError));
  }
}

/** Shown once the order is delivered, for the customer to confirm it really arrived. */
function receivedButton(order, onConfirmed, onError) {
  const button = make("button", "btn primary", "I’ve received my order");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      onConfirmed(await api("POST", `/api/orders/${order.order_id}/received`));
    } catch (error) {
      button.disabled = false;
      onError(error);
    }
  });
  return button;
}

async function follow(order) {
  if (order.status === "DELIVERED" && order.received === undefined) {
    // Orders that come through the chat don't say whether the customer confirmed them.
    order = await api("GET", `/api/orders/${order.order_id}`).catch(() => order);
  }
  showOrder(order);
  if (watching === order.order_id || ["DELIVERED", "CANCELLED"].includes(order.status)) return;
  watching = order.order_id;
  let last = order.status;
  try {
    await listen(await request("GET", `/api/orders/${order.order_id}/events`), (update) => {
      if (watching !== order.order_id) return;
      showOrder(update);
      if (update.status !== last && NEWS[update.status]) addMessage("genie", NEWS[update.status](update.restaurant_name));
      last = update.status;
    });
  } catch { /* The connection dropped. Asking Genie "where is my order" picks it up again. */ }
  if (watching === order.order_id) watching = null;
}

// ---------- my orders ----------

let ordersTimer = null; // set while the orders page is open
let ordersShown = "";

function pastOrder(order) {
  const row = make("li", "card past");
  const when = new Date(order.placed_at * 1000).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
  const state = order.status === "CANCELLED" ? "Cancelled" : order.received ? "Received" : STAGES[order.status];
  row.append(
    make("h3", "", order.restaurant_name),
    make("span", "price", `₹${order.total}`),
    make("p", "when", when),
    make("span", `state is-${order.status}`, state),
    make("p", "", order.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")),
    make("p", "", `To ${order.address}`));
  if (order.status === "DELIVERED" && !order.received) {
    row.append(receivedButton(order, (confirmed) => {
      if (shownOrder?.order_id === confirmed.order_id) showOrder(confirmed);
      refreshOrders();
    }, (error) => { $("orders-note").textContent = error.message; }));
  } else if (!["DELIVERED", "CANCELLED"].includes(order.status)) {
    const track = make("button", "btn", "Track this order");
    track.addEventListener("click", () => { showOrders(false); follow(order); });
    row.append(track);
  }
  return row;
}

async function refreshOrders() {
  const asked = token;
  try {
    const list = await api("GET", "/api/orders");
    if (token !== asked || !ordersTimer) return; // logged out or closed while waiting
    $("orders-note").textContent = !list.length ? "No orders yet. Ask Genie for something to eat."
      : list.length === 20 ? "Your latest 20 orders, newest first." : "Newest first.";
    const now = JSON.stringify(list);
    if (now === ordersShown) return; // nothing changed, so leave the page alone
    ordersShown = now;
    $("orders-list").replaceChildren(...list.map(pastOrder));
  } catch (error) {
    if (token === asked) $("orders-note").textContent = error.message;
  }
}

/** Swaps the chat and the bill for the list of orders, or back. */
function showOrders(open) {
  clearInterval(ordersTimer);
  ordersTimer = null;
  ordersShown = "";
  $("orders-list").replaceChildren();
  $("orders").hidden = !open;
  document.querySelector(".chat").hidden = $("bill-slot").hidden = open;
  $("open-orders").setAttribute("aria-expanded", open);
  $("open-orders").textContent = open ? "Back to chat" : "My orders";
  if (!open) return;
  $("orders-note").textContent = "Loading your orders";
  ordersTimer = setInterval(() => { if (!document.hidden) refreshOrders(); }, 10000);
  refreshOrders();
  $("orders-title").focus();
}
$("open-orders").addEventListener("click", () => showOrders($("orders").hidden));

// ---------- chat ----------

function addToChat(node) {
  if ($("messages").lastChild !== node) $("messages").append(node); // moving a node restarts its animation
  $("messages").scrollTop = $("messages").scrollHeight;
  return node;
}

function addMessage(from, text) {
  if (from === "genie") return addToChat(make("div", "from-genie", text));
  const row = make("div", "from-user");
  row.append(make("p", "", text));
  return addToChat(row);
}

const showError = (error) => addToChat(make("div", "error", error.message));

/** Ideas that fit the time of day where the user is. */
function ideas() {
  const hour = new Date().getHours();
  if (hour >= 5 && hour < 11) return ["Idli for breakfast", "A masala dosa, not too spicy"];
  if (hour >= 11 && hour < 16) return ["A light lunch under ₹300", "Something spicy under ₹300 in 30 minutes"];
  if (hour >= 16 && hour < 19) return ["An evening snack under ₹150", "Pani puri for two"];
  return ["Something spicy under ₹300 in 30 minutes", "Biryani for two"];
}

async function showStarters() {
  const box = make("div", "starters");
  box.append(make("h2", "", "What are you hungry for?"));
  const offer = (label, message = label) => {
    const button = make("button", "", label);
    button.addEventListener("click", () => send(message));
    return button;
  };
  for (const text of [...ideas(), "Kuch teekha khana hai", "Something nice"]) box.append(offer(text));
  addToChat(box);
  const [usual] = await api("GET", "/api/orders/usual").catch(() => []);
  if (usual) {
    const items = usual.items.map((i) => `${i.quantity} × ${i.name}`).join(", ");
    box.querySelector("h2").after(offer(`Your usual: ${items} from ${usual.restaurant_name}`, "My usual, please"));
  }
}

const DOING = {
  search_restaurants: "Searching restaurants", get_menu: "Reading the menu", add_to_cart: "Updating your cart",
  view_cart: "Checking your cart", preview_order: "Preparing the bill", place_order: "Placing the order",
  track_order: "Checking your order", cancel_order: "Cancelling the order",
};

function describe({ name, arguments: args = {} }) {
  const label = DOING[name] ?? name;
  if (name !== "search_restaurants") return label;
  const filters = [args.query, args.cuisine, args.max_price && `up to ₹${args.max_price}`,
    args.max_eta_minutes && `within ${args.max_eta_minutes} min`, args.min_spice && "spicy"].filter(Boolean);
  return filters.length ? `${label}: ${[...new Set(filters)].join(", ")}` : label;
}

async function send(text, { spoken = false } = {}) {
  const button = $("send");
  if (!text.trim() || button.disabled) return;
  button.disabled = true;
  document.body.classList.add("busy");
  document.querySelector(".starters")?.remove();
  document.querySelectorAll("#bill button").forEach((b) => b.remove()); // an old "yes" must not be reused
  stopTalking();
  let billChanged = false;
  addMessage("user", text);
  let reply = null, trace = null, step = null;
  const thinking = addToChat(make("ul", "trace"));
  thinking.append(make("li", "running", "Thinking"));

  const on = {
    text(event) {
      reply ??= addMessage("genie", "");
      reply.textContent += event.text;
      addToChat(reply);
      trace = null;
    },
    tool(event) {
      if (event.state === "running") {
        trace ??= addToChat(make("ul", "trace"));
        step = make("li", "running", describe(event));
        trace.append(step);
        reply = null;
      } else {
        step.className = event.state;
        step.textContent += event.state === "done" ? `. ${event.summary}` : `. Stopped: ${event.message}`;
      }
    },
    cart(event) { watching = null; billChanged = true; showCart(event.cart); },
    preview({ preview }) {
      billChanged = true;
      showCart(preview, { warnings: preview.warnings, address: preview.address, askYes: true });
    },
    confirm_again({ reasons }) {
      billChanged = true;
      for (const reason of reasons) $("bill").append(make("p", "warning", reason));
      $("bill").append(sayButton("Yes, I’m sure", "Yes"));
    },
    order(event) { billChanged = true; follow(event.order); },
    error: showError,
    restart() { reply?.remove(); reply = null; },
    waiting(event) { thinking.firstChild.textContent = event.message; },
    done() {},
  };
  try {
    await listen(await request("POST", "/api/chat", { message: text }), (event) => {
      on[event.type]?.(event);
      // Keep "Thinking" at the bottom until Genie starts writing.
      if (event.type === "text" || event.type === "done") thinking.remove();
      else {
        if (event.type !== "waiting") thinking.firstChild.textContent = "Thinking";
        addToChat(thinking);
      }
    });
  } catch (error) {
    on.error(error);
  }
  thinking.remove();
  if (!billChanged && shownCart) showCart(shownCart); // bring the buttons back
  else if (!billChanged && shownOrder) showOrder(shownOrder);
  if (spoken && reply) talk(reply.textContent);
  button.disabled = false;
  document.body.classList.remove("busy");
  $("message").focus();
}

// ---------- voice ----------
// The browser turns speech into text and back. What was heard goes to Genie like typed text,
// so ordering still needs the bill and a yes.

const SpeechRecognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
let speech = null; // the microphone session that is open now, if any

function stopTalking() { window.speechSynthesis?.cancel(); }

function talk(text) {
  if (!window.speechSynthesis) return;
  const words = new SpeechSynthesisUtterance(text.replace(/₹\s?(\d+(?:,\d+)*)/g, "$1 rupees").replace(/ETA/g, "delivery time"));
  words.lang = $("voice-language").value;
  words.voice = speechSynthesis.getVoices().find((v) => v.lang.replace("_", "-") === words.lang) ?? null;
  speechSynthesis.speak(words);
}

function showListening(on) {
  $("mic").setAttribute("aria-pressed", on);
  document.body.classList.toggle("listening", on);
  $("mic").textContent = on ? "Listening" : "Speak";
}

const SPEECH_PROBLEMS = {
  "not-allowed": "The microphone is blocked. Allow it in your browser’s address bar, then try again.",
  "service-not-allowed": "This browser doesn’t allow speech recognition here. Try Chrome, or type instead.",
  "audio-capture": "No microphone was found.",
  "language-not-supported": "This browser can’t listen in that language. Choose the other one, or type instead.",
  network: "Your browser’s speech service can’t be reached. Please type instead.",
};
const NOT_HEARD = "I didn’t hear anything. Press Speak and try again.";

/** Listen for one sentence. Each press gets a new session: browsers can refuse to restart an old one. */
function startListening() {
  const session = new SpeechRecognition();
  let finished = false; // a sentence was sent, or a problem was shown
  const finish = (problem) => {
    if (speech === session) { speech = null; showListening(false); }
    if (problem && !finished) showError({ message: problem });
    finished = true;
  };
  session.lang = $("voice-language").value;
  session.interimResults = true;
  session.addEventListener("result", (event) => {
    if (finished) return;
    const heard = [...event.results].map((r) => r[0].transcript).join("");
    $("message").value = heard;
    if (!event.results[event.results.length - 1].isFinal) return;
    finish();
    session.stop();
    $("message").value = "";
    send(heard, { spoken: true });
  });
  session.addEventListener("error", ({ error }) => finish(SPEECH_PROBLEMS[error] ?? NOT_HEARD));
  session.addEventListener("end", () => finish(NOT_HEARD));
  session.cancel = () => { finished = true; session.abort(); finish(); };

  speech = session;
  showListening(true);
  try {
    session.start();
  } catch {
    finish("The microphone could not start. Wait a moment, then press Speak again.");
  }
}

if (SpeechRecognition) {
  $("voice").hidden = false;
  $("mic").addEventListener("click", () => {
    if (speech) { speech.cancel(); $("message").value = ""; return; }
    if ($("send").disabled) return;
    stopTalking(); // or Genie would hear itself
    startListening();
  });
}

// ---------- account ----------

function showLocation(container) {
  const [lat, lng] = ["lat", "lng"].map((name) => container.querySelector(`[name=${name}]`).value);
  const known = lat !== "" && lng !== "";
  container.querySelector("[data-location-status]").textContent = known
    ? "Delivery times are measured from your location."
    : "Delivery times are measured from the city centre.";
  container.querySelector("[data-unlocate]").hidden = !known;
}

function setLocation(container, lat = "", lng = "") {
  container.querySelector("[name=lat]").value = lat;
  container.querySelector("[name=lng]").value = lng;
  showLocation(container);
}

function locate(container) {
  const status = container.querySelector("[data-location-status]");
  if (!navigator.geolocation) { status.textContent = "This browser can’t share a location."; return; }
  status.textContent = "Finding you";
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => setLocation(container, coords.latitude.toFixed(5), coords.longitude.toFixed(5)),
    () => { status.textContent = "Location is blocked or unavailable. Delivery times will use the city centre."; },
    { timeout: 15000 });
}

function fillProfile(container, profile = {}) {
  container.replaceChildren($("profile-template").content.cloneNode(true));
  for (const field of container.querySelectorAll("input, select")) {
    const value = profile[field.name];
    if (["lat", "lng"].includes(field.name) && !profile.exact_location) continue;
    if (value !== undefined && value !== null) field.value = Array.isArray(value) ? value.join(", ") : value;
  }
  container.querySelector("[data-locate]").addEventListener("click", () => locate(container));
  container.querySelector("[data-unlocate]").addEventListener("click", () => setLocation(container));
  container.querySelector("[name=city]").addEventListener("change", () => setLocation(container));
  showLocation(container);
}

function readForm(form) {
  const data = Object.fromEntries(new FormData(form));
  if ("allergens" in data) data.allergens = data.allergens.split(",").map((a) => a.trim()).filter(Boolean);
  for (const key of ["lat", "lng"]) if (key in data) data[key] = data[key] ? Number(data[key]) : null;
  if ("budget" in data) data.budget = data.budget ? Number(data.budget) : null;
  return data;
}

/** Shows a message while work runs, because the database can take a few seconds to wake up. */
async function whileOpening(work) {
  const note = $("opening");
  note.textContent = "Opening your chat";
  note.hidden = false;
  const late = setTimeout(() => { note.textContent = "Still opening. The database is waking up."; }, 6000);
  try { return await work; } finally { clearTimeout(late); note.hidden = true; }
}

async function enter(newToken) {
  token = newToken;
  sessionStorage.setItem("twiggy_token", token);
  const [past, cart, [latest], me] = await whileOpening(Promise.all(
    ["/api/chat", "/api/cart", "/api/orders", "/api/profile"].map((path) => api("GET", path, undefined, 25000))));
  profile = me;
  $("welcome").hidden = true;
  $("app").hidden = false;
  $("messages").replaceChildren();
  $("messages").classList.remove("live"); // old messages are simply there, only new ones move
  past.forEach((m) => addMessage(m.role === "user" ? "user" : "genie", m.text));
  if (!past.length) showStarters();
  $("messages").classList.add("live");
  showCart(cart);
  // After a refresh, pick up an order that is on its way, or arrived today and is not confirmed yet.
  const today = latest && Date.now() / 1000 - latest.placed_at < 24 * 3600;
  if (!cart.items.length && today && latest.status !== "CANCELLED" && !latest.received) follow(latest);
  $("message").focus();
}

function logOut() {
  token = watching = profile = shownCart = shownOrder = null;
  stopTalking();
  speech?.cancel();
  sessionStorage.removeItem("twiggy_token");
  showOrders(false);
  $("app").hidden = true;
  $("welcome").hidden = false;
  scrollTo(0, 0);
}

let signingUp = false;
$("account-switch").addEventListener("click", () => {
  signingUp = !signingUp;
  $("account-title").textContent = $("account-submit").textContent = signingUp ? "Create account" : "Log in";
  $("account-switch").textContent = signingUp ? "Log in instead" : "Create an account instead";
  $("account-error").textContent = "";
  $("signup-fields").hidden = !signingUp;
  if (signingUp) fillProfile($("signup-fields"));
  else $("signup-fields").replaceChildren();
});

$("account").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("account-error").textContent = "";
  try {
    await enter((await api("POST", signingUp ? "/api/signup" : "/api/login", readForm(event.target))).token);
  } catch (error) { $("account-error").textContent = error.message; }
});

$("guest").addEventListener("click", async () => {
  $("guest-error").textContent = "";
  try {
    await enter((await api("POST", "/api/eval/token", { diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 })).token);
  } catch (error) {
    $("guest-error").textContent = error.message;
  }
});

$("open-profile").addEventListener("click", async () => {
  try {
    profile = await api("GET", "/api/profile");
    fillProfile($("profile-fields"), profile);
    $("profile-error").textContent = "";
    $("profile").showModal();
  } catch (error) { showError(error); }
});
$("close-profile").addEventListener("click", () => $("profile").close());
$("profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    profile = await api("PATCH", "/api/profile", readForm(event.target));
    $("profile").close();
    if (shownCart) showCart(await api("GET", "/api/cart")); // the delivery time may have changed
  } catch (error) { $("profile-error").textContent = error.message; }
});

$("new-chat").addEventListener("click", async () => {
  showOrders(false);
  try {
    await api("DELETE", "/api/chat");
    $("messages").replaceChildren();
    showStarters();
    if (shownCart) showCart(shownCart);
  } catch (error) { showError(error); }
});
$("log-out").addEventListener("click", logOut);
$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("message").value;
  if (!text.trim() || $("send").disabled) return;
  $("message").value = "";
  send(text);
});

if (token) enter(token).catch(() => {
  logOut();
  $("guest-error").textContent = "Your last chat couldn’t be opened. Log in again, or start a new one.";
});
else $("welcome").hidden = false;
