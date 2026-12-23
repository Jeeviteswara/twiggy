// Genie's page. Text from the server is always set with textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

let token = localStorage.getItem("twiggy_token");
let watching = null; // order id whose live updates we are following

// ---------- talking to the server ----------

async function request(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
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

function showCart(cart, { warnings = [], address, askYes = false } = {}) {
  const bill = $("bill");
  bill.replaceChildren(make("h2", "", cart.restaurant_name ?? "Your cart"));
  if (!cart.items.length) {
    bill.append(make("p", "", "Nothing here yet. Ask Genie for a dish and it will show up on this bill."));
    return;
  }
  bill.append(itemsTable(cart.items, cart.total));
  bill.append(make("p", "", `Arrives in about ${cart.eta_minutes} minutes`));
  if (address) bill.append(make("p", "", `To ${address}`));
  for (const warning of warnings) bill.append(make("p", "warning", warning));
  if (askYes) bill.append(yesButton("Yes, place the order"));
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

function yesButton(label) {
  const button = make("button", "primary", label);
  button.addEventListener("click", () => send("Yes"));
  return button;
}

const STAGES = { PLACED: "Order placed", ACCEPTED: "Accepted", PREPARING: "Being cooked", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };

function showOrder(order) {
  const bill = $("bill");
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
}

async function follow(order) {
  showOrder(order);
  if (watching === order.order_id || ["DELIVERED", "CANCELLED"].includes(order.status)) return;
  watching = order.order_id;
  let last = order.status;
  try {
    await listen(await request("GET", `/api/orders/${order.order_id}/events`), (update) => {
      if (watching !== order.order_id) return;
      showOrder(update);
      if (update.status !== last && STAGES[update.status]) {
        addMessage("genie", `${STAGES[update.status]}: your order from ${update.restaurant_name}.`);
      }
      last = update.status;
    });
  } catch { /* The connection dropped. Asking Genie "where is my order" picks it up again. */ }
  if (watching === order.order_id) watching = null;
}

// ---------- chat ----------

function addToChat(node) {
  $("messages").append(node);
  $("messages").scrollTop = $("messages").scrollHeight;
  return node;
}

function addMessage(from, text) {
  if (from === "genie") return addToChat(make("div", "from-genie", text));
  const row = make("div", "from-user");
  row.append(make("p", "", text));
  return addToChat(row);
}

function showStarters() {
  const box = make("div", "starters");
  box.append(make("h2", "", "What are you hungry for?"));
  for (const text of ["Something spicy under ₹300 in 30 minutes", "A light lunch, not too heavy", "Dosa for two", "Something nice"]) {
    const button = make("button", "", text);
    button.addEventListener("click", () => send(text));
    box.append(button);
  }
  addToChat(box);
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
  return filters.length ? `${label}: ${filters.join(", ")}` : label;
}

async function send(text) {
  const button = $("composer").querySelector("button");
  if (!text.trim() || button.disabled) return;
  button.disabled = true;
  document.querySelector(".starters")?.remove();
  document.querySelectorAll("#bill .primary").forEach((b) => b.remove()); // an old "yes" must not be reused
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
    cart(event) { watching = null; showCart(event.cart); },
    preview({ preview }) { showCart(preview, { warnings: preview.warnings, address: preview.address, askYes: true }); },
    confirm_again({ reasons }) {
      for (const reason of reasons) $("bill").append(make("p", "warning", reason));
      $("bill").append(yesButton("Yes, I’m sure"));
    },
    order(event) { follow(event.order); },
    error(event) { addToChat(make("div", "error", event.message)); },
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
  button.disabled = false;
  $("message").focus();
}

// ---------- account ----------

function fillProfile(container, profile = {}) {
  container.replaceChildren($("profile-template").content.cloneNode(true));
  for (const field of container.querySelectorAll("input, select")) {
    const value = profile[field.name];
    if (value !== undefined && value !== null) field.value = Array.isArray(value) ? value.join(", ") : value;
  }
}

function readForm(form) {
  const data = Object.fromEntries(new FormData(form));
  if ("allergens" in data) data.allergens = data.allergens.split(",").map((a) => a.trim()).filter(Boolean);
  if ("budget" in data) data.budget = data.budget ? Number(data.budget) : null;
  return data;
}

async function enter(newToken) {
  token = newToken;
  localStorage.setItem("twiggy_token", token);
  const [past, cart] = await Promise.all([api("GET", "/api/chat"), api("GET", "/api/cart")]);
  $("welcome").hidden = true;
  $("app").hidden = false;
  $("messages").replaceChildren();
  past.forEach((m) => addMessage(m.role === "user" ? "user" : "genie", m.text));
  if (!past.length) showStarters();
  showCart(cart);
  $("message").focus();
}

function logOut() {
  token = watching = null;
  localStorage.removeItem("twiggy_token");
  $("app").hidden = true;
  $("welcome").hidden = false;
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
  try {
    await enter((await api("POST", "/api/eval/token", { diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 })).token);
  } catch (error) { $("account-error").textContent = error.message; }
});

$("open-profile").addEventListener("click", async () => {
  try {
    fillProfile($("profile-fields"), await api("GET", "/api/profile"));
    $("profile-error").textContent = "";
    $("profile").showModal();
  } catch (error) { addToChat(make("div", "error", error.message)); }
});
$("close-profile").addEventListener("click", () => $("profile").close());
$("profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("PATCH", "/api/profile", readForm(event.target));
    $("profile").close();
  } catch (error) { $("profile-error").textContent = error.message; }
});

$("new-chat").addEventListener("click", async () => {
  try {
    await api("DELETE", "/api/chat");
    $("messages").replaceChildren();
    showStarters();
  } catch (error) { addToChat(make("div", "error", error.message)); }
});
$("log-out").addEventListener("click", logOut);
$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("message").value;
  if (!text.trim() || event.target.querySelector("button").disabled) return;
  $("message").value = "";
  send(text);
});

if (token) enter(token).catch(logOut);
else $("welcome").hidden = false;
