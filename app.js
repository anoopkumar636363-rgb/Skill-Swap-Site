"use strict";

const cards = document.querySelector("#cards");
const search = document.querySelector("#search");
const filters = document.querySelectorAll(".filter");
const loginDialog = document.querySelector("#login-dialog");
const offerDialog = document.querySelector("#offer-dialog");
const requestDialog = document.querySelector("#request-dialog");
const dashboardDialog = document.querySelector("#dashboard-dialog");
const conversationDialog = document.querySelector("#conversation-dialog");
const scheduleDialog = document.querySelector("#schedule-dialog");
const authButton = document.querySelector("#auth-open");
const dashboardLink = document.querySelector("#dashboard-link");
const inboxLink = document.querySelector("#inbox-link");
let listings = [];
let currentUser = null;
let selectedListing = null;
let activeConversationId = null;
let refreshingConversation = false;
let activeDashboardView = "profile";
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
  inboxLink.hidden = !currentUser;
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

async function renderDashboard(view = activeDashboardView) {
  activeDashboardView = view;
  const requestList = document.querySelector("#request-list");
  requestList.replaceChildren();
  try {
    const dashboard = await api("/api/dashboard");
    currentUser = dashboard.user;
    updateSignedInInterface();
    document.querySelector("#dashboard-title").textContent =
      view === "inbox" ? "Inbox." : view === "chats" ? "My chats." : "My profile.";
    document.querySelector("#dashboard-greeting").textContent = view === "inbox"
      ? "New messages from your swap partners."
      : view === "chats"
        ? "Open a conversation to message the other person."
        : `Hi, ${currentUser.name}. Here's your profile and swaps.`;
    document.querySelector("#profile-name").textContent = currentUser.name;
    document.querySelector("#profile-email").textContent = currentUser.email;
    document.querySelector("#profile-card").hidden = view !== "profile";
    document.querySelector("#swap-count").textContent = String(dashboard.requests.length);
    document.querySelector("#skill-count").textContent = String(dashboard.skills_count);
    const activeRequests = dashboard.requests.filter(
      (request) => ["pending", "accepted"].includes(request.status)
    );
    const unreadCount = activeRequests.reduce(
      (total, request) => total + Number(request.unread_count || 0),
      0
    );
    document.querySelector("#inbox-count").textContent = String(unreadCount);
    document.querySelector("#inbox-badge").textContent = String(unreadCount);
    document.querySelector("#inbox-badge").hidden = unreadCount === 0;
    document.querySelectorAll("[data-dashboard-view]").forEach((button) => {
      button.classList.toggle("active", button.dataset.dashboardView === view);
    });

    const visibleRequests = view === "inbox"
      ? activeRequests.filter((request) => Number(request.unread_count) > 0)
      : view === "chats"
        ? activeRequests
        : dashboard.requests;
    if (visibleRequests.length === 0) {
      const empty = document.createElement("div");
      empty.className = "dashboard-empty";
      empty.textContent = view === "inbox"
        ? "You're all caught up. New messages will appear here."
        : view === "chats"
          ? "Messages about swap requests will appear here."
          : "No requests yet. Find a skill you like and suggest a swap.";
      requestList.append(empty);
      return;
    }

    visibleRequests.forEach((request) => {
      const item = document.createElement("div");
      item.className = "request-item";
      const details = document.createElement("div");
      const partnerName = request.direction === "sent"
        ? request.listing_owner_name
        : request.requester_name;
      const isChatView = view === "chats" || view === "inbox";
      const title = document.createElement(isChatView ? "button" : "strong");
      if (isChatView) {
        title.className = "chat-profile-link";
        title.type = "button";
        title.dataset.openConversation = String(request.id);
        title.textContent = partnerName;
      } else {
        title.textContent = request.skill;
      }
      const subtitle = document.createElement("small");
      let inboxPreview = null;
      if (isChatView) {
        if (view === "inbox") {
          subtitle.textContent = `${request.skill} · New message`;
          inboxPreview = document.createElement("p");
          inboxPreview.className = "inbox-message-preview";
          inboxPreview.textContent = request.unread_message || request.note;
        } else {
          const sender = request.last_message_sender_id === currentUser.id
            ? "You: "
            : `${partnerName}: `;
          subtitle.textContent =
            `${request.skill} · ${sender}${request.last_message || request.note}`;
        }
      } else {
        subtitle.textContent = request.direction === "sent"
          ? `To ${request.listing_owner_name} · You offer ${request.offered_skill} · ${request.note}`
          : `From ${request.requester_name} · Offers ${request.offered_skill} · ${request.note}`;
      }
      details.append(title, subtitle);
      if (inboxPreview) details.append(inboxPreview);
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
      }

      if (isChatView && ["pending", "accepted"].includes(request.status)) {
        const button = document.createElement("button");
        button.className = "request-action";
        button.type = "button";
        button.dataset.openConversation = String(request.id);
        button.textContent = "Open chat";
        actions.append(button);
        if (Number(request.unread_count) > 0) {
          const unread = document.createElement("span");
          unread.className = "request-unread";
          unread.textContent = `${request.unread_count} new`;
          actions.append(unread);
        }
      } else if (!isChatView && request.status === "pending") {
        if (request.direction === "sent") {
          const button = document.createElement("button");
          button.className = "request-action";
          button.type = "button";
          button.dataset.requestId = String(request.id);
          button.dataset.status = "cancel";
          button.textContent = "Cancel";
          actions.append(button);
        }
        const messageButton = document.createElement("button");
        messageButton.className = "request-action";
        messageButton.type = "button";
        messageButton.dataset.openConversation = String(request.id);
        messageButton.textContent = "Message";
        actions.append(messageButton);
      } else if (!isChatView && request.status === "accepted") {
        const button = document.createElement("button");
        button.className = "request-action";
        button.type = "button";
        button.dataset.openConversation = String(request.id);
        button.textContent = "Chat & schedule";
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

function localDateTimeValue(date) {
  const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return localDate.toISOString().slice(0, 16);
}

function renderSchedule(request) {
  const summary = document.querySelector("#schedule-summary");
  const confirmButton = document.querySelector("#confirm-schedule");
  summary.replaceChildren();

  const heading = document.createElement("strong");
  const detail = document.createElement("span");
  if (request.schedule_status === "none") {
    heading.textContent = "No meetup time yet";
    detail.textContent = "Propose a time below, then the other person can confirm it.";
  } else {
    const date = new Date(request.scheduled_at);
    heading.textContent = request.schedule_status === "confirmed"
      ? "Meetup confirmed"
      : "Meetup time proposed";
    detail.textContent =
      `${date.toLocaleString()} · ${request.meeting_location} · Proposed by ${request.schedule_by_name}`;
    if (request.schedule_status === "pending" && request.schedule_by !== currentUser.id) {
      detail.textContent += " · Confirm below or propose another time.";
    } else if (request.schedule_status === "pending") {
      detail.textContent += " · Waiting for the other person to confirm.";
    }
  }
  summary.append(heading, detail);
  confirmButton.hidden =
    request.schedule_status !== "pending" || request.schedule_by === currentUser.id;
}

async function renderConversation(requestId, forceScroll = false) {
  const messages = document.querySelector("#message-list");
  const shouldScroll = forceScroll ||
    messages.scrollHeight - messages.scrollTop - messages.clientHeight < 48;
  try {
    const data = await api(`/api/requests/${requestId}/conversation`);
    if (!conversationDialog.open || requestId !== activeConversationId) return;
    const swap = data.request;
    const isRequester = swap.requester_id === currentUser.id;
    const partnerName = isRequester ? swap.listing_owner_name : swap.requester_name;
    const partnerSkill = isRequester ? swap.skill : swap.offered_skill;
    document.querySelector("#conversation-title").textContent = `Chat with ${partnerName}`;
    document.querySelector("#conversation-subtitle").textContent =
      `${swap.skill} · ${swap.status === "accepted" ? "Swap accepted" : "Request pending"}`;
    document.querySelector("#conversation-profile-name").textContent = partnerName;
    document.querySelector("#conversation-profile-skill").textContent =
      `Offers: ${partnerSkill}`;
    document.querySelector("#conversation-profile-avatar").textContent =
      partnerName.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
    document.querySelector("#schedule-panel").hidden = swap.status !== "accepted";
    document.querySelector("#schedule-locked").hidden = swap.status === "accepted";
    document.querySelector("#schedule-form").hidden = swap.status !== "accepted";
    renderSchedule(swap);

    messages.replaceChildren();
    if (data.messages.length === 0) {
      const empty = document.createElement("div");
      empty.className = "chat-empty";
      empty.textContent = "No messages yet. Say hello and talk about your swap.";
      messages.append(empty);
    } else {
      data.messages.forEach((message) => {
        const bubble = document.createElement("article");
        bubble.className = message.sender_id === currentUser.id
          ? "chat-message own"
          : "chat-message";
        const sender = document.createElement("strong");
        sender.textContent = message.sender_id === currentUser.id ? "You" : message.sender_name;
        const body = document.createElement("p");
        body.textContent = message.body;
        const sentAt = document.createElement("time");
        sentAt.dateTime = new Date(message.created_at * 1000).toISOString();
        sentAt.textContent = new Date(message.created_at * 1000).toLocaleString();
        bubble.append(sender, body, sentAt);
        messages.append(bubble);
      });
    }
    if (shouldScroll) messages.scrollTop = messages.scrollHeight;
  } catch (error) {
    messages.replaceChildren();
    const failure = document.createElement("div");
    failure.className = "chat-empty";
    failure.textContent = `Couldn't load this conversation: ${error.message}`;
    messages.append(failure);
  }
}

async function openConversation(requestId) {
  activeConversationId = requestId;
  document.querySelector("#message-form").reset();
  document.querySelector("#schedule-form").reset();
  document.querySelector("#schedule-time").min =
    localDateTimeValue(new Date(Date.now() + 60_000));
  setMessage("message-error", "");
  setMessage("schedule-error", "");
  conversationDialog.showModal();
  await renderConversation(requestId, true);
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
    const createdRequest = await api("/api/requests", {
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
    await renderDashboard("chats");
    await openConversation(createdRequest.id);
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
  await renderDashboard("profile");
});

inboxLink.addEventListener("click", async (event) => {
  event.preventDefault();
  dashboardDialog.showModal();
  await renderDashboard("inbox");
});

document.querySelectorAll("[data-dashboard-view]").forEach((button) => {
  button.addEventListener("click", async () => {
    await renderDashboard(button.dataset.dashboardView);
  });
});

document.querySelector("#request-list").addEventListener("click", async (event) => {
  const conversationButton = event.target.closest("button[data-open-conversation]");
  if (conversationButton) {
    await openConversation(Number(conversationButton.dataset.openConversation));
    return;
  }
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

document.querySelector("#message-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = new FormData(form);
  setMessage("message-error", "");
  try {
    await api(`/api/requests/${activeConversationId}/messages`, {
      method: "POST",
      body: JSON.stringify({ message: formData.get("message") })
    });
    form.reset();
    await renderConversation(activeConversationId, true);
  } catch (error) {
    setMessage("message-error", error.message);
  }
});

document.querySelector("#open-schedule").addEventListener("click", async () => {
  setMessage("schedule-error", "");
  scheduleDialog.showModal();
  if (activeConversationId !== null) {
    await renderConversation(activeConversationId);
  }
});

document.querySelector("#schedule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const startsAt = document.querySelector("#schedule-time").value;
  const localDate = new Date(startsAt);
  if (!startsAt || Number.isNaN(localDate.getTime()) || localDate.getTime() <= Date.now()) {
    setMessage("schedule-error", "Choose a future date and time.");
    return;
  }
  const formData = new FormData(form);
  setMessage("schedule-error", "");
  try {
    await api(`/api/requests/${activeConversationId}/schedule`, {
      method: "POST",
      body: JSON.stringify({
        starts_at: localDate.toISOString(),
        location: formData.get("location")
      })
    });
    await renderConversation(activeConversationId);
  } catch (error) {
    setMessage("schedule-error", error.message);
  }
});

document.querySelector("#confirm-schedule").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  setMessage("schedule-error", "");
  try {
    await api(`/api/requests/${activeConversationId}/schedule/accept`, {
      method: "PATCH",
      body: JSON.stringify({})
    });
    await renderConversation(activeConversationId);
  } catch (error) {
    setMessage("schedule-error", error.message);
  } finally {
    button.disabled = false;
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

conversationDialog.addEventListener("close", () => {
  activeConversationId = null;
  if (dashboardDialog.open && currentUser) void renderDashboard();
});

initialize();
window.setInterval(async () => {
  await loadListings();
  if (dashboardDialog.open && currentUser) await renderDashboard();
}, 15_000);
window.setInterval(async () => {
  if (conversationDialog.open && activeConversationId !== null && !refreshingConversation) {
    refreshingConversation = true;
    try {
      await renderConversation(activeConversationId);
    } finally {
      refreshingConversation = false;
    }
  }
}, 5_000);
