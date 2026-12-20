"use strict";

const cards = document.querySelector("#cards");
const search = document.querySelector("#search");
const filters = document.querySelectorAll(".filter");
const loginDialog = document.querySelector("#login-dialog");
const offerDialog = document.querySelector("#offer-dialog");
const requestDialog = document.querySelector("#request-dialog");
const dashboardDialog = document.querySelector("#dashboard-dialog");
const authButton = document.querySelector("#auth-open");
const dashboardLink = document.querySelector("#dashboard-link");
let listings = [];
let currentUser = null;
let selectedListing = null;
let activeCategory = "All";
let demoLoginEnabled = false;

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin"
  });
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    throw new Error("The server returned an unreadable response.");
  }
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status}).`);
  return payload;
}

function setMessage(id, message) {
  document.querySelector(`#${id}`).textContent = message;
}

function renderListings() {
  const query = search.value.trim().toLowerCase();
  const matches = listings.filter((listing) => {
    const matchesCategory = activeCategory === "All" || listing.category === activeCategory;
    const searchable = `${listing.name} ${listing.location} ${listing.skill} ${listing.want} ${listing.category}`.toLowerCase();
    return matchesCategory && searchable.includes(query);
  });

  cards.replaceChildren();
  if (matches.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = listings.length
      ? "No swaps found. Try another search or category."
      : "Loading skills...";
    cards.append(empty);
    return;
  }

  matches.forEach((listing) => {
    const article = document.createElement("article");
    article.className = "card";

    const top = document.createElement("div");
    top.className = "card-top";
    const person = document.createElement("div");
    person.className = "card-person";
    const avatar = document.createElement("span");
    avatar.className = "person-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = listing.avatar;
    const identity = document.createElement("span");
    const name = document.createElement("strong");
    name.textContent = listing.name;
    const location = document.createElement("small");
    location.textContent = listing.location;
    identity.append(name, location);
    person.append(avatar, identity);
    const rating = document.createElement("span");
    rating.className = "rating";
    rating.textContent = listing.user_id ? "★ NEW" : "★ 5.0";
    top.append(person, rating);

    const title = document.createElement("h3");
    title.textContent = listing.skill;
    const description = document.createElement("p");
    description.className = "card-description";
    description.textContent = listing.description;
    const label = document.createElement("div");
    label.className = "offer-label";
    label.textContent = "Can teach you";
    const offer = document.createElement("div");
    offer.className = "offer";
    const want = document.createElement("span");
    want.textContent = `Hoping to learn: ${listing.want}`;
    const emoji = document.createElement("span");
    emoji.setAttribute("aria-hidden", "true");
    emoji.textContent = listing.emoji;
    offer.append(want, emoji);

    const footer = document.createElement("div");
    footer.className = "card-footer";
    const category = document.createElement("span");
    category.textContent = listing.category;
    const action = document.createElement("button");
    action.type = "button";
    action.dataset.listingId = String(listing.id);
    if (currentUser && listing.user_id === currentUser.id) {
      action.disabled = true;
      action.textContent = "Your listing";
    } else {
      action.textContent = "Suggest a swap →";
    }
    footer.append(category, action);
    article.append(top, title, description, label, offer, footer);
    cards.append(article);
  });
}

async function loadListings() {
  try {
    const result = await api("/api/listings");
    listings = result.listings;
    renderListings();
  } catch (error) {
    cards.replaceChildren();
    const message = document.createElement("div");
    message.className = "empty-state";
    message.textContent = `Couldn't load skills: ${error.message}`;
    cards.append(message);
  }
}

function updateSignedInInterface() {
  dashboardLink.hidden = !currentUser;
  authButton.textContent = currentUser ? "Offer a skill" : "Sign in";
  if (listings.length) renderListings();
}

function showRequestForm(listing) {
  selectedListing = listing;
  setMessage("request-error", "");
  document.querySelector("#request-description").textContent =
    `You're asking ${listing.name} about “${listing.skill}.”`;
  document.querySelector("#request-form").reset();
  requestDialog.showModal();
}

function setAuthMode(mode) {
  const isLogin = mode === "login";
  document.querySelector("#login-form").hidden = !isLogin;
  document.querySelector("#register-form").hidden = isLogin;
  document.querySelector("#demo-info").hidden = !isLogin || !demoLoginEnabled;
  document.querySelector("#login-title").textContent = isLogin ? "Welcome back." : "Join the community.";
  document.querySelector("#login-dialog .dialog-header p").textContent = isLogin
    ? "Sign in to ask for a swap or share something you know."
    : "Create an account to share skills with your community.";
  document.querySelectorAll("[data-auth-mode]").forEach((tab) => {
    const selected = tab.dataset.authMode === mode;
    tab.classList.toggle("active", selected);
    tab.setAttribute("aria-selected", String(selected));
  });
  setMessage("login-error", "");
  setMessage("register-error", "");
}

async function renderDashboard() {
  const requestList = document.querySelector("#request-list");
  requestList.replaceChildren();
  try {
    const dashboard = await api("/api/dashboard");
    currentUser = dashboard.user;
    updateSignedInInterface();
    document.querySelector("#dashboard-greeting").textContent =
      `Hi, ${currentUser.name}. Here's what you're sharing.`;
    document.querySelector("#swap-count").textContent = String(dashboard.requests.length);
    document.querySelector("#skill-count").textContent = String(dashboard.skills_count);

    if (dashboard.requests.length === 0) {
      const empty = document.createElement("div");
      empty.className = "dashboard-empty";
      empty.textContent = "No requests yet. Find a skill you like and suggest a swap.";
      requestList.append(empty);
      return;
    }

    dashboard.requests.forEach((request) => {
      const item = document.createElement("div");
      item.className = "request-item";
      const details = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = request.skill;
      const subtitle = document.createElement("small");
      subtitle.textContent = request.direction === "sent"
        ? `To ${request.listing_owner_name} · You offer ${request.offered_skill} · ${request.note}`
        : `From ${request.requester_name} · Offers ${request.offered_skill} · ${request.note}`;
      details.append(title, subtitle);
      const actions = document.createElement("div");
      actions.className = "request-actions";
      const status = document.createElement("span");
      status.className = "request-status";
      status.textContent = request.status.toUpperCase();
      actions.append(status);

      if (request.status === "pending" && request.direction === "received") {
        ["accepted", "declined"].forEach((nextStatus) => {
          const button = document.createElement("button");
          button.className = "request-action";
          button.type = "button";
          button.dataset.requestId = String(request.id);
          button.dataset.status = nextStatus;
          button.textContent = nextStatus === "accepted" ? "Accept" : "Decline";
          actions.append(button);
        });
      } else if (request.status === "pending" && request.direction === "sent") {
        const button = document.createElement("button");
        button.className = "request-action";
        button.type = "button";
        button.dataset.requestId = String(request.id);
        button.dataset.status = "cancel";
        button.textContent = "Cancel";
        actions.append(button);
      }

      item.append(details, actions);
      requestList.append(item);
    });
  } catch (error) {
    const message = document.createElement("div");
    message.className = "dashboard-empty";
    message.textContent = `Couldn't load your swaps: ${error.message}`;
    requestList.append(message);
  }
}

async function initialize() {
  try {
    const config = await api("/api/config");
    demoLoginEnabled = config.demo_login_enabled === true;
    if (demoLoginEnabled) {
      document.querySelector("#demo-email").textContent = config.demo_email;
      document.querySelector("#demo-password").textContent = config.demo_password;
    }
    setAuthMode(document.querySelector("#register-form").hidden ? "login" : "register");
    const result = await api("/api/me");
    currentUser = result.user;
  } catch (error) {
    currentUser = null;
    cards.replaceChildren();
    const message = document.createElement("div");
    message.className = "empty-state";
    message.textContent = `Couldn't connect to the server: ${error.message}`;
    cards.append(message);
  }
  updateSignedInInterface();
  await loadListings();
}

filters.forEach((button) => {
  button.addEventListener("click", () => {
    activeCategory = button.dataset.category;
    filters.forEach((filter) => filter.classList.toggle("active", filter === button));
    renderListings();
  });
});

search.addEventListener("input", renderListings);

authButton.addEventListener("click", () => {
  if (currentUser) {
    setMessage("offer-error", "");
    document.querySelector("#offer-form").reset();
    offerDialog.showModal();
  } else {
    setAuthMode("login");
    loginDialog.showModal();
  }
});

document.querySelector("#join-button").addEventListener("click", () => {
  if (currentUser) {
    setMessage("offer-error", "");
    document.querySelector("#offer-form").reset();
    offerDialog.showModal();
  } else {
    setAuthMode("login");
    loginDialog.showModal();
  }
});

document.querySelectorAll("[data-auth-mode]").forEach((tab) => {
  tab.addEventListener("click", () => setAuthMode(tab.dataset.authMode));
});

document.querySelector("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  setMessage("login-error", "");
  try {
    const result = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({
        email: document.querySelector("#login-email").value.trim(),
        password: document.querySelector("#login-password").value
      })
    });
    currentUser = result.user;
    updateSignedInInterface();
    loginDialog.close();
    form.reset();
    if (selectedListing) showRequestForm(selectedListing);
  } catch (error) {
    setMessage("login-error", error.message);
  }
});

document.querySelector("#register-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  setMessage("register-error", "");
  const formData = new FormData(form);
  try {
    const result = await api("/api/register", {
      method: "POST",
      body: JSON.stringify({
        name: formData.get("name"),
        email: formData.get("email"),
        password: formData.get("password")
      })
    });
    currentUser = result.user;
    updateSignedInInterface();
    loginDialog.close();
    form.reset();
    await loadListings();
    if (selectedListing) showRequestForm(selectedListing);
  } catch (error) {
    setMessage("register-error", error.message);
  }
});

cards.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-listing-id]");
  if (!button) return;
  const listing = listings.find((item) => item.id === Number(button.dataset.listingId));
  if (!listing) return;
  if (!currentUser) {
    selectedListing = listing;
    setAuthMode("login");
    loginDialog.showModal();
    return;
  }
  showRequestForm(listing);
});

document.querySelector("#request-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!selectedListing || !currentUser) return;
  setMessage("request-error", "");
  const formData = new FormData(form);
  try {
    await api("/api/requests", {
      method: "POST",
      body: JSON.stringify({
        listing_id: selectedListing.id,
        offered_skill: formData.get("offer"),
        note: formData.get("note")
      })
    });
    selectedListing = null;
    form.reset();
    requestDialog.close();
    dashboardDialog.showModal();
    await renderDashboard();
  } catch (error) {
    setMessage("request-error", error.message);
  }
});

document.querySelector("#offer-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!currentUser) return;
  setMessage("offer-error", "");
  const formData = new FormData(form);
  try {
    await api("/api/listings", {
      method: "POST",
      body: JSON.stringify({
        skill: formData.get("skill"),
        category: formData.get("category"),
        want: formData.get("want"),
        description: formData.get("description")
      })
    });
    form.reset();
    offerDialog.close();
    activeCategory = "All";
    filters.forEach((filter) => filter.classList.toggle("active", filter.dataset.category === "All"));
    search.value = "";
    await loadListings();
    document.querySelector("#discover").scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    setMessage("offer-error", error.message);
  }
});

dashboardLink.addEventListener("click", async (event) => {
  event.preventDefault();
  dashboardDialog.showModal();
  await renderDashboard();
});

document.querySelector("#request-list").addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-request-id]");
  if (!button) return;
  button.disabled = true;
  try {
    if (button.dataset.status === "cancel") {
      await api(`/api/requests/${button.dataset.requestId}`, { method: "DELETE" });
    } else {
      await api(`/api/requests/${button.dataset.requestId}/respond`, {
        method: "PATCH",
        body: JSON.stringify({ status: button.dataset.status })
      });
    }
    await renderDashboard();
  } catch (error) {
    button.disabled = false;
    const message = document.createElement("div");
    message.className = "dashboard-empty";
    message.textContent = error.message;
    document.querySelector("#request-list").prepend(message);
  }
});

document.querySelector("#sign-out").addEventListener("click", async () => {
  const button = document.querySelector("#sign-out");
  button.disabled = true;
  try {
    await api("/api/logout", { method: "POST", body: "{}" });
    currentUser = null;
    selectedListing = null;
    updateSignedInInterface();
    dashboardDialog.close();
  } catch (error) {
    setMessage("dashboard-greeting", `Couldn't sign out: ${error.message}`);
  } finally {
    button.disabled = false;
  }
});

document.querySelectorAll("[data-close]").forEach((button) => {
  button.addEventListener("click", () => button.closest("dialog").close());
});

document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
});

initialize();
window.setInterval(async () => {
  await loadListings();
  if (dashboardDialog.open && currentUser) await renderDashboard();
}, 15_000);
