// The order log. Names and addresses are typed by customers, so everything is set with textContent.
const $ = (id) => document.getElementById(id);
const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const EVENTS = {
  PLACED: "Order placed", ACCEPTED: "Accepted", PREPARING: "Being cooked", OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered", CANCELLED: "Cancelled", RECEIVED: "Customer confirmed",
};
const REFRESH_SECONDS = 10;

// Kept only until the tab is closed.
let key = sessionStorage.getItem("twiggy_admin_key");
let orders = [];
const opened = new Set(); // orders whose log is open, so a refresh does not close it

const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", second: "2-digit" });
const day = (seconds) => new Date(seconds * 1000).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

async function load() {
  const response = await fetch("/api/admin/orders", { headers: { Authorization: `Bearer ${key}` } });
  if (response.ok) return (await response.json()).orders;
  const { error } = await response.json().catch(() => ({}));
  throw Object.assign(new Error(error?.message ?? "The order log could not be loaded."), { locked: [401, 404].includes(response.status) });
}

function matches(order, { search, status, accounts }) {
  if (accounts && !order.has_account) return false;
  const delivered = order.status === "DELIVERED";
  if (status === "ACTIVE" && (delivered || order.status === "CANCELLED")) return false;
  if (status === "WAITING" && (!delivered || order.received_at)) return false;
  if (status === "RECEIVED" && !order.received_at) return false;
  if (status === "CANCELLED" && order.status !== "CANCELLED") return false;
  const text = [order.order_id, order.customer, order.from.id, order.from.name, order.from.city, order.to.address,
    ...order.items.map((i) => i.name)].join(" ").toLowerCase();
  return search.toLowerCase().split(/\s+/).every((word) => text.includes(word));
}

function withNote(text, note) {
  const box = make("div", "", text);
  box.append(make("small", "", note));
  return box;
}

function statusCell(order) {
  const box = make("details");
  box.open = opened.has(order.order_id);
  box.addEventListener("toggle", () => (box.open ? opened.add(order.order_id) : opened.delete(order.order_id)));
  const log = make("ol");
  for (const { event, at } of order.log) log.append(make("li", "", `${clock(at)}  ${EVENTS[event]}`));
  box.append(make("summary", "", EVENTS[order.status]), log);
  return box;
}

function confirmedCell(order) {
  if (order.received_at) return make("span", "yes", `Yes, ${clock(order.received_at)}`);
  if (order.status === "DELIVERED") return make("span", "waiting", "Not yet");
  return make("span", "", order.status === "CANCELLED" ? "Cancelled" : "Not delivered yet");
}

function show() {
  const form = new FormData($("filters"));
  const filters = { search: form.get("search").trim(), status: form.get("status"), accounts: form.has("accounts") };
  const shown = orders.filter((order) => matches(order, filters));
  const count = (test) => shown.filter(test).length;
  $("summary").textContent = shown.length
    ? `${shown.length} orders: ${count((o) => !["DELIVERED", "CANCELLED"].includes(o.status))} in progress, `
      + `${count((o) => o.status === "DELIVERED")} delivered, ${count((o) => o.received_at)} confirmed by the customer, `
      + `${count((o) => o.status === "CANCELLED")} cancelled.`
    : orders.length ? "No orders match these filters." : "No orders yet. They will appear here as they are placed.";

  $("rows").replaceChildren(...shown.map((order) => {
    const row = make("tr", `is-${order.status}`);
    const items = make("ul");
    for (const { quantity, name } of order.items) items.append(make("li", "", `${quantity} × ${name}`));
    items.append(make("small", "", order.order_id));
    const cells = [
      withNote(clock(order.placed_at), day(order.placed_at)),
      withNote(order.customer, order.has_account ? "Account" : "Guest or test"),
      withNote(order.from.name, `${order.from.city}, ${order.from.id}`),
      withNote(order.to.address, order.to.city),
      items, make("span", "", `₹${order.total}`), statusCell(order), confirmedCell(order),
    ];
    for (const cell of cells) row.insertCell().append(cell);
    return row;
  }));
}

function lock(message = "") {
  key = null;
  orders = [];
  sessionStorage.removeItem("twiggy_admin_key");
  $("rows").replaceChildren();
  $("log").hidden = true;
  $("unlock").hidden = false;
  $("unlock-error").textContent = message;
  $("key").focus();
}

async function refresh() {
  if (!key) return;
  try {
    orders = await load();
    if (!key) return; // locked while the answer was on its way
    sessionStorage.setItem("twiggy_admin_key", key);
    $("unlock").hidden = true;
    $("log").hidden = false;
    $("log-error").textContent = "";
    show();
  } catch (error) {
    if (error.locked || $("log").hidden) lock(error.message);
    else $("log-error").textContent = "The latest orders could not be loaded. Trying again soon.";
  }
}

$("unlock").addEventListener("submit", (event) => {
  event.preventDefault();
  key = $("key").value.trim();
  $("key").value = "";
  refresh();
});
$("lock").addEventListener("click", () => lock());
$("filters").addEventListener("input", show);
$("filters").addEventListener("submit", (event) => event.preventDefault());

// Only while someone is looking, so an open tab does not keep the database busy.
setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_SECONDS * 1000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

if (key) refresh();
else lock();
